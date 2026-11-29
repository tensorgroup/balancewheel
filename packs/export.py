"""export.py: owns the catalog entries marked `"owner": "bw"` in the `model-seats` pack.json.

Pure functions over the resolved config and `store.load()` output. An entry is `{name, status, notes}`.
Numbers count only the panels where the seat ran its current model. Entries carry no target, finding
title, path, project, profile name, lead id, or conversation.
"""
import difflib
import json
import os
import re
import tempfile
from typing import List, NamedTuple, Optional, Tuple

from lead import handoff
from lead import paths  # noqa: F401  (puts metrics/ on sys.path)
from lead import quota
from seats import verify
from config import json_int  # noqa: E402  (a parameter named config shadows the module everywhere else)
import store  # noqa: E402
import summary  # noqa: E402

NOT_YET = "not yet run"


class PackError(Exception):
    """Every refusal. The message is the one line the user sees."""


def exported_seats(config):
    return verify.seat_items(config)


def model_panels(panels, seat, model):
    """Every panel, sorted by `ts`, where the seat ran `model`. A model that returns keeps its earlier panels."""
    return sorted((p for p in panels if p["seats"].get(seat) == model), key=lambda p: summary.ts_key(p.get("ts")))


def _first_lead_runtime(config):
    profile = (config.get("profiles") or {}).get(config.get("default_profile")) or {}
    order = profile.get("lead_order") or []
    lead = (config.get("leads") or {}).get(order[0]) if order else None
    return lead.get("runtime") if lead else None


def seat_role(config, seat):
    spec = config["seats"][seat]
    if spec.get("title"):
        return spec["title"]
    roles = spec.get("roles") or []
    if roles and roles[0] in ("plan", "decision"):
        return "Planning seat"
    if spec.get("tier") == "reserved":
        return "Reserved escalation seat"
    if spec["runtime"] == _first_lead_runtime(config):
        return "Blind same-vendor seat"
    return "Peer seat"


def _dates(stamps):
    return [t for t in (summary._parse(s) for s in stamps) if t is not None]


def _month(stamps):
    parsed = _dates(stamps)
    return min(parsed).strftime("%Y-%m") if parsed else NOT_YET


def _last_date(stamps):
    parsed = _dates(stamps)
    return max(parsed).strftime("%Y-%m-%d") if parsed else "an unknown date"


def seat_entry(config, data, seat):
    spec = config["seats"][seat]
    model = spec["model"]
    panels = model_panels(data["panels"], seat, model)
    stamps = [p["ts"] for p in panels] + [u.get("ts") for u in data["usage"]
                                          if u.get("seat") == seat and u.get("model") == model]
    name = f"{seat_role(config, seat)} (reference roster, {_month(stamps)}, {model} via {spec['runtime']})"
    row = next(r for r in summary.seat_rows(dict(data, panels=panels), config) if r["seat"] == seat)
    if spec.get("tier") == "reserved":
        status = "reserved"
    elif row["panels"] < config["watches"]["redundant_min_panels"] or any(
            w["kind"] == "redundant-seat" and w["target"] == seat and w["status"] == "open" for w in data["watches"]):
        status = "review-required"
    else:
        status = "preferred"
    if panels:
        record = (f"Record under this model to {_last_date([p['ts'] for p in panels])}: {row['panels']} panels, "
                  f"{row['confirmed']} confirmed, {row['partial']} partial, {row['refuted']} refuted; "
                  f"{row['unique_recent']} unique in the last {row['recent_panels']} panels; "
                  f"{row['wins']} of {row['involved']} disputes won.")
    else:
        record = "No panels under this model yet."
    return {"name": name, "status": status, "notes": spec["policy"].strip() + " " + record}


def lead_model(config, state, lead):
    return quota.lead_model(state, config["leads"][lead])[0]


