#!/usr/bin/env python3
"""config_diff.py — the key paths that differ between two config files, never their values.

    python3 metrics/config_diff.py OLD NEW

A skill shows a config change to the human with this, not with `diff`: a config value can hold a
key or a token, and a diff line would print it. Each output line is one key path, with `+` (only in
NEW), `-` (only in OLD), or `~` (in both, with a different value). A list is one value. A missing
OLD reads as an empty object, for a first setup. Exit 0 with a diff or none, 2 when a file cannot be
read as a JSON object; the error names the file and the line, never a value.
"""
import json
import sys

from config import json_int  # metrics/config.py: the one integer limit for every user file


def _key(k):
    """A key as it prints: plain when it is a simple name, JSON-quoted when not (a dot, a space, a newline)."""
    return k if k and all(c.isalnum() or c in "_-" for c in k) else json.dumps(k)


def changes(old, new, prefix=""):
    """[(mark, path)] in key order."""
    out = []
    for k in sorted(set(old) | set(new)):
        path = prefix + _key(k)
        if k not in old:
            out.append(("+", path))
        elif k not in new:
            out.append(("-", path))
        elif isinstance(old[k], dict) and isinstance(new[k], dict):
            out += changes(old[k], new[k], path + ".")
        elif old[k] != new[k] or type(old[k]) is not type(new[k]):
            out.append(("~", path))
    return out


class ReadError(Exception):
    pass


def load(path, missing_ok):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        if missing_ok:
            return {}
        raise ReadError(f"{path}: no such file")
    except (OSError, UnicodeDecodeError) as e:
        raise ReadError(f"{path}: cannot be read ({type(e).__name__})")
    try:
        obj = json.loads(text, parse_int=json_int)
    except json.JSONDecodeError as e:
        raise ReadError(f"{path}: invalid JSON at line {e.lineno} column {e.colno}")
    except RecursionError:
        raise ReadError(f"{path}: JSON nested too deep")
    except ValueError as e:  # json_int; its text holds no value from the file
        raise ReadError(f"{path}: {e}")
    if not isinstance(obj, dict):
        raise ReadError(f"{path}: the top level is not an object")
    return obj


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0].startswith("-"):
        print("usage: config_diff.py OLD NEW", file=sys.stderr)
        return 2
    try:
        old, new = load(argv[0], missing_ok=True), load(argv[1], missing_ok=False)
        diff = changes(old, new)
    except ReadError as e:
        print(f"config_diff: {e}", file=sys.stderr)
        return 2
    except RecursionError:
        print("config_diff: a config is nested too deep", file=sys.stderr)
        return 2
    for mark, path in diff:
        print(f"{mark} {path}")
    if not diff:
        print("no change")
    return 0


if __name__ == "__main__":
    sys.exit(main())
