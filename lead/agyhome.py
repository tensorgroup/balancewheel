"""agyhome.py — the private gemini dir of an agy lead that bw contains (autonomy guard or bypass).

agy keeps its config, hooks, MCP servers, and state in `~/.gemini`; the user's next, uncontained agy
loads them. So a contained agy lead runs with `--gemini_dir <state>/homes/agy-lead/<worktree key>`, a dir
bw owns, one per worktree (the attacks use the key "verify"). Its login still comes from the macOS
keychain (agy finds it through $HOME; checked for seats 2026-11-23 and for a lead under bw's Seatbelt
profile 2026-12-01).

At each start bw removes the whole dir and builds it again: `config/hooks.json` with the guard entry
(inert unless bw set BW_GUARD_MODE), the user's `GEMINI.md` when it is a regular file, and the empty dirs
agy needs. No MCP config is written, so the lead has no MCP servers. agy writes code into its own dir
(`antigravity-cli/bin`, `antigravity-cli/builtin`, measured 2026-12-05), so nothing a lead writes there
may outlive its session: the rebuild is what keeps it from the next one.
"""
import json
import os

from .guard import install

PARTS = ("homes", "agy-lead")  # under homes/: the only part of bw state a lead may write
VERIFY_KEY = "verify"  # the home of `bw sandbox verify agy` and `bw guard verify agy`
SEED_NAME = "lead-agy"
# Names under a gemini dir that load as code or config, write-denied for the lead (the seats' AGY_CODE,
# plus the hook and MCP files). `config` holds hooks.json and mcp_config.json and is denied whole.
AGY_LEAD_CODE = ["settings.json", "GEMINI.md", "skills", "policies", "config", "plugins",
                 "antigravity-cli/settings.json", "antigravity-cli/GEMINI.md", "antigravity-cli/extensions",
                 "antigravity-cli/updater", "antigravity-cli/knowledge", "antigravity-cli/implicit",
                 "antigravity-cli/annotations"]
# Dirs whose node is write-denied (no rename, no removal): a rename of the parent would get around the
# denies on the names inside it. bw makes them at each start.
AGY_LEAD_NODES = ["antigravity-cli"]
# agy's own state inside a denied name: `config/projects` (its project records; agy cannot start without
# it, checked 2026-12-05). Writable again; bw makes it as a real dir at each start.
AGY_LEAD_STATE = ["config/projects"]
MAX_TEXT = 256 * 1024


def home(state, key):
    return os.path.join(state, *PARTS, key)


def root(state):
    """The dir that holds every agy lead's home: no other lead may read it."""
    return os.path.join(state, *PARTS)


def hooks_text():
    return json.dumps({install.ENTRY: install._entry()}, indent=2) + "\n"


def _user_text(path):
    if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > MAX_TEXT:
        return None
    with open(path, "rb") as f:
        return f.read()


ONBOARDING = "antigravity-cli/cache/onboarding.json"  # agy's first-run screens are done (measured 2026-12-05)
SCHEME_KEYS = ("colorScheme", "lightColorScheme", "darkColorScheme")


def _cli_settings(user_gemini, worktree):
    """antigravity-cli/settings.json for the lead: the worktree trusted (else interactive agy asks first),
    and the user's color scheme keys. No other setting of the user's is copied (permissions, other
    trusted dirs)."""
    out = {}
    raw = _user_text(os.path.join(user_gemini, "antigravity-cli", "settings.json"))
    try:
        user = json.loads(raw) if raw else {}
    except ValueError:
        user = {}
    if isinstance(user, dict):
        out.update({k: user[k] for k in SCHEME_KEYS if isinstance(user.get(k), str)})
    if worktree:
        out["trustedWorkspaces"] = [os.path.realpath(worktree)]
    return json.dumps(out, indent=2) + "\n"


def _onboarding(user_gemini):
    """The user's onboarding record when it is a small JSON object, else None (agy then runs its
    first-run screens, as it would for the user)."""
    raw = _user_text(os.path.join(user_gemini, *ONBOARDING.split("/")))
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    return json.dumps(data, indent=2) + "\n" if isinstance(data, dict) else None


def seed(state, key, user_gemini=None, worktree=None):
    """Remove `<state>/homes/agy-lead/<key>` whole (never through a link) and build it again (0700).
    An interactive agy needs its first-run screens done and the worktree trusted, or it waits on them
    (measured 2026-12-05): bw copies the user's onboarding record and trusts `worktree`."""
    from seats import seed as seedmod  # late: seats imports lead modules
    user_gemini = user_gemini or os.path.expanduser("~/.gemini")
    parent = seedmod.open_dir(state, PARTS)
    try:
        try:
            seedmod.remove_at(parent, key)
        except FileNotFoundError:
            pass
        fd = seedmod.open_dir(state, PARTS + (key,))
    finally:
        os.close(parent)
    try:
        files = {}
        gem = _user_text(os.path.join(user_gemini, "GEMINI.md"))
        if gem is not None:
            files["GEMINI.md"] = gem
        seedmod.write_seeds(state, SEED_NAME, home(state, key), files, home_fd=fd)
        for name in AGY_LEAD_NODES:
            os.close(seedmod._child_dir(fd, name, True))
        cli = seedmod._child_dir(fd, "antigravity-cli", True)
        try:
            seedmod.write_seeds(state, SEED_NAME, os.path.join(home(state, key), "antigravity-cli"),
                                {"settings.json": _cli_settings(user_gemini, worktree)}, home_fd=cli)
            onb = _onboarding(user_gemini)
            if onb is not None:
                cache = seedmod._child_dir(cli, "cache", True)
                try:
                    seedmod.write_seeds(state, SEED_NAME, os.path.join(home(state, key), "antigravity-cli", "cache"),
                                        {"onboarding.json": onb}, home_fd=cache)
                finally:
                    os.close(cache)
        finally:
            os.close(cli)
        cfg = seedmod._child_dir(fd, "config", True)
        try:
            for name in AGY_LEAD_STATE:
                if name.startswith("config/"):
                    os.close(seedmod._child_dir(cfg, name[len("config/"):], True))
            seedmod.write_seeds(state, SEED_NAME, os.path.join(home(state, key), "config"),
                                {"hooks.json": hooks_text()}, home_fd=cfg)
        finally:
            os.close(cfg)
    finally:
        os.close(fd)