def _lead_ids(config):
    profiles = config.get("profiles") or {}
    names = [n for n in [config.get("default_profile")] if n in profiles]
    names += sorted(n for n in profiles if n not in names)
    ids = []
    for n in names:
        ids += [lead for lead in profiles[n].get("lead_order") or [] if lead not in ids]
    return ids


def lead_entries(config, data, state):
    out = []
    rows = summary.lead_rows(data, [])
    for lead in _lead_ids(config):
        runtime = config["leads"][lead]["runtime"]
        model = lead_model(config, state, lead)
        starts = [s.get("start") for s in data["sessions"] if s.get("runtime") == runtime and s.get("model") == model]
        name = f"Lead (reference roster, {_month(starts)}, {model} via {runtime})"
        row = next((r for r in rows if r["runtime"] == runtime and r["model"] == model), None)
        head = "A lead in a lead order; bw does not score lead quality yet. "
        if row:
            tail = (f"Record under this model to {_last_date(starts)}: {row['sessions']} sessions, {row['minutes']} lead minutes, "
                    f"{row['good']} good and {row['bad']} bad ratings, {row['cap_switches']} switches on a cap.")
        else:
            tail = "No sessions under this model yet."
        out.append({"name": name, "status": "review-required", "notes": head + tail})
    return out


# a template token such as <seat policy> or <why>, or TODO; a real policy may use < and > ("< 5 min")
# a whole-token template placeholder such as <role> or <policy here>, or TODO; `x<y and z>w` and
# `List<String>` are real text (the brackets touch a word outside them)
_PLACEHOLDER = re.compile(r"(?<![\w<])<[A-Za-z_][A-Za-z_ -]*>(?![\w>])|\bTODO\b")


def _check_policies(config, seats):
    policy = {s: config["seats"][s]["policy"] for s in seats}
    empty = [s for s, p in policy.items() if not p.strip()]
    if empty:
        raise PackError("seats with no policy (the pack must say why a seat holds its duties): " + ", ".join(empty))
    stub = [s for s, p in policy.items() if _PLACEHOLDER.search(p)]
    if stub:
        raise PackError("seats whose policy is still a placeholder: " + ", ".join(stub))


def _with(name, extra):
    return name[:-1] + extra + ")"


def entries(config, data, state):
    """Seat entries, then lead entries. A name two entries share gets a distinguisher; one that still
    collides is refused, because `bump_kind` and `bullet` key by name."""
    seats = exported_seats(config)
    if not seats:  # lead entries alone are no model-seats export
        raise PackError("no enabled seats in a profile checkpoint or the reserved tier; nothing written")
    _check_policies(config, seats)
    items = []
    for s in seats:
        effort = config["seats"][s].get("effort")
        items.append((seat_entry(config, data, s), s, f", effort {effort}" if effort else None))
    for e, lead in zip(lead_entries(config, data, state), _lead_ids(config)):
        plan = config["leads"][lead].get("plan")
        items.append((e, None, f", {plan} plan" if plan else None))
    counts = {}
    for e, _, _ in items:
        counts[e["name"]] = counts.get(e["name"], 0) + 1
    out, owner = [], {}
    for e, seat, extra in items:
        if counts[e["name"]] > 1 and extra:
            e = dict(e, name=_with(e["name"], extra))
        if e["name"] in owner:
            first = seat or owner[e["name"]]
            hint = f"set seats.{first}.title on one" if first else "give the leads different plans or models"
            raise PackError(f"two catalog entries would be named {e['name']!r}; {hint}")
        owner[e["name"]] = seat
        out.append(e)
    return out


# ---- the pack manifest: owned entries, version bump, bullet ----

PACK_NAME = "model-seats"
PACK_FILE = "pack.json"
OLD_PACK_FILE = "pack.yaml"
ESC_MIN_VERSION = "0.2.0"
OWNER = "bw"
CATEGORY = "model-seat"
# esc's key sets (internal/pack/pack.go): the manifest's top level and one catalog entry
TOP_KEYS = ("schema", "name", "version", "description", "notes", "rules", "skills", "mcp", "catalog", "constraints",
            "update_check", "reporting", "custom_targets")
