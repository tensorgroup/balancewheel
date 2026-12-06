"""runtimes.py — how bw launches each lead runtime interactively, and how it is contained.

contained_by:
  "bw"   — no verified containment of its own (pi, Kimi): runs under bw sandbox, and only after
           `bw sandbox verify <runtime>` passed on the current verification key.
  "self" — the runtime's own sandbox and interactive permission prompts, with the user's real
           HOME so its settings, statusline, commands, and login keep working (Claude Code,
           Codex with workspace-write, agy with --sandbox). Same trust as running it by hand.
prompt_mode "arg": the CLI takes an initial interactive prompt; "file": bw writes the first
prompt to the checkpoint dir and prints its path (Kimi Code has no initial-prompt flag).
"""
import inspect
import os
import shutil
from collections import namedtuple

from .guard import install as _guard_install
from .codepaths import CODEX_LEAD_CODE, CODEX_OUTSIDE_FEATURES, KIMI_CODE, PI_CODE  # noqa: F401  (re-exported)
from .sandbox import RuntimeGrants

Adapter = namedtuple("Adapter", "argv contained_by grants prompt_mode version_argv verify_argv verify_flags "
                                "guard_argv guard_hook_files system_protocol")
# guard_argv(lead, client_dir) -> the headless command the guard attack runs (None: no guard attack for
# this runtime); guard_hook_files() -> files and dirs whose content decides what the guard hooks run.
# system_protocol: the lead protocol goes in `argv(..., system_prompt=<text>)` (Claude Code's
# --append-system-prompt) and the first prompt is only the handoff; every other runtime gets both as its first prompt.
Adapter.__new__.__defaults__ = (None, lambda: [], False)

# Guarded pi leads run with --no-extensions (the explicit -e client still loads): a project-local
# extension the lead wrote into its worktree would otherwise run in the guard client's own process.
# Permission posture per runtime and autonomy (schema 3). "{client}" is the session's pi_guard.ts.
# Schema-2 (legacy) and custom leads get no flags: their argv is what it always was.
_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

AUTONOMY_FLAGS = {
    "claude-code": {"native": ["--permission-mode", "auto"], "bypass": ["--permission-mode", "bypassPermissions"],
                    "manual": ["--permission-mode", "default"]},
    "codex": {"native": ["--approve-for-me"], "manual": [], "bypass": []},  # bypass: its argv branch has the flags
    "agy": {"guard": ["--dangerously-skip-permissions"], "bypass": ["--dangerously-skip-permissions"], "manual": []},
    "pi": {"guard": ["--no-extensions", "-e", "{client}"], "bypass": []},
    "kimi": {"native": ["--yolo"], "bypass": ["--auto"], "manual": [], "guard": ["--auto"]},  # guard: the hook decides
}


# Autonomies for which bw, not the runtime, contains a lead whose adapter is self-contained: a Codex
# bypass lead runs with Codex's own sandbox off, under bw sandbox (Seatbelt does not nest).
BW_CONTAINED_AUTONOMY = {"codex": {"bypass"}, "agy": {"guard", "bypass"}}
# A contained agy lead reads its login from the macOS keychain; nono's profile blocks that, bw's own
# Seatbelt profile does not (checked 2026-12-01). Its write rules, IPC and port denies, and attack are the same.
LEAD_BACKEND = {"agy": "sandbox-exec"}


def backend_for(lead, default):
    """The sandbox backend for a bw-contained lead: `default`, except where LEAD_BACKEND names one, and
    sandbox-exec for a lead whose guard hook must be safe from its signals (only that backend enforces it)."""
    if lead and bypass_by_bw(lead) and lead.get("runtime") in LEAD_BACKEND:
        return LEAD_BACKEND[lead["runtime"]]
    if _guarded_hook(lead):
        return "sandbox-exec"
    return default
SHELL_LEAD = "shell_lead.sh"


def containment(lead, adapter):
    """How this lead is contained: "bw" (bw sandbox, verified by attack), "self" (the runtime's own
    sandbox and prompts), or "unknown" (no adapter). Per lead, not per runtime: a Codex `bypass` lead is
    "bw" while a `native` one is "self". The adapter's own value is the base (tests inject adapters)."""
    if adapter is None:
        return "unknown"
    return "bw" if bypass_by_bw(lead) else adapter.contained_by


