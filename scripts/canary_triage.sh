#!/usr/bin/env bash
# Turn a recorder.canary report.json into GitHub issues + alerts.
#
#   scripts/canary_triage.sh canary-out/report.json
#
# One open issue per failing source ("[scraper-canary] <source>", label
# `scraper-canary` + `canary:blocked` | `canary:broken`) is the only state:
#   ok                      -> close the source's open issue, if any
#   blocked / broken, new   -> open an issue, alert
#   state changed           -> relabel, comment, alert
#   same state as last run  -> nothing (no repeat alert, no repeat agent run)
# Prints `heal=<json list of {source, issue}>` to $GITHUB_OUTPUT: the sources
# that just became `broken` (or every broken one when FORCE_HEAL=true).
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

open_issues="$(gh issue list --state open --label scraper-canary --limit 200 --json number,title,labels)"
heal='[]'

while IFS=$'\t' read -r src state reason; do
  title="[scraper-canary] ${src}"
  issue="$(jq -r --arg t "$title" '[.[] | select(.title == $t)][0].number // empty' <<<"$open_issues")"
  prev="$(jq -r --arg t "$title" '[.[] | select(.title == $t)][0].labels // [] | map(.name)
          | map(select(startswith("canary:")))[0] // "" | sub("^canary:"; "")' <<<"$open_issues")"

  if [[ "$state" == "ok" ]]; then
    if [[ -n "$issue" ]]; then
      gh issue close "$issue" --comment "Recovered: the canary parses \`${src}\` again (${reason}). ${run_url}" >/dev/null
      notify "✅ scraper-canary: ${src} recovered (${reason})"
    fi
    continue
  fi

  became_broken=false
  if [[ -z "$issue" ]]; then
    body="The scraper canary reports \`${src}\` as **${state}**.

**Reason:** ${reason}

Evidence (HTTP responses the adapter saw): artifact \`canary-out\` on ${run_url}

- \`blocked\` = the site refuses the runner (403/429/timeout). No code fix; check the IP/proxy.
- \`broken\` = the site answers but the parser gets nothing usable. The fix agent opens a draft PR and links it here.

This issue closes itself when the canary passes again."
    issue="$(gh issue create --title "$title" --label scraper-canary --label "canary:${state}" --body "$body" | grep -oE '[0-9]+$')"
    notify "🚨 scraper-canary: ${src} is ${state} — ${reason}
${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/issues/${issue}"
    [[ "$state" == "broken" ]] && became_broken=true
  elif [[ "$prev" != "$state" ]]; then
    gh issue edit "$issue" --remove-label "canary:${prev}" --add-label "canary:${state}" >/dev/null
    gh issue comment "$issue" --body "State changed: **${prev}** → **${state}**. ${reason} — ${run_url}" >/dev/null
    notify "🚨 scraper-canary: ${src} went ${prev} → ${state} — ${reason}"
    [[ "$state" == "broken" ]] && became_broken=true
  fi

  if [[ "$state" == "broken" && ( "$became_broken" == true || "${FORCE_HEAL:-false}" == "true" ) ]]; then
    heal="$(jq -c --arg s "$src" --argjson i "$issue" '. + [{source: $s, issue: $i}]' <<<"$heal")"
  fi
done < <(jq -r '.sources | to_entries[] | [.key, .value.state, (.value.reason | gsub("[\t\n]"; " "))] | @tsv' "$report")

echo "heal=${heal}"
[[ -n "${GITHUB_OUTPUT:-}" ]] && echo "heal=${heal}" >> "$GITHUB_OUTPUT"
exit 0
