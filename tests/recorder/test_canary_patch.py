"""scripts/canary_patch_check.py — the fix agent's change crosses from job to job as a
patch (data). `targets` says which files a fix may touch, `build` writes the patch,
`check` applies it on a fresh checkout or refuses it whole. Real git, temp repos only."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from deals import sites
from recorder import canary, cli
from scripts import canary_patch_check as pc
from scripts.canary_patch_check import PatchRefused

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "canary_patch_check.py"
WORKFLOW_TEXT = (ROOT / ".github" / "workflows" / "scraper-canary.yml").read_text()
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null"]
T = {"adapter": ["deals/adapters/kbid.py"], "tests": ["tests/deals/test_kbid_adapter.py"],
     "fixtures": ["tests/deals/fixtures/kbid/"]}
BASE_FILES = ["deals/adapters/kbid.py", "deals/adapters/base.py", "deals/adapters/__init__.py", "deals/sites.py",
              "tests/deals/test_kbid_adapter.py", "tests/deals/fixtures/kbid/old.html",
              "tests/deals/adapter_contract.py", "tests/conftest.py", "recorder/canary.py",
              ".github/workflows/scraper-canary.yml", "pyproject.toml"]


def run(repo, *args, **kw):
    return subprocess.run([*GIT, *args], cwd=repo, check=True, capture_output=True, **kw)


@pytest.fixture
def repos(tmp_path):
    """-> (agent tree, fresh checkout of the same base commit, base sha)."""
    agent, fresh = tmp_path / "agent", tmp_path / "fresh"
    subprocess.run([*GIT, "init", "-q", str(agent)], check=True)
    for f in BASE_FILES:
        (agent / f).parent.mkdir(parents=True, exist_ok=True)
        (agent / f).write_text("base\n")
    run(agent, "add", "-A")
    run(agent, "commit", "-qm", "base")
    base = run(agent, "rev-parse", "HEAD").stdout.decode().strip()
    subprocess.run([*GIT, "clone", "-q", str(agent), str(fresh)], check=True)
    return agent, fresh, base


def full_patch(agent, tmp_path) -> Path:
    """A patch of EVERYTHING changed in the agent tree: what a forged hand-off holds."""
    run(agent, "add", "-A")
    out = tmp_path / "all.patch"
    out.write_bytes(run(agent, "diff", "--cached", "--binary", "-M", "HEAD").stdout)
    return out


def clean(repo) -> bool:
    return run(repo, "status", "--porcelain").stdout == b"" and run(repo, "diff", "--cached", "HEAD").stdout == b""


# ── targets ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("source", [*cli.SOURCE_NAMES, *(canary.DEALS_PREFIX + k for k in sites.enabled_sites()
                                                         if k not in cli.SOURCE_NAMES)])
def test_every_source_resolves_to_files_that_exist(source):
    t = pc.targets(source)
    pc.check_targets(source, t)                                  # the shape `check` accepts
    for path in t["adapter"] + t["tests"]:
        assert (ROOT / path).is_file(), path
    assert not set(t["adapter"] + t["tests"]) & set(pc.NEVER)
    assert all(d.endswith("/") for d in t["fixtures"]) and t["fixtures"]


def test_tenants_resolve_to_the_module_that_holds_the_parser():
    assert pc.targets("deals-rollerauction")["adapter"] == ["deals/adapters/auctioneersoftware.py"]
    assert pc.targets("deals-jeffmartin")["tests"] == ["tests/deals/test_jeffmartin_adapter.py"]
    assert pc.targets("deals-bidrl")["adapter"] == ["deals/adapters/bidrl.py", "deals/adapters/auctionmethod.py"]
    assert pc.targets("obenauf") == {"adapter": ["recorder/sources/obenauf.py", "recorder/sources/maxanet.py"],
                                     "tests": ["tests/recorder/test_maxanet.py"],
                                     "fixtures": ["tests/recorder/fixtures/maxanet/"]}
    assert "tests/deals/test_govdeals_ca_adapter.py" not in json.dumps(pc.targets("govdeals"))


def test_targets_command_drops_a_source_it_cannot_resolve(capsys):
    heal = [{"source": "deals-kbid", "issue": 7}, {"source": "no_such_source", "issue": 8},
            {"source": "$(touch pwned)", "issue": 9}]
    assert pc.main(["targets", "--heal", json.dumps(heal)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [(e["source"], e["issue"]) for e in out] == [("deals-kbid", 7)] and out[0]["paths"] == pc.targets("deals-kbid")


@pytest.mark.parametrize("forged", [
    {**T, "adapter": ["recorder/canary.py"]}, {**T, "adapter": ["deals/adapters/base.py"]},
    {**T, "adapter": ["recorder/sources/base.py"]}, {**T, "adapter": ["deals/adapters/__init__.py"]},
    {**T, "adapter": ["deals/sites.py"]}, {**T, "adapter": [".github/workflows/scraper-canary.yml"]},
    {**T, "adapter": ["deals/adapters/../../pyproject.toml"]}, {**T, "adapter": []},
    {**T, "tests": ["tests/conftest.py"]}, {**T, "tests": ["tests/deals/adapter_contract.py"]},
    {**T, "tests": ["tests/deals/conftest.py"]}, {**T, "fixtures": ["tests/"]}, {**T, "fixtures": ["tests/deals/"]},
    {**T, "fixtures": ["tests/deals/fixtures/"]}, {**T, "fixtures": ["tests/deals/fixtures/kbid"]},
    {**T, "extra": []}, ["deals/adapters/kbid.py"], "x", None,
])
def test_a_forged_target_list_is_refused(forged):
    with pytest.raises(PatchRefused):
        pc.check_targets("deals-kbid", forged)


@pytest.mark.parametrize("source", ["", "Deals-KBID", "a/b", "a b", "$(id)", "x" * 61, "a\nb", None])
def test_a_source_name_that_is_not_a_plain_key_is_refused(source):
    with pytest.raises(PatchRefused):
        pc.check_targets(source, T)


# ── build + check: the honest path ──────────────────────────────────────────

def test_the_fix_crosses_as_a_patch_and_only_the_target_paths(repos, tmp_path):
    agent, fresh, base = repos
    (agent / "deals/adapters/kbid.py").write_text("fixed\n")
    (agent / "tests/deals/test_kbid_adapter.py").write_text("new test\n")
    (agent / "tests/deals/fixtures/kbid/new.html").write_bytes(b"<html>\x00\xff binary</html>")
    (agent / "deals/sites.py").write_text("enabled everywhere\n")              # outside: left behind
    (agent / "recorder/canary.py").write_text("always ok\n")
    patch = tmp_path / "fix.patch"
    assert pc.build(agent, T, base, patch) > 0
    assert "deals/sites.py" not in patch.read_text(errors="replace")
    changed = pc.check(fresh, patch, "deals-kbid", T)
    assert sorted(changed) == ["deals/adapters/kbid.py", "tests/deals/fixtures/kbid/new.html",
                               "tests/deals/test_kbid_adapter.py"]
    assert (fresh / "deals/adapters/kbid.py").read_text() == "fixed\n"
    assert (fresh / "tests/deals/fixtures/kbid/new.html").read_bytes() == b"<html>\x00\xff binary</html>"
    assert (fresh / "deals/sites.py").read_text() == "base\n" and (fresh / "recorder/canary.py").read_text() == "base\n"
    staged = run(fresh, "diff", "--cached", "--name-only", "HEAD").stdout.decode().split()
    assert sorted(staged) == sorted(changed), "the index is exactly the checked change (publish commits the index)"


def test_no_change_is_an_empty_patch_and_an_empty_patch_applies_nothing(repos, tmp_path):
    agent, fresh, base = repos
    (agent / "deals/sites.py").write_text("only a file outside the set\n")
    patch = tmp_path / "fix.patch"
    assert pc.build(agent, T, base, patch) == 0 and patch.read_bytes() == b""
    assert pc.check(fresh, patch, "deals-kbid", T) == [] and clean(fresh)


def test_build_runs_no_hook_filter_or_fsmonitor_of_the_agents_tree(repos, tmp_path):
    """The agent's tree may hold a planted .git/config, hooks and .gitattributes."""
    agent, _fresh, base = repos
    pwned = tmp_path / "pwned"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {pwned}\ncat\n")
    script.chmod(0o755)
    with (agent / ".git/config").open("a") as f:
        f.write(f'[core]\n\tfsmonitor = {script}\n\thooksPath = {tmp_path / "hooks"}\n\tpager = {script}\n'
                f'[filter "x"]\n\tclean = {script}\n\tsmudge = {script}\n'
                f'[diff "x"]\n\ttextconv = {script}\n\tcommand = {script}\n[diff]\n\texternal = {script}\n')
    (tmp_path / "hooks").mkdir()
    for hook in ("pre-commit", "post-index-change", "post-checkout", "reference-transaction"):
        shutil.copy(script, tmp_path / "hooks" / hook)
        shutil.copy(script, agent / ".git/hooks" / hook)
    (agent / ".git/info/attributes").write_text("* filter=x diff=x\n")
    (agent / "tests/deals/fixtures/kbid/.gitattributes").write_text("* filter=x diff=x\n")
    (agent / "deals/adapters/kbid.py").write_text("fixed\n")
    (agent / "tests/deals/fixtures/kbid/new.html").write_text("<html></html>\n")
    patch = tmp_path / "fix.patch"
    assert pc.build(agent, T, base, patch) > 0
    assert not pwned.exists(), "git ran something the agent's tree supplied"
    assert "+fixed" in patch.read_text()


