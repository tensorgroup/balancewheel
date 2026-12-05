"""registry.py — `state_dir/registry.json`: a derived snapshot of what the config wires together.

Config is canonical; this file is rebuilt by `bw registry` and by `bw start`, so deleting it loses
nothing. Nodes: tools, plans, models, seats, leads, profiles, projects; `edges` connect them
(`project→profile`, `profile→lead`, `profile→seat`, `lead→tool`, `seat→tool`, `tool→plan`,
`plan→model`), each once per pair and only between nodes that exist. Every node has an `id`
(`<kind>:<name>`) and a `health` in {verified, pending, capped, unknown}:
  seat      — capped when its seat cap or its plan's is; else its verification state; bw enforces it
              (`origin: "bw"`). A seat from config `local.seats` joins the same collection with
              `origin: "local"`, `enforcement: "local"`, health unknown, no edges, and `last_seen`
              (the newest run or usage row for it in the last 30 days, else None);
  lead      — capped when its plan is; else its verification state (a runtime bw does not contain
              and does not guard needs none: unknown);
  plan      — capped when a cap is recorded; verified when a quota reading is known; else unknown;
  tool      — its leads' verification, aggregated (pending beats verified);
  model     — capped when every plan reaching it is; else unknown;
  profile   — its leads' and seats' states aggregated; project — its profile's.
Nothing here reads a credential: a tool's `auth` is always "unknown". Every external that is
absent (Orca, cc-switch, a tool, seats.json, start.json) shows as unknown or "unavailable";
`build` never raises on one.
"""
import fcntl
import os
import shutil
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from . import ccswitch, containment, orca, proc, quota, runtimes, sandbox
from .guard.review import safe
from .locks import DEFAULT_TOOL_RUNTIME, RuntimeLock, runtime_tools, tool_runtime
from .paths import guarded as _guarded, read_json, write_json_atomic
from .projects import worktree_key
from .runtimes import ADAPTERS
from metrics import config as metrics_config, store
from seats import caps as seat_caps
from .updates import UNREADABLE, VERSION_TIMEOUT_S, installer_of, read_version

HEALTH = ("verified", "pending", "capped", "unknown")
UNAVAILABLE = "unavailable"


def _dict(v):
    return v if isinstance(v, dict) else {}


def _lock_state(state, runtime):
    """held | free, by a non-blocking exclusive try on a separate open, closed at once: a running
    lead's shared lock makes it fail, and closing a descriptor we opened ourselves drops only ours."""
    if not runtime:
        return "free"
    try:
        lock = RuntimeLock(state, runtime)
    except OSError:
        return "free"
    try:
        return "free" if lock.try_exclusive() else "held"
    finally:
        lock.release()


def _lead_verification(state, lead, run, ports=None) -> str:
    """verified | pending | none for one lead: its containment key when bw contains it, and its guard key
    when it is guarded. Per lead: a Codex native lead needs none while a bypass one needs a pass."""
    runtime = lead.get("runtime")
    ad = ADAPTERS.get(runtime)
    if ad is None:
        return "none"
    which = runtimes.backend_for(lead, sandbox.backend())
    states = []
    try:
        if runtimes.containment(lead, ad) == "bw":
            key = containment.verification_key(runtime, ad.version_argv, which, run=run, ports=ports,
                                               grants=runtimes.verify_flags_for(ad, lead, state))
            states.append(containment.is_verified(state, runtime, key))
        if ad.guard_argv is not None and _guarded(lead):
            key = containment.guard_key(runtime, ad.version_argv, which, ad.guard_hook_files(), run=run, ports=ports)
            states.append(containment.is_verified(state, runtime, key, store="guard-verify.json"))
    except Exception:  # an unreadable key is not a verification
        return "pending"
    if not states:
        return "none"
    return "verified" if all(states) else "pending"


def _aggregate(states):
    states = [s for s in states if s]
    if "pending" in states:
        return "pending"
    if states and all(s == "verified" for s in states):
        return "verified"
    return "unknown"


