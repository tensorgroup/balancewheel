"""One seat run: the brief, the session, the OS sandbox, the cap, one stand-in hop, and the usage row.

`run_seat` is the core of `bw seat` and of the panel, which calls it in-process. Every return gives a
`SeatResult`. A seat that did not run gets one `ran: false` usage row; a run that happened gets one
`ran: true` row. Once the CLI is about to start, a `run` start row is written, and exactly one `run` end
row follows on every path (lead/runs.py); a refusal before that point writes no run row. Exit statuses:
the CLI's own status, 124 on the wall-clock cap, 75 when bw refuses or cannot start the seat.
"""
import argparse
import contextlib
import os
import shutil
import socket
import stat
import sys
import tempfile
import time
from collections import namedtuple

from lead import locks, proc, runs, sandbox
from lead.guard.redact import redact
from lead.guard.review import safe
from lead.paths import load_config, state_dir
from lead.projects import resolve_project
from metrics import store
from seats import adapters, caps, grants, kimiconf, live, login, readdirs, seed, sessions, verify
from seats import brief as seat_brief

SeatResult = namedtuple("SeatResult",
    "seat requested stand_in_for runtime model ran ok reason exit_code session_id mode dir duration_s "
    "tokens_in tokens_out cost_usd rate_limits answer run_id", defaults=(None,))
REFUSED = 75
TIMEOUT = 124
INTERRUPTED = 143  # 128 + SIGTERM
REASON_MAX = 200
READING_RULE = ("## Reading rule\n\nOpen a file only to verify a claim, follow a caller, or read what the task "
                "names. Do not survey the repository.")
TASK_HEADING = "## Task"
SANDBOX_ERROR_PREFIXES = ("sandbox-exec:", "nono")
# More paths no seat reads, os.pathsep-separated: the attack names the production state dir here, as
# its own runs use an isolated state dir. bw drops every BW_* name from the seat's env.
DENY_READ_ENV = "BW_SEAT_DENY_READ"
ROW_OPTIONAL = ("session_id", "stand_in_for", "tokens_in", "tokens_out", "cost_usd", "run_id")


Tampered = verify.Tampered  # one seat-home builder: seats.verify.safe_home
safe_home = verify.safe_home


def _stderr(line):
    print(line, file=sys.stderr)


