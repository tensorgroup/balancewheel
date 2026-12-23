"""Drive lead.runner.run with fake adapters (tests only).

argv: run_runner.py <config.json> <worktree> [--use LEAD] [--once] [--auto] [--contained-by-bw RUNTIME]
                    [--guard RUNTIME [--no-hook] [--no-spike]] [--fail-after-launch] [--no-client] [--fail-in-poll]
                    [--verified] [--fail-in-caps] [--probe-lock-in-verify] [--orca-payload FILE] [--orca-raise]
                    [--count-refresh] [--prompt-file] [--missing-binary RUNTIME]
Every runtime maps to tests/fixtures/fake_lead.py; --contained-by-bw marks one as bw-contained
(without a containment record), to test the refusal path. --guard RUNTIME makes every lead of that
runtime guarded (autonomy "guard", source "config"), points BW_AGY_HOOKS at a temp hooks file with
the entry installed (--no-hook: an empty one) and marks agy's hook spike as passed (--no-spike: not).
--no-client points the session at an empty client source dir; --fail-in-poll makes the first poll_guard raise.
--fail-after-launch makes the first give_terminal (called right after the lead is forked) raise.
--verified counts every runtime's containment as verified (the bw-contained one gets FAKE_OUT as a write
grant, so the fake can leave its evidence); each per-session scratch dir is printed as `SCRATCH <path>`.
--fail-in-caps makes every read_caps after the lead started wait for the lead to exit, then raise.
--probe-lock-in-verify makes each _verified call try the lead's runtime lock exclusively from a second
process, append {"runtime", "exclusive"} to FAKE_OUT/verify-lock.jsonl, and count the lead as verified.
--orca-payload FILE answers every `orca ...` shell-out with FILE's content (each argv appended to
FAKE_OUT/orca-calls.jsonl) and reports Orca's version as 9.9.9-test; without it any `orca` call fails.
--orca-raise makes every `orca ...` shell-out (still appended to orca-calls.jsonl) raise OSError.
--missing-binary RUNTIME makes that runtime's argv a binary that does not exist (Popen raises FileNotFoundError).
--codex-check SPEC fakes lead/codexcheck.check for a Codex bypass lead: SPEC is comma-joined flags it returns,
or FAIL:<reason> to refuse; the fake lead's argv then ends with `--mcp-off <flags>`.
--system-protocol RUNTIME makes that runtime's fake adapter take the protocol as a system prompt (as Claude Code does):
the fake's argv then ends with `--system <text>`, and its first prompt is only the handoff, if any.
--late-terminal makes bw wait 2 s between the start of the lead and its own hand-over of the terminal.
--prompt-file gives every fake adapter prompt_mode "file" (bw writes the first prompt for the user to paste).
--count-exit appends one line to FAKE_OUT/on-exit.jsonl per taskworktree.on_exit call (which still runs).
--count-refresh appends one line to FAKE_OUT/refresh-calls.jsonl per probes.refresh call (which still runs).
--panel-notice-raises makes every inbox notice of kind `panel` raise OSError.
--gate-refuses REASON pins every profile `acting` and makes gate.refuses return REASON for every guarded
lead (as for a pinned-acting profile on an unverified guard key).
Every `gh ...` shell-out answers rc 127 ("gh: not found"), so no runner test calls a real `gh`.
A claude-code launch runs the live pane check (lead/claude_pane.ensure) against tests/fixtures/fake_claude.py:
BW_CLAUDE_CMD defaults to it, and FAKE_CLAUDE_LOG to FAKE_OUT/claude-calls.jsonl, so no runner test calls a real `claude`.
The panel worker always runs with no first-verification wait and no verify spawn (no seat version
command, no attack), polling fast; `bw seat` is whatever BW_PANEL_SEAT_CMD names (the tests' fake seat).
"""
import atexit, json, os, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
from lead import quota, runner  # noqa: E402
import lead.guard  # noqa: E402
from lead.guard import install  # noqa: E402
from lead.paths import load_config  # noqa: E402
from lead.runtimes import Adapter  # noqa: E402
from lead.sandbox import RuntimeGrants  # noqa: E402

args = sys.argv[1:]
cfg_path, worktree = args[0], args[1]
if os.environ.get("FAKE_CLOSE_RUN_FAILS"):  # the runner's close of a lead's asks fails (a test of the failure path)
    from lead import inbox as _inbox

    def _close_fails(*_a, **_k):
        raise RuntimeError("close failed")
    _inbox.close_run = _close_fails
if os.environ.get("FAKE_DECIDE_FAILS"):  # the rotation decision at the exit fails (a step before the close)
    from lead import rotation as _rotation
    _real_decide = _rotation.decide

    def _decide_fails(*a, **k):
        if a[-1] == "boundary":
            raise RuntimeError("decide failed")
        return _real_decide(*a, **k)
    _rotation.decide = _decide_fails
