"""limits.py — which models bw may use, and which hosts may run them.

An open model has a maker (the company that made it) and a host (the company that runs it). OpenRouter
sends one model id to many hosts. `routing` turns the host limit into OpenRouter's own `only` list, which
OpenRouter enforces; it is a closed list, so a host that is not in metrics/model_origins.json gets no
prompt. `refusal` checks a model id against the maker limit and the deny list.

Limits here are dicts with `hosts`, `makers`, `allow`, `deny`, and `vendor_cli` (metrics/config.py validates them).
Python 3.9+ standard library only.
"""
import functools
import json
import os
import re

DEFAULT = {"hosts": "not-china", "makers": "any", "allow": [], "deny": [], "vendor_cli": False}
STRICT = {"any": 0, "not-china": 1, "us": 2}  # a higher number is stricter
LISTS = {"not-china": ("us", "other"), "us": ("us",)}  # the lists of the table that each limit accepts
TABLE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "model_origins.json")
# With `vendor_cli`, a model of one of these makers runs in its maker's own CLI only.
VENDOR_CLI = {"anthropic": "claude-code", "google": "agy", "openai": "codex"}
# Names with no maker prefix that a CLI can still take for one of those vendors' models.
VENDOR_NAMES = ((re.compile(r"claude|^(opus|sonnet|haiku|fable)"), "anthropic"), (re.compile(r"gemini|gemma"), "google"),
                (re.compile(r"gpt-|^codex|^o\d"), "openai"))
ROUTER = re.compile(r"^openrouter/|@preset/|router[^/]*$|/switchyard")  # an id that picks a model itself
NO_HOST = "no host allowed by model_limits"
# Vendor CLIs name their own models with no maker prefix. Any other bare id has no known maker.
CLAUDE_NAMES = {"default", "best", "opus", "sonnet", "haiku", "fable", "opusplan"}
BARE = {"codex": (("gpt-", "openai"), ("codex-", "openai")), "claude-code": (("claude-", "anthropic"),),
        "agy": (("claude-", "anthropic"), ("gemini-", "google"), ("gpt-", "openai"))}
# Args that pick another model, provider, or settings file than the config names.
ARGS = {"pi": ("--model", "-m", "--models", "--provider", "--agent-dir"),
        "codex": ("--model", "-m", "--profile", "-p", "--oss", "--local-provider"),
        "claude-code": ("--model", "--fallback-model", "--settings"),
        "agy": ("--model", "-model", "-m", "--gemini_dir", "-gemini_dir")}
CODEX_KEYS_KEPT = {"model_reasoning_effort", "model_reasoning_summary", "model_verbosity"}


@functools.lru_cache(maxsize=None)
def origins():
    with open(TABLE, encoding="utf-8") as f:
        return json.load(f)


def bare_model(m):
    """A model id without a `:variant` suffix on its last part (pi's thinking level, OpenRouter's `:free`)."""
    head, _, last = m.strip().lower().rpartition("/")
    return (head + "/" if head else "") + last.split(":", 1)[0]


def canonical(runtime, model):
    """The one form that limits compare: lower case, no variant, no pi provider prefix. The runtime of a
    judge or triage model, which is an OpenRouter id already, is "openrouter"."""
    m = bare_model(model)
    if runtime == "pi" and m.startswith("openrouter/"):
        m = m[len("openrouter/"):]
    return re.sub(r"\[[^\]]*\]$", "", m)  # Claude Code's context suffix: opus[1m]


def maker(runtime, model):
    """The maker's id prefix, or None when bw cannot tell."""
    m = canonical(runtime, model).lstrip("~")  # `~vendor/x-latest` is OpenRouter's moving alias of one maker
    if "/" in m:
        return m.split("/", 1)[0]
    if runtime == "claude-code" and m in CLAUDE_NAMES:
        return "anthropic"
    return next((who for prefix, who in BARE.get(runtime, ()) if m.startswith(prefix)), None)


def _denied(pattern, names):
    rx = ".*".join(re.escape(p) for p in pattern.lower().split("*"))
    return any(re.fullmatch(rx, n) for n in names)


def _vendor_named(m):
    """The vendor that the last part of an id names, for an id whose maker bw does not know."""
    return next((v for rx, v in VENDOR_NAMES if rx.search(m.rsplit("/", 1)[-1])), None)


