#!/usr/bin/env python3
"""The hand-off of the scraper canary's fix agent: a patch, as DATA.

The fix agent reads scraped pages, so its output is untrusted. It never
commits. Three steps, each run by `.github/workflows/scraper-canary.yml`:

    targets --heal '<json>'          canary job, base code: which files may a
                                     fix for each source touch (the registry)
    targets-ok --source S --targets '<json>'
                                     agent job: the list has the expected shape
    build   --targets '<json>' --base <sha> --out fix.patch
                                     agent job, AFTER the agent: the diff of
                                     those paths only, as a patch file
    check   --source S --targets '<json>' fix.patch
                                     verify + publish jobs, on a FRESH checkout
                                     of the base commit: apply to the index,
                                     look at what really changed, refuse the
                                     whole patch on any path outside the set

`build` and `check` are standard library only and run with `python3 -I`.
Git never reads a config, hook or filter the agent could have written:
`build` uses a NEW git directory (only the object store of the agent's tree is
read), and every call sets hooksPath / fsmonitor / attributesFile and drops
the system and global config.

`check` exit codes: 0 applied (or empty patch), 1 refused. It fails closed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEALS_PREFIX = "deals-"
MAX_PATCH_BYTES = 2_000_000

SOURCE_RE = re.compile(r"[a-z0-9_-]{1,60}")
ADAPTER_RE = re.compile(r"(deals/adapters|recorder/sources)/[a-z0-9][a-z0-9_]*\.py")
TEST_RE = re.compile(r"tests/(deals|recorder)/test_[a-z0-9_]+\.py")
FIXTURE_DIR_RE = re.compile(r"tests/(deals|recorder)/fixtures/[a-z0-9_]+/")
FIXTURE_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")

# Shared by every source, or the judge itself: never part of an automatic fix,
# whatever the target list says.
NEVER = ("deals/adapters/base.py", "deals/adapters/_browser.py", "recorder/sources/base.py",
         "recorder/canary.py", "tests/deals/adapter_contract.py", "scripts/canary_patch_check.py")
NEVER_NAMES = ("conftest.py", "__init__.py", "sitecustomize.py", "usercustomize.py", "pytest.ini",
               "pyproject.toml", "setup.cfg", "setup.py", "tox.ini")
NEVER_SUFFIXES = (".pth", ".py", ".pyc", ".so", ".sh", ".cfg", ".ini", ".toml", ".yml", ".yaml")  # in a fixture dir
SHARED_MODULES = {"base.py", "__init__.py", "_browser.py"}

# Recorder sources that wrap a deals/ adapter (composition, so the class tree
# does not show it).
EXTRA_ADAPTERS = {"govdeals": ("deals/adapters/govdeals.py",), "allsurplus": ("deals/adapters/govdeals.py",)}


class PatchRefused(Exception):
    """The patch may not be applied. The message says which rule."""


# ── git, with nothing the agent could have written in the loop ──────────────

def git(repo, *args, env=None, check=True) -> subprocess.CompletedProcess:
    clean_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"),
                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
                 "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **(env or {})}
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
           "-c", "core.attributesFile=/dev/null", "-c", "core.pager=cat", "-C", str(repo), *args]
    return subprocess.run(cmd, env=clean_env, capture_output=True, check=check)


# ── targets: the registry says which files a fix may touch ──────────────────

def _class_files(obj, package_dir: str) -> list[str]:
    """Repo paths of the modules that define obj's class and its parents,
    inside `package_dir`, minus the modules every source shares."""
    out = []
    for cls in type(obj).__mro__:
        module = sys.modules.get(cls.__module__)
        file = getattr(module, "__file__", None)
        if not file:
            continue
        try:
            rel = Path(file).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            continue
        if rel.startswith(package_dir + "/") and Path(rel).name not in SHARED_MODULES and rel not in out:
            out.append(rel)
    return out


def targets(source: str, root: Path = ROOT) -> dict:
    """{"adapter": [files], "tests": [files], "fixtures": [dirs/]} for one
    report key. Raises LookupError when a part cannot be found."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if source.startswith(DEALS_PREFIX):
        from deals import sites
        key = source[len(DEALS_PREFIX):]
        adapter = _class_files(sites.get_adapter(key), "deals/adapters")
        area = "deals"
    else:
        from recorder import cli
        key = source
        adapter = _class_files(cli.build_registry()[key], "recorder/sources")
        adapter += [p for p in EXTRA_ADAPTERS.get(key, ()) if p not in adapter]
        area = "recorder"
    stems = [key] + [Path(p).stem for p in adapter if Path(p).stem != key]
    stems = list(dict.fromkeys(stems))
    # Exact names only: a glob would hand govdeals the tests of govdeals_ca.
    tests = [p for stem in stems for p in (f"tests/{area}/test_{stem}.py", f"tests/{area}/test_{stem}_adapter.py",
                                           f"tests/{area}/test_{stem}_source.py") if (root / p).is_file()]
    fixtures = [f"tests/{area}/fixtures/{stem}/" for stem in stems
                if (root / "tests" / area / "fixtures" / stem).is_dir()]
    if not fixtures:
        fixtures.append(f"tests/{area}/fixtures/{key}/")       # a first fixture may create it
    found = {"adapter": adapter, "tests": tests, "fixtures": fixtures}
    if not adapter or not tests:
        raise LookupError(f"{source}: no {'adapter' if not adapter else 'test'} file found")
    check_targets(source, found)
    missing = [p for p in adapter + tests if not (root / p).is_file()]
    if missing:
        raise LookupError(f"{source}: not in the tree: {missing}")
    return found