def _holder(state, key):
    """The lead holding a worktree's lock now, else None (a stale file nobody holds names no one)."""
    path = os.path.join(state, "locks", f"{key}.lock")
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            lead = _dict(read_json(path, {})).get("lead")
            return safe(lead) if isinstance(lead, str) and lead else None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    except OSError:
        return None
    finally:
        os.close(fd)


def _tool_health(runtime, leads, lead_by):
    """Its leads' verification, aggregated; "not required" counts as no opinion."""
    if not runtime:
        return "unknown"
    states = [lead_by[n]["verified"] for n, l in sorted(leads.items()) if l.get("runtime") == runtime and n in lead_by]
    return _aggregate([None if v == "not required" else v for v in states])


def _derived_tools(leads_cfg, seats_cfg, tools_cfg, rt_tool):
    """{name: runtime} for each runtime a lead or seat uses that no configured tool maps to."""
    by_default = {rt: name for name, rt in DEFAULT_TOOL_RUNTIME.items()}
    out = {}
    for x in list(leads_cfg.values()) + list(seats_cfg.values()):
        rt = x.get("runtime")
        if not rt or rt in rt_tool or rt in out.values():
            continue
        name = by_default.get(rt, rt)
        if name in tools_cfg or name in out:
            name = rt
        if name not in tools_cfg and name not in out:
            out[name] = rt
    return out


def _prices(state):
    try:
        out = ccswitch.prices(state)
    except Exception:
        return {}
    return out if isinstance(out, dict) else {}


LAST_SEEN_DAYS = 30


def _last_seen(config, now) -> dict:
    """name -> newest row time of a `run` row for the local seat or a `usage` row for its metric, over the
    main log and the extra logs, within LAST_SEEN_DAYS. A seat never seen is absent; an unreadable log counts as empty."""
    local = [s for s in (_dict(config.get("local")).get("seats") or []) if isinstance(s, dict) and s.get("name")]
    if not local:
        return {}
    since = now - LAST_SEEN_DAYS * 86400
    main = store.log_path(config)
    rows = []
    for path in [main] + metrics_config.extra_logs(config, exclude=main):
        try:
            if os.path.exists(path) and not os.path.isfile(path):  # a FIFO would block the read
                continue
            rows += store.read_tail(path, since).events
        except Exception:
            continue
    seen = {}
    for s in local:
        name, metric = s["name"], s.get("metric") or s["name"]
        times = [t for e in rows
                 if (e.get("type") == "run" and e.get("seat") == name) or (e.get("type") == "usage" and e.get("seat") == metric)
                 for t in [store.row_time(e)] if t is not None and since <= t <= now + 86400]
        if times:
            seen[name] = max(times)
    return seen


class _ReadOnce:
    """`run` for one build: a command with no keyword arguments (a version read) runs once, and its
    result, or its exception, answers every later call of it in this build. A result that timed out
    answers only a call with the same timeout or a shorter one; a call that waits longer runs it again.
    `warm` runs the commands at the same time, so `bw start` waits for the slowest one, not for the sum.
    Nothing is kept after the build: a verification key must read the live version.
    Ctrl-C during `warm` stops bw only when the reads end (each within its timeout): Python sends it to
    the main thread, and the read's child process runs in a worker thread."""

    def __init__(self, run):
        self.run = run
        self.lock = threading.Lock()
        self.kept = {}  # argv -> (Future, timeout)

    def __call__(self, argv, timeout, **kw):
        if kw:
            return self.run(argv, timeout, **kw)
        key = tuple(argv)
        with self.lock:
            kept = self.kept.get(key)
            mine = kept is None
            if mine:
                kept = self.kept[key] = (Future(), timeout)
        future, used = kept
        if mine:
            try:
                future.set_result(self.run(argv, timeout))
            except BaseException as e:
                future.set_exception(e)
        result = future.result()
        if timeout > used and getattr(result, "timed_out", False):
            with self.lock:
                if self.kept.get(key) is kept:
                    del self.kept[key]
            return self(argv, timeout)
        return result

    def warm(self, reads):
        """`reads`: (argv, timeout) pairs; an argv read twice keeps its longer timeout."""
        longest = {}
        for argv, timeout in reads:
            if argv:
                longest[tuple(argv)] = max(timeout, longest.get(tuple(argv), 0))
        if len(longest) < 2:
            return
        with ThreadPoolExecutor(max_workers=len(longest)) as pool:
            for f in [pool.submit(self, list(a), t) for a, t in longest.items()]:
                try:
                    f.result()
                except Exception:  # the build's own call gets the same exception and handles it
                    pass


