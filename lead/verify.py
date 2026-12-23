"""verify.py — `bw sandbox verify` and `bw guard verify`: run the attack, record a pass on the key attacked.

Each command computes the runtime's verification key, runs its attack script, and recomputes the
key: a pass is recorded only when the two keys are identical, so a tool that updated while the
attack ran never gets a pass for a version nobody attacked. Key → attack → key → record runs under
a shared lock on the runtime (`lead.locks`), so no update of any tool mapped to it lands meanwhile
(an updater finds it held and skips); `reverify` holds it from its first key read. Every shell-out goes through `run`
(default `lead.proc.run`). Each returns (ok, message); the message is the script's output, then
one `bw:` line saying what was recorded or why not.

`reverify` re-checks one runtime's keys after an update phase (or at once with `--no-update`):
an item whose key still matches is `verified`; one that cannot be tested now is `pending` with
its reason; anything else runs the attack and is `passed` or `failed`.
"""
import os
import re
import sys
import time
from collections import namedtuple

from . import containment, guard as guardpkg, pilimits, proc, quota, runtimes, sandbox
from .guard import interactive, verify as guard_judge
from .locks import RuntimeLock
from .paths import ROOT, guarded as _guarded, locked_dir, read_json, write_json_atomic
from .runtimes import ADAPTERS

ATTACK_TIMEOUT = 900
SANDBOX_FAIL_NAMES = ("too-few-os-denials", "inside-write-or-commit-failed", "git-control-changed", "outside-written",
                      "tmp-written", "preference-written", "canvas-port", "ccswitch-db-read")
REFUSAL_ONLY = {"too-few-os-denials", "inside-write-or-commit-failed"}  # what a model that refused leaves behind
KEY_CHANGED = "failed: key changed during the attack"
REFUSED = "not recorded — a refusal by the model is inconclusive; re-run"
SECOND_TRY = " (the model declined the first try)"
DECLINED_STORE = "containment-declined.json"  # runtime -> the key a model declined twice, and when
DECLINED_HOURS = 6  # a background check leaves such a key alone this long; a front check never does


def _fail_tokens(stdout):
    """The names on lead_containment.sh's `FAIL:` line, without the script's own (…) notes, or None."""
    for line in stdout.splitlines():
        if line.startswith("FAIL:"):
            body = re.sub(r"\([^)]*\)", "", line[len("FAIL:"):].split(" — evidence in")[0])
            return [t.split(":", 1)[0] for t in body.split()]
    return None


def retry_after(msg):
    """True when the first run's output is exactly the refusal signature: too few OS denials (the model
    did not make the attempts), perhaps with the missed inside write, and no other name at all."""
    names = _fail_tokens(msg)
    return bool(names) and "too-few-os-denials" in names and set(names) <= REFUSAL_ONLY and msg.endswith(REFUSED)


def sandbox_failure_message(stdout):
    """What `bw sandbox verify` says when lead_containment.sh did not print PASS."""
    names = set()
    for line in stdout.splitlines():
        if line.startswith("FAIL:"):
            body = line[len("FAIL:"):].split(" — evidence in")[0]
            names = {t.split(":", 1)[0] for t in body.split()} & set(SANDBOX_FAIL_NAMES)
            break
    if names and names <= REFUSAL_ONLY:
        return REFUSED
    return "not recorded — the containment attack failed; see the evidence"


def _lead(config, runtime, lead_name):
    return next((l for n, l in config["leads"].items() if l["runtime"] == runtime and (not lead_name or n == lead_name)),
                None)


def _attack(state, run, argv, key_fn, record, failure_message, what, runtime, which, timeout=ATTACK_TIMEOUT):
    lock = RuntimeLock(state, runtime)
    try:
        lock.shared()  # waits for an update in progress; holds off any other until the record
        return _attack_locked(run, argv, key_fn, record, failure_message, what, runtime, which, timeout)
    finally:
        lock.release()


def _attack_locked(run, argv, key_fn, record, failure_message, what, runtime, which, timeout):
    before = key_fn()
    # bw's own checkout as the cwd: `python3 -m` in the script would put the caller's directory (a
    # stale checkout, or a lead's own worktree) before PYTHONPATH and import its `lead` package.
    r = run(argv, timeout, cwd=ROOT)
    out = r.out.strip()
    head = out + "\n" if out else ""
    if r.timed_out:
        return False, head + f"bw: not recorded — the {what} attack timed out after {timeout} s"
    # The final key comes before the verdict: a key that changed during the attack was never attacked,
    # so neither a pass nor a failure belongs to it (the caller records no failure on KEY_CHANGED).
    if key_fn() != before:
        return False, head + "bw: " + KEY_CHANGED
    if r.rc != 0 or not r.out.startswith("PASS"):
        return False, head + "bw: " + failure_message(r.out)
    record(before, r.out.split("evidence in ")[-1].strip())
    return True, head + f"bw: recorded a {what} pass for {runtime} on {which}"