def check_targets(source: str, t) -> None:
    """The target list itself must have the expected shape. PatchRefused."""
    if not isinstance(source, str) or not SOURCE_RE.fullmatch(source):
        raise PatchRefused(f"source name {source!r} is not [a-z0-9_-]+")
    if not isinstance(t, dict) or set(t) != {"adapter", "tests", "fixtures"} or not all(
            isinstance(v, list) and all(isinstance(p, str) for p in v) for v in t.values()):
        raise PatchRefused("the target list is not {adapter: [...], tests: [...], fixtures: [...]}")
    for kind, pattern in (("adapter", ADAPTER_RE), ("tests", TEST_RE), ("fixtures", FIXTURE_DIR_RE)):
        for p in t[kind]:
            if not pattern.fullmatch(p) or p in NEVER or Path(p).name in NEVER_NAMES:
                raise PatchRefused(f"target {p!r} is not an allowed {kind} path")
    if not t["adapter"] or not t["tests"]:
        raise PatchRefused("the target list names no adapter or no test file")


def path_problem(path: str, t: dict) -> str | None:
    """Why this changed path is outside the set. None = allowed."""
    if path in t["adapter"] or path in t["tests"]:
        return None
    for d in t["fixtures"]:
        if path.startswith(d):
            rest = path[len(d):]
            name = rest.rsplit("/", 1)[-1]
            if not FIXTURE_FILE_RE.fullmatch(rest) or ".." in rest.split("/"):
                return "not a plain file name"
            if name in NEVER_NAMES or name.lower().endswith(NEVER_SUFFIXES):
                return "code or configuration in a fixture folder"
            return None
    return "outside this source's adapter, tests and fixtures"


# ── build: the agent's tree -> a patch of the allowed paths only ────────────