def _needs_key(lead, ad):
    """True when `_lead_verification` reads this lead's containment or guard key."""
    return runtimes.containment(lead, ad) == "bw" or (ad.guard_argv is not None and _guarded(lead))


def _version_argvs(leads_cfg, seats_cfg, tools_cfg, start_tools, rt_tool):
    """(argv, timeout) of the version reads `build` runs: the runtime's (and nono's) for each lead whose
    key it reads, with the key's timeout, and the first source of each tool node with no version in
    start.json, with the tool's. A read left out still runs when the build reaches it, one at a time."""
    argvs = []
    for lead in leads_cfg.values():
        ad = ADAPTERS.get(_dict(lead).get("runtime"))
        try:
            if ad is not None and _needs_key(lead, ad):
                argvs.append((ad.version_argv, containment.READ_TIMEOUT_S))
                if sandbox.backend() == "nono" and shutil.which("nono"):
                    argvs.append((["nono", "--version"], containment.READ_TIMEOUT_S))
        except Exception:  # `_lead_verification` handles the same error
            pass
    nodes = [(n, _dict(t), tool_runtime(n, _dict(t))) for n, t in tools_cfg.items()]
    nodes += [(n, {}, rt) for n, rt in _derived_tools(leads_cfg, seats_cfg, tools_cfg, dict(rt_tool)).items()]
    for name, t, rt in nodes:
        after = _dict(start_tools.get(name)).get("after")
        if isinstance(after, str) and after:
            continue
        if t.get("version"):
            argvs.append((t["version"], VERSION_TIMEOUT_S))
        elif rt in ADAPTERS:
            argvs.append((ADAPTERS[rt].version_argv, VERSION_TIMEOUT_S))
    return argvs


