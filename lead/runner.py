"""runner.py — `bw lead`: one locked, job-controlled lead session per worktree, switching on cap.

Job control: the lead runs in its own process group and gets the terminal's foreground; bw
ignores the terminal's job-control signals while it waits, and takes the terminal back when the
lead's group is gone. Stopping a lead: SIGTERM to the group, a grace period, SIGKILL, then
confirm the group is gone before anything else starts in the worktree.

Lock: an flock on state_dir/locks/<worktree-key>.lock, opened without truncation, whose
descriptor the lead inherits — the kernel holds the lock until bw AND the lead are gone, so a
crashed bw cannot let a second writable lead into the same worktree.

Inbox (lead/inbox.py): the lead publishes asks as files in BW_ASKS and reads answers from BW_INBOX,
a bw-owned file it cannot write. bw ingests asks at session start, about once a second while the
lead runs, and once more after the lead's group is gone (before a switch's handoff), under the
session that published them — except asks left over from an earlier session that never got
drained (bw crashed), which the session-start scan records under the new session. Triage
(lead/triage.py) judges new asks in the poll-loop drain only: a decision in the start, switch, or
exit drain would have no lead to act on it. It runs in a child killed at TRIAGE_KILL_S, at most
TRIAGE_PER_DRAIN per drain; an ask past that stays open, the safe state. Notices (all leads capped, a pinned lead capped, the guard
unreachable, an ingest problem) go to the same inbox.

Runtime lock (lead/locks.py): a shared flock on the lead's runtime, taken before that runtime's
verification is checked and passed to the lead the same way, so no update of the runtime lands
between the check and the launch it allows, or under the running lead. Released only once the
lead's group is gone. At the start bw waits for an update to finish; a mid-session switch tries for
about a second and, while an update holds it, stays on the current lead until a later poll.

Panels (panel/service.py): the lead writes panel requests in BW_PANEL and reads answers in
BW_PANEL_VIEW (lead/protocol/panel.md, rendered with literal paths). Every drain answers them and
schedules the worker; workers run in their own sessions and outlive a lead switch and `bw lead`
itself. bw prints nothing about panels: a problem is one `panel` notice in the inbox.
"""
import contextlib
import fcntl
import json
import math
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from . import claude_pane, containment, desktop, guard as guardpkg, inbox as inboxmod, orca as orcamod, pilimits, probes, proc, quota as quotamod, rotation, sandbox, startview, taskworktree, triage as triagemod, turns
from .handoff import build_handoff, checkpoint_dir, open_panels_section, protocol_text, split_prompt, write_first_prompt
from .guard import broker as brk, gate, judging, launch, trust as guard_trust
from .guard.launch import GuardUnavailable
from .guard.review import safe
from .locks import RuntimeLock
from .paths import ROOT, guarded as _guarded, locked_dir, read_json, write_json_atomic
from .projects import refuse_inside, resolve_project
from . import codexcheck, runtimes
from .runtimes import ADAPTERS

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "metrics"))
import store  # noqa: E402
from metrics import limits  # noqa: E402
from panel import channel as panel_channel, service as panelsvc, state as pstate  # noqa: E402

REFUSED, LOCKED, UNVERIFIED, NO_LEADS, ALL_CAPPED, GUARD_UNAVAILABLE, START_FAILED = 2, 3, 4, 5, 6, 7, 8
START_HEADER = "@bw start"  # bw start's summary in a new lead's first message (lead/startview.py)
INGEST_EVERY_S = 1.0
TRIAGE_PER_DRAIN = 2  # model calls in one drain: the poll loop waits at most this many times TRIAGE_KILL_S
TRIAGE_KILL_S = 3.0
TRY_LOCK_ATTEMPTS, TRY_LOCK_PAUSE_S = 5, 0.25  # a mid-session runtime-lock take: ~1 s before "held"
V0_SCOPE = ("v0: automatic switching for leads that report usage through the Claude Code statusline; "
            "for other leads record a cap with `bw cap <plan>`")


class Lock:
    """The worktree lock. The descriptor the lead inherits is read-only (flock needs no write
    access), so the lead cannot rewrite the metadata; bw writes it through its own descriptor."""

    def __init__(self, state, key):
        os.makedirs(os.path.join(state, "locks"), exist_ok=True)
        self.path = os.path.join(state, "locks", f"{key}.lock")
        self.fd = os.open(self.path, os.O_RDONLY | os.O_CREAT, 0o600)

    def acquire(self):
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def read(self):
        os.lseek(self.fd, 0, os.SEEK_SET)
        try:
            meta = json.loads(os.read(self.fd, 65536).decode() or "{}")
        except ValueError:
            return {}
        return meta if isinstance(meta, dict) else {}

    def write(self, meta):
        fd = os.open(self.path, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC)  # never passed to a lead
        try:
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps(meta).encode())
        finally:
            os.close(fd)


def _holder(path):
    try:
        with open(path) as f:
            h = json.load(f)
    except (OSError, ValueError):
        return {}
    return h if isinstance(h, dict) else {}


def lock_started(meta):
    """A lock's `started` when it is a time ctime can print; None otherwise (holder_line's rule).
    Every reader of lock metadata goes through this and escapes the text fields with `safe`."""
    started = meta.get("started") if isinstance(meta, dict) else None
    if not isinstance(started, (int, float)) or isinstance(started, bool) or not math.isfinite(started):
        return None
    try:
        time.ctime(started)
    except (ValueError, OverflowError, OSError):
        return None
    return float(started)


def holder_line(worktree, path):
    """Who holds a worktree lock, from its file, escaped; any malformed content says only that it is held."""
    h = _holder(path)
    since = lock_started(h)
    if since is None:
        return f"{worktree} is held by another bw lead"
    return (f"{worktree} already has a lead: {safe(h.get('lead'))} (bw pid {safe(h.get('pid'))}, "
            f"lead pid {safe(h.get('child'))}, since {time.ctime(since)})")


JOB_SIGNALS = (signal.SIGTTOU, signal.SIGTTIN, signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP)


def _child_setup(tty=None):
    """In the lead, before exec: its own process group, the terminal, and default job-control signals.
    The lead takes the terminal itself, because bw may not run again until the lead has started, and a
    lead without the terminal stops as soon as it changes the terminal's settings (SIGTTOU).
    bw ignores these signals while it waits, and an ignored disposition survives exec — without this
    reset the lead could not be interrupted or suspended from the keyboard."""
    os.setpgid(0, 0)
    if tty is not None:
        signal.signal(signal.SIGTTOU, signal.SIG_IGN)  # a background group stops on its own tcsetpgrp
        try:
            os.tcsetpgrp(tty, os.getpgrp())
        except OSError:
            pass
    for s in JOB_SIGNALS:
        signal.signal(s, signal.SIG_DFL)


