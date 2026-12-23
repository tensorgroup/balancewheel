"""config.py — load and validate ~/.config/balancewheel/config.json.

Resolved config has absolute paths, defaults applied, and every seat filled in
(`enabled`, `roles`, `args`, `effort`, `provider`, `policy`). Errors name the key path.
"""
import json
import math
import os
import re
from pathlib import Path

if __package__:  # `metrics.config`; every other caller has metrics/ on sys.path
    from . import limits as limitsmod
else:
    import limits as limitsmod

RUNTIMES = {"claude-code", "codex", "pi", "agy"}
# Runtimes an older bw supported, by the name the user knows: a config that still names one gets a line that
# says so (_expect_runtime), not a list of the valid names.
REMOVED_RUNTIMES = {"kimi": "Kimi Code"}
ROLES = {"design", "plan", "review", "debug", "decision"}
EFFORT_LEVELS = {
    "codex": {"low", "medium", "high", "xhigh", "max"},  # "ultra" adds auto task delegation; excluded until verified read-only
    "pi": {"off", "minimal", "low", "medium", "high", "xhigh"},
}
SEAT_NAME = re.compile(r"[a-z0-9-]+")  # used with fullmatch: a trailing newline is refused
TOP_KEYS = {"_comment", "schema_version", "seats", "state_dir", "metrics_log", "commands_dir", "bin_dir", "watches"}
TASK_WORKTREE_DISPOSABLE = (
    "node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/",
    ".ruff_cache/", "dist/", "build/", "target/", ".next/", ".DS_Store")
V3_TOP_KEYS = {"guard", "triage", "improve", "inbox", "task_worktrees", "panel", "canvas", "claude_pane", "local",
               "instructions", "model_limits"}
CANVASES = {"terminal", "orca", "ghostty"}
V3_LEAD_KEYS = {"autonomy"}
V3_PROFILE_KEYS = {"protected_branches", "deploy_commands", "lead_share", "model_limits"}
GUARD_KEYS = {"mode", "model", "models", "key_env", "on_judge_failure", "rules_on_native", "reasoning", "reasonings"}
JUDGE_REASONING = {"off", "minimal"}  # minimal: for a judge model that refuses a request with reasoning off
GUARD_MODES = {"shadow", "auto", "acting"}
JUDGE_FAILURES = {"allow", "ask"}
INBOX_DEFAULTS = {"stale_hours": 24}  # `bw inbox` marks an open ask older than this "maybe stale"; 0: never
TRIAGE_KEYS = {"mode", "model", "key_env", "thresholds"}
TRIAGE_MODES = {"off", "shadow", "acting"}
LOCAL_KEYS = {"seats", "logs", "run_max_s", "families"}
LOCAL_SEAT_KEYS = {"name", "model", "match", "metric", "icon", "color", "runtime"}
RUN_MAX_S_DEFAULT = 2700  # a local run with no end row counts as ended after this many seconds
MATCH_MAX = 200  # characters in local.seats[].match: a plain substring of a Bash command
ICON_MAX = 8  # characters in local.seats[].icon
COLOR = re.compile(r"#[0-9a-fA-F]{6}")  # used with fullmatch
FAMILY_WORD = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")  # used with fullmatch
TRIAGE_THRESHOLDS = {"strong_case": 0.6, "only_person_knows": 0.7, "outward_or_irreversible": 0.3, "high_stakes": 0.3}
SCHEMA_VERSIONS = (1, 2, 3)
AUTONOMY = {"native", "guard", "bypass", "manual"}
SUPPORTED_AUTONOMY = {
    "claude-code": {"native", "bypass", "manual"},
    "codex": {"native", "manual", "bypass"},
    "agy": {"guard", "bypass", "manual"},
    "pi": {"guard", "bypass"},
}
# What a lead gets when a schema-3 file does not say.
DEFAULT_AUTONOMY = {"claude-code": "native", "codex": "native", "agy": "guard", "pi": "guard"}
# What a schema-2 lead effectively runs with today (no flags are added to its argv).
LEGACY_AUTONOMY = {"claude-code": "native", "codex": "manual", "agy": "manual", "pi": "bypass"}
# Flags that set a runtime's permission posture; bw owns them under schema 3.
PERMISSION_ARGS = {
    "claude-code": ["--permission-mode", "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions",
                    "--permission-prompts", "--permission-prompt-tool"],
    "codex": ["--approve-for-me", "-a", "--ask-for-approval", "--full-auto",
              "--dangerously-bypass-approvals-and-sandbox", "--sandbox", "-s"],
    "agy": ["--dangerously-skip-permissions", "--sandbox"],
    "pi": [],
}
MODEL_ARGS = ("--model", "-m", "--models")
# A Codex bypass lead runs under bw sandbox with its tools checked (lead/codexcheck.py): its args are an
# allow-list, because a Codex flag or config key can turn a tool back on or pick another config.
CODEX_BYPASS_FLAGS = {"--search", "--no-alt-screen"}
CODEX_BYPASS_VALUE_FLAGS = set()  # not -i/--image: it takes several values and would swallow the prompt
CODEX_BYPASS_CONFIG_KEYS = {"model_reasoning_effort", "model_reasoning_summary", "model_verbosity"}


def codex_bypass_refused(args):
    """The first arg a Codex bypass lead may not hold, else None."""
    i = 0
    while i < len(args):
        a = args[i]
        if a in CODEX_BYPASS_FLAGS:
            i += 1
        elif a in CODEX_BYPASS_VALUE_FLAGS and i + 1 < len(args):
            i += 2
        elif a in ("-c", "--config") and i + 1 < len(args):
            if args[i + 1].split("=", 1)[0].strip() not in CODEX_BYPASS_CONFIG_KEYS:
                return f"{a} {args[i + 1]}"
            i += 2
        else:
            return a
    return None