def build(tree: Path, t: dict, base: str, out: Path) -> int:
    """Write the diff of the target paths in `tree` against commit `base`.
    A new git directory: the config, hooks and info/attributes of the tree's
    own .git are never read. -> size of the patch in bytes (0 = no change)."""
    tree = Path(tree).resolve()
    if not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise PatchRefused(f"base {base!r} is not a commit id")
    paths = [p for p in t["adapter"] + t["tests"] + [d.rstrip("/") for d in t["fixtures"]]
             if os.path.lexists(tree / p)]
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q", ".")
        env = {"GIT_DIR": str(Path(tmp) / ".git"), "GIT_WORK_TREE": str(tree),
               "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(tree / ".git" / "objects")}
        git(tmp, "read-tree", base, env=env)
        if paths:
            git(tmp, "add", "--intent-to-add", "--", *paths, env=env)
        diff = git(tmp, "diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color",
                   base, "--", *paths, env=env).stdout if paths else b""
    if len(diff) > MAX_PATCH_BYTES:
        raise PatchRefused(f"the patch is {len(diff)} bytes (limit {MAX_PATCH_BYTES})")
    Path(out).write_bytes(diff)
    return len(diff)


# ── check: a fresh checkout + the patch -> applied, or refused ──────────────

def check(repo: Path, patch: Path, source: str, t) -> list[str]:
    """Apply `patch` in `repo` (a fresh checkout of the base commit) and return
    the changed paths. The patch goes to the INDEX first (no file is written),
    the index is compared with HEAD, and only a change set fully inside the
    targets reaches the work tree. Anything else: index restored, PatchRefused."""
    check_targets(source, t)
    patch = Path(patch).resolve()
    if patch.is_symlink() or not patch.is_file():
        raise PatchRefused("no patch file")
    size = patch.stat().st_size
    if size > MAX_PATCH_BYTES:
        raise PatchRefused(f"the patch is {size} bytes (limit {MAX_PATCH_BYTES})")
    if size == 0:
        return []
    if git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise PatchRefused("the checkout is not clean")
    try:
        applied = git(repo, "apply", "--cached", "--whitespace=nowarn", str(patch), check=False)
        if applied.returncode != 0:
            raise PatchRefused("git apply refused the patch: "
                               + applied.stderr.decode("utf-8", "replace").strip()[:300])
        raw = git(repo, "diff", "--cached", "--raw", "--no-renames", "--no-abbrev", "-z", "HEAD").stdout
        fields = raw.decode("utf-8", "surrogateescape").split("\0")
        changed, problems = [], []
        for meta, path in zip(fields[0::2], fields[1::2]):
            old_mode, new_mode, _old, _new, status = meta.lstrip(":").split(" ")
            why = path_problem(path, t)
            if why is None and status not in ("A", "M"):
                why = "deleted, renamed or retyped (only add and modify are allowed)"
            if why is None and (new_mode != "100644" or old_mode not in ("100644", "000000")):
                why = f"file mode {old_mode} -> {new_mode} (a symlink, an executable or a mode change)"
            if why is None and status == "A" and not any(path.startswith(d) for d in t["fixtures"]):
                why = "a new file outside the fixture folder"
            if why:
                problems.append(f"{path!r}: {why}")
            changed.append(path)
        if problems:
            raise PatchRefused(f"{len(problems)} path(s) outside the allowed set — " + "; ".join(problems[:8]))
        if not changed:
            return []
    except BaseException:
        git(repo, "read-tree", "HEAD", check=False)       # the index back to the base commit
        raise
    git(repo, "checkout-index", "--force", "--", *changed)
    return changed


# ── command line ────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("targets", help="add `paths` to each {source, issue} of a heal list")
    p.add_argument("--heal", required=True)
    p = sub.add_parser("build")
    p.add_argument("--targets", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--tree", default=".")
    p.add_argument("--out", required=True)
    p = sub.add_parser("targets-ok", help="exit 1 when a target list does not have the expected shape")
    p.add_argument("--source", required=True)
    p.add_argument("--targets", required=True)
    p = sub.add_parser("check")
    p.add_argument("--source", required=True)
    p.add_argument("--targets", required=True)
    p.add_argument("--repo", default=".")
    p.add_argument("patch")
    args = ap.parse_args(argv)

    if args.cmd == "targets":
        out = []
        for entry in json.loads(args.heal or "[]"):
            try:
                out.append({"source": entry["source"], "issue": int(entry["issue"]),
                            "paths": targets(entry["source"])})
            except Exception as e:  # noqa: BLE001 — that source gets no agent; the issue stays open
                print(f"canary_patch_check: no fix targets for {entry.get('source')!r}: "
                      f"{type(e).__name__}: {e}".replace("\n", " "), file=sys.stderr)
        print(json.dumps(out, separators=(",", ":")))
        return 0
    try:
        t = json.loads(args.targets)
        if args.cmd == "targets-ok":
            check_targets(args.source, t)
        elif args.cmd == "build":
            check_targets("build", t)
            print(f"patch: {build(Path(args.tree), t, args.base, Path(args.out))} bytes")
        else:
            changed = check(Path(args.repo), Path(args.patch), args.source, t)
            print(f"applied: {len(changed)} file(s)")
            for path in changed:
                print(f"  {path}")
    except (PatchRefused, ValueError, subprocess.CalledProcessError) as e:
        detail = e.stderr.decode("utf-8", "replace")[:300] if isinstance(e, subprocess.CalledProcessError) else str(e)
        print(f"REFUSED: {' '.join(detail.split())}"[:1000])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