class Session:
    """One running lead: the child process and its group."""

    def __init__(self, ctx, lead_name, handoff):
        self.ctx, self.lead_name = ctx, lead_name
        self.lead = ctx.config["leads"][lead_name]
        self.adapter = ctx.adapters[self.lead["runtime"]]
        self.id = uuid.uuid4().hex[:12]
        self.head = ctx.git_head()
        cp_dir = checkpoint_dir(ctx.state, ctx.project.worktree_key)
        os.makedirs(cp_dir, exist_ok=True)
        self.broker, self._guard_done = None, False
        self.proc = None
        self.markers_path = os.path.join(cp_dir, "guard-unreachable")
        self.marker_notice_sent = False
        key = ctx.project.worktree_key
        self.request_dir, self.view_root = pstate.request_dir(ctx.state, key), pstate.view_root(ctx.state, key)
        self._panel_setup(ctx)
        # Computed once, before _guard_start and _launch: the prompt and the guard's rule context
        # (Plan 8) must name the same helper path and the same BW_* values.
        self.wait_path = os.path.realpath(os.path.join(self.view_root, "bw-panel-wait"))
        self.lead_env = {"BW_CHECKPOINT": os.path.join(cp_dir, "checkpoint.md"),
                         "BW_ASKS": inboxmod.asks_dir(ctx.state, key), "BW_INBOX": inboxmod.view_path(ctx.state, key),
                         "BW_PANEL": self.request_dir, "BW_START": startview.path(ctx.state, key)}
        try:
            inboxmod.write_view(ctx.state, ctx.project.worktree_key)
        except OSError as e:
            ctx.say(f"bw: the inbox answers file could not be written ({type(e).__name__})")
        self.drain(ctx)  # asks left by an earlier session that never got drained: recorded under this one
        try:
            client_dir = self._guard_start(ctx) if _guarded(self.lead) else None
            self._launch(ctx, lead_name, handoff, cp_dir, client_dir)
        except BaseException:
            self._abort(ctx)
            raise

    def _panel_setup(self, ctx):
        """The request dir (no link followed), the view root, and the wait helper copied into it
        (a copy, not a link: the helper finds panels beside its own real path). A problem is one
        `panel` notice; it never stops `bw lead`."""
        notice = _panel_notice(ctx)
        problem = panel_channel.ensure_request_dir(ctx.state, ctx.project.worktree_key)
        if problem:
            notice("panel", problem, key="requests")  # the drain's key: one notice, not two
        tmp = os.path.join(self.view_root, f".bw-panel-wait.{os.getpid()}.tmp")
        try:
            pstate.ensure_dir(ctx.state, self.view_root)
            if os.path.lexists(tmp):
                os.unlink(tmp)
            shutil.copyfile(os.path.join(ROOT, "bin", "bw-panel-wait"), tmp)
            os.chmod(tmp, 0o444)
            os.replace(tmp, os.path.join(self.view_root, "bw-panel-wait"))
        except OSError as e:
            try:
                if os.path.lexists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
            notice("panel", f"the panel wait helper could not be installed ({type(e).__name__}); "
                            "the lead can still read status.json", key="view")

    def _launch(self, ctx, lead_name, handoff, cp_dir, client_dir):
        system = self.adapter.system_protocol
        protocol = protocol_text(ctx.config, ctx.project.profile, self.request_dir, self.view_root, self.wait_path,
                                 system=system)
        # bw start's summary, once (lead/startview.py): after any handoff, which must stay first.
        summary = startview.take_unread(ctx.state, ctx.project.worktree_key)
        if summary:
            block = (f"{START_HEADER}\nThis is bw start's summary. The user already sees this message, so do not "
                     f"repeat the summary. Reply in one short line, then wait for the user. Take no action on it.\n\n{summary}")
            handoff = f"{handoff}\n\n{block}" if handoff else block
        system_prompt, prompt = split_prompt(handoff, protocol, system)
        argv_prompt = prompt
        if self.adapter.prompt_mode == "file":
            path = write_first_prompt(ctx.state, ctx.project.worktree_key, prompt)
            ctx.say(f"bw: paste the first prompt from {path} into the lead")
            argv_prompt = None
        # The live pane check, before every lead (lead/claude_pane.py): bounded, nonfatal, one line only when
        # it acts. Claude Code reads the pane's files in place from bw's checkout at each session start, so
        # a checkout that this lead could change loses the pane on any runtime; only a claude-code lead also
        # gets it installed or updated. run() already refused a bw inside the project.
        claude_pane.ensure(ctx.config, say=ctx.say, project=ctx.project, install=self.lead["runtime"] == "claude-code")
        # pi gets the checkpoint dir through bw sandbox grants; self-contained runtimes whose
        # own sandbox stops at the worktree (Codex, agy) get it as an extra writable dir. The panel
        # request dir is inside it, so it needs no grant of its own.
        extra = {"system_prompt": system_prompt} if system else {}
        if self.lead["runtime"] == "agy" and runtimes.bypass_by_bw(self.lead):  # its private gemini dir, freshly seeded
            from . import agyhome
            try:
                agyhome.seed(ctx.state, ctx.project.worktree_key, worktree=ctx.project.worktree)
            except OSError as e:  # includes seats.verify.Tampered: a planted link in bw's state
                raise GuardUnavailable(f"the agy lead's private gemini dir could not be rebuilt ({e}); "
                                       f"refusing to start {self.lead_name}")
            extra["state"] = ctx.state
            extra["worktree"] = ctx.project.worktree
        if _codex_bypass(ctx, self.lead):  # again, right before the fork: the worktree may have changed since
            extra["mcp_off"] = codexcheck.check(ctx.config, ctx.state, ctx.project, self.lead, ctx.backend, run=ctx.run)
        contained = runtimes.containment(self.lead, self.adapter)
        argv = self.adapter.argv(self.lead, argv_prompt, [cp_dir] if contained == "self" else [],
                                 client_dir=client_dir, **extra)
        # Every BW_GUARD_* in bw's own environment is stale for this lead; only a guarded session's
        # own values (below) are real.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BW_GUARD_", "BW_TRIAGE"))}
        env.update(self.lead_env, BW_SESSION=self.id, BW_PANEL_VIEW=self.view_root)
        mode = self.triage_mode(ctx)
        if mode != "off" and self.lead["runtime"] == "claude-code":
            env.update(BW_TRIAGE_HOOK=os.path.join(ROOT, "lead", "triage_hook.py"),
                       BW_TRIAGE_CONFIG=json.dumps({"mode": mode, **triage_cfg(ctx)}))
        if self.broker is not None:
            env.update(BW_GUARD_SOCKET=self.broker.sock_path, BW_GUARD_TOKEN=self.broker.token,
                       BW_GUARD_MODE=self.broker.mode, BW_GUARD_DIR=client_dir, BW_GUARD_MARKERS=self.markers_path)
        self.cleanup = lambda: None
        if contained == "bw":
            rg = runtimes.grants_for(self.adapter, self.lead, ctx.state, client_dir=client_dir,
                                     worktree=ctx.project.worktree)
            home = os.path.expanduser("~")
            if rg.private_home:
                home = os.path.join(ctx.state, "homes", ctx.project.worktree_key)
                os.makedirs(home, exist_ok=True)
                _link_git_identity(home)
                rg = rg._replace(write=list(rg.write) + [home])
            scratch = os.path.realpath(tempfile.mkdtemp(prefix="bw-lead-"))
            grants = sandbox.lead_grants(ctx.project, rg, ctx.state)
            argv, drop_profile = sandbox.wrap(argv, grants, runtimes.backend_for(self.lead, ctx.backend), home, scratch, rg.env,
                                              sandbox.denied_ports(ctx.config))

            def cleanup():  # idempotent: the nono profile, then the session's scratch dir
                drop_profile()
                shutil.rmtree(scratch, ignore_errors=True)
            self.cleanup = cleanup
        self.argv = argv
        try:
            self.proc = subprocess.Popen(argv, cwd=ctx.project.worktree, env=env, pass_fds=ctx.pass_fds(),
                                         preexec_fn=lambda: _child_setup(ctx.tty))
        except BaseException:
            ctx.take_terminal()  # the child took it before its exec failed
            raise
        self.pgid = self.proc.pid
        if self.broker is not None:
            self.broker.serve()  # started only now: no thread of ours exists while preexec_fn runs
        ctx.give_terminal(self.pgid)
        model, resolved = quotamod.lead_model(ctx.state, self.lead)
        ctx.log({"type": "session", "phase": "start", "project": ctx.project.worktree_key, "session_id": self.id,
                 "worktree": ctx.project.worktree, "lead": lead_name, "runtime": self.lead["runtime"],
                 "model": model, "resolved": resolved, "plan": self.lead["plan"],
                 "autonomy": {"requested": self.lead.get("autonomy") if self.lead.get("autonomy_source") == "config" else None,
                              "effective": self.lead.get("autonomy", "unknown")},
                 **({"guard_version": self.broker.guard_v} if self.broker is not None else {})})
        ctx.lock.write({"pid": os.getpid(), "child": self.proc.pid, "lead": lead_name, "session_id": self.id,
                        "worktree": ctx.project.worktree, "started": time.time()})

    def _guard_start(self, ctx):
        """Clients copied where no lead can write, stale markers reported, the socket bound and
        self-tested, then paused so no thread of ours is alive when the lead is forked."""
        gdir = os.path.join(ctx.state, "guard", ctx.project.worktree_key)
        try:
            os.makedirs(gdir, mode=0o700, exist_ok=True)
            for name in ("hook.py", "hook.sh", "pi_guard.ts"):
                # a random, exclusive temp name: a link planted at a guessable one is never followed
                fd, tmp = tempfile.mkstemp(dir=gdir, prefix=f".{name}.", suffix=".tmp")
                try:
                    with os.fdopen(fd, "wb") as out, open(os.path.join(launch.HERE, name), "rb") as src:
                        shutil.copyfileobj(src, out)
                    os.chmod(tmp, 0o444)
                    os.replace(tmp, os.path.join(gdir, name))
                except BaseException:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
                    raise
        except OSError as e:
            raise GuardUnavailable(f"guard cannot start: the guard clients could not be installed ({e})")
        stale = launch.read_markers(self.markers_path)
        if stale:
            line = launch.marker_notice(stale, "in the previous session")
            ctx.say(line)
            ctx.notice("guard-unreachable", line[len("bw: "):])
        if os.path.lexists(self.markers_path):
            launch.clear_markers(self.markers_path)
        rt = self.lead["runtime"]
        profile = ctx.project.profile
        # before the broker: the gate's mode is the broker's (G-n). A pinned-shadow profile never acts,
        # so it does not pay for the guard key (the runtime's version call)
        key = _guard_key(ctx, rt, self.lead) if gate.pin(ctx.config, profile) != "shadow" else None
        mode, gate_said = self._guard_mode(ctx, profile, rt, key)
        version = containment._first_line(self.adapter.version_argv)
        session = {"session_id": self.id, "project": ctx.project.worktree_key, "profile": profile,
                   "lead": self.lead_name, "runtime": rt, "runtime_version": version}
        token = secrets.token_hex(16)
        try:
            rules_ctx = launch.rule_context(ctx.project, ctx.config["profiles"][profile], self.head,
                                            checkpoint_dir=checkpoint_dir(ctx.state, ctx.project.worktree_key),
                                            lead_env=self.lead_env, panel_wait=self.wait_path)
            gcfg = guardpkg.guard_for(ctx.config, rt, profile)
            model = gcfg["model"]
            judge = None  # no model: a gray call is recorded at once, before the reply
            if model:
                judge = judging.JudgeRunner(gcfg, ctx.project.worktree, rules_ctx.home)
            self.broker = brk.Broker(ctx.state, gdir, token, mode, session, rules_ctx,
                                     judge_model=model, judge=judge, notice=_guard_notice(ctx),
                                     snapshot=learned_snapshot(ctx, profile, rt))
            self.broker.bind()
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            raise GuardUnavailable(f"guard cannot start: {e}")
        self.broker.serve()
        err, note = launch.self_test(self.broker, rt, gdir, token, mode, ctx.project.worktree, ctx.state)
        if note:
            ctx.say(note)
        if err:
            raise GuardUnavailable(f"{err}; refusing to start {self.lead_name}")
        self.broker.pause()
        if key is not None and not gate_said and not containment.is_verified(ctx.state, rt, key, store=gate.VERIFY_STORE):
            ctx.say(f"bw: the {rt} guard is not verified on this version; run `bw guard verify {rt}`")
        return gdir

    def _guard_mode(self, ctx, profile, rt, key):
        """(mode, said) from the gate, before the fork: its line through ctx.say, its event through
        ctx.log. A refusal raises GuardUnavailable (exit 7). A gate failure runs shadow and says so."""
        try:
            o = gate.decide(ctx.config, ctx.state, profile, rt, key, time.time())
        except Exception as e:
            ctx.say(f"bw: the guard gate failed ({type(e).__name__}: {safe(e)}); the guard runs shadow")
            return "shadow", False
        if o.refuse:
            raise GuardUnavailable(f"{o.line}; refusing to start {self.lead_name}")
        if o.line:
            ctx.say(o.line)
        if o.event:
            ctx.log(o.event)
        return o.mode, bool(o.line) and gate.pin(ctx.config, profile) != "shadow"  # a pinned-shadow line never names the key

    def _abort(self, ctx):
        """A failure while starting: once the lead exists it must stop too (the broker going away
        under a running lead would leave it unguarded); before the fork only the broker needs to,
        and the sandbox profile and scratch dir a failed launch left behind."""
        try:
            if self.proc is not None:
                try:
                    self.stop(5)
                finally:
                    ctx.take_terminal()
            elif getattr(self, "cleanup", None) is not None:
                self.cleanup()
        finally:
            if self.broker is not None:
                self.broker.stop()
                self.broker = None

    def poll_guard(self, ctx):
        if self.broker is not None and not self.marker_notice_sent:
            lines = launch.read_markers(self.markers_path)
            if lines:
                line = launch.marker_notice(lines, "this session")
                ctx.say(line, alert=True)
                ctx.notice("guard-unreachable", line[len("bw: "):])
                self.marker_notice_sent = True

    def triage_mode(self, ctx):
        return ctx.config.get("triage", {}).get("mode", {}).get(ctx.project.profile, "off")

    def drain(self, ctx, triage=False):
        """Ingest every ask in the worktree's asks dir under this session's identity — this lead's,
        and at session start any an earlier session left undrained. `triage`: also judge them; only
        the poll loop passes it. Never raises."""
        key = ctx.project.worktree_key
        mode = self.triage_mode(ctx)
        receipts = mode != "off" and self.lead["runtime"] == "claude-code"
        try:
            recs, problem = inboxmod.ingest(ctx.state, key, ctx.project.worktree, self.lead_name, self.id,
                                            receipts=receipts)
        except Exception as e:  # ingest does not raise by contract; a bug in it must not stop the lead
            recs, problem = [], f"inbox: ingest failed ({type(e).__name__})"
        calls = 0
        for r in recs:
            ctx.log({"type": "ask", "id": r["id"], "project": key, "session_id": self.id, "from": self.lead_name})
            if r.get("source") == "session":
                self._log_triage(ctx, r, "session", "shadow" if r.get("shadow") else "acting",
                                 {"verdict": "decide", "scores": r.get("scores")})
                if not r.get("shadow"):
                    self._say_decided(ctx, r)
                continue
            why = "truncated" if r.get("truncated") else triagemod.prefilter(r["text"])
            if triage and mode != "off":
                if why is not None:
                    self._log_triage(ctx, r, "inbox", mode, {"verdict": "ask", "reason": why})
                elif calls < TRIAGE_PER_DRAIN:
                    calls += 1
                    if self._triage(ctx, r, mode):
                        continue
            ctx.say(f"bw: {self.lead_name} asks [{r['id']}]: {inboxmod.first_line(r['text'])} — "
                    f"answer with bw answer {r['id']} \"…\"", alert=True)
        if problem and ctx.notice("inbox", problem):
            ctx.say(f"bw: {problem}")
        notice = _panel_notice(ctx)
        lead = {"name": self.lead_name, "runtime": self.lead.get("runtime"), "model": self.lead.get("model"),
                "plan": self.lead.get("plan")}
        try:  # panel requests and the scheduler: prints nothing (Design decision 11)
            panelsvc.drain(ctx.config, ctx.state, ctx.project, ctx.panels, lead=lead, session_id=self.id, notice=notice)
        except Exception as e:  # drain does not raise by contract; a bug in it must not stop the lead
            notice("panel", f"the panel drain failed ({type(e).__name__})", key=type(e).__name__)

    def _triage(self, ctx, rec, mode):
        """Judge one ask; True when no one needs telling that it is waiting for an answer."""
        try:
            v = judge_child(triage_cfg(ctx), rec["text"])
            self._log_triage(ctx, rec, "inbox", mode, v)
            if v.get("failed") and ctx.notice("triage", f"triage could not judge a question ({v['reason']}); "
                                                        "questions are reaching you as usual"):
                ctx.say(f"bw: triage could not judge a question ({safe(v['reason'])})")
            if v["verdict"] != "decide":
                return False
            if mode != "acting":
                inboxmod.note_verdict(ctx.state, rec["id"], v["verdict"], v.get("scores"))
                return False
            if inboxmod.triage_answer(ctx.state, rec["id"], v.get("scores")) is None:
                return True  # the user answered while the model was thinking
        except Exception as e:  # noqa: BLE001 — triage never stops a lead; the ask stays as it was recorded
            ctx.say(f"bw: triage failed ({type(e).__name__}); the question stands")
            return False
        self._say_decided(ctx, rec)
        try:
            inboxmod.write_view(ctx.state, ctx.project.worktree_key)
        except OSError as e:  # the decision is recorded; the file catches up at the next write
            ctx.say(f"bw: the inbox answers file could not be written ({type(e).__name__}); tell the lead to carry on",
                    alert=True)
        return True

    def _say_decided(self, ctx, rec):
        ctx.say(f"bw: decided [{rec['id']}] without you: {inboxmod.first_line(rec['text'])} — "
                f"reverse with bw answer {rec['id']} \"…\"")

    def _log_triage(self, ctx, rec, source, mode, v):
        ctx.log({"type": "triage", "id": rec["id"], "project": ctx.project.worktree_key, "session_id": self.id,
                 "lead": self.lead_name, "source": source, "mode": mode, "verdict": v["verdict"],
                 "reason": v.get("reason"), "failed": bool(v.get("failed")), "scores": v.get("scores"),
                 "cost": v.get("cost")})

    def finish_guard(self, ctx):
        """Stop the broker and log the guard event; call before logging `session end`."""
        if self.broker is None or self._guard_done:
            return
        self._guard_done = True
        self.broker.stop()
        lines = launch.read_markers(self.markers_path)
        launch.clear_markers(self.markers_path)
        c = self.broker.counts()
        by = c["decisions"]
        ctx.log({"type": "guard", "session_id": self.id, "project": ctx.project.worktree_key,
                 "profile": ctx.project.profile, "lead": self.lead_name, "runtime": self.lead["runtime"],
                 "mode": self.broker.mode, "guard_version": self.broker.guard_v, "rules_version": self.broker.rules_v,
                 "calls": c["calls"], "decisions": {k: by.get(k, 0) for k in ("allow", "ask", "block")},
                 "gray": c["gray"], "unreachable": len(lines), "latency_ms": c["latency_ms"], "judge": c["judge"],
                 "learned": c["learned"]})

    def group_alive(self):
        try:
            os.killpg(self.pgid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def stop(self, grace):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.pgid, sig)
            except ProcessLookupError:
                break
            deadline = time.time() + (grace if sig == signal.SIGTERM else 5)
            while time.time() < deadline:
                self.proc.poll()
                if not self.group_alive():
                    break
                time.sleep(0.05)
            if not self.group_alive():
                break
        self.proc.wait()
        if self.group_alive():
            raise RuntimeError(f"lead process group {self.pgid} survived SIGKILL; refusing to start another lead")
        self.cleanup()


