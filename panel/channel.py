"""channel.py — a lead's panel requests arrive as files; bw answers each with a response file.

A contained lead publishes one request as one file in `$BW_PANEL` (the request dir, inside its write
grant): it writes `.tmp-<name>`, then renames it to `<id>.request`. bw ingests and unlinks every
request, and writes the answer to `$BW_PANEL_VIEW/responses/<id>.json` (bw's own, read-only to the lead).

Every request file is hostile input:
- the request dir is opened without following a link at either of its last two levels, so a
  swapped-in symlink never points bw's unlinks or reads somewhere else;
- only `<id>.request` names whose id matches REQ_ID are read; each is opened without following a
  link and without blocking, and at most READ_LIMIT bytes are read;
- a panel id must match `state.PANEL_ID` before it reaches a path, and the claim of an `ask` is one
  claim of at most CLAIM_LIMIT characters with no attachment;
- a request id that already has a response is refused under a new name, and the old response stays;
- a request file with a second hard link is refused, and so is JSON with a duplicate key;
- one fenced block (a ```json line, the body, a ``` line) is unfenced, then parsed strictly;
- every lead-chosen name in a problem line is escaped and cut, and at most `inbox.NAMES_SHOWN`
  problem lines are kept, then one line counts the rest. `ingest` never raises.
"""
import json
import os
import re
import secrets
import stat
import time
from typing import Optional

from lead import inbox, paths
from lead.guard.review import safe
from panel import state as pstate

READ_LIMIT = 64 * 1024
REQ_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
CLAIM_LIMIT = 1500
TARGET_LIMIT = 300
FOCUS_LIMIT = 500
PATHS_LIMIT = 20
NONCE_LIMIT = 32
DISPUTE_ID = re.compile(r"[A-Za-z0-9_-]{1,16}")
TYPES = ("panel", "ask", "log", "amend")
ENVELOPE = ("v", "type", "panel", "nonce")
SUFFIX = ".request"
STAKES = ("normal", "high")
NAME_CHARS = 80
HARD_LINK = "request file has more than one hard link"
SEAT_LIMIT = 64
CHECKPOINT_LIMIT = 64
PANEL_FIELDS = ("checkpoint", "target", "focus", "stakes", "paths", "reads")
READS_LIMIT = 4  # seats.readdirs.READS_LIMIT
NO_DEEP = "a lead cannot set the deep tier; leave out \"deep\" (only the user sets it, with bw panel --deep)"


def check_ask(seat, claim, dispute) -> None:
    """The claim-only checks for an `ask`: one ValueError each. The CLI path calls this too."""
    if not isinstance(seat, str) or not 1 <= len(seat) <= SEAT_LIMIT:
        raise ValueError(f"seat must be a string of 1 to {SEAT_LIMIT} characters")
    if not isinstance(claim, str) or not claim:
        raise ValueError("claim must be a non-empty string")
    if len(claim) > CLAIM_LIMIT:
        raise ValueError(f"claim is over {CLAIM_LIMIT} characters; relay one claim")
    if "\0" in claim:  # the claim goes on a seat's argv, where a NUL byte cannot be
        raise ValueError("claim must not hold a NUL character")
    if not isinstance(dispute, str) or not DISPUTE_ID.fullmatch(dispute):
        raise ValueError("dispute must be a dispute id such as d1")


def _repo_relative(p) -> bool:
    if not isinstance(p, str) or not p or "\0" in p or os.path.isabs(p):
        return False
    return os.pardir not in p.replace("\\", "/").split("/")


def _panel_request(req: dict) -> None:
    cp = req.get("checkpoint")
    if not isinstance(cp, str) or not 1 <= len(cp) <= CHECKPOINT_LIMIT:
        raise ValueError(f"checkpoint must be a string of 1 to {CHECKPOINT_LIMIT} characters")
    target = req.get("target")
    if not isinstance(target, str) or not 1 <= len(target) <= TARGET_LIMIT:
        raise ValueError(f"target must be a string of 1 to {TARGET_LIMIT} characters")
    focus = req.setdefault("focus", "")
    if not isinstance(focus, str) or len(focus) > FOCUS_LIMIT:
        raise ValueError(f"focus must be a string of at most {FOCUS_LIMIT} characters")
    if req.setdefault("stakes", "normal") not in STAKES:
        raise ValueError("stakes must be normal or high")
    ps = req.setdefault("paths", [])
    if not isinstance(ps, list) or len(ps) > PATHS_LIMIT or not all(_repo_relative(p) for p in ps):
        raise ValueError(f"paths must be a list of at most {PATHS_LIMIT} repo-relative paths")
    rd = req.setdefault("reads", [])
    if not isinstance(rd, list) or len(rd) > READS_LIMIT or not all(
            isinstance(p, str) and os.path.isabs(p) and "\0" not in p for p in rd):
        raise ValueError(f"reads must be a list of at most {READS_LIMIT} absolute paths from the user's"
                         " panel reads list")
    if "deep" in req:  # the deep tier reserves seats and lengthens the caps: the user's call (spec, --deep)
        raise ValueError(NO_DEEP)