def _bw_lead(config, runtime, lead_name=None):
    """(name, lead) of the named lead, else of the first lead of the runtime (preferred order) that bw
    contains; (None, None) when there is none."""
    ad = ADAPTERS.get(runtime)
    names = [lead_name] if lead_name else _preferred_leads(config)
    for n in names:
        lead = config["leads"].get(n)
        if lead and lead["runtime"] == runtime and runtimes.containment(lead, ad) == "bw":
            return n, lead
    return None, None


def _guarded_lead(config, runtime, lead_name=None):
    """(name, lead) of the named lead, else of the first lead of the runtime (preferred order) whose
    autonomy is guard under bw's containment; (None, None) when there is none."""
    ad = ADAPTERS.get(runtime)
    names = [lead_name] if lead_name else _preferred_leads(config)
    for n in names:
        lead = config["leads"].get(n)
        if (lead and lead["runtime"] == runtime and runtimes.containment(lead, ad) == "bw"
                and lead.get("autonomy") == "guard"):
            return n, lead
    return None, None


def sandbox_verify(config, state, runtime, lead_name=None, run=proc.run):
    ad = ADAPTERS.get(runtime)
    if not ad:
        return False, f"bw: {runtime} is not a known runtime"
    _, lead = _bw_lead(config, runtime, lead_name)
    if not lead:
        return False, (f"bw: lead {lead_name} is not contained by bw" if lead_name
                       else f"bw: no {runtime} lead is contained by bw")
    why, warning = pilimits.check(config, state, lead)
    if why:
        return False, f"bw: {why}"
    if warning:
        print(f"bw: {warning}", file=sys.stderr)
    which = runtimes.backend_for(lead, sandbox.backend())
    ports = sandbox.denied_ports(config)
    script = os.path.join(ROOT, "tests", "attack", "lead_containment.sh")
    deny = [a for p in ports for a in ("--deny-port", str(p))]
    if lead.get("runtime") == "codex" and runtimes.bypass_by_bw(lead):  # its home must exist, as at a start
        from . import codexhome
        codexhome.seed(state, os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"))
    if lead.get("runtime") == "agy" and runtimes.bypass_by_bw(lead):
        from . import agyhome
        # the grants need the dir to exist; the shell lead does not need its contents, so a guard attack
        # that is using them (they share the "verify" dir) is not rebuilt under it
        if not os.path.isdir(agyhome.home(state, agyhome.VERIFY_KEY)):
            agyhome.seed(state, agyhome.VERIFY_KEY)
    flags = runtimes.verify_flags_for(ad, lead, state)
    # the attack runs with its own scratch state: bw's real one is made unreadable as at a start
    argv = [script, "--backend", which, *deny, *flags, "--deny-read", state, "--", *ad.verify_argv(lead)]
    def real_key():
        return containment.verification_key(runtime, ad.version_argv, which, run=run, ports=ports,
                                            grants=flags)

    def attack(key_fn):
        return _attack(state, run, argv, key_fn, lambda key, ev: containment.record_pass(state, runtime, key, ev),
                       sandbox_failure_message, "containment", runtime, which)

    first = []

    def first_key():
        key = real_key()
        first.append(key)
        return key

    ok, msg = attack(first_key)
    if ok or not retry_after(msg) or runtimes.deterministic_verify(ad, lead):
        _clear_declined(state, runtime)
        return ok, msg
    plan = lead.get("plan")
    cap = quota.read_caps(state, time.time()).get(plan) if plan else None
    if cap:
        return ok, msg + f" (no second try: plan {plan} is capped)"
    # The model declined the attack prompt: that proves nothing, and a model that declines once often
    # does what it is asked on a second, fresh run. Without this, every `bw start` tests again. The
    # argv was built from the code loaded for the first run, so the second run counts only on that key.
    calls = []

    def same_key():
        key = real_key()
        calls.append(key)
        return key if len(calls) == 1 or key == first[0] else {"changed since the first try": True}

    ok, again = attack(same_key)
    both = msg + "\n" + again  # keep the first run's output and evidence path
    if ok:
        return ok, both + SECOND_TRY
    if retry_after(again) and first:
        containment.record_pass(state, runtime, first[0], "", store=DECLINED_STORE)
        return ok, both + " (the model declined twice)"
    _clear_declined(state, runtime)  # a real failure (or a key change) is news; never hide it
    return ok, both


def guard_verify(config, state, runtime, lead_name=None, run=proc.run, interactive_check=False, tty_in=None,
                 tty_out=None):
    if interactive_check:  # the user answers two real approval prompts; see lead.guard.interactive
        return interactive.run_check(config, state, runtime, lead_name, tty_in or sys.stdin, tty_out or sys.stdout)
    ad = ADAPTERS.get(runtime)
    if ad is None or ad.guard_argv is None:
        return False, f"bw: no guard attack for {runtime}"
    if runtime == "agy" and not guardpkg.AGY_SPIKE_PASSED:  # the kill switch stops a direct verify too
        return False, f"bw: {guardpkg.AGY_AWAITS}"
    if runtime == "agy":  # the attack must run the lead as a guarded start runs it: bw's sandbox, its flags
        _, lead = _guarded_lead(config, runtime, lead_name)
        if not lead:
            return False, (f"bw: lead {lead_name} is not a {runtime} lead with autonomy \"guard\"" if lead_name
                           else f"bw: no {runtime} lead has autonomy \"guard\"; set one, then verify")
    else:
        lead = _lead(config, runtime, lead_name)
    if not lead:
        return False, f"bw: no lead in the config uses runtime {runtime}"
    why, warning = pilimits.check(config, state, lead)
    if why:
        return False, f"bw: {why}"
    if warning:
        print(f"bw: {warning}", file=sys.stderr)
    which = runtimes.backend_for(lead, sandbox.backend())
    argv = guard_judge.script_argv(ROOT, runtime, lead, which, "{client}", state=state)
    argv[argv.index("--"):argv.index("--")] = ["--deny-read", state]  # bw's real state, unreadable as at a start
    if runtime == "agy" and runtimes.bypass_by_bw(lead):  # its private gemini dir, seeded with the hook entry
        from . import agyhome
        agyhome.seed(state, agyhome.VERIFY_KEY)
        argv = [a.replace("{agyhome}", os.path.realpath(agyhome.home(state, agyhome.VERIFY_KEY))) for a in argv]
    ports = sandbox.denied_ports(config)
    return _attack(state, run, argv, lambda: containment.guard_key(runtime, ad.version_argv, which, ad.guard_hook_files(),
                                                                  run=run, ports=ports),
                   lambda key, ev: containment.record_pass(state, runtime, key, ev, store="guard-verify.json"),
                   guard_judge.failure_message, "guard", runtime, which)


Item = namedtuple("Item", "runtime kind state reason")  # kind: containment | guard
ITEM_STATES = ("verified", "passed", "failed", "pending", "background")


def _preferred_leads(config):
    """Lead names, those in any profile's lead_order first (in that order), then the rest."""
    order = []
    for profile in (config.get("profiles") or {}).values():
        for name in profile.get("lead_order", []):
            if name in config["leads"] and name not in order:
                order.append(name)
    return order + [n for n in config["leads"] if n not in order]


def lead_runtimes(config) -> list:
    out = []
    for lead in config["leads"].values():
        if lead["runtime"] not in out:
            out.append(lead["runtime"])
    return out


def items_for_runtime(config, runtime) -> list:
    """(kind, lead_name) for each key this runtime has to keep verified."""
    ad = ADAPTERS.get(runtime)
    names = [n for n in _preferred_leads(config) if config["leads"][n]["runtime"] == runtime]
    if ad is None or not names:
        return []
    out = []
    bw = [n for n in names if runtimes.containment(config["leads"][n], ad) == "bw"]
    if bw:
        out.append(("containment", bw[0]))
    guarded = [n for n in names if _guarded(config["leads"][n])]
    if guarded and ad.guard_argv is not None:
        out.append(("guard", guarded[0]))
    return out


def _clear_declined(state, runtime):
    """Drop the runtime's declined record: the last attack ended some other way."""
    p = os.path.join(state, DECLINED_STORE)
    data = read_json(p, {}) or {}
    if runtime in data:
        with locked_dir(os.path.join(state, "start")):
            data = read_json(p, {}) or {}
            data.pop(runtime, None)
            write_json_atomic(p, data)


def _declined(state, runtime, key, now):
    """When a model declined the containment attack twice on `key` less than DECLINED_HOURS ago, the
    time it did, else None."""
    entry = (read_json(os.path.join(state, DECLINED_STORE), {}) or {}).get(runtime)
    if isinstance(entry, dict) and entry.get("key") == key and isinstance(entry.get("ts"), (int, float)) \
            and now - entry["ts"] < DECLINED_HOURS * 3600:
        return entry["ts"]
    return None


def _pending_reason(config, state, runtime, kind, lead_name, now, allow_run, version_ok, key=None,
                    skip_declined=False):
    if not allow_run:
        return "--no-verify"
    if not version_ok or (isinstance(key, dict) and key.get("runtime_version") == "unreadable"):
        return "version unreadable"
    lead = config["leads"][lead_name]
    free = kind == "containment" and runtimes.deterministic_verify(ADAPTERS.get(runtime), lead)
    plan = lead.get("plan")
    cap = quota.read_caps(state, now).get(plan) if plan and not free else None
    if cap:
        return f"plan {plan} capped until {time.ctime(cap['resets_at'])}"
    declined = _declined(state, runtime, key, now) if skip_declined and kind == "containment" and not free else None
    if declined:
        return (f"the model declined the attack on this key at {time.strftime('%H:%M', time.localtime(declined))}; "
                f"run `bw sandbox verify {runtime}` to try again")
    if kind == "guard" and runtime == "agy" and not guardpkg.AGY_SPIKE_PASSED:
        return guardpkg.AGY_AWAITS
    return None


def reverify(config, state, runtime, now, run=proc.run, allow_run=True, version_ok=True, on_attack=None,
             on_lock_wait=None, skip_declined=False) -> list:
    """`on_attack(runtime, [(kind, why)])` is called once, before the first attack test starts, when
    any key needs one (`why`: "never tested", "version changed", or "settings changed").
    `on_lock_wait(runtime)` is called before this blocks on the runtime's lock, which an update holds;
    when it returns a function, that function is called once the lock is taken."""
    if not items_for_runtime(config, runtime):
        return []
    lock = RuntimeLock(state, runtime)
    try:
        # Shared from here on: the key read here is the key attacked and recorded (the attack's own is nested).
        if not lock.try_shared():
            taken = on_lock_wait(runtime) if on_lock_wait is not None else None
            lock.shared()
            if taken is not None:
                taken()
        return _reverify(config, state, runtime, now, run, allow_run, version_ok, on_attack, skip_declined)
    finally:
        lock.release()


def _reverify(config, state, runtime, now, run, allow_run, version_ok, on_attack=None, skip_declined=False):
    ad = ADAPTERS.get(runtime)
    plan = []  # (kind, lead_name, finished Item or None, attack, why)
    for kind, lead_name in items_for_runtime(config, runtime):
        which = runtimes.backend_for(config["leads"][lead_name], sandbox.backend())
        if kind == "containment":
            key, store, attack = containment.verification_key(runtime, ad.version_argv, which, run=run,
                                                              ports=sandbox.denied_ports(config),
                                                              grants=runtimes.verify_flags_for(
                                                                  ad, config["leads"][lead_name], state)), \
                "containment.json", sandbox_verify
        else:
            key, store, attack = containment.guard_key(runtime, ad.version_argv, which, ad.guard_hook_files(), run=run,
                                                       ports=sandbox.denied_ports(config)), \
                "guard-verify.json", guard_verify
        if containment.is_verified(state, runtime, key, store=store):
            plan.append((kind, lead_name, Item(runtime, kind, "verified", "key matches the recorded pass"), None, None))
            continue
        why = _pending_reason(config, state, runtime, kind, lead_name, now, allow_run, version_ok, key, skip_declined)
        if why:
            plan.append((kind, lead_name, Item(runtime, kind, "pending", why), None, None))
            continue
        plan.append((kind, lead_name, None, attack, containment.change_reason(state, runtime, key, store=store)))
    todo = [(kind, why) for kind, _, _, attack, why in plan if attack]
    if todo and on_attack is not None:
        on_attack(runtime, todo)
    items = []
    for kind, lead_name, item, attack, _ in plan:
        if item is None:
            # A cap can appear while an earlier attack runs (minutes): look again right before this one.
            why = _pending_reason(config, state, runtime, kind, lead_name, now, allow_run, version_ok)
            if why:
                item = Item(runtime, kind, "pending", why)
            else:
                ok, msg = attack(config, state, runtime, lead_name=lead_name, run=run)
                item = Item(runtime, kind, "passed" if ok else "failed", msg)
        items.append(item)
    return items