DEFAULT_PROTECTED_BRANCHES = ["main", "master"]
V2_TOP_KEYS = {"plans", "tools", "leads", "profiles", "projects", "default_profile", "rotation", "updates", "cockpit", "team"}
SEAT_KEYS = {"runtime", "model", "effort", "roles", "args", "provider", "policy", "enabled"}
V2_SEAT_KEYS = {"plan", "fallback", "tier", "title", "deep_effort"}
SEAT_TIERS = frozenset({"default", "reserved"})
RESERVED_SEAT_NAMES = {"verify", "list"}
BILLING = {"plan", "metered"}
QUOTA_SOURCES = {"statusline", "probe", "orca", "cli", "none"}
PROBES = {"agy", "openrouter"}
PROBE_FOR_VENDOR = {"google": "agy", "openrouter": "openrouter"}
ORCA_PROVIDER = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
ORCA_WINDOW = re.compile(r"^(fableWeekly|bucket:[A-Za-z0-9 ._-]+)$")
ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
DEFAULT_KEY_ENV = "OPENROUTER_API_KEY"
DEPTHS = {"standard", "deep", "deep-on-stakes"}
ROUTER_MODES = {"off", "shadow", "acting"}
ROTATION_DEFAULTS = {"return_above_pct": 50, "cap_expiry_hours": 5, "probe_every_min": 15, "cli_fresh_min": 120}
UPDATES_DEFAULTS = {"min_interval_hours": 0}
PANEL_DEFAULTS = {"cap_min": 12, "deep_cap_min": 30, "max_rounds": 2, "max_parallel": 4}
WATCH_DEFAULTS = {
    "bloat_total": 30, "bloat_per_seat": 8, "bloat_min_seats": 3,
    "skim_min_seats": 3, "skim_min_findings": 15,
    "redundant_min_panels": 5, "redundant_window_panels": 10,
}
DEFAULT_PATH = "~/.config/balancewheel/config.json"


class ConfigError(Exception):
    pass


def config_path(path=None):
    return path or os.environ.get("BALANCEWHEEL_CONFIG") or os.path.expanduser(DEFAULT_PATH)


def _abs(p):
    return os.path.abspath(os.path.expanduser(str(p)))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _k(key):
    """A config key or name as it appears in a message: plain when it is printable, repr'd when not,
    so a newline or control character in a key never splits the one-line message."""
    if isinstance(key, str) and key.isprintable():
        return key
    return repr(key)


def _in(value, allowed):
    """`value in allowed` for a value that came from the file: a wrong type is not a member, and is never hashed."""
    return isinstance(value, str) and value in allowed


def _expect(cond, msg):
    if not cond:
        raise ConfigError(msg)


def _refuse_removed(kp, value, delete):
    """Stop on a runtime bw no longer supports, with the key to delete."""
    if _in(value, REMOVED_RUNTIMES):
        raise ConfigError(f"{kp}: bw no longer supports {REMOVED_RUNTIMES[value]} (runtime {value}); "
                          f"delete {delete}")


def _expect_runtime(kp, value, delete):
    _refuse_removed(kp, value, delete)
    _expect(_in(value, RUNTIMES), f"{kp}: must be one of {sorted(RUNTIMES)}")


def _validate_seat(name, seat, version=1):
    kp = f"seats.{_k(name)}"
    _expect(isinstance(name, str) and SEAT_NAME.fullmatch(name), f"{kp}: seat name must match [a-z0-9-]+")
    _expect(name not in RESERVED_SEAT_NAMES, f"{kp}: name is reserved for bw seat {name}")
    _expect(isinstance(seat, dict), f"{kp}: must be an object")
    unknown = sorted(set(seat) - SEAT_KEYS - (V2_SEAT_KEYS if version >= 2 else set()))
    if unknown:  # not via _expect: an f-string would index an empty list eagerly
        raise ConfigError(f"{kp}.{_k(unknown[0])}: unknown key")
    rt = seat.get("runtime")
    _expect_runtime(f"{kp}.runtime", rt, f"{kp}, and its name in each profile and fallback")
    _expect(isinstance(seat.get("model"), str) and seat["model"], f"{kp}.model: required string")
    roles = seat.get("roles", [])
    _expect(isinstance(roles, list) and all(isinstance(r, str) for r in roles), f"{kp}.roles: must be a list of strings")
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise ConfigError(f"{kp}.roles: unknown role; valid: {sorted(ROLES)}")
    for k in ("effort", "deep_effort"):
        if seat.get(k) is None:
            continue
        _expect(_in(rt, EFFORT_LEVELS),
                f"{kp}.{k}: not accepted for runtime {rt} (agy encodes effort in the model id; claude-code has no effort knob)")
        _expect(_in(seat[k], EFFORT_LEVELS[rt]), f"{kp}.{k}: not valid for {rt}; valid: {sorted(EFFORT_LEVELS[rt])}")
    args = seat.get("args", [])
    _expect(isinstance(args, list) and all(isinstance(a, str) for a in args), f"{kp}.args: must be a list of strings")
    provider = seat.get("provider", {})
    _expect(isinstance(provider, dict), f"{kp}.provider: must be an object")
    policy = seat.get("policy", "")
    _expect(isinstance(policy, str), f"{kp}.policy: must be a string")
    enabled = seat.get("enabled", True)
    _expect(isinstance(enabled, bool), f"{kp}.enabled: must be true or false")
    tier = seat.get("tier", "default")
    _expect(_in(tier, SEAT_TIERS), f"{kp}.tier: must be one of {sorted(SEAT_TIERS)}")
    title = seat.get("title")
    _expect(title is None or (isinstance(title, str) and title.strip() and "\n" not in title and "\r" not in title),
            f"{kp}.title: must be a non-empty single-line string")
    return {"runtime": rt, "model": seat["model"], "effort": seat.get("effort"), "deep_effort": seat.get("deep_effort"), "roles": roles, "tier": tier, "title": title,
            "args": args, "provider": provider, "policy": policy, "enabled": enabled,
            "plan": seat.get("plan"), "fallback": seat.get("fallback")}


def _name_ok(kp, name):
    _expect(isinstance(name, str) and SEAT_NAME.fullmatch(name), f"{kp}: name must match [a-z0-9-]+")


