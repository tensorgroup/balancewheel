#!/usr/bin/env python3
"""Scan tracked files for text that must not land in a public repo.

Rules: home-path, temp-path, email, log-shape, private-term.
Private terms are stored only as SHA-256 digests of the lowercase term in
tests/privacy_terms.sha256. Add one with:  python3 tests/privacy_check.py --hash TERM
Reviewed false positives live in tests/privacy_allow.txt, bound to the exact
line by its hash. An allow entry that matches nothing fails the check.
"""
import argparse
import hashlib
import os
import re
import subprocess
import sys
from collections import namedtuple

Hit = namedtuple("Hit", "path line_no rule line_hash")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SYNTHETIC_NAMES = {"alice", "bob", "user", "runner"}
RESERVED_DOMAINS = {"example.com", "example.org", "example.net", "users.noreply.github.com"}
RESERVED_SUFFIXES = (".example", ".invalid", ".test", ".localhost")

_NAME = r"([^/\s<>\"'`]+)"
HOME_UNIX = re.compile(r"(?<![\w./-])/(?:Users|home)/" + _NAME)
# A URL (file:///Users/<n>, scheme://host/home/<n>) and the macOS firmlink (/System/Volumes/Data/Users/<n>).
HOME_URL = re.compile(r"[A-Za-z][\w+.-]*://[^/\s]*/(?:Users|home)/" + _NAME)
HOME_FIRMLINK = re.compile(r"(?<![\w./-])/System/Volumes/Data/(?:Users|home)/" + _NAME)
# Any drive letter, Users in any case, one backslash or two (escaped in JSON or a string literal), or a slash.
HOME_WIN = re.compile(r"[A-Za-z]:(?:\\{1,2}|/)(?i:users)(?:\\{1,2}|/)([^\\/\s<>\"'`]+)")
TEMP_VAR = re.compile(r"/(?:private/)?var/folders/")
TEMP_ROOT = re.compile(r"(?<![\w./-])/" + "root" + r"/")
EMAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[\w-]+)")
LOG_TS = re.compile(r"^\s*\{.*\"ts\"\s*:")
LOG_KEY = re.compile(r"\"(?:panel_id|session_id|seat)\"\s*:")
TOKEN_SPLIT = re.compile(r"[\W_]+")


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_binary(data):
    head = data[:8192]
    if not head:
        return False
    odd = sum(1 for b in head if b < 32 and b not in (9, 10, 13) or b == 127)
    return odd * 100 > len(head) * 30


def line_rules(line, path, terms):
    found = []
    homes = [m.group(1) for rx in (HOME_UNIX, HOME_URL, HOME_FIRMLINK, HOME_WIN) for m in rx.finditer(line)]
    if any(h.lower() not in SYNTHETIC_NAMES for h in homes):
        found.append("home-path")
    if TEMP_VAR.search(line) or TEMP_ROOT.search(line):
        found.append("temp-path")
    for m in EMAIL.finditer(line):
        domain = m.group(1).lower()
        if domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES):
            continue
        found.append("email")
        break
    if not path.startswith("tests/fixtures/") and LOG_TS.search(line) and LOG_KEY.search(line):
        found.append("log-shape")
    if terms and any(sha256(t) in terms for t in TOKEN_SPLIT.split(line.lower()) if t):
        found.append("private-term")
    return found


