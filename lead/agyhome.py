"""agyhome.py — the private gemini dir of an agy lead that bw contains (autonomy guard or bypass).

agy keeps its config, hooks, MCP servers, and state in `~/.gemini`; the user's next, uncontained agy
loads them. So a contained agy lead runs with `--gemini_dir <state>/homes/agy-lead`, a dir bw owns. Its
login still comes from the macOS keychain (agy finds it through $HOME; checked for seats 2026-11-23 and
for a lead under bw's Seatbelt profile 2026-12-01). At each start bw removes every code name in the dir
and writes `config/hooks.json` with the guard entry (inert unless bw set BW_GUARD_MODE) and the user's
`GEMINI.md` when it is a regular file. No MCP config is written, so the lead has no MCP servers.
"""
import json
import os

from .guard import install

PARTS = ("homes", "agy-lead")  # under homes/: the only part of bw state a lead may write
SEED_NAME = "lead-agy"
# Names under a gemini dir that load as code or config (the seats' AGY_CODE, plus the hook and MCP files).
AGY_LEAD_CODE = ["settings.json", "GEMINI.md", "skills", "policies", "config", "plugins",
                 "antigravity-cli/settings.json", "antigravity-cli/GEMINI.md", "antigravity-cli/extensions",
                 "antigravity-cli/updater", "antigravity-cli/knowledge", "antigravity-cli/implicit",
                 "antigravity-cli/annotations"]
# agy's own state inside a code name: `config/projects` (its project records; agy cannot start without it,
# checked 2026-12-05). Writable again, and gone at the next start with the rest of `config`.
AGY_LEAD_STATE = ["config/projects"]
MAX_TEXT = 256 * 1024


def home(state):
    return os.path.join(state, *PARTS)


def hooks_text():
    return json.dumps({install.ENTRY: install._entry()}, indent=2) + "\n"


def _user_text(path):
    if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > MAX_TEXT:
        return None
    with open(path, "rb") as f:
        return f.read()


def seed(state, user_gemini=None):
    """Make the dir (0700), remove the code names in it, write config/hooks.json and GEMINI.md."""
    from seats import seed as seedmod  # late: seats imports lead modules
    user_gemini = user_gemini or os.path.expanduser("~/.gemini")
    fd = seedmod.open_dir(state, PARTS)
    try:
        for name in AGY_LEAD_CODE:
            parts = name.split("/")
            try:
                if len(parts) == 1:
                    seedmod.remove_at(fd, name)
                else:
                    sub = seedmod._child_dir(fd, parts[0], False)
                    try:
                        seedmod.remove_at(sub, parts[1])
                    finally:
                        os.close(sub)
            except FileNotFoundError:
                pass
        files = {}
        gem = _user_text(os.path.join(user_gemini, "GEMINI.md"))
        if gem is not None:
            files["GEMINI.md"] = gem
        seedmod.write_seeds(state, SEED_NAME, home(state), files, home_fd=fd)
        cfg = seedmod._child_dir(fd, "config", True)
        try:
            seedmod.write_seeds(state, SEED_NAME, os.path.join(home(state), "config"), {"hooks.json": hooks_text()},
                                home_fd=cfg)
        finally:
            os.close(cfg)
    finally:
        os.close(fd)
