"""normalise.py — a runtime's raw hook payload becomes one typed Call the rules can judge.

pi: `payload` is the extension's tool_call event ({toolName, input, ...}); the event carries no
cwd, so the caller passes it. Paths come out absolute and realpath-canonicalised against cwd.
A `~` or `@` prefix keeps both readings (the tool may or may not expand it), and the rules judge
every one. Anything unrecognised, malformed, or oversized is kind "other", which the rules treat
as gray. Never guess a shape: an unknown tool is "other" with its raw name.
"""
import json
import os
from collections import namedtuple

Call = namedtuple("Call", "runtime tool kind command paths server args cwd worktree")

MAX_BYTES = 256 * 1024
_WRITE, _READ = ("write", "edit"), ("read", "grep", "find", "ls")
# Kimi's tool names for the same tools (their inputs use `path` and `command`, as pi's do).
KIMI_TOOLS = {"Bash": "bash", "Write": "write", "Edit": "edit", "Read": "read", "Grep": "grep", "Glob": "find"}
# agy's tool names (spike 2026-12-01: run_command, write_file, read_file; the edit names from agy's tool list).
# Every agy key that names a path (all are judged), and the keys that could name a run_command's directory.
AGY_PATH_KEYS = ("Path", "TargetFile", "AbsolutePath", "File", "SearchPath", "DirectoryPath")
AGY_CWD_KEYS = ("Cwd", "cwd", "WorkingDirectory", "Directory")
AGY_TOOLS = {"run_command": "bash", "write_file": "write", "write_to_file": "write", "replace_file_content": "edit",
             "multi_replace_file_content": "edit", "sed_file": "edit", "notebook_edit": "edit", "read_file": "read",
             "view_file": "read", "grep_search": "grep", "find_by_name": "find", "list_dir": "ls"}


def _real(p):
    try:
        return os.path.realpath(p)
    except (OSError, ValueError):
        return os.path.normpath(p)


def _cands(raw, cwd):
    forms = [raw]
    if raw.startswith("~"):
        forms.append(os.path.expanduser(raw))
    if raw.startswith("@"):
        forms.append(raw[1:])
    return [_real(os.path.join(cwd, f)) for f in forms]


def normalise(runtime, payload, cwd, worktree):
    cwd, worktree = _real(cwd), _real(worktree)

    def other(tool, args=None):
        return Call(runtime, tool, "other", None, (), None, args, cwd, worktree)

    if not isinstance(payload, dict):
        return other("invalid")
    if payload.get("oversized") is True:
        return other("oversized")
    try:
        if len(json.dumps(payload, default=str)) > MAX_BYTES:
            return other("oversized")
    except (TypeError, ValueError):
        return other("invalid")
    if runtime == "agy":  # agy's PreToolUse payload (spike 2026-12-01): {toolCall: {name, args}}
        tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        name, args = tc.get("name"), tc.get("args") if isinstance(tc.get("args"), dict) else None
        if not isinstance(name, str):
            return other("unknown")
        if name not in AGY_TOOLS:  # only a mapped name gets pi's built-in rules
            return other(name, args)
        tool, inp = AGY_TOOLS[name], None
        if args is not None:
            if tool == "bash":
                dirs = [args[k] for k in AGY_CWD_KEYS if k in args]
                if dirs:  # not in the measured payload (agy writes `cd <dir> &&`), so only a plain absolute dir
                    if len(dirs) > 1 or not isinstance(dirs[0], str) or not os.path.isabs(dirs[0]):
                        return other(name, args)
                    cwd = _real(dirs[0])
                inp = {"command": args.get("CommandLine")}
            else:
                present = [args[k] for k in AGY_PATH_KEYS if k in args]
                if not present or not all(isinstance(p, str) for p in present):
                    return other(name, args)  # a path under a key bw does not know: gray, never judged as pathless
                present = list(dict.fromkeys(present))  # every path is judged, for a read as for a write
                inp = {"path": present[0], "edits": [{"path": p} for p in present[1:]]}
    elif runtime == "kimi":  # Kimi's PreToolUse payload (checked 2026-12-01): pi's tools under other names
        tool, inp = payload.get("tool_name"), payload.get("tool_input")
        if not isinstance(tool, str):
            return other("unknown")
        if tool not in KIMI_TOOLS:  # only a mapped name gets pi's built-in rules
            return other(tool, inp if isinstance(inp, dict) else None)
        tool = KIMI_TOOLS[tool]
    elif runtime == "pi":
        tool, inp = payload.get("toolName"), payload.get("input")
    else:
        return other("unknown")
    if not isinstance(tool, str):
        return other("unknown")
    if not isinstance(inp, dict):
        return other(tool)
    if tool == "bash":
        cmd = inp.get("command")
        if isinstance(cmd, str):
            return Call(runtime, tool, "shell", cmd, (), None, None, cwd, worktree)
        return other(tool, inp)
    if tool in _WRITE:
        raws = [inp.get(k) for k in ("path", "file_path", "filePath")]
        raws += [e.get("path") for e in inp.get("edits") or [] if isinstance(e, dict)]
        kind = "write"
    elif tool in _READ:
        raws, kind = [inp.get("path")], "read"
        raws += [e.get("path") for e in inp.get("edits") or [] if isinstance(e, dict)] if runtime == "agy" else []
        if tool != "read" and raws == [None]:
            raws = [""]
    else:
        return other(tool, inp)
    raws = [r for r in raws if r is not None]
    if not all(isinstance(r, str) for r in raws):
        return other(tool, inp)
    paths = list(dict.fromkeys(p for r in raws for p in _cands(r, cwd)))
    return Call(runtime, tool, kind, None, tuple(paths), None, None, cwd, worktree)