os.environ.setdefault("BW_CLAUDE_CMD", json.dumps([sys.executable, str(HERE / "fake_claude.py")]))
os.environ.setdefault("FAKE_CLAUDE_LOG", os.path.join(os.environ["FAKE_OUT"], "claude-calls.jsonl"))
use = args[args.index("--use") + 1] if "--use" in args else None
auto = "--auto" in args
once = "--once" in args
bw_rt = args[args.index("--contained-by-bw") + 1] if "--contained-by-bw" in args else None
guard_rt = args[args.index("--guard") + 1] if "--guard" in args else None
missing_rt = args[args.index("--missing-binary") + 1] if "--missing-binary" in args else None
system_rt = args[args.index("--system-protocol") + 1] if "--system-protocol" in args else None


def fake(rt):
    return Adapter(
        argv=lambda lead, prompt, writable=(), client_dir=None, system_prompt=None, mcp_off=None: (
            ["/nonexistent/bw-fake-missing-binary"] if rt == missing_rt else
            [sys.executable, str(HERE / "fake_lead.py"), lead["model"]] + ([prompt] if prompt else [])
            + (["--system", system_prompt] if system_prompt else []) + (["--mcp-off", *mcp_off] if mcp_off else [])),
        contained_by="bw" if rt == bw_rt else "self",
        grants=lambda lead, client_dir=None: RuntimeGrants([], [os.environ["FAKE_OUT"]] if rt == bw_rt else [], {}, False),
        prompt_mode="file" if "--prompt-file" in args else "arg",
        version_argv=[sys.executable, "--version"], verify_argv=None, verify_flags=lambda lead: [],
        system_protocol=rt == system_rt)


adapters = {rt: fake(rt) for rt in ("claude-code", "codex", "agy", "pi")}
# The literal "panel.run" argv token below is what panel.service._is_worker matches on the worker's
# command line (`ps`): without it, a later `bw lead`'s watchdog (via _trusted) does not trust this
# worker's pid and never signals it. The token is a marker only; run.main gets sys.argv[3:].
PANEL_WORKER = """
import sys
sys.path.insert(0, sys.argv[1])
from unittest import mock
import panel.run as run
from panel import roster
from seats import verify
run.POLL_S = 0.05
with mock.patch.object(roster, "pending_verify", return_value=[]), \\
        mock.patch.object(verify, "spawn_verify", return_value=False):
    sys.exit(run.main(sys.argv[3:]))
"""
from panel import service as panel_service  # noqa: E402
panel_service.WORKER = [sys.executable, "-c", PANEL_WORKER, str(ROOT), "panel.run"]
if "--panel-notice-raises" in args:
    from lead import inbox
    _notice = inbox.notice

    def _raising_notice(state, project, kind, text, now=None, key=None):
        if kind == "panel":
            raise OSError("injected inbox failure")
        return _notice(state, project, kind, text, now=now, key=key)
    inbox.notice = _raising_notice
config = load_config(cfg_path)
if guard_rt:
    for ld in config["leads"].values():
        if ld["runtime"] == guard_rt:
            ld["autonomy"], ld["autonomy_source"] = "guard", "config"
    hooks_dir = tempfile.mkdtemp(prefix="bw-hooks-")
    atexit.register(shutil.rmtree, hooks_dir, ignore_errors=True)
    os.environ["BW_AGY_HOOKS"] = os.path.join(hooks_dir, "hooks.json")
    if "--no-hook" not in args:
        install.install_agy(os.environ["BW_AGY_HOOKS"], config["state_dir"])
    lead.guard.AGY_SPIKE_PASSED = "--no-spike" not in args
if "--fail-after-launch" in args:
    def _boom(self, pgid):
        with open(os.path.join(os.environ["FAKE_OUT"], "launched.pgid"), "w") as f:
            f.write(str(pgid))
        raise RuntimeError("injected failure after launch")
    runner.Context.give_terminal = _boom
if "--no-client" in args:
    from lead.guard import launch
    launch.HERE = tempfile.mkdtemp(prefix="bw-noclient-")
    atexit.register(shutil.rmtree, launch.HERE, ignore_errors=True)
if "--gate-refuses" in args:
    _reason = args[args.index("--gate-refuses") + 1]
    runner.gate.refuses = lambda config, state, profile, runtime, verify_key: _reason
    runner.gate.pin = lambda config, profile: "acting"  # only a pinned-acting profile is ever refused
if "--fail-in-poll" in args:
    def _poll(self, ctx):
        end = time.monotonic() + 20  # on a busy machine the fake lead may not have started yet
        while time.monotonic() < end and not any(n.endswith(".json") for n in os.listdir(os.environ["FAKE_OUT"])):
            time.sleep(0.05)
        raise RuntimeError("injected failure in the poll loop")
    runner.Session.poll_guard = _poll