def _validate_plans(obj, version):
    plans = obj.get("plans", {})
    _expect(isinstance(plans, dict), "plans: must be an object")
    out = {}
    for name, p in plans.items():
        kp = f"plans.{_k(name)}"
        _name_ok(kp, name)
        _expect(isinstance(p, dict), f"{kp}: must be an object")
        bad = sorted(set(p) - {"vendor", "billing", "quota", "budget_usd_month", "orca_provider", "orca_windows",
                          "probe", "key_env"})
        if bad:
            raise ConfigError(f"{kp}.{_k(bad[0])}: unknown key")
        _expect(isinstance(p.get("vendor", ""), str), f"{kp}.vendor: must be a string")
        _expect(_in(p.get("billing"), BILLING), f"{kp}.billing: must be one of {sorted(BILLING)}")
        quota = p.get("quota", "none")
        _expect(_in(quota, QUOTA_SOURCES), f"{kp}.quota: must be one of {sorted(QUOTA_SOURCES)}")
        _expect(quota != "cli" or version >= 3, f'{kp}.quota: "cli" needs schema_version 3')
        if "budget_usd_month" in p:
            _expect(p["billing"] == "metered", f"{kp}.budget_usd_month: only on metered plans")
            b = p["budget_usd_month"]
            _expect(isinstance(b, (int, float)) and not isinstance(b, bool) and math.isfinite(b) and b >= 0,
                    f"{kp}.budget_usd_month: must be a finite non-negative number")
        provider = p.get("orca_provider")
        if "orca_provider" in p:
            _expect(isinstance(provider, str) and ORCA_PROVIDER.fullmatch(provider),
                    f"{kp}.orca_provider: must match [A-Za-z][A-Za-z0-9]*")
            _expect(quota != "none", f"{kp}.orca_provider: not allowed with quota \"none\"")
        _expect(quota != "orca" or provider, f"{kp}.orca_provider: required when quota is \"orca\"")
        windows = p.get("orca_windows", {})
        if "orca_windows" in p:
            _expect(isinstance(windows, dict), f"{kp}.orca_windows: must be an object")
            _expect(not windows or provider, f"{kp}.orca_windows: requires orca_provider")
            for wid, names in windows.items():
                _expect(isinstance(wid, str) and ORCA_WINDOW.fullmatch(wid),
                        f"{kp}.orca_windows.{_k(wid)}: id must be fableWeekly or bucket:<name>")
                _expect(isinstance(names, list) and all(isinstance(n, str) for n in names),
                        f"{kp}.orca_windows.{_k(wid)}: must be a list of lead or seat names")
        probe = p.get("probe")
        if "probe" in p:
            _expect(_in(probe, PROBES), f"{kp}.probe: must be one of {sorted(PROBES)}")
        elif quota == "probe":
            probe = PROBE_FOR_VENDOR.get(p.get("vendor", ""))  # None: reported unknown at probe time
        if "key_env" in p:
            _expect(isinstance(p["key_env"], str) and ENV_NAME.fullmatch(p["key_env"]),
                    f"{kp}.key_env: must match [A-Z_][A-Z0-9_]*")
            _expect(probe == "openrouter", f"{kp}.key_env: only with probe \"openrouter\"")
        out[name] = {"vendor": p.get("vendor", ""), "billing": p["billing"], "quota": quota,
                     "budget_usd_month": p.get("budget_usd_month"), "orca_provider": provider,
                     "orca_windows": {k: list(v) for k, v in windows.items()}, "probe": probe,
                     "key_env": p.get("key_env", DEFAULT_KEY_ENV)}
    return out


TOOL_KEYS = {"update", "version", "app", "self_updating", "runtime", "timeout_s"}
DEFAULT_TOOL_TIMEOUT_S = 600


def _argv(kp, v):
    _expect(isinstance(v, list) and v and all(isinstance(a, str) and a for a in v),
            f"{kp}: must be a non-empty argv list of strings")


def _validate_tools(obj, warnings):
    """Known keys are checked; an unknown key is dropped with a warning (a later bw may know it)."""
    tools = obj.get("tools", {})
    _expect(isinstance(tools, dict), "tools: must be an object")
    out = {}
    for name, t in tools.items():
        kp = f"tools.{_k(name)}"
        _expect(isinstance(t, dict), f"{kp}: must be an object")
        for k in sorted(set(t) - TOOL_KEYS):
            warnings.append(f"{kp}.{_k(k)}: unknown key (ignored)")
        for k in ("update", "version"):
            if k in t:
                _argv(f"{kp}.{k}", t[k])
        if "app" in t:
            _expect(isinstance(t["app"], str) and t["app"].strip(), f"{kp}.app: must be a non-empty path string")
        if "self_updating" in t:
            _expect(isinstance(t["self_updating"], bool), f"{kp}.self_updating: must be true or false")
        if "runtime" in t:
            _expect_runtime(f"{kp}.runtime", t["runtime"], kp)
        timeout = t.get("timeout_s", DEFAULT_TOOL_TIMEOUT_S)
        _expect(_is_int(timeout) and timeout >= 1, f"{kp}.timeout_s: must be an integer of at least 1")
        tool = {k: v for k, v in t.items() if k in TOOL_KEYS}
        tool["timeout_s"] = timeout
        out[name] = tool
    return out


COCKPIT_KEYS = {"port"}
DEFAULT_COCKPIT_PORT = 8765  # lead/sandbox.py denies the same default in every sandbox


def _validate_cockpit(obj, warnings):
    """`port` is checked; an unknown key is dropped with a warning, as under tools.*."""
    given = obj.get("cockpit", {})
    _expect(isinstance(given, dict), "cockpit: must be an object")
    for k in sorted(set(given) - COCKPIT_KEYS):
        warnings.append(f"cockpit.{_k(k)}: unknown key (ignored)")
    port = given.get("port", DEFAULT_COCKPIT_PORT)
    _expect(_is_int(port) and 1024 <= port <= 65535, "cockpit.port: must be an integer from 1024 to 65535")
    return {"port": port}


def _has_permission_arg(runtime, args):
    for a in args:
        for flag in PERMISSION_ARGS[runtime]:
            if a == flag or a.startswith(flag + "="):
                return a
    return None


def _validate_leads(obj, plans, version=2):
    leads = obj.get("leads", {})
    _expect(isinstance(leads, dict), "leads: must be an object")
    out = {}
    for name, ld in leads.items():
        kp = f"leads.{_k(name)}"
        _name_ok(kp, name)
        _expect(isinstance(ld, dict), f"{kp}: must be an object")
        bad = sorted(set(ld) - {"runtime", "model", "plan", "args"} - (V3_LEAD_KEYS if version >= 3 else set()))
        if bad:
            raise ConfigError(f"{kp}.{_k(bad[0])}: unknown key" + (" (needs schema_version 3)" if bad[0] in V3_LEAD_KEYS else ""))
        _expect_runtime(f"{kp}.runtime", ld.get("runtime"), f"{kp}, and its name in each profile")
        _expect(isinstance(ld.get("model"), str) and ld["model"], f"{kp}.model: required string")
        _expect(_in(ld.get("plan"), plans), f"{kp}.plan: must name a plan")
        args = ld.get("args", [])
        _expect(isinstance(args, list) and all(isinstance(a, str) for a in args), f"{kp}.args: must be a list of strings")
        rt = ld["runtime"]
        if version >= 3:
            if "autonomy" in ld:
                autonomy, source = ld["autonomy"], "config"
                _expect(_in(autonomy, AUTONOMY), f"{kp}.autonomy: must be one of {sorted(AUTONOMY)}")
                _expect(_in(autonomy, SUPPORTED_AUTONOMY[rt]),
                        f"{kp}.autonomy: {autonomy} is not supported for {rt}; valid: {sorted(SUPPORTED_AUTONOMY[rt])}")
            else:
                autonomy, source = DEFAULT_AUTONOMY[rt], "default"
            owned = _has_permission_arg(rt, args)
            _expect(owned is None, f"{kp}.args: an argument sets the permission posture, which autonomy owns under schema 3; remove it")
            if rt == "codex" and autonomy == "bypass":
                bad = codex_bypass_refused(args)
                _expect(bad is None, f"{kp}.args: {bad} is not allowed for a Codex bypass lead")
            if rt == "agy" and autonomy in ("guard", "bypass"):  # agy's hidden flags move its dirs (lead/agyhome.py)
                _expect(not args, f"{kp}.args: a contained agy lead takes no args; agy's flags can move the dirs "
                                  "bw protects (--gemini_dir, --app_data_dir)")
            if autonomy == "guard":  # the self-judge check reads `model`; an args model would win at launch
                for a in args:
                    _expect(not (a in MODEL_ARGS or a.startswith(tuple(f + "=" for f in MODEL_ARGS))),
                            f"{kp}.args: {a} sets the model, which leads.{_k(name)}.model sets for a guarded lead")
        else:
            autonomy = "custom" if _has_permission_arg(rt, args) else LEGACY_AUTONOMY[rt]
            source = "legacy"
        out[name] = {"runtime": rt, "model": ld["model"], "plan": ld["plan"], "args": args,
                     "autonomy": autonomy, "autonomy_source": source}
    return out


