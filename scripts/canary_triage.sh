#!/usr/bin/env bash
# Turn a recorder.canary report.json into GitHub issues + alerts.
#
#   scripts/canary_triage.sh canary-out/report.json
#
# One open issue per failing source ("[scraper-canary] <source>", label
# `scraper-canary` + `canary:<state>`) is the only state. States: `blocked`,
# `broken`, `stale` (our own job stopped reading the site), and `blocked+stale`
# / `broken+stale` when both are true (still ONE issue).
#   ok                      -> close the source's open issue, if any
#   not ok, new             -> open an issue, alert
#   state changed           -> relabel, comment, alert
#   same state as last run  -> nothing (no repeat alert, no repeat agent run)
#   feed_ok=false in the report (staleness unknown this run)
#                           -> an issue that says `stale` is left as it is
#   no report.json (missing, empty, not JSON: the canary itself died)
#                           -> ONE issue "[scraper-canary] canary did not run"
#                              + alert, once; it closes on the next good report
#   a state this script has no label for
#                           -> logged, skipped; the other sources go on
# Prints `heal=<json list of {source, issue}>` to $GITHUB_OUTPUT: the sources
# that just became `broken` (or every broken one when FORCE_HEAL=true). A
# source that is only `stale` or `blocked` is never in it: no parser to fix.
#
# `reason` is text an adapter may have quoted from a page. In an issue it gets
# a zero-width space after every `@` (no live mention) and a length cap.
#
# Needs: gh (GH_TOKEN, GH_REPO), jq. Telegram is optional (TELEGRAM_BOT_TOKEN,
# TELEGRAM_CHAT_ID, TELEGRAM_TOPIC_HEALTH).
set -euo pipefail

report="${1:?usage: canary_triage.sh <report.json>}"
run_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID:-}"

notify() {
  [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]] || return 0
  local args=(--form-string "chat_id=${TELEGRAM_CHAT_ID}" --form-string "text=$1"
              --form-string "disable_web_page_preview=true")
  [[ -n "${TELEGRAM_TOPIC_HEALTH:-}" ]] && args+=(--form-string "message_thread_id=${TELEGRAM_TOPIC_HEALTH}")
  curl -sS -m 20 -o /dev/null "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" "${args[@]}" \
    || echo "telegram send failed (ignored)" >&2
}

gh label create scraper-canary --color BFD4F2 --description "Scraper canary: a source stopped parsing" --force >/dev/null
gh label create canary:blocked --color FBCA04 --description "Site refuses the canary (no code fix)" --force >/dev/null
gh label create canary:broken --color D93F0B --description "Site answers, parser fails (code fix)" --force >/dev/null
gh label create canary:stale --color C5DEF5 --description "Our own job stopped reading the site (no code fix)" --force >/dev/null
gh label create canary:blocked+stale --color FBCA04 --description "Site refuses the canary AND our job stopped reading it" --force >/dev/null
gh label create canary:broken+stale --color D93F0B --description "Parser fails AND our job stopped reading it" --force >/dev/null

open_issues="$(gh issue list --state open --label scraper-canary --limit 200 --json number,title,labels)"