ENTRY_KEYS = ("name", "category", "status", "notes", "owner")
_SURROGATE = re.compile("[\ud800-\udfff]")
_SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_STALE_CATEGORIES = ("model-seat", "lead")


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise PackError(f"pack.json has the key {key!r} twice in one object; esc refuses duplicate keys")
        out[key] = value
    return out


def _constant(literal):
    raise PackError(f"pack.json holds {literal}, which is not JSON; esc refuses it")


def _int(digits):
    try:
        return json_int(digits)
    except ValueError as e:
        raise PackError(f"pack.json holds {e}; bw cannot read it") from None


def _check_surrogates(doc):
    """Every key and string, with an explicit stack: a deep document must not recurse."""
    stack = [doc]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            for k, v in value.items():
                stack.append(k)
                stack.append(v)
        elif isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, str) and _SURROGATE.search(value):
            raise PackError("pack.json holds a lone surrogate escape (\\ud800 to \\udfff); "
                            "esc reads it as U+FFFD, so fix the text")


def _check_keys(obj, known, where):
    folded = {k.casefold(): k for k in known}
    for key in obj:
        if key in known:
            continue
        match = folded.get(key.casefold())
        if match is not None:
            raise PackError(f"pack.json has the key {key!r} {where}, a case variant of {match!r}; esc refuses it")
        raise PackError(f"pack.json has the key {key!r} {where}, which esc does not know; esc would refuse the pack")


def load_pack(text):
    """Validation only: the result is never written back."""
    try:
        doc = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant, parse_int=_int)
    except json.JSONDecodeError as e:
        raise PackError(f"pack.json is not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}") from None
    except RecursionError:
        raise PackError("pack.json is nested too deep") from None
    except ValueError as e:
        raise PackError(f"pack.json could not be read: {e}") from None
    if not isinstance(doc, dict):
        raise PackError("pack.json must hold one JSON object")
    _check_surrogates(doc)
    _check_keys(doc, TOP_KEYS, "at the top level")
    catalog = doc.get("catalog")
    if isinstance(catalog, list):
        for i, item in enumerate(catalog):
            if isinstance(item, dict):
                _check_keys(item, ENTRY_KEYS, f"in catalog entry {i + 1}")
    return doc


class Spans(NamedTuple):
    version: Tuple[int, int]
    catalog: Optional[Tuple[int, int]]
    items: List[Tuple[int, int]]


_SCAN_DISAGREES = "internal error: the pack.json scan disagrees with the JSON parser; nothing written"
_WS = " \t\r\n"
_LITERAL_END = ",]}" + _WS


def _string_end(text, i):
    """One past the closing quote of the string that opens at `text[i]`."""
    j = i + 1
    while True:
        k = text.find('"', j)
        if k < 0:
            raise PackError(_SCAN_DISAGREES)
        slashes = 0
        while text[k - 1 - slashes] == "\\":
            slashes += 1
        if slashes % 2 == 0:
            return k + 1
        j = k + 1