HELD_MAX = 200  # lines kept while a lead owns the terminal; questions stay in the inbox past it


class Context:
    def __init__(self, config, state, project, lock, adapters, backend, out):
        self.config, self.state, self.project, self.lock = config, state, project, lock
        self.adapters, self.backend, self.out = adapters, backend, out
        self.tty = sys.stdin.fileno() if sys.stdin.isatty() else None
        self.runtime_lock = None
        self.panels = panelsvc.Jobs()  # one per `bw lead` run: workers outlive a lead switch
        self.notice_failed = False
        self.cap_signal_failed = False
        # Lines said while a lead owns the terminal. A full-screen lead (Claude Code, Codex) draws over
        # them, and the user's typing lands on top: they wait here and print when bw has the terminal back.
        self._held = None
        self.notify = desktop.notify
        self.run = proc.run
        self._notifiers = []  # started notifier processes, reaped at each say and when the terminal comes back

    def pass_fds(self):
        return (self.lock.fd,) + ((self.runtime_lock.fd,) if self.runtime_lock is not None else ())

    def take_runtime_lock(self, lead_name):
        """A shared lock on the lead's runtime; blocks (saying so once) while that runtime is
        being updated. For the start, where there is nothing else to do meanwhile."""
        rt = self.config["leads"][lead_name]["runtime"]
        lk = RuntimeLock(self.state, rt)
        if not lk.try_shared():
            self.say(f"bw: waiting for the {rt} update to finish")
            lk.shared()
        return lk

    def try_runtime_lock(self, lead_name):
        """The shared lock without blocking for long (the poll loop must keep running); None while
        held. A few tries over about a second: the registry takes the lock exclusively for an
        instant to see whether a runtime is in use, and that must not cost a whole poll."""
        lk = RuntimeLock(self.state, self.config["leads"][lead_name]["runtime"])
        for attempt in range(TRY_LOCK_ATTEMPTS):
            if lk.try_shared():
                return lk
            if attempt + 1 < TRY_LOCK_ATTEMPTS:
                time.sleep(TRY_LOCK_PAUSE_S)
        lk.release()
        return None

    def release_runtime_lock(self):
        if self.runtime_lock is not None:
            self.runtime_lock.release()
            self.runtime_lock = None

    def say(self, msg, alert=False):
        """A line for the user. While a lead owns the terminal it is held, and printed when the terminal
        comes back; `alert` (a question that waits for the user) also sends a desktop notification."""
        if self._held is None:
            print(msg, file=self.out, flush=True)
            return
        if len(self._held) < HELD_MAX:
            self._held.append(msg)
        elif len(self._held) == HELD_MAX:
            self._held.append("bw: (more lines were dropped; `bw inbox` lists the questions)")
        self._notifiers = desktop.reap(self._notifiers)
        if alert:
            p = self.notify("bw", msg[len("bw: "):] if msg.startswith("bw: ") else msg)
            if p is not None:
                self._notifiers.append(p)

    def notice(self, kind, text, key=None):
        """A bw notice in the inbox; the record, or None when one is already open. Never raises."""
        try:
            return inboxmod.notice(self.state, self.project.worktree_key, kind, text, key=key)
        except OSError as e:
            if not self.notice_failed:
                self.say(f"bw: the inbox could not be written ({type(e).__name__}); notices go only here",
                         alert=True)
                self.notice_failed = True
            return None

    def open_item_texts(self):
        """This worktree's open inbox items for the handoff, escaped and bounded."""
        try:
            return inboxmod.handoff_items(self.state, self.project.worktree_key)
        except OSError:
            return []

    def log(self, ev):
        store.append(store.log_path(self.config), ev)

    def git_head(self):
        r = subprocess.run(["git", "-C", self.project.worktree, "rev-parse", "HEAD"], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None

    def give_terminal(self, pgid):
        if self.tty is not None:
            if self._held is None:
                self._held = []
            try:
                os.tcsetpgrp(self.tty, pgid)
            except OSError:
                pass

    def take_terminal(self):
        if self.tty is not None:
            try:
                os.tcsetpgrp(self.tty, os.getpgrp())
            except OSError:
                pass
        held, self._held = self._held, None
        self._notifiers = desktop.reap(self._notifiers)
        if held:
            print("bw: while the lead ran:", file=self.out, flush=True)
            for line in held:
                print(f"  {line}", file=self.out, flush=True)


def _guard_notice(ctx):
    """The guard judge's notice callback: straight to the inbox, never printing (R12). Not ctx.notice,
    which prints into the lead's terminal when the inbox cannot be written. A failure raises here;
    Broker._notice catches it and writes an `error` record instead."""
    def notice(kind, text):
        inboxmod.notice(ctx.state, ctx.project.worktree_key, kind, text)
    return notice


def _panel_notice(ctx):
    """A `panel` notice in the inbox that never prints and never raises (an inbox OSError is
    dropped). Not ctx.notice: that prints a line through ctx.say when the inbox cannot be written."""
    def notice(kind, text, key=None):
        try:
            inboxmod.notice(ctx.state, ctx.project.worktree_key, kind, text, key=key)
        except OSError:
            pass
    return notice


def _open_lines(ctx):
    """The worktree's unfinished panels for a handoff. When they cannot be read: one `panel`
    notice and []; a handoff never fails on panel state."""
    try:
        return panelsvc.open_lines(ctx.state, ctx.project.worktree_key)
    except Exception as e:  # noqa: BLE001
        _panel_notice(ctx)("panel", f"the open panels could not be read for the handoff ({type(e).__name__})",
                           key="open-lines")
        return []


def _link_git_identity(home):
    """A private HOME still commits as the user: link the user's git config into it (read-only
    to the lead by the sandbox's read grant)."""
    for rel in (".gitconfig", os.path.join(".config", "git")):
        src, dst = os.path.expanduser(os.path.join("~", rel)), os.path.join(home, rel)
        if os.path.exists(src) and not os.path.lexists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.symlink(src, dst)


def _pins_path(state):
    return os.path.join(state, "leads.json")


def read_pin(state, key):
    return (read_json(_pins_path(state), {}) or {}).get(key)


def write_pin(state, key, lead):
    with locked_dir(os.path.join(state, "pins.lock.d")):  # other worktrees update the same file
        pins = read_json(_pins_path(state), {}) or {}
        if lead:
            pins[key] = lead
        else:
            pins.pop(key, None)
        write_json_atomic(_pins_path(state), pins)


class LeadNameError(ValueError):
    def __init__(self, msg, unknown=False):
        super().__init__(msg)
        self.unknown = unknown  # no lead matched (several matching is not unknown)


def resolve_lead(leads, word):
    """The lead a word names, from the config only: the exact name; else the one lead that has a
    dash-separated name part equal to the word (`neon` -> `agy-neon`) or runs on the runtime the word
    names (`codex` -> the codex lead). LeadNameError when none or several match."""
    if word in leads:
        return word
    found = sorted({n for n in leads if word in n.split("-")}
                   | {n for n, lead in leads.items() if (lead or {}).get("runtime") == word})
    if len(found) == 1:
        return found[0]
    if found:
        raise LeadNameError(f"{word!r} matches several leads ({', '.join(found)}); name one")
    raise LeadNameError(f"no lead named {word!r}; leads: {', '.join(sorted(leads)) or 'none configured'}", unknown=True)


def triage_cfg(ctx):
    t = ctx.config["triage"]
    return {"model": t["model"], "key_env": t["key_env"], "thresholds": t["thresholds"],
            "routing": limits.routing(limits.for_profile(ctx.config, ctx.project.profile))}


def judge_child(cfg, text):
    """lead/triage.py in a child killed at TRIAGE_KILL_S, so a stalled reply cannot hold the poll loop."""
    with tempfile.TemporaryFile("w+") as f:
        json.dump({"text": text, "config": cfg}, f)
        f.seek(0)
        r = proc.run([sys.executable, "-I", os.path.join(ROOT, "lead", "triage.py")], TRIAGE_KILL_S, stdin=f)
    if r.timed_out:
        return {"verdict": "ask", "reason": "timeout", "failed": True}
    try:
        v = json.loads(r.out)
    except ValueError:
        return {"verdict": "ask", "reason": "no verdict", "failed": True}
    return v if isinstance(v, dict) and v.get("verdict") in ("decide", "ask") else \
        {"verdict": "ask", "reason": "no verdict", "failed": True}


CODEX_RECHECK_S = 60


def _codex_bypass(ctx, lead):
    return lead["runtime"] == "codex" and runtimes.bypass_by_bw(lead)


def _codex_ready(ctx, lead_name):
    """Why a Codex bypass lead cannot start (None when it can or is not one): checked before the current
    lead stops, so a failure keeps it (lead/codexcheck.py). The launch checks again just before it forks."""
    lead = ctx.config["leads"][lead_name]
    if not _codex_bypass(ctx, lead):
        return None
    failed = getattr(ctx, "codex_failed", {})
    ctx.codex_failed = failed
    last = failed.get(lead_name)
    if last and time.time() - last[0] < CODEX_RECHECK_S:  # rotation polls often; the check runs codex 3 times
        return last[1]
    try:
        codexcheck.check(ctx.config, ctx.state, ctx.project, lead, ctx.backend, run=ctx.run)
    except (codexcheck.NotReady, OSError, ValueError) as e:
        failed[lead_name] = (time.time(), str(e))
        return str(e)
    failed.pop(lead_name, None)
    return None


def _limits_ready(ctx, lead_name):
    """Why model_limits stops this lead, else None. A weak pi config under bw's default alone is one warning."""
    why, warning = pilimits.check(ctx.config, ctx.state, ctx.config["leads"][lead_name], ctx.project.profile)
    told = getattr(ctx, "limits_told", None)
    if not isinstance(told, set):
        told = ctx.limits_told = set()
    if warning and lead_name not in told:
        told.add(lead_name)
        ctx.say(f"bw: {lead_name}: {warning}")
    return why


def _launch_ready(ctx, lead_name):
    return _limits_ready(ctx, lead_name) or _guard_ready(ctx, lead_name) or _codex_ready(ctx, lead_name)


def learned_snapshot(ctx, profile, runtime):
    """The session's learned rules (guard learned rules, part 2). The log's bytes are read under its append
    lock, so the offset is the log size at that moment, at a line boundary; they are parsed after the lock
    is released. A cut last line or any failure gives no learned rules this session (the judge decides),
    with one line saying so."""
    from .guard import learn, record
    box = {}

    def read(data, size):
        box["v"] = (data, size)
        return None
    try:
        record.append_checked(ctx.state, read)
        data, size = box["v"]
        if data and not data.endswith(b"\n"):
            ctx.say("bw: the guard log ends in a cut line; learned rules are off for this session")
            return learn.EMPTY
        loaded = record.fold_events(*record.store.parse_events(data))
        if not any(r["action"] == "accept" for r in loaded["rules"]):
            return learn.Snapshot({}, {}, size)
        if loaded["warnings"]:  # a skipped line may be the stop or wrong mark that revoked a rule
            ctx.say(safe(f"bw: learned rules are off for this session: the guard log has a line bw skipped "
                         f"({loaded['warnings'][0]}); fix or remove it in {record.path(ctx.state)}"))
            return learn.EMPTY
        return learn.snapshot(loaded, gate.current_key(ctx.config, profile, runtime), ctx.project.worktree_key,
                              size, learn.eval_vectors(ctx.project.worktree))
    except Exception as e:  # noqa: BLE001 - no learned rules is the safe result of any failure here
        ctx.say(safe(f"bw: learned rules are off for this session ({e})"))
        return learn.EMPTY


def _guard_ready(ctx, lead_name):
    """Why a guarded lead cannot start (None when it can or is not guarded)."""
    lead = ctx.config["leads"][lead_name]
    if not _guarded(lead):
        return None
    why = guard_trust.layout_problem(ctx.state, ctx.project)
    if why:
        return why
    if lead["runtime"] == "agy" and not runtimes.bypass_by_bw(lead):  # unreachable today: agy guard is bw-contained
        return "a guarded agy lead runs under bw sandbox with its own gemini dir; this lead does not"
    sock = os.path.join(ctx.state, "guard", ctx.project.worktree_key, "sock")
    n = len(os.fsencode(sock))
    if n > brk.MAX_PATH:
        return f"guard socket path is {n} bytes, over the {brk.MAX_PATH}-byte limit: {sock}"
    # a pinned-acting profile on an unverified guard key: refused here, so a cap switch stays put (G-q).
    # Only a pinned-acting profile can be refused, so only it computes the guard key.
    if gate.pin(ctx.config, ctx.project.profile) != "acting":
        return None
    return gate.refuses(ctx.config, ctx.state, ctx.project.profile, lead["runtime"], _guard_key(ctx, lead["runtime"], lead))


def _guard_key(ctx, runtime, lead=None):
    ad = ctx.adapters[runtime]
    return containment.guard_key(runtime, ad.version_argv, runtimes.backend_for(lead, ctx.backend), ad.guard_hook_files(),
                                 ports=sandbox.denied_ports(ctx.config))


def _take_cap_signal(ctx, state, key):
    """True when the lead dropped `cap-signal` and bw removed it. The checkpoint dir is the lead's:
    anything there (a directory, a non-empty one) that cannot be removed is one notice, not a crash,
    and not a cap."""
    sig = os.path.join(checkpoint_dir(state, key), "cap-signal")
    if not os.path.lexists(sig):
        return False
    try:
        if os.path.isdir(sig) and not os.path.islink(sig):
            os.rmdir(sig)
        else:
            os.remove(sig)
        return True
    except OSError as e:
        if not ctx.cap_signal_failed:
            ctx.cap_signal_failed = True
            text = f"cap-signal could not be removed ({type(e).__name__}); it is ignored"
            ctx.say(f"bw: {text}")
            ctx.notice("inbox", text)
        return False


def _verified(ctx, lead_name):
    lead = ctx.config["leads"][lead_name]
    ad = ctx.adapters[lead["runtime"]]
    if runtimes.containment(lead, ad) != "bw":
        return True
    key = containment.verification_key(lead["runtime"], ad.version_argv, runtimes.backend_for(lead, ctx.backend),
                                       ports=sandbox.denied_ports(ctx.config),
                                       grants=runtimes.verify_flags_for(ad, lead, ctx.state))
    return containment.is_verified(ctx.state, lead["runtime"], key)


def _spec(config, name):
    """A lead as a `lead` event names it; None for no lead."""
    if not name:
        return None
    ld = config["leads"][name]
    return {"lead": name, "runtime": ld["runtime"], "model": ld["model"]}


def _logged_quota(q):
    """Arbitrated quota for a lead event: Orca's cross-check reading is display only, not logged."""
    return {plan: {k: v for k, v in a.items() if k != "cross_check"} if isinstance(a, dict) else a
            for plan, a in q.items()}


def run(config, state, cwd, use=None, auto=False, adapters=None, backend=None, out=None,
        run=proc.run, bw_path=None, once=False):
    """`use` pins that lead for this worktree; with `once` it leads this session only and no pin is
    written (`bw start <lead>`)."""
    out = out or sys.stdout
    adapters = adapters or ADAPTERS
    project = resolve_project(cwd, config)
    refusal = refuse_inside(project, bw_path or os.path.join(ROOT, "bin", "bw"), config.get("path"))
    if refusal:
        print(f"bw: {refusal}", file=out)
        return REFUSED
    profile = config["profiles"][project.profile]
    if not profile["lead_order"] and not use:
        print(f"bw: no leads configured for profile {project.profile}", file=out)
        return NO_LEADS
    lock = Lock(state, project.worktree_key)
    if not lock.acquire():
        print(f"bw: {holder_line(project.worktree, lock.path)}", file=out)
        return LOCKED
    ctx = Context(config, state, project, lock, adapters, backend or sandbox.backend(), out)
    ctx.run = run
    stale = lock.read()
    if stale.get("session_id") and isinstance(stale["session_id"], str):
        ctx.log({"type": "session", "phase": "end", "project": project.worktree_key,
                 "session_id": stale["session_id"], "reason": "lost"})
        lock.write({})  # recorded once; an early exit below must not leave it to be logged again
    if use and not once:
        write_pin(state, project.worktree_key, use)
    elif auto:
        write_pin(state, project.worktree_key, None)
    # a one-run lead stays `pinned` for every decision of this session: start, running, and boundary
    pinned = use if use and once else read_pin(state, project.worktree_key)
    rot = config["rotation"]
    poll_s = float(os.environ.get("BW_PROBE_SECONDS", rot["probe_every_min"] * 60))
    grace = float(os.environ.get("BW_STOP_GRACE", 10))
    for s in JOB_SIGNALS:
        signal.signal(s, signal.SIG_IGN)

    def now_state():
        # per-plan arbitrated quota; caps past their reset are cleared once a fresh reading (or
        # the expiry window) says so, and the rest stay included: a plan that was capped must
        # clear the return threshold first
        now = time.time()
        q = quotamod.read_quota(state, config, now)
        quotamod.clear_expired_caps(state, q, now, rot["cap_expiry_hours"])
        return q, quotamod.read_caps(state, now, rot["cap_expiry_hours"], include_expired=True)

    def refresh():
        # network probes and one Orca read: before the first decision and at the boundary only
        try:
            res = probes.refresh(config, state, time.time(),
                                 plans=rotation.plans_touched(config, profile, pinned), run=run)
        except Exception as e:
            ctx.say(f"bw: quota refresh failed ({type(e).__name__}); deciding on what is on disk")
            return
        for line in res["notes"]:
            ctx.say(f"bw: {line}")

    refresh()
    share = profile.get("lead_share") or []
    announced = turns.take(state, project.worktree_key)
    profile = rotation.with_turns(profile, turns.read(state, share), announced)
    q, caps = now_state()
    now = time.time()
    d = rotation.decide(profile, config["leads"], rot, None, pinned, q, caps, now, "start")
    if once and d.lead != pinned:  # a named lead that cannot start now is refused, never replaced
        ctx.say(f"bw: {pinned} cannot start now ({d.notice or 'not available'}); run bw start without a lead "
                f"to rotate")
        lock.write({})
        return ALL_CAPPED
    if d.notice:
        ctx.say(f"bw: {d.notice}")
    if d.reason == "none-eligible":
        ctx.notice("all-capped", d.notice or "no lead can start")
    if pinned and d.lead != pinned:
        ctx.notice("pinned-capped", d.notice or f"pinned lead {pinned} did not start; {d.lead or 'no lead'} did")
    # `--use` overriding the order's pick is a `lead` event (Design decision 20: overrides per lead)
    unpinned = rotation.decide(profile, config["leads"], rot, None, None, q, caps, now, "start") if use else None
    override = unpinned is not None and d.lead and unpinned.lead != d.lead
    if not d.lead:
        ctx.say(f"bw: no lead started — {d.notice or 'no lead available'}")
        lock.write({})
        return ALL_CAPPED if d.reason == "none-eligible" and profile["lead_order"] else NO_LEADS
    if not turns.record(state, d.lead) and share:  # before the launch: a lead that cannot start has had its turn
        ctx.say("bw: could not record this lead's turn; the next start may choose it again")
    ctx.runtime_lock = ctx.take_runtime_lock(d.lead)  # before the check, held through the launch
    if not _verified(ctx, d.lead):
        ctx.release_runtime_lock()
        rt = config["leads"][d.lead]["runtime"]
        ctx.say(f"bw: {rt} has no verified containment for this version; run `bw sandbox verify {rt}`")
        return UNVERIFIED
    why = _launch_ready(ctx, d.lead)
    if why:
        ctx.release_runtime_lock()
        ctx.say(f"bw: {d.lead} cannot start: {why}")
        lock.write({})
        return GUARD_UNAVAILABLE
    session, handoff, warned, orca_failed = None, None, False, False
    # A fresh start learns of open and failed panels too, not only a lead that takes over (P6-12).
    handoff = open_panels_section(_open_lines(ctx))
    current = d.lead
    run_sessions = []  # every session of this run: a clean final exit closes the asks they published
    while True:
        try:
            session = Session(ctx, current, handoff)
        except GuardUnavailable as e:
            ctx.release_runtime_lock()
            ctx.say(f"bw: {e}")
            lock.write({})
            return GUARD_UNAVAILABLE
        except Exception as e:  # e.g. the runtime's binary is gone: no lead runs; say so once and end
            ctx.release_runtime_lock()
            ctx.say(f"bw: {current} could not start ({type(e).__name__}: {safe(e)}); no lead is running")
            lock.write({})
            return START_FAILED
        run_sessions.append(session.id)
        ctx.say(f"bw: {current} ({session.lead['runtime']}) leading {project.worktree} — {d.reason}")
        if override:
            ctx.log({"type": "lead", "project": project.worktree_key, "from": _spec(config, unpinned.lead),
                     "to": _spec(config, current), "reason": "override", "quota": _logged_quota(q)})
            override = False
        switched = False
        next_poll = time.time() + poll_s
        next_ingest = time.time() + INGEST_EVERY_S
        try:
            while session.proc.poll() is None:
                time.sleep(0.1)
                if time.time() >= next_ingest:
                    session.drain(ctx, triage=True)
                    next_ingest = time.time() + INGEST_EVERY_S  # a slow judge must not make drains back to back
                if time.time() < next_poll:
                    continue
                next_poll = time.time() + poll_s
                session.poll_guard(ctx)
                # A contained lead cannot write bw's caps; its hook drops cap-signal in its own
                # checkpoint dir instead, and bw records the cap for the current plan.
                if _take_cap_signal(ctx, state, project.worktree_key):
                    quotamod.record_cap(state, session.lead["plan"], time.time(),
                                        expiry_hours=rot["cap_expiry_hours"], source="lead-hook")
                # Orca's local cache, re-read for display and freshness only (no network, no cap):
                # the running decision below acts on caps alone. A failing read never stops the lead.
                # (orca.refresh returns before any Orca call when no plan maps Orca.)
                try:
                    shape_note = orcamod.refresh(state, config, time.time(), run=run)
                except Exception as e:
                    shape_note = None
                    if not orca_failed:
                        ctx.say(f"bw: orca re-read failed ({type(e).__name__}); the lead keeps running")
                        orca_failed = True
                if shape_note:
                    ctx.say(f"bw: {shape_note}")
                q, caps = now_state()
                d = rotation.decide(profile, config["leads"], rot, current, pinned, q, caps, time.time(), "running")
                if d.reason == "none-eligible":
                    ctx.notice("all-capped", d.notice)
                    if not warned:
                        ctx.say(f"bw: {d.notice}")
                        warned = True
                    continue
                if d.lead == current:
                    continue
                # The next lead's runtime lock comes before its checks and is kept for its launch.
                # Held by an update: like a refused check, stay and try again at the next poll.
                nxt = ctx.try_runtime_lock(d.lead)
                if nxt is None:
                    if not warned:
                        ctx.say(f"bw: staying on {current}: {config['leads'][d.lead]['runtime']} is being updated")
                        warned = True
                    continue
                if not _verified(ctx, d.lead):
                    nxt.release()
                    if not warned:
                        rt = config["leads"][d.lead]["runtime"]
                        ctx.say(f"bw: {current} is capped but {d.lead} has no verified containment; "
                                f"run `bw sandbox verify {rt}` (staying on {current})")
                        warned = True
                    continue
                why = _launch_ready(ctx, d.lead)
                if why:
                    nxt.release()
                    if not warned:
                        ctx.say(f"bw: {current} is capped but {d.lead} cannot start: {why} (staying on {current})")
                        warned = True
                    continue
                # The terminal goes back to bw only after the lead's group is gone: a TUI that
                # restores the terminal on SIGTERM must still own it, or it stops on SIGTTOU.
                try:
                    session.stop(grace)
                except BaseException:
                    nxt.release()
                    raise
                ctx.release_runtime_lock()  # the old lead's group is gone
                ctx.runtime_lock = nxt
                ctx.take_terminal()
                session.drain(ctx)  # what it published on its way out, before the handoff lists it
                session.finish_guard(ctx)
                ctx.log({"type": "session", "phase": "end", "project": project.worktree_key,
                         "session_id": session.id, "reason": "switch"})
                lock.write({})  # logged; a failure before the next session's metadata must not log it again as lost
                ctx.log({"type": "lead", "project": project.worktree_key, "from": _spec(config, current),
                         "to": _spec(config, d.lead), "reason": d.reason, "quota": _logged_quota(q)})
                if pinned and d.lead != pinned:
                    ctx.notice("pinned-capped", f"pinned lead {pinned} is capped; {d.lead} took over")
                handoff = build_handoff(project.worktree, session.head, state, project.worktree_key,
                                        ctx.open_item_texts(), open_panels=_open_lines(ctx))
                ctx.say(f"bw: {current} is capped; handing off to {d.lead}")
                current, switched = d.lead, True
                turns.record(state, current)
                break
        except BaseException:
            # bw is failing with a lead running: stop it (and its broker) rather than leave it
            # running unguarded with no log, then let the error surface
            try:
                if session.group_alive():
                    session.stop(grace)
                else:
                    session.cleanup()
            finally:
                ctx.take_terminal()
                ctx.release_runtime_lock()
                session.drain(ctx)
                session.finish_guard(ctx)
            raise
        if switched:
            continue
        ctx.take_terminal()
        if session.group_alive():  # leftovers in the lead's group (servers, watchers) stop with it
            session.stop(grace)
        else:
            session.cleanup()
        ctx.release_runtime_lock()  # the lead's group is gone
        session.drain(ctx)
        session.finish_guard(ctx)
        ctx.log({"type": "session", "phase": "end", "project": project.worktree_key,
                 "session_id": session.id, "reason": "exit"})
        lock.write({})
        refresh()
        q, caps = now_state()
        profile = rotation.with_turns(profile, turns.read(state, share))  # the turns the next start will see
        d = rotation.decide(profile, config["leads"], rot, current, pinned, q, caps, time.time(), "boundary")
        # between two leads that share, the next one is only the next turn, not a lead that came back
        if d.reason == "returned" and d.lead != current and not (d.lead in share and current in share):
            ctx.log({"type": "lead", "project": project.worktree_key, "from": _spec(config, current),
                     "to": _spec(config, d.lead), "reason": "returned", "quota": _logged_quota(q)})
            ctx.say(f"bw: {d.lead} is available again — the next `bw lead` starts it")
        # Last, while bw still holds the worktree lock and after every step that can fail: a lead that
        # ended with exit status 0 closes the asks its run published (inbox.close_on_exit).
        if (config.get("inbox") or {}).get("close_on_exit", True) and session.proc.returncode == 0:
            try:
                closed = inboxmod.close_run(state, project.worktree_key, run_sessions)
                if closed:
                    n = len(closed)
                    ctx.say(f"bw: closed {n} open ask{'s' if n != 1 else ''} of this lead — bw inbox --all shows"
                            " them; bw answer <id> still works")
            except Exception as e:
                ctx.say(f"bw: could not close this lead's asks ({type(e).__name__})")
        # bw's own lock descriptor goes first (flock is per open file description): on_exit takes a fresh
        # lock, so a leftover child that inherited the old descriptor still keeps the task worktree.
        os.close(lock.fd)
        try:
            taskworktree.on_exit(state, project, run, config, ctx.say)
        except Exception as e:
            ctx.say(f"bw: task worktree check failed ({type(e).__name__})")
        return 0