def refusal(limits, runtime, model):
    """Why the limits refuse this model (one line that names the key and the fix), or None."""
    m, who = canonical(runtime, model), maker(runtime, model)
    raw = model.strip().lower()  # with its variant, so `*:free` and `vendor/m:free` match
    if runtime == "pi" and raw.startswith("openrouter/"):
        raw = raw[len("openrouter/"):]
    names = [n for x in (m, raw) for n in [x, x.lstrip("~")] + ([f"{who}/{x}"] if who and "/" not in x else [])]
    for pattern in limits["deny"]:
        if _denied(pattern, names):
            return f"model_limits.deny refuses {m} ({pattern}); choose another model"
    limited = limits["makers"] != "any"
    own = limits.get("vendor_cli")
    if (limited or own or limits["deny"]) and ROUTER.search(m):
        return (f"{m} is a router that picks a model itself, so model_limits cannot check it; "
                "name one model")
    if runtime == "pi" and (limited or own or limits["hosts"] != "any") and not model.strip().lower().startswith("openrouter/"):
        return (f"model_limits holds on OpenRouter only for pi; {m} must start with openrouter/, or set hosts "
                "and makers to any and vendor_cli to false (needs schema_version 3)")
    known = any(who in table for table in origins()["makers"].values())
    if own and not known:
        who = _vendor_named(m) or who
    if own and runtime in ("pi", "openrouter") and not known and who not in VENDOR_CLI \
            and not ("/" in m and m in {canonical("openrouter", a) for a in limits["allow"]}):
        return (f"model_limits.vendor_cli needs the full id of a maker that bw knows (pi completes a partial name, and an "
                f"unknown id can be a router): <maker>/<model>, not {m}; or add the full id to model_limits.allow")
    home = VENDOR_CLI.get(who) if own else None
    if home and runtime != home:
        where = "bw calls a judge or triage model on OpenRouter" if runtime == "openrouter" else f"this one runs in {runtime}"
        return (f"model_limits.vendor_cli lets {m} run in {home} only, and {where}; "
                f"{'choose a model of another maker' if runtime == 'openrouter' else f'use runtime {home}'}")
    if not limited or m in {canonical("openrouter", a) for a in limits["allow"]}:
        return None
    table, want = origins()["makers"], limits["makers"]
    if any(who in table[k] for k in LISTS[want]):
        return None
    if who in table["cn"]:
        why = f"{who} is based in China"
    elif who in table["other"]:
        why = f"{who} is not based in the US"
    else:
        return (f"model_limits.makers is {want}, and bw does not know who made {m} "
                f"({who or 'no maker in the id'}); choose another model, or add {m} to model_limits.allow")
    return f"model_limits.makers is {want}, and {why}; choose a model other than {m}"


def unrouted(limits, runtime, model):
    """Why pi sends no host list with this model, or None. pi 1.10.0 calls OpenRouter's Claude models on its
    `anthropic-messages` API, and it sends openRouterRouting on `openai-completions` only."""
    m = canonical(runtime, model or "").lstrip("~")
    if runtime != "pi" or limits["hosts"] == "any" or not (
            m.startswith("anthropic/") or "/" not in m and _vendor_named(m) == "anthropic"):  # pi completes a bare name
        return None
    return (f"pi sends OpenRouter no host list for {canonical(runtime, model)}, so model_limits.hosts does not hold for it; "
            "use the claude-code runtime for a Claude model, or set model_limits.hosts to any")


def routing(limits):
    """OpenRouter's provider preference for the host limit, or None for no limit."""
    if limits["hosts"] == "any":
        return None
    hosts = origins()["hosts"]
    return {"only": sorted(h for k in LISTS[limits["hosts"]] for h in hosts[k])}


def provider(cfg):
    """The `provider` object of a request bw sends itself. A config that lost its `routing` key on the
    way gets the default limit, not an open route."""
    route = cfg["routing"] if "routing" in cfg else routing(DEFAULT)
    return {"zdr": True, **(route or {})}


def failure(e, cfg):
    """The name of a failed request: the exception's type, never its text, because that can hold the key.
    OpenRouter answers 404 when `only` leaves no host for the model."""
    if getattr(e, "code", None) == 404 and "only" in provider(cfg):
        return NO_HOST
    return type(e).__name__


