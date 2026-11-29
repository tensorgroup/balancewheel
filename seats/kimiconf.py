"""The kimi seat's config: one model and its provider, read from the config of the seat's own login.

Kimi Code reads its providers and model aliases only from `$KIMI_CODE_HOME/config.toml`. The
seat home must hold a copy, but a kimi config can also hold hooks, services, and other
providers' keys. `bw seat login` leaves that config in `<state>/seats/logins/<seat>` (seats.login);
the user's own kimi config is never read. `seat_config` keeps the seat model's table, the one provider it names, and
that provider's `oauth` table, with allowlisted keys only, and writes them as canonical TOML.

The grammar is a strict subset of TOML, applied to the whole file (fail closed). Lines in an
array of tables (`[[hooks]]`) are lexed only for headers and string boundaries, so a
multi-line hook command is skipped. `credential_id` names the seat's login file. A reason never
echoes config text. Pure: no I/O except `read_source`.
"""
import json
import os
import re
import stat

MODEL_KEYS = frozenset({"provider", "model", "max_context_size", "capabilities", "display_name",
                        "support_efforts", "default_effort"})
PROVIDER_KEYS = frozenset({"type", "base_url", "api_key"})
OAUTH_KEYS = frozenset({"storage", "key", "oauth_host"})
SOURCE_BYTES = 64 * 1024
INT_DIGITS_MAX = 19  # an int64 has 19 digits; Python's int() refuses 4301 and more with a plain ValueError
CREDENTIAL_KEY = re.compile(r"oauth/([A-Za-z0-9_-]+)")  # S2: one plain name, never a path

_WS = " \t"
_BARE = re.compile(r"[A-Za-z0-9_-]+")
_INT = re.compile(r"[+-]?(?:0|[1-9](?:_?[0-9])*)")
_HEX = frozenset("0123456789abcdefABCDEF")
_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


class KimiConfigError(ValueError):
    """The kimi config cannot make a seat config. The message is short and holds no config text."""


def _fail(lineno, reason):
    raise KimiConfigError(f"line {lineno}: {reason}" if lineno else reason)


def _check_chars(value, lineno):
    for c in value:
        o = ord(c)
        if o < 0x20 or o == 0x7F:
            _fail(lineno, "control character in a string")
        if 0xD800 <= o <= 0xDFFF:
            _fail(lineno, "surrogate in a string")
    return value


def _skip_ws(s, i):
    while i < len(s) and s[i] in _WS:
        i += 1
    return i


def _basic(s, i, lineno):
    """The basic string that opens at s[i]; returns (value, index after it)."""
    out, i = [], i + 1
    while i < len(s):
        c = s[i]
        if c == '"':
            return _check_chars("".join(out), lineno), i + 1
        if c == "\\":
            e = s[i + 1:i + 2]
            if e in _ESCAPES:
                out.append(_ESCAPES[e])
                i += 2
                continue
            width = {"u": 4, "U": 8}.get(e)
            digits = s[i + 2:i + 2 + width] if width else ""
            if not width or len(digits) != width or not all(d in _HEX for d in digits):
                _fail(lineno, "bad escape in a string")
            code = int(digits, 16)
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                _fail(lineno, "bad escape in a string")
            out.append(chr(code))
            i += 2 + width
            continue
        out.append(c)
        i += 1
    _fail(lineno, "unclosed string")


def _literal(s, i, lineno):
    end = s.find("'", i + 1)
    if end < 0:
        _fail(lineno, "unclosed string")
    return _check_chars(s[i + 1:end], lineno), end + 1


def _string(s, i, lineno):
    if s.startswith('"""', i) or s.startswith("'''", i):
        _fail(lineno, "multi-line string")
    return _basic(s, i, lineno) if s[i] == '"' else _literal(s, i, lineno)


def _key(s, i, lineno):
    if i < len(s) and s[i] in "\"'":
        return _string(s, i, lineno)
    m = _BARE.match(s, i)
    if not m:
        _fail(lineno, "bad key")
    return m.group(0), m.end()


def _line_end(s, i, lineno):
    i = _skip_ws(s, i)
    if i < len(s) and s[i] != "#":
        _fail(lineno, "unexpected text after a value")


def _header(s, i, lineno):
    """The header that opens at s[i]; returns (path tuple, is array of tables)."""
    array = s.startswith("[[", i)
    i += 2 if array else 1
    path = []
    while True:
        seg, i = _key(s, _skip_ws(s, i), lineno)
        path.append(seg)
        i = _skip_ws(s, i)
        if s.startswith(".", i):
            i += 1
            continue
        close = "]]" if array else "]"
        if not s.startswith(close, i):
            _fail(lineno, "bad header")
        _line_end(s, i + len(close), lineno)
        return tuple(path), array


