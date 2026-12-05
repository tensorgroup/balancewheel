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


def utf16(data):
    """The UTF-16 codec for `data`, or None. A BOM decides it; without one, text whose odd or even bytes
    are nearly all NUL is UTF-16. A file stored that way would otherwise read as binary and be skipped."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    head = data[:8192]
    if len(head) < 4:
        return None
    even, odd = head[0::2], head[1::2]
    if odd.count(0) * 10 >= len(odd) * 9 and even.count(0) * 10 < len(even):
        return "utf-16-le"
    if even.count(0) * 10 >= len(even) * 9 and odd.count(0) * 10 < len(odd):
        return "utf-16-be"
    return None


def as_text(data):
    """The text to scan in `data`, or None for binary."""
    codec = utf16(data)
    if codec:
        return data.decode(codec, errors="replace")
    if is_binary(data):
        return None
    return data.decode("utf-8", errors="replace")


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
        text = as_text(data)
        if text is None:
            continue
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


# ---- --index: scan the bytes git commits, read from the index ----
# A checkout can differ from the blob: a `.gitattributes` filter or `working-tree-encoding` rewrites
# the file on the way out, and a skip-worktree entry is not written at all. Reading the blobs with
# `git cat-file` (no --filters) scans exactly what a commit holds.

def index_entries(cwd=None):
    """[(mode, sha, path)] for each stage-0 entry of the index git would commit (GIT_INDEX_FILE is
    honored). Gitlinks (submodules) carry no bytes here and are left out."""
    out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=cwd, check=True, stdout=subprocess.PIPE).stdout
    entries = []
    for rec in out.decode("utf-8", errors="surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, sha, _stage = meta.split()
        if mode != "160000":
            entries.append((mode, sha, path))
    return entries


def read_blobs(shas, cwd=None):
    """{sha: bytes} for each blob, from one `git cat-file --batch` run."""
    want = sorted(set(shas))
    if not want:
        return {}
    r = subprocess.run(["git", "cat-file", "--batch"], cwd=cwd, check=True, input="".join(s + "\n" for s in want).encode(),
                       stdout=subprocess.PIPE)
    data, pos, blobs = r.stdout, 0, {}
    for sha in want:
        nl = data.index(b"\n", pos)
        head = data[pos:nl].split()
        if len(head) != 3:
            raise ListError(f"git cat-file could not read {sha}")
        size = int(head[2])
        blobs[sha] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return blobs


TERMS_PATH = "tests/privacy_terms.sha256"
ALLOW_PATH = "tests/privacy_allow.txt"


def _lines_file(text, loader):
    """Run a terms or allow loader over text held in memory (a blob)."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as f:
        f.write(text)
    try:
        return loader(f.name)
    finally:
        os.unlink(f.name)


def head_blob(path, cwd=None):
    """The bytes of `path` at HEAD, or None (no HEAD yet, or no such path)."""
    r = subprocess.run(["git", "cat-file", "blob", "HEAD:" + path], cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL)
    return r.stdout if r.returncode == 0 else None


def index_main():
    """Scan the index: what `git commit` is about to record. Terms and allow entries come from the index
    too, as data. Terms at HEAD are added, so a commit that drops a digest does not switch it off for its
    own content. A change to the allow list is named, because it can hide a hit."""
    entries = index_entries()
    if not entries:
        print("privacy_check: the index holds no files; nothing proves the commit is clean", file=sys.stderr)
        return 2
    blobs = read_blobs(sha for _, sha, _ in entries)
    by_path = {path: blobs[sha] for _, sha, path in entries}
    for need in (TERMS_PATH, ALLOW_PATH):
        if need not in by_path:
            print(f"privacy_check: {need} is not in the index; refusing to scan without it", file=sys.stderr)
            return 2
    terms = _lines_file(by_path[TERMS_PATH].decode("utf-8"), load_terms)
    old_terms = head_blob(TERMS_PATH)
    if old_terms is not None:
        terms |= _lines_file(old_terms.decode("utf-8"), load_terms)
    allow = _lines_file(by_path[ALLOW_PATH].decode("utf-8"), load_allow)
    old_allow = head_blob(ALLOW_PATH)
    if old_allow is not None and old_allow != by_path[ALLOW_PATH]:
        print(f"privacy_check: this commit changes {ALLOW_PATH}; review each new entry, because an allow "
              f"entry hides a hit", file=sys.stderr)
    paths = sorted(by_path)
    all_hits = scan(paths, by_path.__getitem__, terms, set())
    return report(all_hits, allow, None, paths)


def report(all_hits, allow, files, paths):
    used = {(h.path, h.rule, h.line_hash) for h in all_hits}
    hits = [h for h in all_hits if (h.path, h.rule, h.line_hash) not in allow]
    # With --files, an entry for a path not scanned this run is not stale. Without it, every entry
    # counts, so one for a file that is gone from the repo still fails the check.
    unused = sorted(e for e in allow - used if files is None or e[0] in set(paths))
    for h in hits:
        print("%s:%d: %s (line hash %s)" % (h.path, h.line_no, h.rule, h.line_hash))
    for p, r, d in unused:
        print("unused allow entry: %s %s %s" % (p, r, d))
    return 1 if hits or unused else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hash", metavar="TERM", help="print the digest of one term and exit")
    ap.add_argument("--files", nargs="*", help="scan these paths instead of git ls-files")
    ap.add_argument("--index", action="store_true",
                    help="scan the blobs in the git index (what a commit records), not the working tree")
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
    if args.index:
        try:
            return index_main()
        except (ListError, subprocess.CalledProcessError, UnicodeDecodeError) as e:
            print(f"privacy_check: {e}", file=sys.stderr)
            return 2
    try:
        terms = load_terms(args.terms)
        allow = load_allow(args.allow)
    except ListError as e:
        print(f"privacy_check: {e}", file=sys.stderr)
        return 2
    paths = [normalise(p) for p in args.files] if args.files is not None else tracked_files()

    all_hits = scan(paths, read_path, terms, set())
    return report(all_hits, allow, args.files, paths)


if __name__ == "__main__":
    sys.exit(main())