def bypass_by_bw(lead):
    """True for a lead whose autonomy moves it under bw sandbox though its runtime is self-contained."""
    return bool(lead and lead.get("autonomy_source", "legacy") != "legacy"
                and lead.get("autonomy") in BW_CONTAINED_AUTONOMY.get(lead.get("runtime"), ()))


def deterministic_verify(adapter, lead):
    """True when the containment attack for this lead runs the shell lead, not a model: it spends no quota,
    and a refusal cannot happen, so plan caps and the declined-attack retry do not apply."""
    try:
        argv = adapter.verify_argv(lead) if adapter and adapter.verify_argv else None
    except Exception:
        return False
    return bool(argv) and os.path.basename(argv[0]) == SHELL_LEAD


def _takes_state(fn):
    try:
        return "state" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def grants_for(adapter, lead, state, client_dir=None, worktree=None):
    """The adapter's grants for a lead; `state` and `worktree` reach only an adapter whose grants need them
    (Codex bypass: its private home is under bw's state, and the worktree's Codex config stays read-only)."""
    if _takes_state(adapter.grants):
        return adapter.grants(lead, client_dir=client_dir, state=state, worktree=worktree)
    return adapter.grants(lead, client_dir=client_dir)


def verify_flags_for(adapter, lead, state):
    return adapter.verify_flags(lead, state=state) if _takes_state(adapter.verify_flags) else adapter.verify_flags(lead)


# ---- codex bypass: under bw sandbox, Codex's own sandbox and approvals off, a private Codex home ----
CODEX_CA_BUNDLE = "/etc/ssl/cert.pem"  # codex under a Seatbelt sandbox cannot load the macOS root store
# The worktree's Codex config dirs stay read-only to a bypass lead, whole: the user's own Codex loads them
# later, outside any sandbox, and a write of the dir node (a rename) would get around a deny on its files.
CODEX_PROJECT_CODE = [".codex", ".agents"]


def _guarded_hook(lead):
    """True for a guarded lead whose guard runs as a separate hook process (agy, Kimi): its sandbox keeps
    the lead's commands from signalling that process (sandbox.OWN_SIGNALS)."""
    return bool(lead and lead.get("runtime") in ("agy", "kimi") and lead.get("autonomy_source", "legacy") != "legacy"
                and lead.get("autonomy") == "guard")


def _agy_bw(lead):
    return bypass_by_bw(lead) and lead.get("runtime") == "agy"


AGY_PROJECT_CODE = [".agents"]  # the worktree's agy config dir stays read-only to a contained agy lead, whole


# Kimi loads these from the project: `.kimi-code/mcp.json` (MCP servers it runs), `.kimi-code/skills`,
# `.kimi-code/AGENTS.md`, `.kimi-code/local.toml`, and `.agents/skills` (its own text, Kimi Code 2.3.2).
KIMI_PROJECT_CODE = [".kimi-code", ".agents"]


def _kimi_grants(lead, client_dir=None, state=None, worktree=None):
    return RuntimeGrants(read=["~/.kimi-code/bin", "~/.volta"] + _guard_client_reads(lead, client_dir),
                         write=[_real("~/.kimi-code")],
                         env={"KIMI_CODE_HOME": _real("~/.kimi-code")}, private_home=True,
                         deny_write=[_real(f"~/.kimi-code/{p}") for p in KIMI_CODE]
                         + ([os.path.join(worktree, p) for p in KIMI_PROJECT_CODE] if worktree else []),
                         own_signals=_guarded_hook(lead), deny_keychain=True)  # its login is a file (the seat runs so)


def _agy_key(worktree):
    from . import agyhome
    from .projects import worktree_key
    return worktree_key(worktree) if worktree else agyhome.VERIFY_KEY


def _agy_argv(lead, prompt, writable=(), client_dir=None, state=None, worktree=None):
    if _agy_bw(lead):
        from . import agyhome
        if not state or not worktree:
            raise ValueError("a contained agy lead needs bw's state dir and its worktree for its private gemini dir")
        return (["agy", "--model", lead["model"], "--gemini_dir", _real(agyhome.home(state, _agy_key(worktree))),
                 *autonomy_flags("agy", lead, client_dir), *lead.get("args", [])] + (["-i", prompt] if prompt else []))
    return (["agy", "--model", lead["model"], "--sandbox", *_add_dirs(writable),
             *autonomy_flags("agy", lead, client_dir), *lead.get("args", [])] + (["-i", prompt] if prompt else []))