# The canary itself: no usable report = one issue + one alert, not silence.
dead_title="[scraper-canary] canary did not run"
dead_issue="$(jq -r --arg t "$dead_title" '[.[] | select(.title == $t)][0].number // empty' <<<"$open_issues")"
if ! jq -e '.sources | type == "object"' "$report" >/dev/null 2>&1; then
  if [[ -z "$dead_issue" ]]; then
    dead_issue="$(gh issue create --title "$dead_title" --label scraper-canary --label canary:broken --body "The scraper canary wrote no usable \`report.json\` (crash, timeout or a failed install). NO source was checked in this run. Log: ${run_url}

This issue closes itself when the canary writes a report again." | grep -oE '[0-9]+$')"
    notify "🚨 scraper-canary: the canary did not run — no source was checked. ${run_url}"
  fi
  echo "heal=[]"
  [[ -n "${GITHUB_OUTPUT:-}" ]] && echo "heal=[]" >> "$GITHUB_OUTPUT"
  exit 0
fi
if [[ -n "$dead_issue" ]]; then
  gh issue close "$dead_issue" --comment "The canary wrote a report again. ${run_url}" >/dev/null
  notify "✅ scraper-canary: the canary runs again"
fi

feed_ok="$(jq -r 'if .feed_ok == false then "false" else "true" end' "$report")"
heal='[]'

while IFS=$'\t' read -r src state reason gh_reason; do
  title="[scraper-canary] ${src}"
  case "$state" in
    ok|blocked|broken|stale|blocked+stale|broken+stale) ;;
    *) echo "canary_triage: ${src}: unknown state '${state}', skipped" >&2; continue ;;
  esac
  issue="$(jq -r --arg t "$title" '[.[] | select(.title == $t)][0].number // empty' <<<"$open_issues")"
  prev="$(jq -r --arg t "$title" '[.[] | select(.title == $t)][0].labels // [] | map(.name)
          | map(select(startswith("canary:")))[0] // "" | sub("^canary:"; "")' <<<"$open_issues")"

  # The status feed was unreadable: this run cannot say "no longer stale".
  [[ "$feed_ok" != "true" && "$prev" == *stale* ]] && continue

  if [[ "$state" == "ok" ]]; then
    if [[ -n "$issue" ]]; then
      gh issue close "$issue" --comment "Recovered: \`${src}\` is ok again (${gh_reason}). ${run_url}" >/dev/null
      notify "✅ scraper-canary: ${src} recovered (${reason})"
    fi
    continue
  fi

  became_broken=false
  if [[ -z "$issue" ]]; then
    body="The scraper canary reports \`${src}\` as **${state}**.

**Reason:** ${gh_reason}

Evidence (HTTP responses the adapter saw): artifact \`canary-out\` on ${run_url}

- \`blocked\` = the site refuses the runner (403/429/timeout). No code fix; check the IP/proxy.
- \`broken\` = the site answers but the parser gets nothing usable. The fix agent opens a draft PR and links it here.
- \`stale\` = the site may be fine, but OUR job has not read it inside its window (\`paused\` on /platform/api/sites). No code fix and no fix agent. Look at: the recorder health table (\`python -m recorder health\`), \`~/.blackwhole/logs/recorder.log\`, the proxy env (\`RECORDER_PROXY_URL\` / \`RECORDER_PROXY_HOSTS\`), and for a \`deals-<site>\` source the daily discovery job (\`scripts/run_discovery.sh\`).
- \`blocked+stale\` / \`broken+stale\` = both are true.

This issue closes itself when the canary passes again."
    issue="$(gh issue create --title "$title" --label scraper-canary --label "canary:${state}" --body "$body" | grep -oE '[0-9]+$')"
    notify "🚨 scraper-canary: ${src} is ${state} — ${reason}
${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/issues/${issue}"
    [[ "$state" == broken* ]] && became_broken=true
  elif [[ "$prev" != "$state" ]]; then
    gh issue edit "$issue" --remove-label "canary:${prev}" --add-label "canary:${state}" >/dev/null
    gh issue comment "$issue" --body "State changed: **${prev}** → **${state}**. ${gh_reason} — ${run_url}" >/dev/null
    notify "🚨 scraper-canary: ${src} went ${prev} → ${state} — ${reason}"
    [[ "$state" == broken* && "$prev" != broken* ]] && became_broken=true
  fi

  if [[ "$state" == broken* && ( "$became_broken" == true || "${FORCE_HEAL:-false}" == "true" ) ]]; then
    heal="$(jq -c --arg s "$src" --argjson i "$issue" '. + [{source: $s, issue: $i}]' <<<"$heal")"
  fi
done < <(jq -r '.sources | to_entries[]
  | ((.value.reason // "") | tostring | gsub("[[:cntrl:]]"; " ") | .[0:600]) as $r
  | [.key, (.value.state | tostring), $r, ($r | gsub("@\u200b?"; "@\u200b"))] | @tsv' "$report")

echo "heal=${heal}"
[[ -n "${GITHUB_OUTPUT:-}" ]] && echo "heal=${heal}" >> "$GITHUB_OUTPUT"
exit 0