def _array(s, i, lineno):
    items, i = [], _skip_ws(s, i + 1)
    if s.startswith("]", i):
        return ("array", items), i + 1
    while True:
        if i >= len(s):
            _fail(lineno, "array spans lines")
        if s[i] not in "\"'":
            _fail(lineno, "array holds a value that is not a string")
        item, i = _string(s, i, lineno)
        items.append(item)
        i = _skip_ws(s, i)
        if s.startswith(",", i):
            i = _skip_ws(s, i + 1)
            if s.startswith("]", i):
                return ("array", items), i + 1
            continue
        if s.startswith("]", i):
            return ("array", items), i + 1
        _fail(lineno, "array spans lines" if i >= len(s) else "bad array")


def _value(s, i, lineno):
    if i >= len(s) or s[i] == "#":
        _fail(lineno, "key without a value")
    c = s[i]
    if c in "\"'":
        v, i = _string(s, i, lineno)
        return ("str", v), i
    if c == "[":
        return _array(s, i, lineno)
    if c == "{":
        _fail(lineno, "inline table")
    for word, b in (("true", True), ("false", False)):
        if s.startswith(word, i):
            return ("bool", b), i + len(word)
    m = _INT.match(s, i)
    if not m:
        _fail(lineno, "unsupported value")
    digits = m.group(0).lstrip("+-").replace("_", "")
    if len(digits) > INT_DIGITS_MAX:  # before int(): a long literal is a config error, never a ValueError
        _fail(lineno, f"integer over {INT_DIGITS_MAX} digits")
    return ("int", int(m.group(0).replace("_", ""))), m.end()


def _keyline(s, i, lineno):
    key, i = _key(s, i, lineno)
    i = _skip_ws(s, i)
    if s.startswith(".", i):
        _fail(lineno, "dotted key")
    if not s.startswith("=", i):
        _fail(lineno, "not a key line")
    value, i = _value(s, _skip_ws(s, i + 1), lineno)
    _line_end(s, i, lineno)
    return key, value


def _close_multiline(s, i, delim):
    """Index after the delimiter that closes a multi-line string from s[i], or -1."""
    if delim == "'''":
        end = s.find("'''", i)
        if end < 0:
            return -1
    else:
        end = i
        while True:
            if end >= len(s):
                return -1
            if s[end] == "\\":
                end += 2
                continue
            if s.startswith('"""', end):
                break
            end += 1
    end += 3
    for _ in range(2):  # a string may end in up to two of its own quotes: """a"""""
        if end < len(s) and s[end] == delim[0]:
            end += 1
    return end


def _loose(s, i, lineno, open_delim):
    """Scan a line in an array of tables for string boundaries; returns the open multi-line delimiter or None."""
    if open_delim:
        i = _close_multiline(s, i, open_delim)
        if i < 0:
            return open_delim
    while i < len(s):
        c = s[i]
        if c == "#":
            return None
        for delim in ('"""', "'''"):
            if s.startswith(delim, i):
                i = _close_multiline(s, i + 3, delim)
                if i < 0:
                    return delim
                break
        else:
            if c in "\"'":
                i = _skip_string(s, i, lineno)
            else:
                i += 1
    return None


def _skip_string(s, i, lineno):
    """Index after the one-line string that opens at s[i]. Boundaries only: no check of its content."""
    quote, i = s[i], i + 1
    while i < len(s):
        if quote == '"' and s[i] == "\\":
            i += 2
            continue
        if s[i] == quote:
            return i + 1
        i += 1
    _fail(lineno, "unclosed string")


def _parse(text):
    """Standard tables as {path: {key: value}}, and the array-of-tables paths."""
    if text.startswith("﻿"):
        text = text[1:]
    tables, arrays = {(): {}}, set()
    current, in_array, open_delim = (), False, None
    for lineno, line in enumerate(text.split("\n"), 1):
        if line.endswith("\r"):
            line = line[:-1]
        if open_delim:
            open_delim = _loose(line, 0, lineno, open_delim)
            continue
        i = _skip_ws(line, 0)
        if i >= len(line) or line[i] == "#":
            continue
        if line[i] == "[":
            path, is_array = _header(line, i, lineno)
            if path in tables or (path in arrays and not is_array):
                _fail(lineno, "table defined twice")
            if any(path[j] in tables.get(path[:j], ()) for j in range(len(path))):
                _fail(lineno, "table defined over a key")
            if is_array:
                if any(t[:len(path)] == path for t in tables if len(t) > len(path)):
                    _fail(lineno, "array of tables over a defined table")
                arrays.add(path)
            else:
                # In TOML a table under an array of tables belongs to its last item, not the top level.
                if any(path[:j] in arrays for j in range(1, len(path))):
                    _fail(lineno, "table under an array of tables")
                tables[path] = {}
            current, in_array = path, is_array
            continue
        if in_array:
            open_delim = _loose(line, i, lineno, None)
            continue
        key, value = _keyline(line, i, lineno)
        if key in tables[current]:
            _fail(lineno, "key defined twice")
        if current + (key,) in tables or current + (key,) in arrays:
            _fail(lineno, "key defined over a table")
        tables[current][key] = value
    if open_delim:
        _fail(0, "unclosed multi-line string")
    return tables, arrays