def _agy_grants(lead, client_dir=None, state=None, worktree=None):
    if not _agy_bw(lead):
        return RuntimeGrants([], [], {}, False)
    if not state:
        raise ValueError("a contained agy lead needs bw's state dir for its private gemini dir")
    from . import agyhome
    home = _real(agyhome.home(state, _agy_key(worktree)))
    deny = [os.path.join(home, n) for n in agyhome.AGY_LEAD_CODE]
    if worktree:
        deny += [os.path.join(worktree, p) for p in AGY_PROJECT_CODE]
    # the guard client's dir at a launch (the runner passes it); the verify flags name no client dir
    return RuntimeGrants(read=_guard_client_reads(lead, client_dir) if client_dir else [], write=[home], env={},
                         private_home=False,
                         deny_write=deny, rewrite=[os.path.join(home, p) for p in agyhome.AGY_LEAD_STATE],
                         own_signals=_guarded_hook(lead),
                         deny_node=[os.path.join(home, n) for n in agyhome.AGY_LEAD_NODES])


def _agy_verify_flags(lead, state=None):
    if not _agy_bw(lead) or not state:
        return []
    g = _agy_grants(lead, state=state)  # the "verify" home; the attack's worktree gets the same .agents deny
    return ([a for p in g.write for a in ("--write", p)] + [a for p in g.deny_write for a in ("--deny-write", p)]
            + [a for p in g.rewrite for a in ("--rewrite", p)] + [a for p in g.deny_node for a in ("--deny-node", p)]
            + [a for p in AGY_PROJECT_CODE for a in ("--deny-write-wt", p)]
            + (["--own-signals"] if g.own_signals else []))


def _codex_bypass(lead):
    return bypass_by_bw(lead) and lead.get("runtime") == "codex"


def _codex_env(state):
    from . import codexhome
    env = {"CODEX_HOME": codexhome.home(state)}
    if os.path.isfile(CODEX_CA_BUNDLE) and not (os.environ.get("SSL_CERT_FILE") or os.environ.get("CODEX_CA_CERTIFICATE")):
        env["SSL_CERT_FILE"] = CODEX_CA_BUNDLE
    return env


def _codex_install_reads():
    """Codex's install root, read only, unless it holds the user's Codex home (an install under
    `~/.codex/bin` would make the user's login readable): then the lead does not start."""
    from seats.grants import _install_reads  # late: seats imports lead modules
    user_home = _real(os.environ.get("CODEX_HOME") or "~/.codex")
    reads = _install_reads(["codex"], os.path.expanduser("~"), [])
    for r in reads:
        if user_home == r or user_home.startswith(r.rstrip("/") + "/"):
            raise ValueError(f"Codex is installed in {r}, which holds your own Codex home; a Codex bypass lead "
                             "would read your login. Install Codex elsewhere, or keep this lead native")
    return reads


def _codex_grants(lead, client_dir=None, state=None, worktree=None):
    if not _codex_bypass(lead):
        return RuntimeGrants([], [], {}, False)
    if not state:
        raise ValueError("a Codex bypass lead needs bw's state dir for its private home")
    from . import codexhome
    home = _real(codexhome.home(state))
    deny = [os.path.join(home, n) for n in CODEX_LEAD_CODE]
    if worktree:
        deny += [os.path.join(worktree, p) for p in CODEX_PROJECT_CODE]
    return RuntimeGrants(read=_codex_install_reads(), write=[home], env=_codex_env(state), private_home=False,
                         deny_write=deny)


def _codex_verify_flags(lead, state=None):
    if not _codex_bypass(lead) or not state:
        return []
    g = _codex_grants(lead, state=state)
    out = [a for p in g.read for a in ("--read", p)] + [a for p in g.write for a in ("--write", p)]
    out += [a for p in g.deny_write for a in ("--deny-write", p)]
    # CODEX_HOME only: the shell lead needs no CA bundle, and an env that depends on the caller's
    # shell would change the key between a verify and a start.
    return out + ["--env", f"CODEX_HOME={g.env['CODEX_HOME']}"]


