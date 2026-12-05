#!/usr/bin/env python3
"""Install tests/hooks/pre-commit into this clone's git dir, for maintainers of this repo.

The hook goes into the common git dir's hooks/, so every linked worktree uses it. That dir is outside
the working tree, where a contained lead cannot write, so a lead cannot change what the hook runs on
a human's commit. The installed hook is a copy: run this again after the template changes.

An existing pre-commit hook that differs is left alone unless --force. With core.hooksPath set, git
reads hooks from that path instead, so this installs nothing and says so.
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "pre-commit")
PREFIX = "install pre-commit: "


def git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def main(argv=None, cwd=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="replace a different pre-commit hook")
    args = ap.parse_args(argv)
    cwd = cwd or os.path.dirname(HERE)
    if git("config", "core.hooksPath", cwd=cwd):
        print(PREFIX + "core.hooksPath is set, so git does not read the git dir's hooks; installed nothing",
              file=sys.stderr)
        return 1
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd)
    if not common:
        print(PREFIX + "not inside a git clone", file=sys.stderr)
        return 1
    hooks = os.path.join(common, "hooks")
    os.makedirs(hooks, exist_ok=True)
    dest = os.path.join(hooks, "pre-commit")
    with open(TEMPLATE, "rb") as f:
        want = f.read()
    if os.path.islink(dest):
        print(PREFIX + dest + " is a symlink; installed nothing", file=sys.stderr)
        return 1
    if os.path.exists(dest):
        with open(dest, "rb") as f:
            have = f.read()
        if have == want:
            print(PREFIX + "ok " + dest)
            return 0
        if not args.force:
            print(PREFIX + dest + " differs from the template; run again with --force to replace it",
                  file=sys.stderr)
            return 1
    tmp = dest + ".tmp"
    shutil.copyfile(TEMPLATE, tmp)
    os.chmod(tmp, 0o755)
    os.replace(tmp, dest)
    print(PREFIX + "installed " + dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