def _emit_key(key):
    return key if _BARE.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _emit_value(value):
    kind, v = value
    if kind == "str":
        return json.dumps(v, ensure_ascii=False)
    if kind == "bool":
        return "true" if v else "false"
    if kind == "int":
        return str(v)
    return "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in v) + "]"


def _seat_tables(text, model):
    """(tables, arrays, model path, provider path, oauth path) for the seat model."""
    if not isinstance(model, str) or not model:
        _fail(0, "no seat model")
    _check_chars(model, 0)
    tables, arrays = _parse(text)
    mpath = ("models", model)
    if mpath not in tables:
        _fail(0, "the seat model has no table")
    provider = tables[mpath].get("provider")
    if not provider or provider[0] != "str":
        _fail(0, "the seat model names no provider")
    ppath = ("providers", provider[1])
    if ppath not in tables:
        _fail(0, "the seat model's provider has no table")
    return tables, arrays, mpath, ppath, ppath + ("oauth",)


def credential_id(text, model):
    """The id of the seat's login file, `credentials/<id>.json`: its provider's `oauth.key` is
    `oauth/<id>` and `oauth.storage` is "file" (a keychain login has no file bw can keep)."""
    tables, _, _, _, opath = _seat_tables(text, model)
    if opath not in tables:
        _fail(0, "the seat model's provider has no oauth table")
    oauth = tables[opath]
    if oauth.get("storage") != ("str", "file"):
        _fail(0, 'the seat login is not kept in a file (oauth.storage is not "file")')
    key = oauth.get("key")
    m = CREDENTIAL_KEY.fullmatch(key[1]) if key and key[0] == "str" else None
    if not m:
        _fail(0, "the seat login key is not oauth/<id>")
    return m.group(1)


def seat_config(text, model):
    """Canonical TOML for the seat: `default_model`, the model, its provider, and its oauth table."""
    tables, arrays, mpath, ppath, opath = _seat_tables(text, model)
    kept = [(mpath, MODEL_KEYS, "the model"), (ppath, PROVIDER_KEYS, "the provider")]
    if opath in tables:
        kept.append((opath, OAUTH_KEYS, "the provider's oauth"))
    for path in tables:
        if (path[:2] == mpath and path != mpath) or (path[:2] == ppath and path not in (ppath, opath)):
            _fail(0, "a table under a kept table")  # a sub-table is a key of the kept table
    for path in arrays:
        if path[:2] in (mpath, ppath):
            _fail(0, "an array of tables under a kept table")
    for path, allowed, name in kept:
        if not set(tables[path]) <= allowed:
            _fail(0, f"unknown key in {name} table")
    out = [f"default_model = {json.dumps(model, ensure_ascii=False)}\n"]
    for path, _, _ in kept:
        header = ".".join([path[0], json.dumps(path[1], ensure_ascii=False)] + [_emit_key(p) for p in path[2:]])
        out.append(f"\n[{header}]\n")
        for key in sorted(tables[path]):
            out.append(f"{_emit_key(key)} = {_emit_value(tables[path][key])}\n")
    return "".join(out)


def read_source(path, dir_fd=None):
    """Text of a kimi config: a regular file (no link), UTF-8, at most SOURCE_BYTES. With `dir_fd`,
    `path` is a name under that open dir."""
    try:
        # NONBLOCK: a FIFO must not hang the open
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=dir_fd)
    except FileNotFoundError:
        raise KimiConfigError("no kimi config") from None
    except OSError as exc:
        try:
            linked = stat.S_ISLNK(os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode)
        except OSError:
            linked = False
        if linked:
            raise KimiConfigError("kimi config is a link") from None
        raise KimiConfigError(f"kimi config cannot be opened ({exc.strerror})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise KimiConfigError("kimi config is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(SOURCE_BYTES + 1)
    except OSError as exc:  # EIO and the like after the open: a config error, never an escape
        raise KimiConfigError(f"kimi config cannot be read ({exc.strerror})") from None
    finally:
        os.close(fd)
    if len(data) > SOURCE_BYTES:
        raise KimiConfigError("kimi config is over 64 KiB")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise KimiConfigError("kimi config is not UTF-8") from None