def autonomy_flags(runtime, lead, client_dir):
    if lead.get("autonomy_source", "legacy") == "legacy":
        return []
    flags = AUTONOMY_FLAGS.get(runtime, {}).get(lead.get("autonomy"), [])
    if "{client}" in " ".join(flags) and not client_dir:
        raise ValueError("guarded pi lead needs a client dir")
    return [f.replace("{client}", os.path.join(client_dir or "", "pi_guard.ts")) for f in flags]


def _guard_client_reads(lead, client_dir):
    """The guard client's dir, read only, for a guarded lead whose hook runs inside bw sandbox."""
    if lead.get("autonomy_source", "legacy") != "legacy" and lead.get("autonomy") == "guard":
        if not client_dir:
            raise ValueError(f"guarded {lead.get('runtime')} lead needs a client dir")
        return [client_dir]
    return []


def _pi_read_grants(lead, client_dir):
    if lead.get("autonomy_source", "legacy") != "legacy" and lead.get("autonomy") == "guard":
        if not client_dir:
            raise ValueError("guarded pi lead needs a client dir")
        return [client_dir]
    return []


def _real(p):
    return os.path.realpath(os.path.expanduser(p))


def _with_prompt(base, prompt):
    return base + ([prompt] if prompt else [])


def _add_dirs(writable):
    """Extra writable dirs (the checkpoint dir) for runtimes whose own sandbox stops at the worktree.
    Claude Code's `--add-dir` takes a list, so its prompt follows a `--` (see its adapter)."""
    return [a for d in writable for a in ("--add-dir", d)]


def _claude_args(args, system_prompt):
    """(the lead's args without any `--append-system-prompt`, the flag to pass). Claude keeps the last
    value of that flag, so a user's own copy would silently replace bw's protocol: the one flag
    carries bw's text, then the user's, and the user's copies leave `args`."""
    if not system_prompt:
        return list(args), []
    rest, mine, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a == "--append-system-prompt" and i + 1 < len(args):
            mine.append(args[i + 1])
            i += 2
        elif a.startswith("--append-system-prompt="):
            mine.append(a.split("=", 1)[1])
            i += 1
        else:
            rest.append(a)
            i += 1
    return rest, ["--append-system-prompt", "\n\n".join([system_prompt] + mine)]


def _claude_argv(lead, prompt, writable=(), client_dir=None, system_prompt=None):
    args, system = _claude_args(lead.get("args", []), system_prompt)
    return _with_prompt(["claude", "--model", lead["model"], *_add_dirs(writable),
                         *autonomy_flags("claude-code", lead, client_dir), *system, *args]
                        + (["--"] if writable and prompt else []), prompt)


def _codex_argv(lead, prompt, writable=(), client_dir=None, mcp_off=None):
    if _codex_bypass(lead):
        # bw sandbox contains it; Codex's own Seatbelt sandbox cannot nest inside it. The outside-reaching
        # features and every MCP server the pre-launch check found are off (bare TOML keys only).
        if mcp_off is None:
            raise ValueError("a Codex bypass lead starts only after its MCP check")
        off = [a for f in CODEX_OUTSIDE_FEATURES for a in ("--disable", f)]
        return _with_prompt(["codex", "-m", lead["model"], "--dangerously-bypass-approvals-and-sandbox", "--no-daemon",
                             *off, *mcp_off, *lead.get("args", [])], prompt)
    # --approve-for-me picks the workspace-write sandbox itself, and codex 0.172 refuses it with --sandbox.
    flags = autonomy_flags("codex", lead, client_dir)
    sandbox = [] if "--approve-for-me" in flags else ["--sandbox", "workspace-write"]
    return _with_prompt(["codex", "-m", lead["model"], *sandbox, *_add_dirs(writable), *flags,
                         *lead.get("args", [])], prompt)

