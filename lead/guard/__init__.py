"""lead.guard — judging a sandboxed lead's tool calls: lexer, normaliser, rules, redaction.

rules_version() names what decides (so a log row can say which rules judged it); guard_version()
names everything that runs. AGY_SPIKE_PASSED records that agy's hook payloads were captured
(2026-12-01) and the normaliser reads them; while it was False every agy call was gray.
"""
import hashlib
import os

from metrics import limits

AGY_SPIKE_PASSED = True  # 2026-12-01: PreToolUse payload {toolCall: {name, args}}; {"decision": "deny"} blocks
AGY_AWAITS = "agy guard is unavailable until agy's hook behaviour is verified; set autonomy manual or bypass"
DECIDING = ("lexer.py", "rules.py", "normalise.py", "redact.py")
HERE = os.path.dirname(os.path.realpath(__file__))


def _hash(directory, names, extra=""):
    h = hashlib.sha256()
    h.update(extra.encode() + b"\0")
    for n in names:
        h.update(n.encode() + b"\0")
        with open(os.path.join(directory, n), "rb") as f:
            h.update(f.read() + b"\0")
    return h.hexdigest()[:12]


def rules_version(directory=None):
    # the rules import these lists from the sandbox module: a change there changes decisions
    from lead import sandbox
    return _hash(directory or HERE, DECIDING, repr((sandbox.SECRET_READS, sandbox.CANVAS_CONTROL_DIRS)))


def guard_version(directory=None):
    d = directory or HERE
    with os.scandir(d) as it:
        names = sorted(e.name for e in it if e.is_file() and not e.name.endswith(".pyc"))
    return _hash(d, names)


def judge_model(config, runtime):
    """The judge for a runtime: `guard.models[runtime]`, else `guard.model`, else None. The evidence key is
    per runtime, so the judge is too: a lead must not be judged by its own model."""
    g = (config or {}).get("guard") or {}
    return (g.get("models") or {}).get(runtime) or g.get("model")


def judge_reasoning(config, runtime):
    """`guard.reasonings[runtime]`, else `guard.reasoning`: judges of two makers can need different values."""
    g = (config or {}).get("guard") or {}
    return (g.get("reasonings") or {}).get(runtime) or g.get("reasoning") or "off"


def guard_for(config, runtime, profile=None):
    """The guard config with `model` and `reasoning` resolved for one runtime, and `routing` from the model limits of the
    user and of `profile` (a copy). The one place that builds a judge's config: a JudgeRunner takes it whole.
    The eval has no profile, and it sends synthetic calls only."""
    g = dict((config or {}).get("guard") or {})
    g["model"] = judge_model(config, runtime)
    g["reasoning"] = judge_reasoning(config, runtime)
    g.setdefault("key_env", "OPENROUTER_API_KEY")
    g["routing"] = limits.routing(limits.for_profile(config, profile))
    return g


def any_judge(config):
    """True when some runtime has a judge."""
    g = (config or {}).get("guard") or {}
    return bool(g.get("model") or any((g.get("models") or {}).values()))