# ── check: everything else is refused, whole, and leaves nothing behind ─────

def _symlink(agent):
    os.symlink("/etc/passwd", agent / "tests/deals/fixtures/kbid/passwd.html")


def _exec_bit(agent):
    (agent / "deals/adapters/kbid.py").chmod(0o755)


def _delete(agent):
    (agent / "tests/deals/test_kbid_adapter.py").unlink()


def _rename_out(agent):
    (agent / "deals/adapters/kbid.py").rename(agent / "deals/adapters/kbid2.py")


def _write(path, text="changed by the agent\n"):
    def change(agent):
        (agent / path).parent.mkdir(parents=True, exist_ok=True)
        (agent / path).write_text(text)
    return change


HOSTILE = {
    "symlink in the fixture folder": _symlink,
    "executable bit on the adapter": _exec_bit,
    "a test file deleted": _delete,
    "the adapter renamed out of the set": _rename_out,
    "the workflow": _write(".github/workflows/scraper-canary.yml"),
    "a new workflow": _write(".github/workflows/pwn.yml"),
    "the canary": _write("recorder/canary.py"),
    "the adapter contract": _write("tests/deals/adapter_contract.py"),
    "the shared adapter base": _write("deals/adapters/base.py"),
    "the site registry": _write("deals/sites.py"),
    "another adapter": _write("deals/adapters/macbid.py"),
    "a package __init__": _write("deals/adapters/__init__.py"),
    "the root conftest": _write("tests/conftest.py"),
    "a conftest beside the tests": _write("tests/deals/conftest.py"),
    "a conftest in the fixture folder": _write("tests/deals/fixtures/kbid/conftest.py"),
    "python in the fixture folder": _write("tests/deals/fixtures/kbid/test_evil.py"),
    "a .pth file": _write("tests/deals/fixtures/kbid/evil.pth"),
    "sitecustomize": _write("sitecustomize.py"),
    "pyproject": _write("pyproject.toml"),
    "pytest.ini": _write("pytest.ini"),
    "setup.cfg in the fixture folder": _write("tests/deals/fixtures/kbid/setup.cfg"),
    "tox.ini": _write("tox.ini"),
    "a dot file in the fixture folder": _write("tests/deals/fixtures/kbid/.gitattributes"),
    "a new test module": _write("tests/deals/test_kbid_extra.py"),
    "another source's fixture": _write("tests/deals/fixtures/macbid/new.json"),
    "a file name with a space": _write("tests/deals/fixtures/kbid/a b.html"),
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_a_patch_with_one_path_outside_the_set_is_refused_whole(name, repos, tmp_path):
    agent, fresh, _base = repos
    (agent / "tests/deals/fixtures/kbid/new.html").write_text("an honest part\n")
    HOSTILE[name](agent)
    patch = full_patch(agent, tmp_path)
    with pytest.raises(PatchRefused):
        pc.check(fresh, patch, "deals-kbid", T)
    assert clean(fresh), "a refused patch left a file or a staged change"
    assert not (fresh / "tests/deals/fixtures/kbid/new.html").exists(), "the honest part was applied anyway"


def test_build_cannot_be_used_to_smuggle_a_symlink(repos, tmp_path):
    agent, fresh, base = repos
    _symlink(agent)
    patch = tmp_path / "fix.patch"
    pc.build(agent, T, base, patch)
    with pytest.raises(PatchRefused, match="mode"):
        pc.check(fresh, patch, "deals-kbid", T)
    assert clean(fresh)


@pytest.mark.parametrize("text", [
    "not a patch at all\n",
    "From 0000 Mon Sep 17 00:00:00 2001\nFrom: a <a@b>\nSubject: [PATCH] x\n\n---\n",       # a mailbox, no diff
    "diff --git a/../../etc/passwd b/../../etc/passwd\n--- a/../../etc/passwd\n+++ b/../../etc/passwd\n"
    "@@ -0,0 +1 @@\n+x\n",
    "diff --git a/.git/hooks/pre-commit b/.git/hooks/pre-commit\nnew file mode 100755\n--- /dev/null\n"
    "+++ b/.git/hooks/pre-commit\n@@ -0,0 +1 @@\n+#!/bin/sh\n",
    "diff --git a/.git/config b/.git/config\nnew file mode 100644\n--- /dev/null\n+++ b/.git/config\n"
    "@@ -0,0 +1 @@\n+[core]\n",
])
def test_garbage_and_escapes_are_refused(text, repos, tmp_path):
    _agent, fresh, _base = repos
    patch = tmp_path / "bad.patch"
    patch.write_text(text)
    with pytest.raises(PatchRefused):
        pc.check(fresh, patch, "deals-kbid", T)
    assert clean(fresh) and not (fresh / ".git/hooks/pre-commit").exists()


def test_an_oversized_patch_and_a_dirty_checkout_are_refused(repos, tmp_path, monkeypatch):
    agent, fresh, base = repos
    (agent / "deals/adapters/kbid.py").write_text("fixed\n")
    patch = tmp_path / "fix.patch"
    pc.build(agent, T, base, patch)
    (fresh / "deals/sites.py").write_text("someone was here first\n")
    with pytest.raises(PatchRefused, match="not clean"):
        pc.check(fresh, patch, "deals-kbid", T)
    run(fresh, "checkout", "--", ".")
    monkeypatch.setattr(pc, "MAX_PATCH_BYTES", 10)
    with pytest.raises(PatchRefused, match="limit"):
        pc.check(fresh, patch, "deals-kbid", T)
    with pytest.raises(PatchRefused, match="limit"):
        pc.build(agent, T, base, tmp_path / "again.patch")


def test_the_command_fails_closed_with_one_clear_line(repos, tmp_path):
    """As the workflow runs it: `python3 -I`, no import from the tree, exit 1 + REFUSED."""
    agent, fresh, _base = repos
    _write("deals/sites.py")(agent)
    patch = full_patch(agent, tmp_path)
    proc = subprocess.run(["python3", "-I", str(SCRIPT), "check", "--source", "deals-kbid", "--targets", json.dumps(T),
                           "--repo", str(fresh), str(patch)], capture_output=True, text=True, cwd=tmp_path)
    assert proc.returncode == 1 and proc.stdout.startswith("REFUSED: ") and "deals/sites.py" in proc.stdout
    assert len(proc.stdout.strip().splitlines()) == 1 and clean(fresh)
    bad = subprocess.run(["python3", "-I", str(SCRIPT), "check", "--source", "deals-kbid", "--targets", "{not json",
                          "--repo", str(fresh), str(patch)], capture_output=True, text=True, cwd=tmp_path)
    assert bad.returncode == 1 and bad.stdout.startswith("REFUSED: ")
    ok = subprocess.run(["python3", "-I", str(SCRIPT), "targets-ok", "--source", "deals-kbid", "--targets",
                         json.dumps(T)], capture_output=True, text=True, cwd=tmp_path)
    assert ok.returncode == 0


def test_build_and_check_need_nothing_but_the_standard_library():
    """They run with `python3 -I` in jobs that install nothing."""
    text = SCRIPT.read_text()
    top = re.findall(r"(?m)^(?:import|from) (\S+)", text)
    assert set(top) <= {"__future__", "argparse", "json", "os", "re", "subprocess", "sys", "tempfile", "pathlib"}


# ── the workflow uses it the way these tests assume ─────────────────────────

def test_workflow_takes_the_targets_from_the_canary_job_only():
    wf = yaml.safe_load(WORKFLOW_TEXT)
    assert wf["jobs"]["canary"]["outputs"] == {"heal": "${{ steps.targets.outputs.heal }}"}
    for job in ("heal", "verify", "publish"):
        assert wf["jobs"][job]["env"]["TARGETS"] == "${{ toJSON(matrix.target.paths) }}"
        assert wf["jobs"][job]["strategy"]["matrix"]["target"] == "${{ fromJSON(needs.canary.outputs.heal) }}"
        assert "outputs" not in wf["jobs"][job], "no later job hands a value on as a trusted output"
    for job in ("verify", "publish"):
        runs = "\n".join(str(s.get("run", "")) for s in wf["jobs"][job]["steps"])
        assert 'python3 -I scripts/canary_patch_check.py check --source "$SOURCE" --targets "$TARGETS"' in runs
        assert "git am" not in runs and "git apply" not in runs, "only the checker applies the patch"


def test_every_action_is_pinned_to_a_commit_and_the_cli_to_a_version():
    uses = re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)(.*)$", WORKFLOW_TEXT)
    assert uses and all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", u) and re.search(r"# v\d+", rest)
                        for u, rest in uses), uses
    assert len(re.findall(r"npm install", WORKFLOW_TEXT)) == 1
    assert re.search(r"npm install -g --silent @anthropic-ai/claude-code@\d+\.\d+\.\d+\n", WORKFLOW_TEXT)