def scan(text):
    """The spans of the top-level `version` value, the top-level `catalog` array, and each of its items.
    Precondition: `load_pack(text)` succeeded. One pass with an explicit stack; offsets are str indices."""
    # a frame: [kind, start, expect_key, key]; kind is "{" or "["
    stack, top_keys = [], []
    version = catalog = None
    items = []
    n, i = len(text), 0

    def done(start, end):
        nonlocal version, catalog
        if len(stack) == 1 and stack[0][0] == "{":
            if stack[0][3] == "version":
                version = (start, end)
            elif stack[0][3] == "catalog":
                catalog = (start, end)
        elif len(stack) == 2 and stack[0][0] == "{" and stack[0][3] == "catalog" and stack[1][0] == "[":
            items.append((start, end))

    while i < n:
        c = text[i]
        if c in _WS or c == ":":
            i += 1
        elif c == ",":
            if stack and stack[-1][0] == "{":
                stack[-1][2] = True
            i += 1
        elif c in "{[":
            stack.append([c, i, c == "{", None])
            i += 1
        elif c in "}]":
            if not stack:
                raise PackError(_SCAN_DISAGREES)
            start = stack.pop()[1]
            i += 1
            done(start, i)
        elif c == '"':
            j = _string_end(text, i)
            if stack and stack[-1][0] == "{" and stack[-1][2]:
                key = json.loads(text[i:j])
                stack[-1][2], stack[-1][3] = False, key
                if len(stack) == 1:
                    top_keys.append(key)
            else:
                done(i, j)
            i = j
        else:
            j = i
            while j < n and text[j] not in _LITERAL_END:
                j += 1
            done(i, j)
            i = j
    if stack or top_keys != list(load_pack(text)) or version is None:
        raise PackError(_SCAN_DISAGREES)
    return Spans(version, catalog, items)


def pack_name(doc):
    name = doc.get("name")
    return name if isinstance(name, str) else None


def find_version(doc):
    if "version" not in doc:
        raise PackError("The pack needs exactly one top-level `version` key.")
    v = doc["version"]
    if not isinstance(v, str) or not _SEMVER.fullmatch(v):
        raise PackError("The pack `version` is not in the form X.Y.Z.")
    return tuple(int(p) for p in v.split("."))


def _catalog(doc):
    if "catalog" not in doc:
        raise PackError('The pack has no top-level "catalog" array. Add "catalog": [] and run bw pack export again.')
    catalog = doc["catalog"]
    if not isinstance(catalog, list):
        raise PackError("The pack `catalog` is not a list.")
    for i, item in enumerate(catalog):
        if not isinstance(item, dict):
            raise PackError(f"catalog entry {i + 1} is not an object")
    return catalog


def find_owned(doc):
    """The slice `start:end` of `doc["catalog"]` that bw owns, or None when no entry is owned."""
    owned = [i for i, item in enumerate(_catalog(doc)) if item.get("owner") == OWNER]
    if not owned:
        return None
    if owned[-1] - owned[0] + 1 != len(owned):
        raise PackError('The catalog entries with "owner": "bw" are not next to each other. Keep them in one run.')
    return owned[0], owned[-1] + 1


def owned_entries(doc, run):
    if run is None:
        return []
    out, names = [], set()
    for i in range(*run):
        item = doc["catalog"][i]
        for key in ("name", "category", "status", "notes"):
            if key in item and not isinstance(item[key], str):
                raise PackError(f"catalog entry {i + 1} has \"owner\": \"bw\" and a {key!r} that is not a string")
        # Two owned entries with one name would fold into one when bw compares the run, and the rewrite would
        # drop one of them in silence. repr keeps a name from the pack on one line.
        name = item.get("name", "")
        if name in names:
            raise PackError(f'the catalog entries with "owner": "bw" hold the name {name!r} twice; '
                            "delete one and run bw pack export again")
        names.add(name)
        # a missing category is a change bw must write, so it is None here, never the default
        out.append({"name": item.get("name", ""), "category": item.get("category"),
                    "status": item.get("status", ""), "notes": item.get("notes", "")})
    return out


def stale_names(doc):
    """Ruling P7: hand entries that look like bw entries from before pack.json."""
    catalog = doc.get("catalog")
    if not isinstance(catalog, list):
        return []
    return [item["name"] for item in catalog if isinstance(item, dict) and "owner" not in item and _looks_like_bw(item)]


def _looks_like_bw(item):
    return (item.get("category") in _STALE_CATEGORIES and isinstance(item.get("name"), str)
            and "(reference roster, " in item["name"])