def _string_list(kp, value):
    _expect(isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value),
            f"{kp}: must be a list of non-empty strings")
    return list(value)


def _validate_profiles(obj, leads, seats, version=2):
    profiles = obj.get("profiles", {})
    _expect(isinstance(profiles, dict), "profiles: must be an object")
    out = {}
    for name, pr in profiles.items():
        kp = f"profiles.{_k(name)}"
        _name_ok(kp, name)
        _expect(isinstance(pr, dict), f"{kp}: must be an object")
        bad = sorted(set(pr) - {"lead_order", "checkpoints", "depth", "router"} - (V3_PROFILE_KEYS if version >= 3 else set()))
        if bad:
            raise ConfigError(f"{kp}.{_k(bad[0])}: unknown key" + (" (needs schema_version 3)" if bad[0] in V3_PROFILE_KEYS else ""))
        order = pr.get("lead_order", [])
        _expect(isinstance(order, list), f"{kp}.lead_order: must be a list")
        for ld in order:
            _expect(_in(ld, leads), f"{kp}.lead_order: unknown lead")
        share = pr.get("lead_share", [])
        _expect(isinstance(share, list), f"{kp}.lead_share: must be a list")
        for ld in share:
            _expect(_in(ld, order), f"{kp}.lead_share: a lead is not in this profile's lead_order")
            _expect(share.count(ld) == 1, f"{kp}.lead_share: a lead is listed twice")
            _expect(order.count(ld) == 1, f"{kp}.lead_order: a lead in lead_share is listed twice")
        _expect(len(share) != 1, f"{kp}.lead_share: needs two or more leads")
        cps_in = pr.get("checkpoints", {})
        _expect(isinstance(cps_in, dict), f"{kp}.checkpoints: must be an object")
        cps = {}
        for cp, spec in cps_in.items():
            ckp = f"{kp}.checkpoints.{_k(cp)}"
            _expect(cp in ROLES, f"{ckp}: unknown checkpoint; valid: {sorted(ROLES)}")
            _expect(isinstance(spec, dict), f"{ckp}: must be an object")
            bad = sorted(set(spec) - {"seats", "required", "min_seats"})
            if bad:
                raise ConfigError(f"{ckp}.{_k(bad[0])}: unknown key")
            cs = spec.get("seats", [])
            _expect(isinstance(cs, list) and cs, f"{ckp}.seats: required non-empty list")
            for s in cs:
                _expect(_in(s, seats), f"{ckp}.seats: unknown seat")
            req = spec.get("required", [])
            _expect(isinstance(req, list), f"{ckp}.required: must be a list")
            for s in req:
                _expect(s in cs, f"{ckp}.required: a seat is not in this checkpoint's seats")
            mn = spec.get("min_seats", min(2, len(cs)))
            _expect(_is_int(mn) and 1 <= mn <= len(cs), f"{ckp}.min_seats: must be between 1 and {len(cs)}")
            cps[cp] = {"seats": cs, "required": req, "min_seats": mn}
        depth = pr.get("depth", "standard")
        _expect(_in(depth, DEPTHS), f"{kp}.depth: must be one of {sorted(DEPTHS)}")
        router = pr.get("router", "off")
        _expect(_in(router, ROUTER_MODES), f"{kp}.router: must be one of {sorted(ROUTER_MODES)}")
        protected = _string_list(f"{kp}.protected_branches", pr.get("protected_branches", DEFAULT_PROTECTED_BRANCHES))
        deploy = _string_list(f"{kp}.deploy_commands", pr.get("deploy_commands", []))
        limits = _validate_limits(f"{kp}.model_limits", pr["model_limits"], ("hosts", "makers", "deny", "vendor_cli")) if "model_limits" in pr else None
        out[name] = {"model_limits": limits, "lead_order": order, "lead_share": share, "checkpoints": cps, "depth": depth, "router": router,
                     "protected_branches": protected, "deploy_commands": deploy}
    return out


def _validate_limits(kp, given, keys):
    """The keys the user gave, checked."""
    _expect(isinstance(given, dict), f"{kp}: must be an object")
    bad = sorted(set(given) - set(keys))
    if bad:
        why = (" (a profile can only make a limit stricter; put allow in the top-level model_limits)"
               if bad[0] == "allow" else "")
        raise ConfigError(f"{kp}.{_k(bad[0])}: unknown key{why}")
    for k in ("hosts", "makers"):
        if k in given:
            _expect(_in(given[k], limitsmod.STRICT), f"{kp}.{k}: must be one of {sorted(limitsmod.STRICT)}")
    _expect(isinstance(given.get("vendor_cli", False), bool), f"{kp}.vendor_cli: must be true or false")
    for k in ("allow", "deny"):
        for m in _string_list(f"{kp}.{k}", given[k]) if k in given else ():
            _expect(not m.lower().startswith("openrouter/") or m.count("/") == 1,
                    f"{kp}.{k}: write a model id without the leading openrouter/")
            _expect(k == "deny" or "*" not in m, f"{kp}.allow: names exact model ids, with no *")
    return dict(given)