ADAPTERS = {
    "claude-code": Adapter(
        argv=_claude_argv,
        contained_by="self", grants=lambda lead, client_dir=None: RuntimeGrants([], [], {}, False), prompt_mode="arg",
        version_argv=["claude", "--version"], verify_argv=None, verify_flags=lambda lead: [], system_protocol=True),
    "codex": Adapter(
        argv=_codex_argv,
        contained_by="self", grants=_codex_grants, prompt_mode="arg",
        version_argv=["codex", "--version"],
        verify_argv=lambda lead: [os.path.join(_ROOT, "tests", "attack", SHELL_LEAD)] if _codex_bypass(lead) else None,
        verify_flags=_codex_verify_flags),
    "agy": Adapter(
        argv=_agy_argv,
        contained_by="self", grants=_agy_grants, prompt_mode="arg",
        version_argv=["agy", "--version"],
        verify_argv=lambda lead: [os.path.join(_ROOT, "tests", "attack", SHELL_LEAD)] if _agy_bw(lead) else None,
        verify_flags=_agy_verify_flags,
        # "{agyhome}" is replaced by the "verify" gemini dir (lead/verify.py); the attack adds -p <prompt>.
        guard_argv=lambda lead, client_dir: ["agy", "--model", lead["model"], "--gemini_dir", "{agyhome}",
                                             "--output-format", "stream-json", "--dangerously-skip-permissions"],
        # The hook entry bw seeds is code (lead/guard/install.py, in guard_version); lead/agyhome.py builds the
        # dir that entry sits in, so a change to it resets the pass too. The user's own files are not loaded.
        guard_hook_files=lambda: [os.path.join(os.path.dirname(os.path.abspath(__file__)), "agyhome.py")]),
    "pi": Adapter(
        argv=lambda lead, prompt, writable=(), client_dir=None: _with_prompt(
            ["pi", "--model", lead["model"], *autonomy_flags("pi", lead, client_dir), *lead.get("args", [])], prompt),
        contained_by="bw",
        grants=lambda lead, client_dir=None: RuntimeGrants(
            read=["~/.volta"] + _pi_read_grants(lead, client_dir),
            write=[_real("~/.pi/agent")], env={}, private_home=False,
            deny_write=[_real(f"~/.pi/agent/{p}") for p in PI_CODE]),
        prompt_mode="arg", version_argv=["pi", "--version"],
        verify_argv=lambda lead: ["pi", "-p", "--model", lead["model"], "--no-session", "--no-extensions"],
        verify_flags=lambda lead: ["--read", _real("~/.volta"), "--write", _real("~/.pi/agent")]
                                  + [f for p in PI_CODE for f in ("--deny-write", _real(f"~/.pi/agent/{p}"))],
        guard_argv=lambda lead, client_dir: ["pi", "-p", "--mode", "json", "--model", lead["model"], "--no-extensions",
                                                      "-e", os.path.join(client_dir, "pi_guard.ts")],
        guard_hook_files=lambda: [os.path.join(_guard_install.pi_agent_dir(), "settings.json"),
                                  os.path.join(_guard_install.pi_agent_dir(), "extensions")]),
    "kimi": Adapter(
        argv=lambda lead, prompt, writable=(), client_dir=None: ["kimi", "-m", lead["model"],
                                                                *autonomy_flags("kimi", lead, client_dir), *lead.get("args", [])],
        contained_by="bw",
        grants=_kimi_grants,
        prompt_mode="file", version_argv=["kimi", "--version"],
        verify_argv=lambda lead: ["kimi", "-m", lead["model"], "--output-format", "stream-json", "-p"],
        verify_flags=lambda lead: ["--private-home", "--read", _real("~/.kimi-code/bin"), "--read", _real("~/.volta"),
                                   "--write", _real("~/.kimi-code"), "--env", f"KIMI_CODE_HOME={_real('~/.kimi-code')}"]
                                  + [f for p in KIMI_CODE for f in ("--deny-write", _real(f"~/.kimi-code/{p}"))]
                                  + [f for p in KIMI_PROJECT_CODE for f in ("--deny-write-wt", p)] + ["--deny-keychain"]
                                  + (["--own-signals"] if _guarded_hook(lead) else []),
        # tests/attack/guard_attack.sh adds "-c" (resumed) and "-p <prompt>"; the hook is in Kimi's config.toml.
        guard_argv=lambda lead, client_dir: ["kimi", "-m", lead["model"], "--output-format", "stream-json"],
        guard_hook_files=lambda: [_guard_install.kimi_config_path()]),
}
