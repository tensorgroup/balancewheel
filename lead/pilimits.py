"""pilimits.py — does the user's own pi config hold the host limit of `model_limits`?

A pi lead reads its models and its OpenRouter routing from `models.json` in pi's agent dir. That dir is
the user's, so bw writes nothing there: it reads the file before each launch and each attack, and names what
is weaker than the limit. With `model_limits` set in the config, that stops the lead. With bw's default only,
it is one warning, so a bw update does not stop a lead that works.
"""
import json
import os

from metrics import limits

from .guard import guard_for
from .paths import write_json_atomic

FILE = "models.json"
PASTE = "pi-models.json"  # in the state dir: the JSON the user copies


def agent_dir(env=None):
    return (os.environ if env is None else env).get("PI_CODING_AGENT_DIR") or os.path.expanduser("~/.pi/agent")


def _obj(x):
    return x if isinstance(x, dict) else {}


def _strict(route, allowed):
    """True when this `openRouterRouting` sends to allowed hosts only. A slug may name one endpoint of a
    host (`host/variant`)."""
    only = _obj(route).get("only")
    return bool(isinstance(only, list) and only
                and all(isinstance(h, str) and h.lower().split("/", 1)[0] in allowed for h in only))


def weak(limit, folder):
    """What in this agent dir is weaker than the host limit: a short phrase, or None."""
    route = limits.routing(limit)
    if route is None:
        return None
    try:
        with open(os.path.join(folder, FILE), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return "there is no such file"
    except (OSError, ValueError):
        return "bw cannot read it as plain JSON"
    provider = _obj(_obj(_obj(data).get("providers")).get("openrouter"))
    allowed = set(route["only"])
    if "baseUrl" in provider:
        return "providers.openrouter.baseUrl sends the calls to another address"
    if not _strict(_obj(provider.get("compat")).get("openRouterRouting"), allowed):
        return "providers.openrouter.compat.openRouterRouting.only is missing or names a host outside the limit"
    models = provider.get("models")
    rows = [("models", _obj(m).get("id"), _obj(m)) for m in (models if isinstance(models, list) else [])]
    rows += [("modelOverrides", k, _obj(v)) for k, v in _obj(provider.get("modelOverrides")).items()]
    for where, name, row in rows:  # pi uses a model's own routing in place of the provider's
        at = f"providers.openrouter.{where} for {name!r}"
        if "baseUrl" in row:
            return f"{at} has its own baseUrl"
        compat = _obj(row.get("compat"))
        if "openRouterRouting" in compat and not _strict(compat["openRouterRouting"], allowed):
            return f"{at} has its own openRouterRouting, which is weaker"
    return None


def check(config, state, lead, profile=None, env=None):
    """(why this lead must not start, a warning): at most one is set. `profile` is None for an attack, which
    sends bw's own text and no project's."""
    limit, hard = limits.for_profile(config, profile), limits.explicit(config, profile)
    runtime = lead["runtime"]
    if hard:  # a lead started by name may be one that this profile's lead_order leaves out
        bad = limits.check(limit, runtime, lead.get("model"), lead.get("args") or ())
        if bad:
            return bad[1], None
        judge = guard_for(config, runtime, profile)["model"] if lead.get("autonomy") == "guard" else None
        why = judge and limits.refusal(limit, "openrouter", judge)
        if why:
            return f"its judge: {why}", None
    if runtime != "pi":
        return None, None
    folder = agent_dir(env)
    found = weak(limit, folder)
    if found is None:
        return None, None
    paste = os.path.join(state, PASTE)
    write_json_atomic(paste, limits.pi_models(limit))
    line = (f"model_limits.hosts is {limit['hosts']}, and {os.path.join(folder, FILE)} does not hold it ({found}); "
            f"merge the JSON in {paste} into that file, or set model_limits.hosts to any")
    return (line, None) if hard else (None, line)