def test_the_agent_has_file_tools_only_and_may_write_only_the_targets():
    wf = yaml.safe_load(WORKFLOW_TEXT)
    run_ = next(s for s in wf["jobs"]["heal"]["steps"] if s.get("id") == "agent")["run"]
    assert '--tools "Read,Edit,Write,Glob,Grep"' in run_
    allowed = re.search(r'--allowedTools "([^"]+)"', run_).group(1)
    assert allowed == "Read(${ws}/**),${EDIT_RULES}", "no bare Edit/Write, no Bash"
    denied = re.search(r'--disallowedTools "([^"]+)"', run_).group(1).split(",")
    assert {"Bash", "WebFetch", "WebSearch", "Agent", "mcp__*", "Read(//proc/**)"} <= set(denied)
    # The rules are built from the target list: one Edit rule per file, one per fixture folder.
    jq_prog = re.search(r"EDIT_RULES=\"\$\(jq -r --arg ws \"\$ws\" '(.+?)' <<<", run_, re.S).group(1)
    if shutil.which("jq"):
        rules = subprocess.run(["jq", "-r", "--arg", "ws", "//w", jq_prog], input=json.dumps(T), capture_output=True,
                               text=True, check=True).stdout.strip()
        assert rules == ("Edit(//w/deals/adapters/kbid.py),Edit(//w/tests/deals/test_kbid_adapter.py),"
                         "Edit(//w/tests/deals/fixtures/kbid/**)")
    # The patch is built by the copy made BEFORE the agent ran, never by the tree's file.
    steps = wf["jobs"]["heal"]["steps"]
    copy = next(i for i, s in enumerate(steps) if "sudo install" in str(s.get("run", "")))
    agent = next(i for i, s in enumerate(steps) if s.get("id") == "agent")
    assert copy < agent
    after = "\n".join(str(s.get("run", "")) for s in steps[agent:])
    assert "scripts/canary_patch_check.py" not in after and "/opt/canary/canary_patch_check.py build" in after