def _check_limits(user, profiles, seats, leads, guard, triage, warnings):
    """Refuse each model the limits forbid: every enabled seat, lead, judge, and triage model against the
    user's limits, and those a profile can run against that profile's. With no `model_limits` anywhere, a
    lead gets a warning instead: a bw update alone must not stop a working lead."""
    cfg = {"model_limits": user, "profiles": profiles}

    def judged(names, every=False):
        if every:  # `bw guard eval` can run each of them, with no guarded lead
            rows = [("guard.model", guard["model"])] + [(f"guard.models.{_k(rt)}", m) for rt, m in guard["models"].items()]
            yield from ((key, "openrouter", m, []) for key, m in rows if m)
            return
        for rt in {leads[n]["runtime"] for n in names if leads[n]["autonomy"] == "guard"}:
            key = f"guard.models.{_k(rt)}" if guard["models"].get(rt) else "guard.model"
            yield key, "openrouter", guard["models"].get(rt) or guard["model"], []

    def check(where, limits, seat_names, lead_names, triaged, hard):
        rows = [(f"seats.{_k(n)}", seats[n]["runtime"], seats[n]["model"], seats[n]["args"], True) for n in seat_names]
        rows += [(f"leads.{_k(n)}", leads[n]["runtime"], leads[n]["model"], leads[n]["args"], hard) for n in lead_names]
        rows += [(*row, True) for row in judged(lead_names, every=not where)]
        if triaged:
            rows.append(("triage.model", "openrouter", triage["model"], [], True))
        for key, runtime, model, args, stops in rows:
            found = limitsmod.check(limits, runtime, model, args)
            if found is None and limitsmod.unrouted(limits, runtime, model):
                found, stops = ("model", limitsmod.unrouted(limits, runtime, model)), hard
            if found is None:
                continue
            line = (f"{key}.{found[0]}" if key.startswith(("seats.", "leads.")) else key) + f": {found[1]}"
            if stops:
                raise ConfigError(where + line)
            warnings.append(where + line)

    for name, p in profiles.items():
        for k in ("hosts", "makers"):
            given = (p.get("model_limits") or {}).get(k)
            _expect(given is None or limitsmod.STRICT[given] >= limitsmod.STRICT[user[k]],
                    f"profiles.{_k(name)}.model_limits.{k}: {given} is looser than model_limits.{k} ({user[k]}); "
                    "a profile can only be stricter")
        _expect((p.get("model_limits") or {}).get("vendor_cli", True) or not user["vendor_cli"],
                f"profiles.{_k(name)}.model_limits.vendor_cli: false is looser than model_limits.vendor_cli (true); "
                "a profile can only be stricter")
    check("", limitsmod.for_profile(cfg), [n for n, s in seats.items() if s["enabled"]], list(leads),
          any(m != "off" for m in triage["mode"].values()), user["explicit"])
    for name, p in profiles.items():
        if p.get("model_limits"):
            check(f"profile {_k(name)}: ", limitsmod.for_profile(cfg, name), limitsmod.reach(p, seats), p["lead_order"],
                  triage["mode"][name] != "off", True)


def same_model(lead_runtime, lead_model, judge):
    """The judge is the guarded lead's own model. A pi lead names an OpenRouter model as
    `openrouter/<id>[:thinking]`, so one `openrouter/` prefix comes off the lead's side only: the judge is
    an OpenRouter id already, and `openrouter/auto` is one."""
    lead = lead_model.strip().lower()
    if lead_runtime == "pi" and lead.startswith("openrouter/"):
        lead = lead[len("openrouter/"):]
    return limitsmod.bare_model(lead) == limitsmod.bare_model(judge)


def _validate_guard(obj, profiles, leads, version):
    given = obj.get("guard", {})
    _expect(isinstance(given, dict), "guard: must be an object")
    bad = sorted(set(given) - GUARD_KEYS)
    if bad:
        raise ConfigError(f"guard.{_k(bad[0])}: unknown key")
    # Schema 3 defaults to auto: the gate decides. Schema 2 keeps shadow. An explicit "shadow" is a pin.
    mode = {p: "auto" if version >= 3 else "shadow" for p in profiles}
    m_in = given.get("mode", {})
    _expect(isinstance(m_in, dict), "guard.mode: must be an object")
    for prof, m in m_in.items():
        kp = f"guard.mode.{_k(prof)}"
        _expect(_in(prof, profiles), f"{kp}: unknown profile")
        _expect(_in(m, GUARD_MODES), f"{kp}: must be one of {sorted(GUARD_MODES)}")
        mode[prof] = m
    model = given.get("model")
    if model is not None:
        _expect(isinstance(model, str) and model.strip(), "guard.model: must be a non-empty string")
    models = given.get("models", {})
    _expect(version >= 3 or "models" not in given, "guard.models: needs schema_version 3")
    _expect(isinstance(models, dict), "guard.models: must be an object (runtime -> model id)")
    for rt, m in models.items():
        _refuse_removed(f"guard.models.{_k(rt)}", rt, f"guard.models.{_k(rt)}")
        judged = sorted(r for r, modes in SUPPORTED_AUTONOMY.items() if "guard" in modes)
        _expect(_in(rt, judged), f"guard.models.{_k(rt)}: not a runtime the guard judges; valid: {judged}")
        _expect(isinstance(m, str) and m.strip(), f"guard.models.{_k(rt)}: must be a non-empty string")
    for name, ld in leads.items():
        judge = models.get(ld["runtime"]) or model
        where = f"guard.models.{_k(ld['runtime'])}" if ld["runtime"] in models else "guard.model"
        _expect(not (ld["autonomy"] == "guard" and judge and same_model(ld["runtime"], ld["model"], judge)),
                f"{where}: must differ from the lead's own model (lead {_k(name)})")
    key_env = given.get("key_env", "OPENROUTER_API_KEY")
    _expect(isinstance(key_env, str) and key_env.strip(), "guard.key_env: must be a non-empty string")
    # Deprecated and inert: every judge failure records and applies the rules' own decision. It is still
    # validated, so an older file loads. It is in neither the policy digest nor the eval key.
    failure = given.get("on_judge_failure", "allow")
    _expect(_in(failure, JUDGE_FAILURES), f"guard.on_judge_failure: must be one of {sorted(JUDGE_FAILURES)}")
    reasoning = given.get("reasoning", "off")
    _expect(version >= 3 or "reasoning" not in given, "guard.reasoning: needs schema_version 3")
    _expect(_in(reasoning, JUDGE_REASONING), f"guard.reasoning: must be one of {sorted(JUDGE_REASONING)}")
    reasonings = given.get("reasonings", {})
    _expect(version >= 3 or "reasonings" not in given, "guard.reasonings: needs schema_version 3")
    _expect(isinstance(reasonings, dict), f"guard.reasonings: must be an object (runtime -> {sorted(JUDGE_REASONING)})")
    for rt, r in reasonings.items():
        judged = sorted(x for x, modes in SUPPORTED_AUTONOMY.items() if "guard" in modes)
        _expect(_in(rt, judged), f"guard.reasonings.{_k(rt)}: not a runtime the guard judges; valid: {judged}")
        _expect(_in(r, JUDGE_REASONING), f"guard.reasonings.{_k(rt)}: must be one of {sorted(JUDGE_REASONING)}")
    rules = given.get("rules_on_native", False)
    _expect(isinstance(rules, bool), "guard.rules_on_native: must be true or false")
    _expect(not rules, "guard.rules_on_native: not built yet")
    return {"mode": mode, "model": model, "models": dict(models), "key_env": key_env, "on_judge_failure": failure,
            "rules_on_native": False, "reasoning": reasoning, "reasonings": dict(reasonings)}