def merge(user, profile):
    """The user's limits made stricter by a profile's."""
    p = profile or {}
    out = {k: max(user[k], p.get(k, user[k]), key=STRICT.get) for k in ("hosts", "makers")}
    out["vendor_cli"] = bool(user.get("vendor_cli") or p.get("vendor_cli"))
    return {**out, "allow": list(user["allow"]), "deny": user["deny"] + [d for d in p.get("deny", []) if d not in user["deny"]]}


def _user(config):
    given = (config or {}).get("model_limits") or DEFAULT
    return {k: given.get(k, DEFAULT[k]) for k in DEFAULT}


def for_profile(config, profile=None):
    prof = ((config or {}).get("profiles") or {}).get(profile) or {}
    return merge(_user(config), prof.get("model_limits"))


def explicit(config, profile=None):
    """True when the user set a limit, for all profiles or for this one. False: only the default holds."""
    prof = ((config or {}).get("profiles") or {}).get(profile) or {}
    return bool(((config or {}).get("model_limits") or {}).get("explicit") or prof.get("model_limits"))


def strictest(config):
    """The user's limits made stricter by every profile's: what a seat home, which all projects share, gets."""
    out = _user(config)
    for p in ((config or {}).get("profiles") or {}).values():
        out = merge(out, p.get("model_limits"))
    return out


def refused_arg(runtime, args):
    """The first arg that sets a model, a provider, or a settings file, else None."""
    flags = ARGS.get(runtime, ())
    for i, a in enumerate(args):
        for f in flags:
            short = len(f) == 2
            if a == f or a.startswith(f if short else f + "="):
                return a
        if runtime != "codex":
            continue
        if a in ("-c", "--config"):
            pair, shown = (args[i + 1] if i + 1 < len(args) else ""), " ".join(args[i:i + 2])
        elif a.startswith("--config="):
            pair, shown = a[len("--config="):], a
        elif a.startswith("-c"):
            pair, shown = a[2:].lstrip("="), a
        else:
            continue
        key = pair.split("=", 1)[0].replace('"', "").replace("'", "").strip()
        if key not in CODEX_KEYS_KEPT and (key.startswith(("model", "profile")) or "provider" in key or "base_url" in key):
            return shown
    return None


def check(limits, runtime, model, args=()):
    """(the config field, one line) when these limits refuse a seat or a lead, else None."""
    why = refusal(limits, runtime, model) if model else None
    if why:
        return "model", why
    if not _active(limits):
        return None
    arg = refused_arg(runtime, args)
    if arg is None:
        return None
    return "args", (f"{arg} can pick a model or provider that model_limits did not check; remove it, or set "
                    "model_limits.hosts and model_limits.makers to any, vendor_cli to false, and deny to [] (needs schema_version 3)")


def pi_models(limits):
    """The models.json that holds the host limit in a pi agent dir, or None for no limit."""
    route = routing(limits)
    return route and {"providers": {"openrouter": {"compat": {"openRouterRouting": route}}}}


def _active(limits):
    return bool(limits["hosts"] != "any" or limits["makers"] != "any" or limits["deny"] or limits.get("vendor_cli"))


def shown(config):
    """The active limit in one line, for `bw seat list` and `bw start`; None when nothing is limited."""
    lim = strictest(config)
    if not _active(lim):
        return None
    own = ", vendor models in their own CLI only" if lim["vendor_cli"] else ""
    deny = f", deny {', '.join(lim['deny'])}" if lim["deny"] else ""
    return f"model limits: hosts {lim['hosts']}, makers {lim['makers']}{own}{deny}" + (
        "" if explicit(config) else " (bw's default; set model_limits to change it)")


def reach(profile, seats):
    """The enabled seats a profile can run: its checkpoints' seats, the reserved seats, and every
    fallback of those."""
    def on(n):
        return n in seats and seats[n].get("enabled", True)
    todo = [n for cp in (profile.get("checkpoints") or {}).values() for n in cp["seats"]]
    todo += [n for n, s in seats.items() if s.get("tier") == "reserved"]
    seen = set()
    while todo:
        n = todo.pop()
        if n and n not in seen and on(n):
            seen.add(n)
            todo.append(seats[n].get("fallback"))
    return [n for n in seats if n in seen]