if "--late-terminal" in args:  # bw loses the CPU right after it starts the lead
    _give = runner.Context.give_terminal
    def _late(self, pgid):
        time.sleep(2)
        _give(self, pgid)
    runner.Context.give_terminal = _late
if "--codex-check" in args:  # fake lead/codexcheck.check: these comma-joined flags, or "FAIL:<reason>"
    _spec = args[args.index("--codex-check") + 1]

    def _fake_check(*a, **k):
        if _spec.startswith("FAIL:"):
            raise runner.codexcheck.NotReady(_spec[5:])
        return [f for f in _spec.split(",") if f]
    runner.codexcheck.check = _fake_check
if "--verified" in args:
    runner._verified = lambda ctx, lead_name: True
    tempfile.tempdir = None  # honour TMPDIR from the environment
    _mkdtemp = tempfile.mkdtemp

    def _logged_mkdtemp(*a, **k):
        d = _mkdtemp(*a, **k)
        if k.get("prefix") == "bw-lead-":
            print(f"SCRATCH {d}", flush=True)
        return d
    tempfile.mkdtemp = _logged_mkdtemp
    if not shutil.which("sandbox-exec"):
        # Linux has no seatbelt. These tests are about the runner, not the sandbox: run the lead plain.
        def _plain_wrap(argv, grants, which, home, scratch, env, ports=None, allow_cwd=True):
            return (["/usr/bin/env", f"HOME={home}", f"TMPDIR={scratch}",
                     *[f"{k}={v}" for k, v in env.items()], *argv], lambda: None)
        runner.sandbox.wrap = _plain_wrap
if "--probe-lock-in-verify" in args:
    import json, subprocess

    def _probe_verified(ctx, lead_name):
        rt = ctx.config["leads"][lead_name]["runtime"]
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from lead.locks import RuntimeLock; "
                "print(RuntimeLock(sys.argv[2], sys.argv[3]).try_exclusive())")
        r = subprocess.run([sys.executable, "-c", code, str(ROOT), ctx.state, rt], capture_output=True, text=True)
        with open(os.path.join(os.environ["FAKE_OUT"], "verify-lock.jsonl"), "a") as f:
            f.write(json.dumps({"runtime": rt, "exclusive": r.stdout.strip()}) + "\n")
        return True
    runner._verified = _probe_verified
if "--fail-in-caps" in args:
    sessions = []
    _init, _read_caps = runner.Session.__init__, quota.read_caps

    def _session_init(self, *a, **k):
        sessions.append(self)
        _init(self, *a, **k)

    def _caps(*a, **k):
        if not sessions:
            return _read_caps(*a, **k)
        sessions[-1].proc.wait()  # the lead has exited and its group is gone
        raise RuntimeError("injected failure after the lead exited")
    runner.Session.__init__ = _session_init
    quota.read_caps = _caps
from lead import orca  # noqa: E402
from lead.proc import Result, run as real_run  # noqa: E402

orca.app_version = lambda *a, **k: "9.9.9-test"  # never the real app bundle
orca_payload = args[args.index("--orca-payload") + 1] if "--orca-payload" in args else None
orca_raise = "--orca-raise" in args

if "--count-refresh" in args:
    import json
    from lead import probes
    _refresh = probes.refresh

    def _counted(*a, **k):
        with open(os.path.join(os.environ["FAKE_OUT"], "refresh-calls.jsonl"), "a") as f:
            f.write(json.dumps({"plans": k.get("plans")}) + "\n")
        return _refresh(*a, **k)
    probes.refresh = _counted

if "--count-exit" in args:
    import json
    from lead import taskworktree
    _on_exit = taskworktree.on_exit

    def _counted_exit(*a, **k):
        with open(os.path.join(os.environ["FAKE_OUT"], "on-exit.jsonl"), "a") as f:
            f.write(json.dumps({"call": "on_exit"}) + "\n")
        return _on_exit(*a, **k)
    taskworktree.on_exit = _counted_exit


def fake_run(argv, timeout, **kw):
    if argv[:1] == ["gh"]:  # no runner test calls a real `gh` (the task worktree check at exit asks it)
        return Result(127, "", "gh: not found", False)
    if argv[:1] != ["orca"]:
        return real_run(argv, timeout, **kw)
    if orca_payload is None and not orca_raise:
        return Result(127, "", "orca: not found", False)
    import json
    with open(os.path.join(os.environ["FAKE_OUT"], "orca-calls.jsonl"), "a") as f:
        f.write(json.dumps({"argv": argv, "timeout": timeout}) + "\n")
    if orca_raise:
        raise OSError("injected failure reading Orca")
    with open(orca_payload) as f:
        return Result(0, f.read(), "", False)


sys.exit(runner.run(config, config["state_dir"], worktree, use=use, auto=auto, once=once,
                    adapters=adapters, backend="sandbox-exec", run=fake_run))