def _validate_triage(obj, profiles):
    given = obj.get("triage", {})
    _expect(isinstance(given, dict), "triage: must be an object")
    bad = sorted(set(given) - TRIAGE_KEYS)
    if bad:
        raise ConfigError(f"triage.{_k(bad[0])}: unknown key")
    mode = {p: "off" for p in profiles}
    m_in = given.get("mode", {})
    _expect(isinstance(m_in, dict), "triage.mode: must be an object")
    for prof, m in m_in.items():
        kp = f"triage.mode.{_k(prof)}"
        _expect(_in(prof, profiles), f"{kp}: unknown profile")
        _expect(_in(m, TRIAGE_MODES), f"{kp}: must be one of {sorted(TRIAGE_MODES)}")
        mode[prof] = m
    model = given.get("model")
    if model is not None:
        _expect(isinstance(model, str) and model.strip(), "triage.model: must be a non-empty string")
    _expect(model is not None or all(m == "off" for m in mode.values()),
            "triage.model: required unless every profile's mode is off")
    key_env = given.get("key_env", "OPENROUTER_API_KEY")
    _expect(isinstance(key_env, str) and key_env.strip(), "triage.key_env: must be a non-empty string")
    thresholds = dict(TRIAGE_THRESHOLDS)
    t_in = given.get("thresholds", {})
    _expect(isinstance(t_in, dict), "triage.thresholds: must be an object")
    for k, v in t_in.items():
        _expect(k in TRIAGE_THRESHOLDS, f"triage.thresholds.{_k(k)}: unknown key; valid: {sorted(TRIAGE_THRESHOLDS)}")
        _expect(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1,
                f"triage.thresholds.{_k(k)}: must be a number from 0 to 1")
        thresholds[k] = v
    return {"mode": mode, "model": model, "key_env": key_env, "thresholds": thresholds}


def _validate_improve(obj):
    given = obj.get("improve", {})
    _expect(isinstance(given, dict), "improve: must be an object")
    bad = sorted(set(given) - {"panel_logs"})
    if bad:
        raise ConfigError(f"improve.{_k(bad[0])}: unknown key")
    logs = given.get("panel_logs", [])
    _expect(isinstance(logs, list) and all(isinstance(p, str) and p.strip() for p in logs),
            "improve.panel_logs: must be a list of paths")
    return {"panel_logs": [_abs(p) for p in logs]}


def _validate_task_worktrees(obj):
    given = obj.get("task_worktrees", {})
    _expect(isinstance(given, dict), "task_worktrees: must be an object")
    bad = sorted(set(given) - {"disposable"})
    if bad:
        raise ConfigError(f"task_worktrees.{_k(bad[0])}: unknown key")
    disposable = (_string_list("task_worktrees.disposable", given["disposable"])
                  if "disposable" in given else list(TASK_WORKTREE_DISPOSABLE))
    return {"disposable": disposable}


def _home_or_abs(p):
    """A path that does not depend on the directory bw runs in."""
    return p.startswith("/") or p.startswith("~/")


def _validate_instructions(obj):
    """`instructions`: the user's source file and each runtime's target (`bw setup instructions`). Paths stay
    as written ("~" is expanded when they are used); a target of false turns that runtime off."""
    given = obj.get("instructions", {})
    _expect(isinstance(given, dict), "instructions: must be an object")
    bad = sorted(set(given) - {"source", "targets"})
    if bad:
        raise ConfigError(f"instructions.{_k(bad[0])}: unknown key")
    out = {}
    if "source" in given:
        _expect(_single_line(given["source"]) and _home_or_abs(given["source"]),
                "instructions.source: must be a one-line path that starts with / or ~/")
        out["source"] = given["source"]
    if "targets" in given:
        t = given["targets"]
        _expect(isinstance(t, dict), "instructions.targets: must be an object")
        for rt, v in t.items():
            _expect_runtime(f"instructions.targets.{_k(rt)}", rt, f"instructions.targets.{_k(rt)}")
            _expect(v is False or (_single_line(v) and _home_or_abs(v)),
                    f"instructions.targets.{_k(rt)}: must be false or a one-line path that starts with / or ~/")
        out["targets"] = dict(t)
    return out


def _single_line(v):
    return isinstance(v, str) and bool(v.strip()) and "\n" not in v and "\r" not in v


def _validate_local(obj, seats):
    """The `local` section: seats and logs bw reads but does not run. Absent optional seat keys are None."""
    given = obj.get("local", {})
    _expect(isinstance(given, dict), "local: must be an object")
    bad = sorted(set(given) - LOCAL_KEYS)
    if bad:
        raise ConfigError(f"local.{_k(bad[0])}: unknown key")
    seats_in = given.get("seats", [])
    _expect(isinstance(seats_in, list), "local.seats: must be a list")
    out, names = [], set()
    for i, s in enumerate(seats_in):
        kp = f"local.seats[{i}]"
        _expect(isinstance(s, dict), f"{kp}: must be an object")
        bad = sorted(set(s) - LOCAL_SEAT_KEYS)
        if bad:
            raise ConfigError(f"{kp}.{_k(bad[0])}: unknown key")
        name = s.get("name")
        _expect(isinstance(name, str) and SEAT_NAME.fullmatch(name), f"{kp}.name: must match [a-z0-9-]+")
        _expect(name not in seats, f"{kp}.name: {name!r} is a bw seat")
        _expect(name not in names, f"{kp}.name: {name!r} is used twice")
        names.add(name)
        match = s.get("match")
        _expect(_single_line(match) and len(match) <= MATCH_MAX,
                f"{kp}.match: must be a non-empty single-line string of at most {MATCH_MAX} characters")
        for k in ("model", "metric"):
            if s.get(k) is not None:
                _expect(_single_line(s[k]), f"{kp}.{k}: must be a non-empty single-line string")
        icon = s.get("icon")
        if icon is not None:
            _expect(_single_line(icon) and len(icon) <= ICON_MAX, f"{kp}.icon: must be at most {ICON_MAX} characters")
        color = s.get("color")
        if color is not None:
            _expect(isinstance(color, str) and COLOR.fullmatch(color), f"{kp}.color: must be #rrggbb")
        runtime = s.get("runtime")
        if runtime is not None:
            _expect_runtime(f"{kp}.runtime", runtime, f"{kp}.runtime")
        out.append({"name": name, "model": s.get("model"), "match": match, "metric": s.get("metric") or name,
                    "icon": icon, "color": color, "runtime": runtime})
    logs = given.get("logs", [])
    _expect(isinstance(logs, list) and all(isinstance(p, str) and p.strip() for p in logs),
            "local.logs: must be a list of paths")
    run_max_s = given.get("run_max_s", RUN_MAX_S_DEFAULT)
    _expect(_is_int(run_max_s) and run_max_s >= 1, "local.run_max_s: must be an integer of at least 1")
    families = given.get("families", {})
    _expect(isinstance(families, dict), "local.families: must be an object")
    for word, color in families.items():
        _expect(isinstance(word, str) and FAMILY_WORD.fullmatch(word),
                f"local.families: each key must match {FAMILY_WORD.pattern}")
        _expect(isinstance(color, str) and COLOR.fullmatch(color), f"local.families.{word}: must be #rrggbb")
    return {"seats": out, "logs": [_abs(p) for p in logs], "run_max_s": run_max_s, "families": dict(families)}


