"""codexcheck.py — before a Codex bypass lead starts: its tools stay inside the floor.

Run under bw sandbox with the lead's own grants, env, and worktree (the project's `.codex/config.toml`
loads there too), so what is checked is what the lead will load. `codex mcp list --json` names every
MCP server; each enabled one gets `-c mcp_servers.<name>.enabled=false` (a bare TOML key: Codex 0.172
fails to load a quoted one), and a second list must show none enabled. `codex features list` must show
every outside-reaching feature off. Anything unexpected refuses the start (fail closed): no login, a
list that fails or times out, a shape that is not the one 0.172 prints, a name that is not a bare key.
"""
import json
import os
import re
import shutil
import tempfile

from . import codexhome, proc, runtimes, sandbox
from .codepaths import CODEX_OUTSIDE_FEATURES

TIMEOUT_S = 20
BARE = re.compile(r"^[A-Za-z0-9_-]+$")


class NotReady(RuntimeError):
    """The lead cannot start; the text says why."""


def _config_args(lead):
    """The lead's `-c` args (the only args a bypass lead may hold that change config)."""
    args, out, i = lead.get("args", []), [], 0
    while i < len(args):
        if args[i] in ("-c", "--config") and i + 1 < len(args):
            out += ["-c", args[i + 1]]
            i += 2
        else:
            i += 1
    return out


def _features_off():
    return [a for f in CODEX_OUTSIDE_FEATURES for a in ("--disable", f)]


def check(config, state, project, lead, backend, run=proc.run, user_codex_home=None):
    """The `-c` flags that turn off the lead's MCP servers; raises NotReady with the reason."""
    codexhome.seed(state, user_codex_home or os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"),
                   project.worktree)
    if not codexhome.has_login(state):
        raise NotReady(f"a Codex bypass lead has its own login; run once: {codexhome.login_hint(state)}")
    ad = runtimes.ADAPTERS["codex"]
    rg = runtimes.grants_for(ad, lead, state, worktree=project.worktree)
    grants = sandbox.lead_grants(project, rg, state)
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="bw-codex-check-"))
    env = dict(os.environ, **rg.env)
    try:
        def codex(extra, *sub):
            argv, drop = sandbox.wrap(["codex", "--no-daemon", *_features_off(), *_config_args(lead), *extra, *sub],
                                      grants, backend, os.path.expanduser("~"), scratch, rg.env,
                                      sandbox.denied_ports(config))
            try:
                r = run(argv, TIMEOUT_S, cwd=project.worktree, env=env)
            finally:
                drop()
            if r.timed_out or r.rc != 0:
                raise NotReady(f"`codex {' '.join(sub)}` failed under the lead's sandbox "
                               f"({'timed out' if r.timed_out else f'exit {r.rc}'})")
            return r.out

        def servers(extra):
            try:
                data = json.loads(codex(extra, "mcp", "list", "--json"))
                if not isinstance(data, list) or not all(
                        isinstance(s, dict) and isinstance(s.get("name"), str) and isinstance(s.get("enabled"), bool)
                        for s in data):
                    raise ValueError("shape")
                return {s["name"]: s["enabled"] for s in data}
            except NotReady:
                raise
            except (ValueError, KeyError, TypeError):
                raise NotReady("`codex mcp list --json` printed a shape bw does not know; no MCP server can be "
                               "checked, so the lead does not start")

        off = []
        for name, enabled in sorted(servers([]).items()):
            if not enabled:
                continue
            if not isinstance(name, str) or not BARE.match(name):
                raise NotReady(f"codex MCP server {name!r} cannot be turned off by bw (its name is not a bare key); "
                               "rename or remove it, or keep this lead native")
            off += ["-c", f"mcp_servers.{name}.enabled=false"]
        still = [n for n, e in servers(off).items() if e]
        if still:
            raise NotReady(f"codex MCP server {still[0]} could not be turned off; a Codex bypass lead runs with "
                           "no MCP servers")
        seen = {}
        for line in codex(off, "features", "list").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] in CODEX_OUTSIDE_FEATURES:
                seen[parts[0]] = parts[-1]
        for f in CODEX_OUTSIDE_FEATURES:  # fail closed: each one listed, and off
            if seen.get(f) != "false":
                why = "is still on" if seen.get(f) == "true" else "is not listed as off"
                raise NotReady(f"codex feature {f} {why}; it acts outside the lead's sandbox")
        return off
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