def scan(paths, read, terms, allow):
    """Return Hit(path, line_no, rule, line_hash) for every unallowed finding."""
    hits = []
    for path in paths:
        if terms and any(sha256(t) in terms for t in TOKEN_SPLIT.split(path.lower()) if t):
            h = Hit(path, 0, "private-term", sha256(path))
            if (h.path, h.rule, h.line_hash) not in allow:
                hits.append(h)
        data = read(path)
        if is_binary(data):
            continue
        text = data.decode("utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            for rule in line_rules(line, path, terms):
                key = (path, rule, sha256(stripped))
                if key not in allow:
                    hits.append(Hit(path, n, rule, key[2]))
    return hits


RULES = ("home-path", "temp-path", "email", "log-shape", "private-term")
DIGEST = re.compile(r"[0-9a-f]{64}")


class ListError(Exception):
    """A terms or allow line that is not well formed. A bad line must fail the check, never be skipped:
    a typo in a digest would otherwise turn a private term off in silence."""


def load_terms(path):
    terms = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for n, raw in enumerate(f, 1):
                tok = raw.split("#", 1)[0].strip().lower()
                if not tok:
                    continue
                if not DIGEST.fullmatch(tok):
                    raise ListError(f"{path}:{n}: a terms line must be one SHA-256 digest (64 hex characters)")
                terms.add(tok)
    return terms


def load_allow(path):
    allow = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for n, raw in enumerate(f, 1):
                body = raw.split("#", 1)[0].split()
                if not body:
                    continue
                if len(body) != 3 or body[1] not in RULES or not DIGEST.fullmatch(body[2]):
                    raise ListError(f"{path}:{n}: an allow line must be <path>  <rule>  <64-hex line hash>")
                allow.add(tuple(body))
    return allow


def normalise(p):
    """A --files path as git names it: relative to the repo root with `/` separators. A path outside the
    repo stays as given."""
    full = os.path.normpath(os.path.join(os.getcwd(), p))
    # Resolve the parent only: a symlink at the path itself is scanned as a link, never followed.
    full = os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full))
    rel = os.path.relpath(full, os.path.realpath(ROOT))
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return p
    return rel.replace(os.sep, "/")


def read_path(p):
    """The bytes git commits for a path: a file's content, or a symlink's target text (never followed)."""
    full = p if os.path.isabs(p) else os.path.join(ROOT, p)
    if os.path.islink(full):
        return os.fsencode(os.readlink(full))
    if not os.path.isfile(full):
        return b""
    with open(full, "rb") as f:
        return f.read()


def tracked_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                         stdout=subprocess.PIPE).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hash", metavar="TERM", help="print the digest of one term and exit")
    ap.add_argument("--files", nargs="*", help="scan these paths instead of git ls-files")
    ap.add_argument("--allow", default=os.path.join(HERE, "privacy_allow.txt"))
    ap.add_argument("--terms", default=os.path.join(HERE, "privacy_terms.sha256"))
    args = ap.parse_args(argv)
    if args.hash is not None:
        term = args.hash.lower()
        # The scan matches whole tokens, so a separator anywhere (a space, a dot, a trailing newline) means
        # the digest of the term as given would never match. Refuse it rather than strip it in silence.
        if not re.fullmatch(r"[^\W_]+", term):
            print("refused: a term must be one token (letters and digits only, no leading or trailing "
                  "separator); this one would never match", file=sys.stderr)
            return 2
        print(sha256(term))
        return 0
    try:
        terms = load_terms(args.terms)
        allow = load_allow(args.allow)
    except ListError as e:
        print(f"privacy_check: {e}", file=sys.stderr)
        return 2
    paths = [normalise(p) for p in args.files] if args.files is not None else tracked_files()

    all_hits = scan(paths, read_path, terms, set())
    used = {(h.path, h.rule, h.line_hash) for h in all_hits}
    hits = [h for h in all_hits if (h.path, h.rule, h.line_hash) not in allow]
    # With --files, an entry for a path not scanned this run is not stale. Without it, every entry
    # counts, so one for a file that is gone from the repo still fails the check.
    unused = sorted(e for e in allow - used if args.files is None or e[0] in set(paths))
    for h in hits:
        print("%s:%d: %s (line hash %s)" % (h.path, h.line_no, h.rule, h.line_hash))
    for p, r, d in unused:
        print("unused allow entry: %s %s %s" % (p, r, d))
    return 1 if hits or unused else 0


if __name__ == "__main__":
    sys.exit(main())
