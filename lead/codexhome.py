"""codexhome.py — the private Codex home of a Codex bypass lead.

A bypass lead must not write the user's own `~/.codex`: it holds the Codex binary (`packages/`), the
sockets of a background Codex server that runs outside any sandbox (`ipc/`, `app-server-daemon/`), and
config that the user's next, uncontained Codex loads. So the lead gets `<state>/homes/codex-lead`, its
own login (`CODEX_HOME=<home> codex login`, once, by the user), and a config that bw writes at each
start: no MCP servers, no notify, no hooks, every outside-reaching feature off, and the worktree trusted.
The user's `AGENTS.md` is copied in when it is a regular file. Writes go through seats.seed (a staging
dir under bw's state, one rename per file, no link followed).
"""
import json
import os
import shlex

from . import codepaths

PARTS = ("homes", "codex-lead")  # under homes/: the only part of bw state a lead may write (sandbox.lead_grants)
SEED_NAME = "lead-codex"  # its staging dir: <state>/seats/staging/lead-codex (bw-only)
MAX_AGENTS = 256 * 1024


def home(state):
    return os.path.join(state, *PARTS)


def login_hint(state):
    return f"CODEX_HOME={shlex.quote(home(state))} codex login"


def has_login(state):
    p = os.path.join(home(state), "auth.json")
    return os.path.isfile(p) and not os.path.islink(p)


def config_text(worktree=None):
    lines = ["# Written by bw at each start of a Codex bypass lead; an edit here does not last.", ""]
    if worktree:
        lines += [f"[projects.{json.dumps(worktree, ensure_ascii=False)}]", 'trust_level = "trusted"', ""]
    lines += ["[features]"]
    lines += [f"{f} = false" for f in codepaths.CODEX_OUTSIDE_FEATURES]
    return "\n".join(lines) + "\n"


def _user_agents(user_codex_home):
    p = os.path.join(user_codex_home, "AGENTS.md")
    if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > MAX_AGENTS:
        return None
    with open(p, "rb") as f:
        return f.read()


def seed(state, user_codex_home, worktree=None):
    """Make the home (0700), remove every other code name in it (a lead could have moved the home away
    and made a new one with planted files), and write its config, and the user's AGENTS.md when present.
    Raises seats.verify.Tampered when a link or a non-regular file is in the way."""
    from seats import seed as seedmod  # late: seats imports lead modules
    fd = seedmod.open_dir(state, PARTS)
    try:
        files = {"config.toml": config_text(worktree)}
        agents = _user_agents(user_codex_home)
        if agents is not None:
            files["AGENTS.md"] = agents
        for name in codepaths.CODEX_LEAD_CODE:  # bw's own files too: a planted link is unlinked, not followed
            try:
                seedmod.remove_at(fd, name)
            except FileNotFoundError:
                pass
        seedmod.write_seeds(state, SEED_NAME, home(state), files, home_fd=fd)
    finally:
        os.close(fd)