def build(config, state, now, run=proc.run) -> dict:
    plans_cfg = _dict(config.get("plans"))
    leads_cfg = _dict(config.get("leads"))
    seats_cfg = _dict(config.get("seats"))
    tools_cfg = _dict(orca.active_tools(config))
    profiles_cfg = _dict(config.get("profiles"))
    projects_cfg = _dict(config.get("projects"))
    rt_tool = runtime_tools({"tools": tools_cfg})
    started = _dict(read_json(os.path.join(state, "start.json"), {}))
    start_tools = _dict(started.get("tools"))
    seats_state = read_json(os.path.join(state, "seats.json"), {})
    seats_state = seats_state if isinstance(seats_state, dict) else {}
    rot = _dict(config.get("rotation"))
    try:
        arbitrated = quota.read_quota(state, config, now)
    except Exception:
        arbitrated = {}
    caps = quota.read_caps(state, now, rot.get("cap_expiry_hours", 5))
    prices = _prices(state)
    run = _ReadOnce(run)
    run.warm(_version_argvs(leads_cfg, seats_cfg, tools_cfg, start_tools, rt_tool))

    # leads: verification per lead (containment is per lead)
    ports = sandbox.denied_ports(config)
    verification = {name: _lead_verification(state, l, run, ports) for name, l in leads_cfg.items()}

    def plan_capped(plan):
        return plan in caps

    leads = []
    for name, l in sorted(leads_cfg.items()):
        ad = ADAPTERS.get(l.get("runtime"))
        v = verification.get(name, "none")
        health = "capped" if plan_capped(l.get("plan")) else v if v in ("verified", "pending") else "unknown"
        leads.append({"id": f"lead:{name}", "name": name, "runtime": l.get("runtime"), "model": l.get("model"),
                      "plan": l.get("plan"), "autonomy": l.get("autonomy"),
                      "contained_by": runtimes.containment(l, ad),
                      "verified": v if v != "none" else "not required", "health": health})

    seats = []
    for name, s in sorted(seats_cfg.items()):
        ad = ADAPTERS.get(s.get("runtime"))
        entry = seats_state.get(name)
        if isinstance(entry, dict) and "verified" in entry:
            v = "verified" if entry["verified"] else "pending"
        else:
            v = "unknown"
        health = "capped" if seat_caps.capped(config, state, name, now) is not None else v
        seats.append({"id": f"seat:{name}", "name": name, "runtime": s.get("runtime"), "model": s.get("model"),
                      "plan": s.get("plan"), "fallback": s.get("fallback"), "verified": v,
                      "enforcement": "bw", "origin": "bw", "health": health})
    seen = _last_seen(config, now)
    taken = {n["name"] for n in seats}
    for s in _dict(config.get("local")).get("seats") or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or s["name"] in taken:
            continue
        seats.append({"id": f"seat:{s['name']}", "name": s["name"], "runtime": s.get("runtime"), "model": s.get("model"),
                      "plan": None, "fallback": None, "verified": "unknown", "enforcement": "local",
                      "origin": "local", "last_seen": seen.get(s["name"]), "health": "unknown"})

    lead_by = {n["name"]: n for n in leads}
    seat_by = {n["name"]: n for n in seats}

    plans = []
    for name, p in sorted(plans_cfg.items()):
        snap = arbitrated.get(name) or {}
        known = bool(snap) and not snap.get("unknown")
        health = "capped" if plan_capped(name) else "verified" if known else "unknown"
        plans.append({"id": f"plan:{name}", "name": name, "billing": p.get("billing"), "quota": p.get("quota"),
                      "source": snap.get("source"), "snapshot": snap or None, "cap": caps.get(name),
                      "health": health})
    plan_health = {p["name"]: p["health"] for p in plans}

    def tool_node(name, t, rt, configured):
        entry = _dict(start_tools.get(name))
        version = entry.get("after") if isinstance(entry.get("after"), str) else None
        if not version:
            try:
                if configured:
                    version = read_version(name, t, run)
                else:
                    ad = ADAPTERS.get(rt)
                    r = run(list(ad.version_argv), VERSION_TIMEOUT_S) if ad else None
                    line = next((x.strip() for x in (r.out or "").splitlines() if x.strip()), "") if r and r.rc == 0 else ""
                    version = line or UNREADABLE
            except Exception:
                version = UNREADABLE
        last = entry.get("last_update_at")
        ad = ADAPTERS.get(rt)
        binary = os.path.basename(ad.version_argv[0]) if ad and not configured and ad.version_argv else name
        return {"id": f"tool:{name}", "name": name, "runtime": rt, "configured": configured,
                "path": shutil.which(binary) or t.get("app"), "version": version, "install": installer_of(t),
                "last_update_at": last if isinstance(last, (int, float)) and not isinstance(last, bool) else None,
                "auth": "unknown", "locks": _lock_state(state, rt), "health": _tool_health(rt, leads_cfg, lead_by)}

    tools = [tool_node(n, _dict(t), tool_runtime(n, _dict(t)), True) for n, t in sorted(tools_cfg.items())]
    for n, rt in sorted(_derived_tools(leads_cfg, seats_cfg, tools_cfg, rt_tool).items()):
        tools.append(tool_node(n, {}, rt, False))
        rt_tool[rt] = n
    tools.sort(key=lambda t: t["name"])
    tool_names = {t["name"] for t in tools}

    def tool_of(runtime):
        n = rt_tool.get(runtime)
        return n if n in tool_names else None

    models = {}
    for kind, cfg in (("lead", leads_cfg), ("seat", seats_cfg)):
        for _, x in sorted(cfg.items()):
            m = x.get("model")
            if not isinstance(m, str) or not m:
                continue
            e = models.setdefault(m, {"tools": set(), "plans": set()})
            if tool_of(x.get("runtime")):
                e["tools"].add(tool_of(x.get("runtime")))
            if x.get("plan") in plans_cfg:
                e["plans"].add(x["plan"])
    model_nodes = []
    for m, e in sorted(models.items()):
        price = prices.get(m)
        ps = sorted(e["plans"])
        model_nodes.append({"id": f"model:{m}", "name": m, "tools": sorted(e["tools"]), "plans": ps,
                            "price": price if price else UNAVAILABLE,
                            "health": "capped" if ps and all(plan_health.get(p) == "capped" for p in ps) else "unknown"})

    pins = _dict(read_json(os.path.join(state, "leads.json"), {}))
    profiles, profile_health = [], {}
    for name, p in sorted(profiles_cfg.items()):
        p = _dict(p)
        order = [n for n in p.get("lead_order", []) if n in lead_by]
        cps = {cp: {"seats": [s for s in _dict(spec).get("seats", []) if s in seat_by],
                    "required": list(_dict(spec).get("required", [])), "min_seats": _dict(spec).get("min_seats")}
               for cp, spec in sorted(_dict(p.get("checkpoints")).items())}
        members = [lead_by[n]["health"] for n in order] + [seat_by[s]["health"] for c in cps.values() for s in c["seats"]]
        if order and all(lead_by[n]["health"] == "capped" for n in order):
            health = "capped"
        else:
            health = _aggregate([h if h in ("verified", "pending") else None for h in members]) if members else "unknown"
        profile_health[name] = health
        profiles.append({"id": f"profile:{name}", "name": name, "lead_order": order, "checkpoints": cps,
                         "health": health})

    projects = []
    for path, prof in sorted(projects_cfg.items()):
        key = worktree_key(path)
        projects.append({"id": f"project:{path}", "name": path, "path": path, "profile": prof,
                         "current_lead": _holder(state, key),
                         "pinned": pins.get(key) if isinstance(pins.get(key), str) else "auto",
                         "health": profile_health.get(prof, "unknown")})

    edges, seen = [], set()

    def edge(a, b, kind):
        if (a, b, kind) not in seen:
            seen.add((a, b, kind))
            edges.append({"from": a, "to": b, "kind": kind})

    for pr in projects:
        if pr["profile"] in profiles_cfg:
            edge(pr["id"], f"profile:{pr['profile']}", "project→profile")
    for pf in profiles:
        for n in pf["lead_order"]:
            edge(pf["id"], f"lead:{n}", "profile→lead")
        for c in pf["checkpoints"].values():
            for s in c["seats"]:
                edge(pf["id"], f"seat:{s}", "profile→seat")
    for kind, cfg in (("lead", leads_cfg), ("seat", seats_cfg)):
        for name, x in sorted(cfg.items()):
            t = tool_of(x.get("runtime"))
            plan = x.get("plan") if x.get("plan") in plans_cfg else None
            if t:
                edge(f"{kind}:{name}", f"tool:{t}", f"{kind}→tool")
                if plan:
                    edge(f"tool:{t}", f"plan:{plan}", "tool→plan")
            if plan and isinstance(x.get("model"), str) and x["model"]:
                edge(f"plan:{plan}", f"model:{x['model']}", "plan→model")

    return {"generated_at": now, "tools": tools, "plans": plans, "models": model_nodes, "seats": seats,
            "leads": leads, "profiles": profiles, "projects": projects, "edges": edges}


def path(state):
    return os.path.join(state, "registry.json")


def write(state, reg):
    write_json_atomic(path(state), reg)