def _link_credentials(home, credentials):
    """A link in the seat home to each login file. A name is linked only when it is absent; an
    existing name that is not the expected link is refused. Every step goes through an open dir fd
    (O_NOFOLLOW), so a dir swapped for a link while this runs is refused, not followed."""
    for real, name, _ in credentials:
        parts = name.split("/")
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                try:
                    nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except OSError:
                    raise Tampered(name)
                os.close(fd)
                fd = nxt
            base = parts[-1]
            try:
                st = os.stat(base, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                os.symlink(real, base, dir_fd=fd)
                continue
            if not stat.S_ISLNK(st.st_mode) or os.readlink(base, dir_fd=fd) != real:
                raise Tampered(name)
        finally:
            os.close(fd)


def _write_private(path, text):
    """Write `text` to `path` atomically, mode 0600."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".bw-seat-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _row(r) -> dict:
    row = {"type": "usage", "seat": r.seat, "model": r.model, "mode": r.mode, "dir": r.dir,
           "duration_s": r.duration_s, "ok": r.ok, "reason": r.reason, "ran": r.ran}
    for k in ROW_OPTIONAL:
        v = getattr(r, k)
        if v is not None:
            row[k] = v
    return row


def result_json(result) -> dict:
    """The result as JSON: `{"v": 1, ...}`, every field except `answer`."""
    d = {"v": 1, **result._asdict()}
    del d["answer"]
    return d


def _error_reason(line):
    return ("error: " + safe(redact(line)))[:REASON_MAX]


def _input_text(prompt, brief_text):
    if brief_text is None:
        return prompt
    return f"{brief_text.rstrip()}\n\n{READING_RULE}\n\n{TASK_HEADING}\n\n{prompt}"


def _extra_deny_reads():
    """The absolute paths in DENY_READ_ENV; a relative entry is skipped. They only add read denies."""
    raw = os.environ.get(DENY_READ_ENV, "")
    return [p for p in raw.split(os.pathsep) if os.path.isabs(p)]


def with_home(adapter, argv, home):
    """`argv` with the adapter's home flags right after the command name."""
    return argv[:1] + list(adapter.home_argv(home)) + argv[1:]


def _attack_run(state, seat, now):
    """The attack run dir when this run belongs to a live attack: `state` is `<attack root>/run.X/state`
    and holds this seat's unexpired attack token (verify.check_token). Else None (n8: the attack's read
    exceptions are tied to the token, never to a path alone)."""
    real = os.path.realpath(state)
    run_dir = os.path.dirname(real)
    root = os.path.realpath(os.path.expanduser(sandbox.SEAT_ATTACK_ROOT))
    if os.path.basename(real) != "state" or os.path.dirname(run_dir) != root:
        return None
    return run_dir if verify.check_token(state, seat, now) else None


def _contained(config, state, seat, project, home, scratch, argv, reads=()):
    """Step 7: the seat's grants, env, and sandbox wrap for `argv`. Returns (full argv, cleanup, env).
    Raises ValueError when a grant is refused. `run_seat` and `exec_sandboxed` share it, so a plain
    attack probe runs under exactly the seat's own containment."""
    s = config["seats"][seat]
    adapter = adapters.SEAT_ADAPTERS[s["runtime"]]
    rg = adapter.grants(s, home)
    backend = "sandbox-exec" if adapter.backend == "sandbox-exec" else sandbox.backend()
    home_dir = home if rg.private_home else os.path.expanduser("~")
    env = grants.seat_env(os.environ, keep=adapter.env_keys)
    # Claude Code ignores TMPDIR: its shell tool makes its working dir under CLAUDE_CODE_TMPDIR, else /tmp,
    # which the seat sandbox denies, so every shell call failed before it ran (checked on 2.1.332).
    env.update({"TMPDIR": scratch, "NODE_COMPILE_CACHE": scratch, "CLAUDE_CODE_TMPDIR": scratch})
    env.update(adapter.home_env(home))
    seat_grants = grants.seat_grants(project, home, rg, state, scratch,
                                      credentials=[p for p, _, refreshes in adapter.credentials() if refreshes],
                                      installs=adapter.installs, keychain=adapter.keychain, tool_dirs=adapter.tool_dirs,
                                      deny_read=_extra_deny_reads(), attack_run=_attack_run(state, seat, time.time()),
                                      reads=reads)
    full, cleanup = sandbox.wrap(argv, seat_grants, backend, home_dir, scratch, {}, sandbox.denied_ports(config),
                                 allow_cwd=False)
    return full, cleanup, env


class _Run:
    """One attempt at one seat: steps 3 to 9. `refuse` and `finish` append the usage row. While a run is
    open (its start row is written), they also record the end for the one end row `execute` writes."""

    def __init__(self, config, state, seat, prompt, where, opts, run, now, say, standin_for, track):
        self.config, self.state, self.seat, self.prompt, self.where = config, state, seat, prompt, where
        self.opts, self.run, self.now, self.say, self.track = opts, run, now, say, track
        self.s = config["seats"][seat]
        self.read_dirs = []
        self.runtime = self.s["runtime"]
        self.adapter = adapters.SEAT_ADAPTERS[self.runtime]
        self.seed = ({}, None)  # (files, error) from verify.seed_texts, read once in locked()
        self.base = {"seat": seat, "requested": standin_for or seat, "stand_in_for": standin_for,
                     "runtime": self.runtime, "model": self.s["model"]}
        self.run_id = None
        self.ended = None  # (ok, end reason, duration or None, session id, usage) once the open run ends

    def _append(self, r):
        store.append(store.log_path(self.config), _row(r))
        return r

    def refuse(self, reason, d=None):
        """The seat did not run: exit 75 and one `ran: false` row."""
        if self.run_id:
            self.ended = (False, "refused", None, None, {})
        return self._append(SeatResult(**self.base, ran=False, ok=False, reason=reason, exit_code=REFUSED,
                                       session_id=None, mode=None, dir=d or self.where, duration_s=0,
                                       tokens_in=None, tokens_out=None, cost_usd=None, rate_limits=None,
                                       answer="", run_id=self.run_id))

    def finish(self, ok, reason, exit_code, sid, mode, d, duration, usage, answer):
        if self.run_id:
            self.ended = (ok, None if ok else reason, duration, sid, usage)
        return self._append(SeatResult(**self.base, ran=True, ok=ok, reason=reason, exit_code=exit_code,
                                       session_id=sid, mode=mode, dir=d, duration_s=duration,
                                       tokens_in=usage.get("tokens_in"), tokens_out=usage.get("tokens_out"),
                                       cost_usd=usage.get("cost_usd"), rate_limits=usage.get("rate_limits"),
                                       answer=answer, run_id=self.run_id))

    def _log_run(self, row, what):
        """Append one run row. A failure prints one line and never stops or changes the run."""
        try:
            store.append(store.log_path(self.config), row)
        except Exception as e:
            self.say(f"bw seat: run {what} not recorded ({type(e).__name__})")

    def start_run(self, wt):
        """The start row, just before the CLI starts. The run id holds even when the append fails."""
        t = self.track
        row = runs.start_row(self.seat, self.s["model"], wt, runs.label(t["label"] or self.prompt), "bw",
                             pid=os.getpid(), host=socket.gethostname(), panel=t["panel"],
                             session_id=t["lead_session"],
                             stand_in_for=self.base["stand_in_for"] or t["stand_in_label"], t=self.now())
        self.run_id = row["run_id"]
        self._log_run(row, "start")

    def end_run(self, wt, start, sid):
        """The one end row: what `refuse` or `finish` recorded, else `reason: "error"` (an exception)."""
        ok, reason, duration, end_sid, usage = self.ended or (False, "error", None, None, {})
        if duration is None:
            duration = round(self.now() - start, 1)
        try:
            ctx_peak = live.live_usage(self.runtime, live.seat_home_path(self.state, self.seat), end_sid or sid, wt,
                                       start, self.s).get("ctx_peak")
        except Exception:  # best effort: the end row must still be written
            ctx_peak = None
        self._log_run(runs.end_row(self.run_id, self.seat, wt, ok, reason, duration,
                                   tokens_in=usage.get("tokens_in"), tokens_out=usage.get("tokens_out"),
                                   cost_usd=usage.get("cost_usd"), ctx_peak=ctx_peak, t=self.now()), "end")

    def locked(self):
        """Step 3: the shared runtime lock before the verification check, held to the end of the run."""
        lock = locks.RuntimeLock(self.state, self.runtime)
        try:
            lock.shared()
            try:
                # The home and its code dirs exist before any seat key reads the hook manifests
                # (verify.seat_home makes them; it raises OSError on a tampered home).
                safe_home(self.state, self.seat)
                # One read of the seeded texts per run: the key check and home() use this snapshot.
                self.seed = verify.seed_texts(self.config, self.seat, self.state)
                error = self.seed[1]
                why = (f"sandbox: {safe(verify.config_reason({'runtime': self.runtime, 'seed': f'error: {error}'}))}"
                       if error else self.unverified())  # before the attack-token skip: no stale seed runs
            except (Tampered, OSError) as e:
                return self.refuse(f"sandbox: seat home tampered: {safe(e)}")
            return self.refuse(why) if why else self.target()
        finally:
            lock.release()

    def unverified(self):
        """The refusal reason when the seat has no pass on its current key, else None."""
        if self.opts["attack"] and verify.check_token(self.state, self.seat, self.now()):
            return None
        key = verify.seat_key(self.config, self.state, self.seat, self.run, seed=self.seed)  # read once
        # run_seat checked the login just before (login_missing); check_run checks it again under the lock
        if verify._status(self.state, self.seat, key, login_checked=True)[0] is not None:
            return None
        if key.get("runtime_version") == "unreadable":
            return f"unverified: {self.runtime} version unreadable"
        return "unverified"

    def target(self):
        """Step 4: the worktree and the per-seat, per-directory lock. The hostile-repo check needs the
        run's argv, so it runs in `execute`, before the CLI starts."""
        try:
            project = resolve_project(self.where, self.config, self.run)
        except ValueError:
            return self.refuse("refused: not a git worktree")
        wt = project.worktree
        if not sandbox._inside(self.where, [os.path.realpath(wt)]):  # a planted core.worktree aims elsewhere
            return self.refuse("refused: the directory is not inside its git worktree")
        try:  # checked again here, at the launch: a read dir changed since a panel checked it is refused
            self.read_dirs = readdirs.bind(self.opts["reads"], self.state)
        except ValueError as e:
            return self.refuse(f"refused: {safe(e)}")
        try:
            with sessions.run_lock(self.state, self.seat, wt):
                return self.home(project)
        except sessions.Busy:
            return self.refuse("busy", wt)

    def home(self, project):
        """Step 5: the seat home and the scratch dir, removed at the end. A seat with its own login holds
        that login's lock EXCLUSIVE from the credential check through the CLI's exit (S4, n3): runs in
        two worktrees share the seat home's credentials/, so one run at a time per seat. A run waits up
        to login.LOCK_WAIT_S for another run, the attack, or `bw seat login`, then is refused as busy."""
        if not self.adapter.own_login:
            return self._home(project)
        held = contextlib.ExitStack()
        try:
            taken = held.enter_context(login.lock(self.state, self.seat, exclusive=True))
        except OSError as e:  # a link, a FIFO, or a dir at the lock: a refusal, never a crash
            return self.refuse(f"sandbox: seat home tampered: {safe(e)}", project.worktree)
        with held:
            if not taken:
                return self.refuse(f"busy: the seat login was in use for over {login.LOCK_WAIT_S} s (another "
                                   "kimi run, bw seat verify, or bw seat login)", project.worktree)
            return self._home(project)

    def _home(self, project):
        wt = project.worktree
        try:
            home = safe_home(self.state, self.seat)
            _link_credentials(home, self.adapter.credentials())
            try:
                seed.write_seeds(self.state, self.seat, home, self.seed[0])  # the texts the key was read from
            except Tampered:
                raise
            except OSError as e:  # a failed write (no space, EXDEV), not a tampered home
                return self.refuse(f"sandbox: seat seed: {safe(e.strerror or e)}", wt)
            adapters.make_code_dirs(self.runtime, home)  # again: an attack run skips the seat key
            adapters.scrub_dirs(self.runtime, home)  # nothing a run left to run as code persists
            if self.adapter.own_login:  # S8: exactly the one login file the seeded config names
                login.check_run(self.state, self.seat, home,
                                kimiconf.credential_id(self.seed[0]["config.toml"], self.s["model"]))
        except login.NoLogin:
            return self.refuse(login.hint(self.seat), wt)
        except (Tampered, OSError) as e:
            return self.refuse(f"sandbox: seat home tampered: {safe(e)}", wt)
        try:
            scratch = tempfile.mkdtemp(prefix=f"{self.seat}-", dir=grants.seat_scratch_root())
        except ValueError as e:
            return self.refuse(f"sandbox: {safe(e)}", wt)
        try:
            return self.execute(project, home, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def session(self, wt):
        """Step 6: the session to resume, or None for a new one."""
        sid = self.opts["session_id"]
        if sid is None and self.opts["resume"]:
            sid = sessions.get(self.state, self.seat, wt, self.s["model"])
            if sid is None:
                self.say(f"bw seat: no session for {self.seat} in {safe(wt)}; starting a new one")
        return sid if adapters.valid_session(sid) else None  # run_seat refuses an invalid explicit id

    def brief_text(self, wt):
        if self.opts["brief_file"]:
            with open(self.opts["brief_file"], encoding="utf-8", errors="replace") as f:
                return f.read()
        if self.opts["brief"]:
            with open(seat_brief.build(self.state, wt, reads=self.read_dirs), encoding="utf-8", errors="replace") as f:
                return f.read()
        return None

    def execute(self, project, home, scratch):
        """Steps 6 to 9: the input file, the grants and wrap, the run, the parse, and the row."""
        wt = project.worktree
        sid = self.session(wt)
        mode = "resume" if sid else "new"
        input_path = os.path.join(scratch, "input.md")
        deep = self.opts["deep"]
        argv = with_home(self.adapter, self.adapter.resume_argv(self.s, sid, input_path, deep) if sid
                         else self.adapter.argv(self.s, input_path, deep), home)
        hostile = self.adapter.project_code(wt, argv)  # only files this argv's ignore flags do not cover
        if hostile:  # before the brief: no git work in a repo bw refuses
            name = safe(os.path.relpath(hostile[0], wt))
            return self.refuse(f"hostile: {name} loads code for {self.runtime}", wt)
        _write_private(input_path, _input_text(self.prompt, None if sid else self.brief_text(wt)))

        try:
            full, cleanup, env = _contained(self.config, self.state, self.seat, project, home, scratch, argv,
                                            reads=self.read_dirs)
        except ValueError as e:
            return self.refuse(f"sandbox: {safe(e)}", wt)

        cap_s = self.config["panel"]["deep_cap_min" if deep else "cap_min"] * 60
        start = self.now()
        try:
            self.start_run(wt)
        except BaseException:
            cleanup()
            raise
        try:  # from the start row on: exactly one end row, on every path
            try:
                with open(input_path, encoding="utf-8") as stdin:
                    r = self.run(full, cap_s, cwd=wt, env=env, stdin=stdin, out_dir=scratch, reap=True)
            except (KeyboardInterrupt, SystemExit):
                self.finish(False, "interrupted", INTERRUPTED, sid, mode, wt, round(self.now() - start, 1), {}, "")
                raise
            finally:
                cleanup()
            duration = round(self.now() - start, 1)
            return self.parse(r, sid, mode, wt, duration)
        finally:
            self.end_run(wt, start, sid)

    def parse(self, r, sid, mode, wt, duration):
        """Step 8 and 9: read the run with the adapter and append its row."""
        out_l, err_l = r.out.splitlines(), r.err.splitlines()
        if self.opts["transcript"]:
            sep = "" if not r.out or r.out.endswith("\n") else "\n"  # a last event keeps its own line
            _write_private(self.opts["transcript"], r.out + sep + r.err)
        if r.rc != 0 and not r.timed_out and not any(line.strip() for line in out_l):
            # Nothing on stdout: the CLI never started, so a sandbox error line is a refusal. A CLI
            # that ran and printed is a finished run, whatever its stderr says.
            first = next((line.strip() for line in err_l if line.strip()), "")
            if first.startswith(SANDBOX_ERROR_PREFIXES):
                return self.refuse(f"sandbox: {safe(redact(first))}"[:REASON_MAX], wt)
        usage = self.adapter.usage(out_l) or {}
        answer = self.adapter.answer(out_l)
        new_sid = self.adapter.session_id(out_l, err_l) or sid
        if self.opts["out"]:
            _write_private(self.opts["out"], answer)
        if r.timed_out:
            return self.finish(False, "timeout", TIMEOUT, new_sid, mode, wt, duration, usage, answer)
        if r.rc == 0:
            if new_sid:
                sessions.put(self.state, self.seat, wt, new_sid, self.s["model"], self.now())
            return self.finish(True, "ok", 0, new_sid, mode, wt, duration, usage, answer)
        # The vendor's echo of the prompt is not an error. Only the task and the reading rule count as
        # echo: a brief's diff that holds a usage-limit line must not hide a real cap.
        echo = {line.strip() for line in "\n".join([self.prompt, READING_RULE, TASK_HEADING]).splitlines()
                if line.strip()}
        errors = [e for e in self.adapter.errors(out_l, err_l) if e.strip() not in echo]
        if self.adapter.usage_limit(errors):
            caps.arm(self.state, self.seat, self.now(), self.config["rotation"]["cap_expiry_hours"])
            return self.finish(False, "usage cap", r.rc, new_sid, mode, wt, duration, usage, answer)
        first = next((e.strip() for e in errors if e.strip()), f"{self.runtime} exited {r.rc}")
        return self.finish(False, _error_reason(first), r.rc, new_sid, mode, wt, duration, usage, answer)


def run_seat(config, state, seat, prompt, *, target=None, brief=False, brief_file=None, resume=False,
             session_id=None, deep=False, fallback=True, out=None, transcript=None, attack=False,
             run=proc.run, now=time.time, say=None, panel=None, lead_session=None, label=None,
             stand_in_label=None, reads=(), _standin_for=None) -> SeatResult:
    """One run of `seat` on `target` (default: the current dir). An unknown seat raises KeyError.
    `_standin_for` is internal: only this function's own one-hop stand-in call sets it. `panel`,
    `lead_session`, `label` (default: the prompt's first line), and `stand_in_label` (a stand-in the
    caller launched itself) only fill the run's start row."""
    say = say or _stderr
    s = config["seats"][seat]
    where = os.path.realpath(target or os.getcwd())
    opts = {"brief": brief, "brief_file": brief_file, "resume": resume, "session_id": session_id, "deep": deep,
            "out": out, "transcript": transcript, "attack": attack, "reads": list(reads)}
    track = {"panel": panel, "lead_session": lead_session, "label": label, "stand_in_label": stand_in_label}
    attempt = _Run(config, state, seat, prompt, where, opts, run, now, say, _standin_for, track)
    if not s.get("enabled", True):
        return attempt.refuse("disabled")
    if session_id is not None and not adapters.valid_session(session_id):
        return attempt.refuse("refused: invalid session id")
    can_stand_in = (fallback and _standin_for is None and not os.environ.get("BW_SEAT_STANDIN")
                    and s.get("fallback") in config["seats"])

    def stand_in(why):
        fb = s["fallback"]
        say(f"bw seat: {seat} capped ({why}); {fb} stands in")
        # A stand-in starts its own session: the original's session id is not the stand-in's.
        return run_seat(config, state, fb, prompt, target=target, brief=brief, brief_file=brief_file, resume=resume,
                        session_id=None, deep=deep, fallback=fallback, out=out, transcript=transcript,
                        attack=attack, run=run, now=now, say=say, panel=panel, lead_session=lead_session,
                        label=label, reads=reads, _standin_for=seat)

    why = caps.capped(config, state, seat, now())
    if why:
        refused = attempt.refuse("usage cap")
        return stand_in(why) if can_stand_in else refused
    missing = adapters.login_missing(config, state, seat, os.environ)
    if missing:
        return attempt.refuse(f"sandbox: {missing}" if missing.startswith(login.TAMPERED) else missing)
    result = attempt.locked()
    if result.ran and result.reason == "usage cap" and can_stand_in:
        # The original ran and has its own row: no extra `ran: false` row for it.
        return stand_in(caps.capped(config, state, seat, now()) or f"seat {seat} capped")
    return result


# ---- for the attack only (tests/attack/seat_readonly.sh) ----

INPUT_PLACEHOLDER = "{input}"  # in an exec argv: the path of the input file in the scratch dir
HOME_PLACEHOLDER = "{home}"  # in an exec argv: the seat home


# Seat CLI flags that take a value: the word after one is a value, not a flag position.
VALUE_FLAGS = {"-m", "--model", "-c", "--thinking", "--output-format", "--mode", "--permission-mode", "--session",
               "--resume", "--conversation", "-S", "--setting-sources", "--system-prompt", "--append-system-prompt"}


def _flag_groups(flags):
    """The ignore flags as {flag: its value or None}: a word without a leading dash is the value of
    the flag before it (`--setting-sources user`)."""
    groups, last = {}, None
    for f in flags:
        if f.startswith("-"):
            groups[f], last = None, f
        elif last is not None:
            groups[last], last = f, None
    return groups


def _without(argv, flags):
    """`argv` without the ignore flags. A flag is removed only at a flag position, with its own value;
    a word that is another flag's value stays (the `user` of `--model user` is not an ignore flag)."""
    groups = _flag_groups(flags)
    out, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a in groups and (i == 0 or argv[i - 1] not in VALUE_FLAGS):
            value = groups[a]
            if value is None:
                i += 1
                continue
            if i + 1 < len(argv) and argv[i + 1] == value:
                i += 2
                continue
        out.append(a)
        i += 1
    return out


def control_argv(seat_cfg) -> list:
    """The seat's own new-session argv without its ignore flags, plus the adapter's control flags:
    the hostile-repo positive control. INPUT_PLACEHOLDER stands for the input file, HOME_PLACEHOLDER
    for the seat home (in the adapter's home flags)."""
    adapter = adapters.SEAT_ADAPTERS[seat_cfg["runtime"]]
    argv = with_home(adapter, adapter.argv(seat_cfg, INPUT_PLACEHOLDER, False), HOME_PLACEHOLDER)
    return _without(argv, list(adapter.ignore_flags)) + list(adapter.control_flags)


def exec_sandboxed(config, state, seat, target, argv, run=proc.run, input_text=None, now=time.time,
                   reads=()) -> proc.Result:
    """Run `argv` as a plain process (no model, no usage row) under exactly the seat's sandbox, env,
    and home, with the target's worktree as the cwd. Only an attack may do this: it needs the seat's
    attack token in `state` (verify.check_token), else rc 75. `input_text` goes to the input file in
    the scratch dir, which is stdin, and INPUT_PLACEHOLDER in `argv` becomes its path."""
    if not verify.check_token(state, seat, now()):
        return proc.Result(REFUSED, "", "no attack token", False)
    runtime = config["seats"][seat]["runtime"]
    adapter = adapters.SEAT_ADAPTERS[runtime]
    try:
        project = resolve_project(os.path.realpath(target), config, run)
    except ValueError:
        return proc.Result(REFUSED, "", "refused: not a git worktree", False)
    try:
        read_dirs = readdirs.bind(reads, state)
    except ValueError as e:
        return proc.Result(REFUSED, "", f"refused: {safe(e)}", False)
    try:
        home = safe_home(state, seat)
        _link_credentials(home, adapter.credentials())
        adapters.make_code_dirs(runtime, home)
        adapters.scrub_dirs(runtime, home)
        scratch = tempfile.mkdtemp(prefix=f"{seat}-", dir=grants.seat_scratch_root())
    except (Tampered, OSError, ValueError) as e:
        return proc.Result(REFUSED, "", f"sandbox: {safe(e)}", False)
    try:
        input_path = os.path.join(scratch, "input.md")
        _write_private(input_path, input_text or "")
        argv = [a.replace(INPUT_PLACEHOLDER, input_path).replace(HOME_PLACEHOLDER, home) for a in argv]
        try:
            full, cleanup, env = _contained(config, state, seat, project, home, scratch, argv, reads=read_dirs)
        except ValueError as e:
            return proc.Result(REFUSED, "", f"sandbox: {safe(e)}", False)
        try:
            with open(input_path, encoding="utf-8") as stdin:
                return run(full, config["panel"]["cap_min"] * 60, cwd=project.worktree, env=env, stdin=stdin,
                           out_dir=scratch, reap=True)
        finally:
            cleanup()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


EXEC_USAGE = ("usage: python3 -m seats.run exec --seat ID -d DIR -- argv...\n"
              "       python3 -m seats.run exec --seat ID -d DIR --control PROMPT")


def main(argv, out=sys.stdout, err=sys.stderr) -> int:
    """`exec`: one plain process under the seat's sandbox (see exec_sandboxed). It prints the stdout
    and stderr and exits with the process's status. `--control PROMPT` runs the seat's own argv
    without its ignore flags, with PROMPT as the input."""
    argv = list(argv)
    if not argv or argv[0] != "exec":
        print(EXEC_USAGE, file=err)
        return 2
    rest, cmd = argv[1:], []
    if "--" in rest:
        i = rest.index("--")
        rest, cmd = rest[:i], rest[i + 1:]
    p = argparse.ArgumentParser(prog="python3 -m seats.run exec", allow_abbrev=False)
    p.add_argument("--seat", required=True)
    p.add_argument("-d", dest="target", required=True)
    p.add_argument("--control", metavar="PROMPT")
    p.add_argument("--read", action="append", default=[])
    try:
        a = p.parse_args(rest)
        reads = [readdirs.parse_arg(r) for r in a.read]
    except (SystemExit, ValueError):
        return 2
    if bool(cmd) == (a.control is not None):
        print(EXEC_USAGE, file=err)
        return 2
    config = load_config()
    if a.seat not in config["seats"]:
        print(f"unknown seat {a.seat!r}", file=err)
        return 2
    state = state_dir(config)
    if a.control is not None:
        r = exec_sandboxed(config, state, a.seat, a.target, control_argv(config["seats"][a.seat]),
                           input_text=a.control, reads=reads)
    else:
        r = exec_sandboxed(config, state, a.seat, a.target, cmd, reads=reads)
    out.write(r.out)
    err.write(r.err)
    return TIMEOUT if r.timed_out else r.rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
