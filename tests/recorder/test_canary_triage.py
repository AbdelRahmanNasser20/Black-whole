"""scripts/canary_triage.sh — which issues it opens/closes and who gets the fix
agent. `gh` is a stub on PATH that logs its arguments; nothing leaves the box."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("jq")), reason="needs bash + jq")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "canary_triage.sh"
GH_STUB = """#!/usr/bin/env bash
all="$*"
printf '%s\\n' "${all//$'\\n'/ }" >> "$GH_LOG"
case "$1 $2" in
  "issue list") cat "$GH_ISSUES" ;;
  "issue create") echo "https://github.com/o/r/issues/77" ;;
esac
"""


def _issue(number, source, state):
    return {"number": number, "title": f"[scraper-canary] {source}",
            "labels": [{"name": "scraper-canary"}, {"name": f"canary:{state}"}]}


def triage(tmp_path, sources, issues=(), feed_ok=True, force_heal=False):
    """-> (heal list, the gh calls that change something)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(0o755)
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"feed_ok": feed_ok, "sources": {
        k: {"state": s, "reason": f"reason of {k}", "lots": 0} for k, s in sources.items()}}))
    (tmp_path / "issues.json").write_text(json.dumps(list(issues)))
    log, out = tmp_path / "gh.log", tmp_path / "out.txt"
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GH_LOG": str(log),
           "GH_ISSUES": str(tmp_path / "issues.json"), "GITHUB_OUTPUT": str(out),
           "FORCE_HEAL": "true" if force_heal else "false"}
    subprocess.run(["bash", str(SCRIPT), str(report)], check=True, env=env, capture_output=True)
    heal = json.loads(out.read_text().strip().removeprefix("heal="))
    calls = [c for c in log.read_text().splitlines() if not c.startswith(("label create", "issue list"))]
    return heal, calls


def test_new_stale_source_gets_one_issue_and_no_fix_agent(tmp_path):
    heal, calls = triage(tmp_path, {"public_surplus": "stale"})
    assert heal == []
    assert len(calls) == 1 and calls[0].startswith("issue create")
    assert "--label canary:stale" in calls[0]
    for hint in ("python -m recorder health", "recorder.log", "RECORDER_PROXY_URL", "RECORDER_PROXY_HOSTS",
                 "run_discovery.sh"):
        assert hint in calls[0]


def test_stale_is_never_healed_even_when_forced(tmp_path):
    heal, calls = triage(tmp_path, {"mibid": "stale", "deals-kbid": "blocked+stale"},
                         issues=[_issue(5, "mibid", "stale"), _issue(6, "deals-kbid", "blocked+stale")],
                         force_heal=True)
    assert heal == [] and calls == []                 # same state as last run: no repeat alert


def test_blocked_source_that_is_also_stale_keeps_its_one_issue(tmp_path):
    heal, calls = triage(tmp_path, {"public_surplus": "blocked+stale"}, issues=[_issue(5, "public_surplus", "blocked")])
    assert heal == []
    assert calls[0] == "issue edit 5 --remove-label canary:blocked --add-label canary:blocked+stale"
    assert calls[1].startswith("issue comment 5") and len(calls) == 2


def test_stale_issue_closes_when_the_site_is_live_again(tmp_path):
    _heal, calls = triage(tmp_path, {"public_surplus": "ok"}, issues=[_issue(5, "public_surplus", "stale")])
    assert len(calls) == 1 and calls[0].startswith("issue close 5")


def test_unreadable_feed_leaves_a_stale_issue_alone(tmp_path):
    heal, calls = triage(tmp_path, {"public_surplus": "ok", "mibid": "blocked"}, feed_ok=False,
                         issues=[_issue(5, "public_surplus", "stale"), _issue(6, "mibid", "blocked+stale")])
    assert heal == [] and calls == []


def test_broken_and_stale_still_gets_the_fix_agent_once(tmp_path):
    heal, _calls = triage(tmp_path, {"deals-kbid": "broken+stale"})
    assert heal == [{"source": "deals-kbid", "issue": 77}]


def test_broken_source_turning_stale_too_does_not_rerun_the_agent(tmp_path):
    heal, calls = triage(tmp_path, {"hibid": "broken+stale"}, issues=[_issue(9, "hibid", "broken")])
    assert heal == [] and calls[0].startswith("issue edit 9")
    heal, _calls = triage(tmp_path / "back", {"hibid": "broken"}, issues=[_issue(9, "hibid", "broken+stale")])
    assert heal == []


def test_existing_states_behave_as_before(tmp_path):
    heal, calls = triage(tmp_path, {"usgovbid": "broken", "gsa": "blocked", "hibid": "ok", "mnbid": "broken"},
                         issues=[_issue(3, "hibid", "blocked"), _issue(4, "mnbid", "blocked")])
    assert heal == [{"source": "usgovbid", "issue": 77}, {"source": "mnbid", "issue": 4}]
    assert [c.split(" --")[0] for c in calls] == [
        "issue create", "issue create", "issue close 3", "issue edit 4", "issue comment 4"]
