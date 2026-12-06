#!/usr/bin/env python3
"""Install the privacy pre-commit hook into this clone's git dir, for maintainers of this repo.

It copies tests/hooks/pre-commit to hooks/pre-commit and hooks/pre-merge-commit, and
tests/privacy_check.py to hooks/bw-privacy-check.py, in the common git dir, so every linked worktree
uses them. A contained lead cannot write that folder (lead/sandbox.py denies it), so a commit runs the
copy you installed, never a checker a lead staged. Run this from a checkout you have reviewed, and run
it again after either source file changes: the hook warns when the staged checker differs.

An existing file that differs is left alone unless --force. A symlink is refused. When core.hooksPath
is set (even to an empty value), git reads hooks from somewhere else, so this installs nothing.
"""
import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = {"pre-commit": os.path.join(HERE, "pre-commit"),
           "pre-merge-commit": os.path.join(HERE, "pre-commit"),
           "bw-privacy-check.py": os.path.join(os.path.dirname(HERE), "privacy_check.py")}
EXEC = {"pre-commit", "pre-merge-commit"}
PREFIX = "install pre-commit: "


def git(args, cwd):
    """(exit code, stdout stripped)."""
    r = subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return r.returncode, r.stdout.strip()


def _write(dest, data, mode):
    """Write `data` to `dest` through a new private temp file in the same folder, then rename it."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".bw-install-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def main(argv=None, cwd=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="replace an installed file that differs")
    args = ap.parse_args(argv)
    cwd = cwd or os.path.dirname(HERE)
    if git(["config", "--get", "core.hooksPath"], cwd)[0] == 0:
        print(PREFIX + "core.hooksPath is set, so git does not read the git dir's hooks; installed nothing",
              file=sys.stderr)
        return 1
    code, common = git(["rev-parse", "--git-common-dir"], cwd)
    if code != 0 or not common:
        print(PREFIX + "not inside a git clone", file=sys.stderr)
        return 1
    hooks = os.path.join(os.path.abspath(os.path.join(cwd, common)), "hooks")
    os.makedirs(hooks, exist_ok=True)
    plan = []
    for name, src in SOURCES.items():
        dest = os.path.join(hooks, name)
        with open(src, "rb") as f:
            want = f.read()
        mode = 0o755 if name in EXEC else 0o644
        if os.path.islink(dest):
            print(PREFIX + dest + " is a symlink; installed nothing", file=sys.stderr)
            return 1
        if os.path.exists(dest):
            with open(dest, "rb") as f:
                same = f.read() == want
            if same and (name not in EXEC or os.access(dest, os.X_OK)):
                continue
            if not same and not args.force:
                print(PREFIX + dest + " differs; run again with --force to replace it", file=sys.stderr)
                return 1
        plan.append((dest, want, mode))
    for dest, want, mode in plan:
        _write(dest, want, mode)
        print(PREFIX + "installed " + dest)
    if not plan:
        print(PREFIX + "ok " + hooks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