def stale_warnings(doc):
    """Ruling P7 and final P6: one warning per hand entry that looks like a bw entry, in catalog order. An entry
    with an owner that is not bw (such as "balancewheel") gets its own warning: bw does not own it."""
    catalog = doc.get("catalog")
    if not isinstance(catalog, list):
        return []
    out = []
    for item in catalog:
        if not isinstance(item, dict) or not _looks_like_bw(item):
            continue
        if "owner" not in item:
            out.append(stale_warning(item["name"]))
        elif item["owner"] != OWNER:
            out.append(foreign_warning(item["name"], item["owner"]))
    return out


# Names and owners come from the pack, which anyone can edit: repr keeps each message on one line.
def stale_warning(name):
    return (f'catalog entry {name!r} has no "owner": "bw" but looks like a bw entry from before pack.json; '
            'mark it "owner": "bw" or delete it')


def foreign_warning(name, owner):
    return (f"catalog entry {name!r} looks like a bw entry, but its owner {owner!r} is not bw; bw does not own "
            'this entry; set "owner": "bw" or rename it')


def _json_str(s):
    """One JSON string token, escaped as Go's encoder escapes it (raw UTF-8, U+2028 and U+2029 escaped)."""
    return json.dumps(s, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def entry_object(e):
    return {"name": e["name"], "category": CATEGORY, "status": e["status"], "notes": e["notes"], "owner": OWNER}


def render_run(entries, indent, newline):
    inner = indent + "  "
    out = []
    for e in entries:
        fields = [f"{inner}{_json_str(k)}: {_json_str(v)}" for k, v in entry_object(e).items()]
        out.append("{" + newline + ("," + newline).join(fields) + newline + indent + "}")
    return ("," + newline + indent).join(out)


def _norm(e):
    return e["name"], e.get("category", CATEGORY), e["status"], e["notes"]


def bump_kind(old, new):
    if [_norm(e) for e in old] == [_norm(e) for e in new]:
        return None
    if {e["name"] for e in old} != {e["name"] for e in new}:
        return "minor"
    before = {e["name"]: _norm(e) for e in old}
    return "minor" if any(before[e["name"]][1:3] != _norm(e)[1:3] for e in new) else "patch"


def next_version(version, kind):
    major, minor, patch = version
    return f"{major}.{minor + 1}.0" if kind == "minor" else f"{major}.{minor}.{patch + 1}"


def _check_utf8(entries, text=None):
    for e in entries:
        for value in ([e["name"], e["notes"]] if text is None else [e["name"], e["status"], e["notes"]]):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise PackError(f"the config text for catalog entry {ascii(e['name'])} holds a lone surrogate; "
                                "fix the seat or lead text in the config") from None
    if text is not None:
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            name = entries[0]["name"] if entries else ""
            raise PackError(f"the config text for catalog entry {ascii(name)} holds a lone surrogate; "
                            "fix the seat or lead text in the config") from None


def _indent_at(text, pos):
    """The whitespace between the line start and `pos`, or "" when other text comes first on the line."""
    prefix = text[text.rfind("\n", 0, pos) + 1:pos]
    return "" if prefix.strip(" \t") else prefix


def _line_indent(text, pos):
    line = text[text.rfind("\n", 0, pos) + 1:pos]
    return line[:len(line) - len(line.lstrip(" \t"))]


def rewrite(text, entries):
    """(new_text, old_version, new_version, old_entries). `new_version` is None when nothing changed."""
    if not entries:
        raise PackError("no seats or leads to export; nothing written")
    _check_utf8(entries)
    doc = load_pack(text)
    version = find_version(doc)
    old_version = ".".join(str(p) for p in version)
    run = find_owned(doc)
    old = owned_entries(doc, run)
    inside = range(*run) if run else range(0)
    names = {e["name"] for e in entries}
    for i, item in enumerate(doc["catalog"]):
        if i in inside or not isinstance(item.get("name"), str) or item["name"] not in names:
            continue
        if "owner" not in item:
            raise PackError(f'a catalog entry without "owner": "bw" is also named {item["name"]!r}; '
                            'mark it "owner": "bw" or rename it')
        raise PackError(f'a catalog entry owned by {item["owner"]!r} is also named {item["name"]!r}; '
                        "give the bw seat a title (seats.<id>.title) or rename that entry")
    kind = bump_kind(old, entries)
    if kind is None:
        return text, old_version, None, old
    new_version = next_version(version, kind)
    spans = scan(text)
    if spans.catalog is None or len(spans.items) != len(doc["catalog"]):
        raise PackError(_SCAN_DISAGREES)
    # a file with any CRLF line ending gets a CRLF run, wherever the catalog sits in it
    newline = "\r\n" if text.count("\r\n") else "\n"
    edits = [(spans.version[0], spans.version[1], json.dumps(new_version))]
    if run:
        start, end = spans.items[run[0]][0], spans.items[run[1] - 1][1]
        edits.append((start, end, render_run(entries, _indent_at(text, start), newline)))
    elif spans.items:
        indent = _indent_at(text, spans.items[0][0])
        at = spans.items[-1][1]
        edits.append((at, at, "," + newline + indent + render_run(entries, indent, newline)))
    else:
        k = _line_indent(text, spans.catalog[0])
        body = newline + k + "  " + render_run(entries, k + "  ", newline) + newline + k
        edits.append((spans.catalog[0] + 1, spans.catalog[1] - 1, body))
    for a, b, replacement in sorted(edits, reverse=True):
        text = text[:a] + replacement + text[b:]
    _check_utf8(entries, text)
    return text, old_version, new_version, old


def bullet(old_version, new_version, old, new, today):
    before, after = {e["name"]: e for e in old}, {e["name"]: e for e in new}
    quote = lambda names: ", ".join(f'"{n}"' for n in names)  # noqa: E731
    parts = []
    added = [n for n in after if n not in before]
    removed = [n for n in before if n not in after]
    if added:
        parts.append(f"added {quote(added)}")
    if removed:
        parts.append(f"removed {quote(removed)}")
    both = [n for n in after if n in before]
    for n in both:
        was, now = before[n].get("category", CATEGORY), after[n].get("category", CATEGORY)
        if was != now:
            parts.append(f'"{n}": category set to {now}' if was is None else f'"{n}": category {was} to {now}')
        if before[n]["status"] != after[n]["status"]:
            parts.append(f'"{n}": {before[n]["status"]} to {after[n]["status"]}')
    refreshed = sum(1 for n in both if before[n]["notes"] != after[n]["notes"])
    if refreshed:
        parts.append(f"record lines refreshed for {refreshed} entries")
    head = (f"- `{PACK_NAME}` {new_version} ({today}, exported by `bw pack export` from the balancewheel log; "
            f"was {old_version}): ")
    return head + ("; ".join(parts) or "entries reordered")


def _write_text_atomic(path, data, mode=0o644):
    """A fresh temp file in the same directory, then `os.replace`. A failure leaves no temp file behind,
    and a stale one left by a killed run never blocks the next."""
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_pack(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _check_git(pack_dir, git_rc):
    timeout = f"git timed out in {pack_dir}; try again"
    unreadable = f"git config in {pack_dir} could not be read; git not run"
    rc, _, _ = git_rc(pack_dir, "ls-files", "--error-unmatch", "--", PACK_FILE)
    if rc == 124:
        raise PackError(timeout)
    if rc == 125:
        raise PackError(unreadable)
    if rc != 0:
        rc2, _, _ = git_rc(pack_dir, "rev-parse", "--git-dir")
        if rc2 != 0:
            raise PackError(f"{pack_dir} is not a git checkout; bw writes {PACK_FILE} only where git can show the change")
        raise PackError(f"{PACK_FILE} is not tracked by git (untracked or ignored); commit it first")
    rc, out, _ = git_rc(pack_dir, "status", "--porcelain", "--untracked-files=all", "--ignored", "--", PACK_FILE)
    if rc == 124:
        raise PackError(timeout)
    if rc == 125:
        raise PackError(unreadable)
    if rc != 0:
        raise PackError(f"git status failed in {pack_dir}; {PACK_FILE} not written")
    if out.strip():
        raise PackError(f"{PACK_FILE} has uncommitted changes; commit or discard them first")


def export(config, data, pack_dir, state, dry_run=False, today=None, git_rc=None):
    """Rewrite bw's owned catalog entries and the version of `<pack_dir>/pack.json`. See the plan for the order."""
    git_rc = git_rc or handoff._git_rc
    today = today or store.now_ts()[:10]
    old_path = os.path.join(pack_dir, OLD_PACK_FILE)
    try:
        os.lstat(old_path)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise PackError(f"could not check for {old_path}: {e.strerror}") from None
    else:
        raise PackError(f"{old_path} is the old esc manifest. bw writes {PACK_FILE}, which esc {ESC_MIN_VERSION} and "
                        "later read. Convert the pack with esc's guide (docs/reference.md, \"Converting from YAML\"), "
                        f"delete {OLD_PACK_FILE}, and run bw pack export again.")
    path = os.path.join(pack_dir, PACK_FILE)
    try:
        st = os.lstat(path)
    except OSError:
        raise PackError(f"{path} does not exist") from None
    if os.path.islink(path):
        raise PackError(f"{path} is a symlink; bw does not write through symlinks")
    if not os.path.isfile(path):
        raise PackError(f"{path} is not a regular file")
    try:
        raw = _read_pack(path)
    except OSError as e:
        raise PackError(f"could not read {path}: {e.strerror}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise PackError(f"{path} is not valid UTF-8") from None
    if text.startswith("\ufeff"):
        raise PackError(f"{path} starts with a byte order mark, which esc does not read; remove it")
    doc = load_pack(text)
    name = pack_name(doc)
    if name != PACK_NAME:
        raise PackError(f"{path}: name is {name!r}, not {PACK_NAME}")
    _check_git(pack_dir, git_rc)
    new_entries = entries(config, data, state)
    new_text, old_version, new_version, old = rewrite(text, new_entries)
    # P7: only before bw owns a run; after that, hand roster entries are the user's
    warnings = stale_warnings(doc) if find_owned(doc) is None else []
    result = {"path": path, "changed": False, "old_version": old_version, "new_version": None,
              "diff": "", "bullet": None, "bullet_path": None, "warnings": warnings}
    if new_version is None:
        return result
    diff = "".join(difflib.unified_diff(text.splitlines(True), new_text.splitlines(True),
                                        "a/pack.json", "b/pack.json"))
    text_bullet = bullet(old_version, new_version, old, new_entries, today)
    result.update(changed=True, new_version=new_version, diff=diff, bullet=text_bullet)
    if dry_run:
        return result
    # the bullet first, so a failed bullet write leaves the pack as it was; a refusal after it deletes
    # the bullet, so no bullet names a version that was never written
    bullet_path = os.path.join(state, "packs", f"{PACK_NAME}-{new_version}.md")
    os.makedirs(os.path.dirname(bullet_path), exist_ok=True)
    _write_text_atomic(bullet_path, (text_bullet + "\n").encode("utf-8"))
    try:
        try:
            again = _read_pack(path)
        except OSError:
            raise PackError(f"{PACK_FILE} changed during the export; run it again") from None
        if again != raw:
            raise PackError(f"{PACK_FILE} changed during the export; run it again")
        _write_text_atomic(path, new_text.encode("utf-8"), mode=st.st_mode & 0o7777)
    except BaseException:
        try:
            os.unlink(bullet_path)
        except OSError:
            pass
        raise
    result["bullet_path"] = bullet_path
    kind = bump_kind(old, new_entries)
    try:
        store.append(store.log_path(config), {"type": "pack_export", "pack": PACK_NAME, "from": old_version,
                                              "to": new_version, "bump": kind, "entries": len(new_entries)})
    except OSError as e:
        result["event_error"] = type(e).__name__
    return result