def extra_logs(config, exclude=None):
    """Every log bw reads besides the main one: `local.logs`, then `improve.panel_logs`.
    One entry per real path (the first spelling is kept); a log with the same real path as `exclude` is left out.
    `config` may be partial (only `improve`, for example)."""
    seen = {os.path.realpath(exclude)} if exclude else set()
    out = []
    for p in (config.get("local") or {}).get("logs", []) + (config.get("improve") or {}).get("panel_logs", []):
        real = os.path.realpath(p)
        if real not in seen:
            seen.add(real)
            out.append(p)
    return out


def _validate_inbox(obj):
    """inbox: stale_hours (an int, INBOX_DEFAULTS) and close_on_exit (a bool, default true: a lead that ends
    with exit status 0 closes the asks its run published)."""
    given = obj.get("inbox", {})
    _expect(isinstance(given, dict), "inbox: must be an object")
    for k in given:
        _expect(k == "close_on_exit" or k in INBOX_DEFAULTS,
                f"inbox.{_k(k)}: unknown key; valid: {sorted(list(INBOX_DEFAULTS) + ['close_on_exit'])}")
    close = given.get("close_on_exit", True)
    _expect(isinstance(close, bool), "inbox.close_on_exit: must be true or false")
    inbox = _validate_defaults({"inbox": {k: v for k, v in given.items() if k != "close_on_exit"}}, "inbox",
                               INBOX_DEFAULTS)
    inbox["close_on_exit"] = close
    return inbox


def _validate_defaults(obj, key, defaults, minimum=0):
    vals = dict(defaults)
    given = obj.get(key, {})
    _expect(isinstance(given, dict), f"{key}: must be an object")
    for k, v in given.items():
        _expect(k in defaults, f"{key}.{_k(k)}: unknown key; valid: {sorted(defaults)}")
        _expect(_is_int(v) and v >= minimum,
                f"{key}.{_k(k)}: must be an integer of at least {minimum}" if minimum else f"{key}.{_k(k)}: must be a non-negative integer")
        vals[k] = v
    return vals


def _resolve_canvas(obj, plans, tools, version):
    """The canvas the lead opens in. A schema-3 file with no key keeps Orca only when it uses Orca today."""
    if "canvas" in obj:
        canvas = obj["canvas"]
        _expect(isinstance(canvas, str) and canvas in CANVASES, f"canvas: must be one of {sorted(CANVASES)}")
        return canvas
    if version < 3:
        return "orca"
    uses = "orca" in tools or any(p.get("orca_provider") for p in plans.values())
    return "orca" if uses else "terminal"


MAX_INT_DIGITS = 4300  # Python's own limit on int() from text (3.10.7+, 3.9.14+); an older 3.9 has none


def json_int(digits):
    """`parse_int` for every json.loads of a user's file: the same limit on every Python, as a ValueError
    (not a JSONDecodeError) that each caller turns into its own one-line error. An older Python also never
    spends quadratic time on a huge literal."""
    if len(digits.lstrip("-")) > MAX_INT_DIGITS:
        raise ValueError(f"an integer with more than {MAX_INT_DIGITS} digits")
    return int(digits)


def _no_dupes(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ConfigError(f"duplicate key {_k(key)}")
        out[key] = value
    return out


# A frozen snapshot: {FROZEN_KEY: 1, "config": <a config load_config returned>}. `bw seat verify` writes
# one into each attack run dir and points the attack's child at it, so the child runs on exactly the
# config the parent loaded (an edit-then-restore of the real file never reaches it).
FROZEN_KEY = "bw_frozen_config"


def freeze_config(config, path):
    """Write `config` (as load_config returned it) to `path` as a frozen snapshot, mode 0600."""
    body = {FROZEN_KEY: 1, "config": {k: v for k, v in config.items() if k != "path"}}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(body, f, indent=1)


def load_config(path=None):
    p = config_path(path)
    try:
        raw = Path(p).read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"{p}: {e.strerror or e}") from e
    except UnicodeDecodeError as e:
        raise ConfigError(f"{p}: not UTF-8 text (byte {e.start})") from e
    try:
        obj = json.loads(raw, object_pairs_hook=_no_dupes, parse_int=json_int)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p}: invalid JSON at line {e.lineno} column {e.colno}: {e.msg}") from e
    except RecursionError as e:
        raise ConfigError(f"{p}: JSON nested too deep") from e
    except ValueError as e:  # json_int
        raise ConfigError(f"{p}: {e}") from e
    try:
        return _from_obj(obj, p)
    except RecursionError as e:
        raise ConfigError(f"{p}: config nested too deep") from e