class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs) -> dict:
    out = {}
    for k, v in pairs:
        if k in out:
            raise _DuplicateKey("request has a duplicate key")
        out[k] = v
    return out


FENCE_OPEN = ("```", "```json")
FENCE_CLOSE = "```"


def _unfence(text: str) -> str:
    """The body of a request whose whole content is one fenced block (a lead often copies the fence
    with the JSON); any other text is returned unchanged and parsed strictly."""
    lines = text.strip().split("\n")
    if len(lines) >= 2 and lines[0].strip() in FENCE_OPEN and lines[-1].strip() == FENCE_CLOSE:
        return "\n".join(lines[1:-1])
    return text


def parse(data: bytes) -> dict:
    """The request as a dict, defaults filled in. ValueError with one message the lead can read.
    A `panel` request keeps only its own fields and the envelope; `log` and `amend` keep every key,
    so the drain can name the ignored ones."""
    try:
        req = json.loads(_unfence(data.decode("utf-8")), object_pairs_hook=_no_duplicates)
    except _DuplicateKey as e:
        raise ValueError(str(e)) from None
    except (UnicodeDecodeError, ValueError, RecursionError):  # deep nesting raises RecursionError
        raise ValueError("request is not UTF-8 JSON") from None
    if not isinstance(req, dict):
        raise ValueError("request must be a JSON object")
    v = req.get("v")
    if not isinstance(v, int) or isinstance(v, bool) or v != 1:
        raise ValueError('request must have "v": 1')
    nonce = req.get("nonce")
    if nonce is not None and (not isinstance(nonce, str) or len(nonce) > NONCE_LIMIT):
        raise ValueError(f"nonce must be a string of at most {NONCE_LIMIT} characters")
    kind = req.get("type")
    if kind not in TYPES:
        raise ValueError("type must be one of " + ", ".join(TYPES))
    if kind == "panel":
        _panel_request(req)
        return {k: req[k] for k in ENVELOPE + PANEL_FIELDS if k in req}
    pid = req.get("panel")
    if not isinstance(pid, str) or not pstate.PANEL_ID.fullmatch(pid):
        raise ValueError("panel must be a panel id such as p3f9a1c2")
    if kind == "ask":
        check_ask(req.get("seat"), req.get("claim"), req.get("dispute"))
    elif kind == "log":
        if not isinstance(req.get("verdicts"), dict):
            raise ValueError("verdicts must be an object")
    elif "patch" not in req:
        raise ValueError("amend needs a patch")
    elif not isinstance(req.get("patch"), dict):
        raise ValueError("patch must be an object")
    return req