def _from_obj(obj, p):
    _expect(isinstance(obj, dict), "top level must be an object")
    if FROZEN_KEY in obj:  # a snapshot of an already loaded config (freeze_config): used as it is
        frozen = obj.get("config")
        _expect(obj[FROZEN_KEY] == 1 and isinstance(frozen, dict) and isinstance(frozen.get("seats"), dict),
                f"{FROZEN_KEY}: not a frozen config snapshot")
        return {**frozen, "path": p}
    version = obj.get("schema_version", 1)
    _expect(_is_int(version) and version in SCHEMA_VERSIONS,
            f"schema_version: unsupported value (this version reads 1, 2 and 3)")
    unknown = sorted(set(obj) - TOP_KEYS - (V2_TOP_KEYS if version >= 2 else set()) - (V3_TOP_KEYS if version >= 3 else set()))
    if unknown:
        raise ConfigError(f"{_k(unknown[0])}: unknown key" + (" (needs schema_version 3)" if unknown[0] in V3_TOP_KEYS
                          else " (needs schema_version 2)" if unknown[0] in V2_TOP_KEYS else ""))
    seats_in = obj.get("seats")
    _expect(isinstance(seats_in, dict) and seats_in, "seats: required non-empty object")
    seats = {name: _validate_seat(name, s, version) for name, s in seats_in.items()}
    plans = _validate_plans(obj, version)
    for name, s in seats.items():
        if s["plan"] is not None:
            _expect(_in(s["plan"], plans), f"seats.{_k(name)}.plan: must name a plan")
        if s["fallback"] is not None:
            _expect(_in(s["fallback"], seats) and s["fallback"] != name, f"seats.{_k(name)}.fallback: must name another seat")
    warnings = []
    tools = _validate_tools(obj, warnings)
    for pname, plan in plans.items():
        if plan["quota"] == "cli":
            warnings.append(f'plans.{pname}.quota: "cli" has no feeding CLI yet (reads unknown until one does)')
    canvas = _resolve_canvas(obj, plans, tools, version)
    leads = _validate_leads(obj, plans, version)
    for pname, plan in plans.items():
        for wid, names in plan["orca_windows"].items():
            for n in names:
                _expect(_in(n, leads) or _in(n, seats),
                        f"plans.{pname}.orca_windows.{_k(wid)}: an entry is neither a lead nor a seat")
    profiles = _validate_profiles(obj, leads, seats, version)
    if not profiles:
        profiles = {"default": {"lead_order": [], "checkpoints": {}, "depth": "standard", "router": "off",
                                "protected_branches": list(DEFAULT_PROTECTED_BRANCHES), "deploy_commands": []}}
    default_profile = obj.get("default_profile", "default" if "default" in profiles else sorted(profiles)[0])
    _expect(_in(default_profile, profiles), f"default_profile: unknown profile")
    projects = obj.get("projects", {})
    _expect(isinstance(projects, dict), "projects: must be an object")
    for path_key, prof in projects.items():
        _expect(_in(prof, profiles), f"projects.{_k(path_key)}: unknown profile")
    guard = _validate_guard(obj, profiles, leads, version)
    triage = _validate_triage(obj, profiles)
    given_limits = _validate_limits("model_limits", obj.get("model_limits", {}), limitsmod.DEFAULT)
    model_limits = {**{k: list(v) if isinstance(v, list) else v for k, v in limitsmod.DEFAULT.items()}, **given_limits,
                    "explicit": "model_limits" in obj}
    _check_limits(model_limits, profiles, seats, leads, guard, triage, warnings)
    improve = _validate_improve(obj)
    task_worktrees = _validate_task_worktrees(obj)
    instructions = _validate_instructions(obj)
    inbox = _validate_inbox(obj)
    local = _validate_local(obj, seats)
    claude_pane = obj.get("claude_pane", True)
    _expect(isinstance(claude_pane, bool), "claude_pane: must be true or false")
    given_rotation = obj.get("rotation")
    _expect(version >= 3 or not isinstance(given_rotation, dict) or "cli_fresh_min" not in given_rotation,
            "rotation.cli_fresh_min: needs schema_version 3")
    rotation = _validate_defaults(obj, "rotation", ROTATION_DEFAULTS)
    _expect(rotation["cli_fresh_min"] >= 1, "rotation.cli_fresh_min: must be at least 1")
    given_updates = obj.get("updates", {})
    self_update = True  # bw start updates bw's own install clone (lead/selfupdate.py); false turns that off
    if isinstance(given_updates, dict) and "self_update" in given_updates:
        _expect(isinstance(given_updates["self_update"], bool), "updates.self_update: must be true or false")
        self_update = given_updates["self_update"]
        given_updates = {k: v for k, v in given_updates.items() if k != "self_update"}
    updates = _validate_defaults({"updates": given_updates}, "updates", UPDATES_DEFAULTS)
    updates["self_update"] = self_update
    panel = _validate_defaults(obj, "panel", PANEL_DEFAULTS, minimum=1)
    cockpit = _validate_cockpit(obj, warnings)
    for k in ("state_dir", "metrics_log", "commands_dir", "bin_dir"):
        if k in obj:
            _expect(isinstance(obj[k], str) and obj[k].strip(), f"{k}: must be a non-empty string path")
    state_dir = _abs(obj.get("state_dir", "~/.local/state/balancewheel"))
    metrics_log = _abs(obj["metrics_log"]) if obj.get("metrics_log") else os.path.join(state_dir, "metrics.jsonl")
    watches = dict(WATCH_DEFAULTS)
    w_in = obj.get("watches", {})
    _expect(isinstance(w_in, dict), "watches: must be an object")
    for k, v in w_in.items():
        _expect(k in WATCH_DEFAULTS, f"watches.{_k(k)}: unknown key; valid: {sorted(WATCH_DEFAULTS)}")
        _expect(_is_int(v) and v >= 0, f"watches.{_k(k)}: must be a non-negative integer")
        watches[k] = v
    _expect(watches["redundant_min_panels"] >= 1, "watches.redundant_min_panels: must be at least 1")
    return {
        "schema_version": version,
        "canvas": canvas,
        "plans": plans,
        "tools": tools,
        "leads": leads,
        "profiles": profiles,
        "projects": {_abs(k): v for k, v in projects.items()},
        "default_profile": default_profile,
        "rotation": rotation,
        "updates": updates,
        "panel": panel,
        "cockpit": cockpit,
        "guard": guard,
        "model_limits": model_limits,
        "triage": triage,
        "improve": improve,
        "task_worktrees": task_worktrees,
        "instructions": instructions,
        "inbox": inbox,
        "local": local,
        "claude_pane": claude_pane,
        "path": p,
        "seats": seats,
        "state_dir": state_dir,
        "metrics_log": metrics_log,
        "commands_dir": _abs(obj.get("commands_dir", "~/.claude/commands")),
        "bin_dir": _abs(obj.get("bin_dir", "~/.local/bin")),
        "watches": watches,
        "warnings": warnings,
    }


if __name__ == "__main__":
    import sys
    try:
        print(json.dumps(load_config(sys.argv[1] if len(sys.argv) > 1 else None), indent=2))
    except ConfigError as e:
        sys.exit(f"config error: {e}")