def _nonce(data: bytes) -> Optional[str]:
    """The request's nonce when it has a valid one, so a refusal can still echo it."""
    try:
        req = json.loads(_unfence(data.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    n = req.get("nonce") if isinstance(req, dict) else None
    return n if isinstance(n, str) and len(n) <= NONCE_LIMIT else None


def open_request_dir(state, key) -> int:
    """The request dir as a descriptor. The checkpoint dir is made with no link followed; the
    `panel` dir in it is made 0700 when absent. A symlink at either level raises OSError."""
    cp_path, leaf = pstate.request_dir_parts(state, key)
    pstate.ensure_dir(state, cp_path)
    cp = os.open(cp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.mkdir(leaf, 0o700, dir_fd=cp)
        except FileExistsError:
            pass
        return os.open(leaf, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cp)
    finally:
        os.close(cp)


def ensure_request_dir(state, key) -> Optional[str]:
    """Make the request dir at session start. None on success, else one line for a notice."""
    try:
        os.close(open_request_dir(state, key))
        return None
    except (OSError, ValueError) as e:
        return f"the panel request dir cannot be made ({type(e).__name__}); panel requests will not reach bw"


def _responses(state, key) -> str:
    return os.path.join(pstate.view_root(state, key), "responses")


def _error(msg, nonce=None) -> ValueError:
    err = ValueError(msg)
    err.nonce = nonce
    return err


def _refusal(stem) -> ValueError:
    err = ValueError(f"request id {stem} was used before; send the request again with a new id")
    err.reused = True
    return err


def ingest(state, key, limit=None) -> tuple:
    """([(req_id, request dict or ValueError)], problems). Every taken file is unlinked; a dir is left.
    At most `limit` requests are answered, in name order; the rest wait for the next call.
    A ValueError carries `nonce` (the request's, when it had a valid one) and, for a reused id,
    `reused=True`. Never raises: a filesystem error is one problem line."""
    out, problems = [], []
    try:
        dfd = open_request_dir(state, key)
    except (OSError, ValueError) as e:
        return [], [f"the panel request dir cannot be read ({type(e).__name__}); panel requests are not reaching bw"]
    try:
        try:
            names = sorted(n for n in os.listdir(dfd) if n.endswith(SUFFIX) and not n.startswith(".tmp-"))
            responses = _responses(state, key)
        except OSError as e:
            return [], [f"the panel request dir cannot be listed ({type(e).__name__})"]
        for name in names:
            if limit is not None and len(out) >= limit:
                break
            shown = safe(name)[:NAME_CHARS]
            stem = name[:-len(SUFFIX)]
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    problems.append(f"a directory named like a request was left in place: {shown}")
                    continue
                if not REQ_ID.fullmatch(stem):
                    os.unlink(name, dir_fd=dfd)
                    problems.append(f"a request with a bad name was deleted unread: {shown}")
                    continue
                # A used id is refused first, whatever the file holds: no answer replaces a response.
                used = os.path.lexists(os.path.join(responses, f"{stem}.json"))
                if not stat.S_ISREG(st.st_mode):
                    os.unlink(name, dir_fd=dfd)
                    out.append((stem, _refusal(stem) if used else _error("not a regular file")))
                    continue
                if st.st_nlink > 1:
                    os.unlink(name, dir_fd=dfd)
                    out.append((stem, _refusal(stem) if used else _error(HARD_LINK)))
                    continue
                try:
                    data = inbox.read_at(dfd, name, READ_LIMIT, single_link=True)
                except OSError:
                    data = None  # swapped for a link or a FIFO after the stat
                os.unlink(name, dir_fd=dfd)
                if data is None:  # swapped after the stat: a link, a FIFO, or a hard link
                    out.append((stem, _refusal(stem) if used else _error("not a regular file or hard-linked")))
                    continue
                if used:
                    err = _refusal(stem)
                elif len(data) >= READ_LIMIT:
                    err = ValueError("request is over 64 KiB")
                else:
                    try:
                        out.append((stem, parse(data)))
                        continue
                    except ValueError as e:
                        err = e
                err.nonce = _nonce(data) if len(data) < READ_LIMIT else None
                out.append((stem, err))
            except OSError as e:
                problems.append(f"a request was not ingested: {shown} ({type(e).__name__})")
    finally:
        os.close(dfd)
    return out, _capped(problems)


def _capped(problems) -> list:
    """At most `inbox.NAMES_SHOWN` problem lines, then one line that counts the rest."""
    more = len(problems) - inbox.NAMES_SHOWN
    return problems if more <= 0 else problems[:inbox.NAMES_SHOWN] + [f"and {more} more"]


def respond(state, key, req_id, obj: dict, nonce=None, reused=False) -> str:
    """Write the response atomically to `responses/<req_id>.json`, or, when `reused`, to the first free
    `responses/<req_id>.reused-<n>.json` (the old response stays). Returns the path."""
    if not isinstance(req_id, str) or not REQ_ID.fullmatch(req_id):
        raise ValueError(f"bad request id: {req_id!r}")
    d = pstate.ensure_dir(state, _responses(state, key))
    body = {**obj, "nonce": nonce, "received": time.time()}
    if not reused:
        dest = os.path.join(d, f"{req_id}.json")
        paths.write_json_atomic(dest, body)
        return dest
    tmp = os.path.join(d, f".{req_id}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "x") as f:
            json.dump(body, f)
        n = 1
        while True:
            dest = os.path.join(d, f"{req_id}.reused-{n}.json")
            try:
                os.link(tmp, dest)  # fails when the name is taken: never replaces a response
                return dest
            except FileExistsError:
                n += 1
    finally:
        os.unlink(tmp)

