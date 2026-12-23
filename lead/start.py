"""start.py — `bw start [path]`: update the tools, re-verify, read quota, pick the lead, open it.

What it prints (sections on a terminal, `bw start: ` lines elsewhere) is `lead/startout.py`'s. Steps:
  1. resolve the project; refuse when bw's own real path or its config file lies inside the
     target worktree or its common git dir (`projects.refuse_inside`, shared with `bw lead`: a
     lead could edit the next `bw lead`, or the update/version commands bw runs unsandboxed);
  1a. when a person runs bw start at a terminal (stdin and stdout terminals, in the foreground, no
     `BW_SESSION`) and the target's lead lock is held, ask once (after bw's own update, before the slow
     steps): Enter makes a task worktree from the local default branch (`lead.taskworktree.make`, the
     target's pin copied) and every later step runs on it; a number resumes an idle task worktree; `c`,
     any other answer, or end of input runs the checks and opens no lead. On a main checkout with no lead
     (since 2026-11-30, option B), ask too: on the default branch Enter makes a task worktree and `h` works
     here; on another branch or a detached HEAD Enter works here and `n` makes one. No question for a free
     linked worktree, or when there is no default branch and no idle task worktree. Then remove the merged task
     worktrees of the repo (`taskworktree.sweep`; not the target, the original target, or the current
     directory's worktree); its lines print under Also;
  2. update every tool in parallel (`lead.updates`), unless --no-update;
  2a. first, refresh quota for every plan the profile touches (`lead.probes`: OpenRouter's key, one Orca
     read when a plan maps Orca; agy awaits its shape) and decide the lead at the "start" moment; the
     Quota lines are held (Checks stays open) and print after the checks, one line per plan;
  3. re-verify the chosen lead's own runtime on a pool (option A, 2026-11-28): it is submitted when
     its tool's update finishes, or at once when no tool updates it; the pool is joined before the
     workspace opens; then the guard eval (`lead.guard.evaluate`) when its key changed or its last
     result was incomplete (--no-verify: no judge call, the line says pending). Every other lead
     runtime with something to check goes to one detached `lead.bgchecks` child, spawned after the
     workspace opens; with no lead to start, every runtime is checked here;
  4. write the lead's summary (`lead.startview`: bw's own words only) and `start.json`;
  5. rebuild `state_dir/registry.json` (`lead.registry`), a derived snapshot; then, on a terminal only,
     offer the guard's interactive approval check for each runtime that needs it and lacks it
     (`lead.guard.interactive`; Enter skips; not with --no-verify); then, on a terminal only, offer a short
     review of a few unmarked guard decisions, at most once a day (`lead.guard.offer`; Enter skips;
     not with --no-verify);
  6. open the worktree. When stdin and stdout are terminals and the target is the worktree of the
     current directory (no path, or a path inside it), the lead starts in this terminal: `bw start`
     does every other step first, then `chdir`s and `exec`s `bw lead` (what the `.command` file runs)
     as its last act. Otherwise a Terminal tab through a `.command` file in the state dir; with
     `canvas: ghostty`, a Ghostty tab that runs the same file (through Ghostty's AppleScript), else the
     Terminal tab; with `canvas: orca`, an Orca pane when Orca runs, else the Terminal tab; neither → print the command and exit 1. A worktree whose lock is
     held already has a lead and is not opened again;
  7. verify every reachable seat whose key changed, in one detached background child; the lead
     never waits (the child reads the seat keys itself; start reads none);
  8. the cockpit hint, the cc-switch checks, the Orca checks when Orca is in use, config warnings.
`state_dir/start.json` records what happened. `--dry-run` runs only git (and `orca status`
when the canvas is Orca) and writes nothing. For the lead that would start, it names the live pane
check that `bw lead` runs before every lead (`lead/claude_pane.py`): the source check on every runtime,
and the install or update for a `claude-code` lead with `claude_pane` not false.
"""
import os
import pwd
import re
import shlex
import sys
import termios
import time
from concurrent.futures import ThreadPoolExecutor

from metrics import limits

from . import bgchecks, handoff, selfupdate, startview
from . import ccswitch, checks, inbox, instructions, orca, probes, proc, quota, registry, rotation, runner, taskworktree, turns, updates, verify as verifymod
from .status import orca_checks
from .locks import NON_RUNTIME_TOOLS, runtime_tools, tool_runtime
from .paths import ROOT, read_json, write_json_atomic
from .progress import Progress
from .projects import NotARepository, refuse_inside, resolve_project
from .rotation import Decision, decide
from .startout import BAD, INFO, OK, Report
from .guard import any_judge, evaluate, gate, interactive, judge_model, offer
from seats import verify as seat_verify

PASSED_ENV = ("BALANCEWHEEL_CONFIG", "BW_STATE_DIR")
ORCA_CREATE_TIMEOUT_S = 30
OPEN_TIMEOUT_S = 30
# The first Ghostty call can wait on macOS's Automation prompt; give the user time to answer it.
GHOSTTY_TIMEOUT_S = 120
# A Ghostty tab (Ghostty 1.4 AppleScript) that runs the .command file in the worktree. The shell command
# and the worktree reach the run handler as arguments, never as script text. Ghostty runs `command` as
# shell text, so the command is built (and quoted) in Python: the user's login shell, interactive, runs
# the file, as Terminal does, so the lead gets the same PATH and environment as a Terminal tab.
GHOSTTY_SCRIPT = [
    "on run argv",
    'tell application "Ghostty"',
    "set cfg to new surface configuration",
    "set command of cfg to item 1 of argv",
    "set initial working directory of cfg to item 2 of argv",
    "set wait after command of cfg to true",
    "if (count of windows) > 0 then",
    "new tab in front window with configuration cfg",
    "else",
    "new window with configuration cfg",
    "end if",
    "try",
    "activate",  # focus only: a failure here must not count as a failed open (no second launch)
    "end try",
    "end tell",
    "end run",
]


def _passed(env):
    """(name, absolute path) for each PASSED_ENV set here: the lead's shell starts in the target
    worktree, where a relative path would name something else."""
    return [(k, os.path.abspath(os.path.expanduser(env[k]))) for k in PASSED_ENV if env.get(k)]


def _lead_args(use):
    """`bw lead`'s arguments: a lead named at `bw start` leads this session only (no pin is written)."""
    return ["lead", f"--use={use}", "--once"] if use else ["lead"]  # one word: a name may start with "-"


def _lead_command(bw, env, use=None):
    assignments = [f"{k}={v}" for k, v in _passed(env)]
    return shlex.join(["env", *assignments, bw, *_lead_args(use)])


def _command_file(state, project, bw, env, use=None):
    path = os.path.join(state, "start", f"{project.worktree_key}.command")
    lines = ["#!/bin/sh"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in _passed(env)]
    lines += [f"cd {shlex.quote(project.worktree)} || exit 1", f"exec {shlex.join([bw, *_lead_args(use)])}"]
    return path, "\n".join(lines) + "\n"


def _login_shell():
    try:
        shell = pwd.getpwuid(os.getuid()).pw_shell
    except KeyError:
        shell = ""
    return shell if shell and os.path.isabs(shell) else "/bin/sh"


def _ghostty_command(path, shell=None):
    """The shell text Ghostty runs: the login shell, interactive, exec'ing the .command file."""
    return shlex.join([shell or _login_shell(), "-l", "-i", "-c", "exec " + shlex.quote(path)])


def _ghostty_argv(path, worktree, shell=None):
    return ["osascript", *[a for line in GHOSTTY_SCRIPT for a in ("-e", line)], _ghostty_command(path, shell), worktree]


# osascript error numbers bw explains: the app is missing (the script does not compile), or the user
# refused Automation access.
GHOSTTY_ERRORS = {"(-2741)": "Ghostty 1.4 or later not found",
                  "(-1743)": "Automation access to Ghostty refused (System Settings > Privacy & Security > Automation)"}


def _ghostty_detail(r):
    if r.timed_out:
        return "timed out"
    text = (r.err or "") + (r.out or "")
    for code, why in GHOSTTY_ERRORS.items():
        if code in text:
            return why
    return _detail(r)


def _write_command_file(path, content):
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    try:
        os.fchmod(fd, 0o700)
        os.write(fd, content.encode())
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _detail(r):
    first = (r.err or r.out or "").strip().splitlines()
    return f"exit {r.rc}" + (f": {first[0]}" if first else "")


def _orca_argv(project, cmd):
    return ["orca", "terminal", "create", "--worktree", f"path:{project.worktree}",
            "--title", f"{os.path.basename(project.worktree)} lead", "--command", cmd]


def _tool_plan_line(name, tcfg, update):
    if tcfg.get("self_updating"):
        return f"{name}: self-updating; version only"
    if not tcfg.get("update"):
        return f"{name}: no update command; version only"
    if not update:
        return f"{name}: not updated (--no-update)"
    rt = tool_runtime(name, tcfg)
    if rt is None and name not in NON_RUNTIME_TOOLS:
        return f"{name}: not updated — no update lock, set tools.{name}.runtime"
    lock = f"lock runtime-{rt}" if rt else "no lock"
    return f"would update {name}: {shlex.join(tcfg['update'])} · {lock} · installer {updates.installer_of(tcfg)}"


KIND_WORDS = {"containment": "sandbox", "guard": "guard"}
LEAD_REASONS = {"chosen": "named at bw start, for this start only", "pinned": "pinned to this worktree", "order": "first in the profile's lead order",
                "turn": "its turn in the profile's lead share",
                "capped": "an earlier lead's plan is capped", "quota-low": "an earlier lead's quota is low",
                "pool-full": "an earlier lead is in a full quota pool"}


def _lead_reason(d, profile):
    """The decision's reason in words. "quota-low" on the profile's first lead means no lead had quota to
    spare and bw took the first, not that an earlier lead was skipped."""
    order = (profile or {}).get("lead_order") or []
    if d.reason == "quota-low" and (not order or d.lead == order[0]):
        return "every lead's quota is low; this one is first in the order"
    return LEAD_REASONS.get(d.reason, d.reason)


def _tool_line(rep, res):
    """One tool's result in plain words."""
    name, ver = res.tool, res.after
    if res.result == "updated":
        rep.ok("Updates", f"{name}: updated {res.before} → {res.after}")
    elif res.result == "current":
        rep.ok("Updates", f"{name}: {ver}, current")
    elif res.result == "failed":
        rep.bad("Updates", f"{name}: update failed ({res.detail})")
    elif res.result == "timed-out":
        rep.bad("Updates", f"{name}: update timed out ({res.detail})")
    elif res.result == "unreadable" and res.after != updates.UNREADABLE:  # only the old version was unreadable
        rep.ok("Updates", f"{name}: updated to {res.after}; the old version could not be read")
    elif res.result == "unreadable":
        rep.bad("Updates", f"{name}: updated, but the new version cannot be read ({res.detail})")
    elif res.result == "no-update-command":
        rep.line("Updates", f"{name}: {ver}, no update command")
    elif res.result == "self-updating":
        rep.line("Updates", f"{name}: {ver}, updates itself")
    else:  # skipped-locked, skipped-interval, skipped-no-lock
        rep.line("Updates", f"{name}: {ver}, not updated ({res.detail})")


def _no_lock_line(rep, config, runtimes, rt_tool, tools):
    """One line for every runtime that no tool updates (it was one line each)."""
    missing = [rt for rt in runtimes if rt not in rt_tool]
    if not missing:
        return
    if not any((t or {}).get("update") for t in tools.values()):
        rep.line("Updates", 'skipped: your config lists no update commands (see "tools" in docs/leads.md)')
    else:
        rep.line("Updates", f"not updated: no tool in your config updates {', '.join(missing)} "
                            '(set tools.<name>.runtime; see "tools" in docs/leads.md)')


def _item_line(rep, item):
    label = f"{item.runtime} {KIND_WORDS.get(item.kind, item.kind)}"
    reason = item.reason or ""
    if item.state == "background":
        rep.line("Checks", f"{label}: checking in the background; the lead's session gets the result")
    elif item.state == "verified":
        rep.ok("Checks", f"{label}: passed earlier, nothing changed since")
    elif item.state == "passed":
        second = reason.endswith(verifymod.SECOND_TRY)
        rep.ok("Checks", f"{label}: passed" + (" on the second try (the model declined the first)" if second else ""))
    elif item.state == "pending":
        rep.line("Checks", f"{label}: not tested (--no-verify)" if reason == "--no-verify" else f"{label}: not tested: {reason}")
    else:
        lines = [ln.strip() for ln in reason.splitlines() if ln.strip()]
        why = re.sub(r"^bw: (not recorded — )?(failed: )?", "", lines[-1]) if lines else ""
        # Only the attack script's own verdict line, after its LAST marker: a bw: message can quote tool
        # text, and an `outside-written:` list holds names the attacked model chose.
        found = startview.evidence_path(reason)  # the path may hold spaces
        why = why.replace("; see the evidence", "") if found else why
        rep.bad("Checks", f"{label}: failed" + (f": {why}" if why else "") + (f". Evidence: {found}" if found else ""))


def _wait_text(runtime, todo, updated):
    """What an attack test is about to do and why, for the line printed before the first one starts."""
    kinds = " and ".join(KIND_WORDS.get(k, k) for k, _ in todo)
    reasons = []
    for kind, why in todo:
        word = KIND_WORDS.get(kind, kind)
        if why == "never tested":
            text = f"{runtime}'s {word} has not been tested yet"
        elif why == "version changed":
            text = f"{runtime} was just updated" if runtime in updated else f"{runtime}'s version changed since its last test"
        else:
            text = f"{runtime}'s settings changed since its last test"
        if text not in reasons:
            reasons.append(text)
    return (f"testing the {runtime} lead's {kinds}. This takes about a minute and uses a little model quota, "
            f"because {' and '.join(reasons)}. Please wait.")


SHOWN_REPOS = 8


def _shown_path(path, home):
    """`path` as the user types it: `~/…` under their home, shell-quoted."""
    home = os.path.realpath(home).rstrip(os.sep) if home else ""
    if home and path.startswith(home + os.sep):
        return "~/" + shlex.quote(path[len(home) + 1:])
    return shlex.quote(path)


def not_a_repository_help(e, home=None):
    """The `bw start` message for a folder that is not in a git repository: what is wrong, what to do,
    and, when the folder holds repositories, the exact commands that start one of them."""
    home = home if home is not None else os.path.expanduser("~")
    lines = [str(e),
             "bw start opens a lead on one git repository. Run it inside a repository, "
             "or give the repository's path."]
    if e.repos:
        repos = e.repos
        lines.append("Repositories in this folder, most recently used first:")
        lines += [f"  bw start {_shown_path(r, home)}" for r in repos[:SHOWN_REPOS]]
        if len(repos) > SHOWN_REPOS:
            lines.append(f"  … and {len(repos) - SHOWN_REPOS} more")
    else:
        lines.append("Example: bw start ~/code/my-project")
    lines.append("New project: git init <dir>, then bw start <dir>.")
    return "\n".join(lines)


def _terminal(stream):
    return bool(getattr(stream, "isatty", lambda: False)())


def _foreground(stream, tcgetpgrp=os.tcgetpgrp, getpgrp=os.getpgrp):
    """Whether this process owns the terminal's foreground process group. A job started with `&` does not,
    and must not take the terminal from the shell. A stream with no descriptor cannot be in the background."""
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return True
    try:
        return tcgetpgrp(fd) == getpgrp()
    except OSError:
        return False


def _cwd_worktree(config, run, cwd):
    """(the worktree of the current directory (`cwd`, default os.getcwd()), the paths the sweep must skip, or
    None when the sweep must not run). Outside a repository the worktree is None and the directory itself is
    skipped (a git timeout reads as "not a repository" too); any other failure skips the sweep."""
    try:
        cwd = cwd or os.getcwd()
        wt = resolve_project(cwd, config, run).worktree
        return wt, {wt}
    except NotARepository:
        return None, {os.path.realpath(cwd)}
    except (ValueError, OSError):
        return None, None


def _offerable(out, stdin, env, foreground):
    """Whether bw start may offer a task worktree: a person at a terminal (stdin and stdout), bw start in
    the foreground, and not a lead (`BW_SESSION`)."""
    return _terminal(out) and _terminal(stdin) and bool(foreground(stdin)) and "BW_SESSION" not in (env or {})


def _prompt_line(rep, text, mark=INFO):
    """A line of the task worktree prompt. It prints before any section opens, so it takes no section
    heading: on a terminal it is indented like a section line (with `~`), elsewhere a `bw start: ` line."""
    if rep.tty:
        rep.out.write((f"  {mark} " if mark else "    ") + rep.tilde(text) + "\n")
        rep.out.flush()
    else:
        rep.say(f"  {text}" if not mark else text)


COULD_NOT_CHECK_DEFAULT = taskworktree.COULD_NOT_CHECK_DEFAULT


def _default_short(project, run):
    """(the default branch's short name, None), or (None, why no task worktree can be made from it)."""
    ref, why = taskworktree._default(project.main_worktree, run)
    if ref is None:
        return None, why
    short = taskworktree._short(ref)
    if taskworktree.default_local(project.main_worktree, run) is None:
        return None, taskworktree.no_local(short)
    return short, None


def _local_default(project, run):
    """True when the default branch is the main checkout's own branch (no `origin` remote)."""
    ref, _ = taskworktree._default(project.main_worktree, run)
    return bool(ref) and ref.startswith(taskworktree.LOCAL_PREFIX)


def _choose(rep, project, idle, short, why, stdin, lock_path):
    """Print the holder line and the menu, read one line. -> ("new", None), ("resume", entry), or ("checks", None)."""
    _prompt_line(rep, runner.holder_line(project.worktree, lock_path))
    _prompt_line(rep, f"[Enter] start a second task in a new worktree (from {short})" if short
                 else f"[Enter] just run the checks (no new task worktree: {why})", None)
    numbered = _resume_lines(rep, idle)
    _prompt_line(rep, "[c]     just run the checks", None)
    answer = _read_answer(stdin)
    if answer is None:
        return "checks", None
    if answer == "" and short:
        return "new", None
    if answer in numbered:
        return "resume", numbered[answer]
    return "checks", None


HEAD_DETACHED, HEAD_UNKNOWN = "detached", "unknown"


def _main_head(project, run):
    """What the main worktree has checked out: the full branch ref (`refs/heads/feat/x`), HEAD_DETACHED, or
    HEAD_UNKNOWN when git failed or timed out. The full ref, not `--short`: a tag named like the branch makes
    `--short` print `heads/main`."""
    r = run(["git", "-C", project.main_worktree, *handoff.SAFE, "symbolic-ref", "-q", "HEAD"],
            taskworktree.GIT_TIMEOUT, env=handoff._env())
    ref = r.out.strip()
    if r.timed_out:
        return HEAD_UNKNOWN
    if r.rc == 0 and ref.startswith("refs/heads/") and len(ref) > len("refs/heads/"):
        return ref
    return HEAD_DETACHED if r.rc == 1 else HEAD_UNKNOWN


def _head_words(head):
    """(the status line's ending, the `work here` label) for a `_main_head` value."""
    if head == HEAD_DETACHED:
        return "is on a detached HEAD", "work here"
    if head == HEAD_UNKNOWN:
        return "is on a branch bw could not read", "work here"
    name = head[len("refs/heads/"):]
    return f"is on {name}", f"work here (on {name})"


def _read_answer(stdin):
    """One line from the person at the terminal, after discarding what was typed before the menu printed.
    -> the stripped answer, or None at the end of input (never Enter: no lead the user did not ask for)."""
    try:  # input typed before the menu printed never answers it
        termios.tcflush(stdin.fileno(), termios.TCIFLUSH)
    except (AttributeError, OSError, ValueError, termios.error):
        pass
    try:
        answer = stdin.readline()
    except (OSError, ValueError):  # a closed or unreadable stdin is the end of input
        answer = ""
    if answer == "":
        return None
    bare = answer.rstrip("\r\n")
    return bare.strip() if bare.strip() else ("" if bare == "" else "?")  # spaces alone are no Enter


def _resume_lines(rep, idle):
    numbered = {}
    for n, e in enumerate(idle, start=2):
        numbered[str(n)] = e
        commits = "?" if e.get("commits") is None else e["commits"]
        _prompt_line(rep, f"{f'[{n}]':<8}resume {e['id']} ({commits} commits, no lead)", None)
    return numbered


def _choose_free(rep, project, idle, short, why, head, stdin, local=False):
    """The question on a main checkout with no lead (option B, 2026-11-30): on the default branch Enter makes a
    new task worktree and `h` works here; on another branch, a detached HEAD, or a branch bw could not read,
    Enter works here and `n` makes one (`h` works here too). `head` is `_main_head`'s value. `local`: the default
    is the checkout's own branch (no `origin`), so Enter works here there too and `n` makes one.
    -> ("new", None), ("here", None), ("resume", entry), or ("checks", None)."""
    status, here = _head_words(head)
    _prompt_line(rep, f"{project.worktree} {status}")
    new_line = f"start a new task in a new worktree (from {short})"
    enter_new = bool(short) and head == f"refs/heads/{short}" and not local
    if enter_new:
        _prompt_line(rep, f"[Enter] {new_line}", None)
        _prompt_line(rep, "[h]     work here (a quick, small fix)", None)
    else:
        _prompt_line(rep, f"[Enter] {here}" if short else f"[Enter] {here} (no new task worktree: {why})", None)
        if short:
            _prompt_line(rep, f"[n]     {new_line}", None)
    numbered = _resume_lines(rep, idle)
    _prompt_line(rep, "[c]     just run the checks", None)
    answer = _read_answer(stdin)
    if answer is None:
        return "checks", None
    if answer == "":
        return ("new" if enter_new else "here"), None
    if answer == "h":
        return "here", None
    if answer == "n" and short and not enter_new:
        return "new", None
    if answer in numbered:
        return "resume", numbered[answer]
    return "checks", None


def _second_task(config, state, project, run, rep, stdin, offerable, now, bw, named_ok=True):
    """The one question: on a worktree whose lead lock is held, and (since 2026-11-30) on a main checkout with
    no lead. -> (project, mode, code): mode "free" (the lock is free; the lead starts here), "held" (held, no
    offer: `_workspace` prints the holder line), "checks" (the user chose the checks only), "new" or
    "resume" (project is the task worktree). `code` is set only on a failure."""
    held = _lead_running(state, project)
    if not offerable:
        return project, ("held" if held else "free"), None
    if not held and (project.worktree != project.main_worktree or not named_ok):
        # a linked worktree (a task worktree, or the user's own) is already one; a named lead that cannot
        # start now is refused before any worktree is made (the dry run says the same)
        return project, "free", None
    short, why = _default_short(project, run)
    idle = taskworktree.idle(state, project, run)
    if held:
        lock_path = os.path.join(state, "locks", f"{project.worktree_key}.lock")
        mode, entry = _choose(rep, project, idle, short, why, stdin, lock_path)
    else:
        # no default branch, or a local-only one (the main checkout's own branch): a free checkout keeps
        # its no-question start, and with idle task worktrees Enter still works here; a held lock still
        # offers a task worktree from the local branch
        local = bool(short) and _local_default(project, run)
        if (why in taskworktree.NO_DEFAULTS or local) and not idle:
            return project, "free", None
        mode, entry = _choose_free(rep, project, idle, short, why, _main_head(project, run), stdin, local=local)
    if mode == "here":
        return project, "free", None
    if mode == "checks":
        _prompt_line(rep, "not opening another" if held else "just running the checks")
        return project, "checks", None
    try:
        if mode == "new":
            entry = taskworktree.make(state, project, run, now, config)
        new = resolve_project(entry["path"], config, run)
    except (taskworktree.TaskWorktreeError, ValueError, OSError) as e:
        _prompt_line(rep, str(e) if isinstance(e, taskworktree.TaskWorktreeError)
                     else f"could not open the task worktree ({type(e).__name__})", BAD)
        return project, mode, 1
    refusal = refuse_inside(new, bw, config.get("path"))
    if refusal:
        rep.say(refusal)
        return project, mode, 2
    if mode == "new":
        try:
            pin = runner.read_pin(state, project.worktree_key)
            if pin:
                runner.write_pin(state, new.worktree_key, pin)
        except OSError as e:
            _prompt_line(rep, f"could not copy the lead pin: {e.strerror or e}", BAD)
            return project, mode, 1
        _prompt_line(rep, f"task worktree: {new.worktree} (branch {entry['branch']}, from {short} {entry['base'][:7]})", OK)
        taskworktree.log_event(config, {"phase": "made", "id": entry["id"]})
    else:
        _prompt_line(rep, f"resuming task worktree {new.worktree}")
        taskworktree.log_event(config, {"phase": "resumed", "id": entry["id"]})
    return new, mode, None


def start(config, state, path, run=proc.run, out=sys.stdout, now=None, dry_run=False, verify=True, update=True,
          bw_path=None, env=os.environ, fetch=probes._fetch, clock=None, stdin=None, tty=None, width=None,
          cwd=None, chdir=os.chdir, execve=os.execve, foreground=_foreground, tab=False, self_update=False,
          restart=None, use=None, spawn_fetch=selfupdate.spawn_fetch) -> int:
    """`clock` (default time.time; a fixed `now` freezes it) is read at the start (quota and the lead
    decision, before the updates and checks), again for the second decision after the front checks,
    and again before the registry.
    `tty` (default: `out` is a terminal) picks the sectioned layout; `width` its line width.
    With stdin and stdout on a terminal and the target the worktree of `cwd` (default: the current
    directory) and `tab` is not set, the lead starts in this process (`chdir`, then `execve`, as the last step) instead of
    in a new tab.
    `use`: a lead the user named (`bw start <lead>`), used in place of this worktree's pin for this start
    and passed to `bw lead --use <lead> --once`; no pin is written.
    `spawn_fetch`: starts the detached fetch of bw's own clone for the next start (lead/selfupdate.py)."""
    if clock is None:
        clock = time.time if now is None else (lambda: now)
    now = clock()
    if tty is None:
        tty = bool(getattr(out, "isatty", lambda: False)())
    rep = Report(out, tty=tty, width=width)

    # 1. the project, and bw itself outside it
    try:
        project = resolve_project(path or cwd or os.getcwd(), config, run)
    except NotARepository as e:
        for line in not_a_repository_help(e, (env or {}).get("HOME")).splitlines():
            rep.say(line)  # every plain line keeps the `bw start: ` prefix
        return 2
    except ValueError as e:
        rep.say(str(e))
        return 2
    bw = os.path.realpath(bw_path or os.path.join(ROOT, "bin", "bw"))
    refusal = refuse_inside(project, bw, config.get("path"))
    if refusal:
        rep.say(refusal)
        return 2
    profile = (config.get("profiles") or {}).get(project.profile) or {}
    runtimes = verifymod.lead_runtimes(config)
    rt_tool = runtime_tools(config)
    tools = orca.active_tools(config)
    plans = rotation.plans_touched(config, profile, use or runner.read_pin(state, project.worktree_key))
    stdin = stdin or sys.stdin
    # `here` is decided on the target the user named: after a swap to a task worktree it stays as it was.
    # The current directory's worktree (a path inside it counts), resolved once: for `here` and the sweep.
    cwd_worktree, cwd_skip = _cwd_worktree(config, run, cwd)
    here = (not tab and _terminal(out) and _terminal(stdin) and foreground(stdin) and cwd_worktree == project.worktree)
    offerable = _offerable(out, stdin, env, foreground)
    restarted = env.get(selfupdate.RESTARTED_ENV)
    env = {k: v for k, v in env.items() if k != selfupdate.RESTARTED_ENV}  # never passed on to a lead
    os.environ.pop(selfupdate.RESTARTED_ENV, None)  # a lead's environment is built from os.environ too
    bw_root = os.path.dirname(os.path.dirname(bw))
    if dry_run:
        return _dry_run(config, state, project, profile, runtimes, rt_tool, tools, plans, run, now, update, verify,
                        bw, env, rep, here, bw_root if self_update else None, offerable=offerable, use=use)
    if not restarted:  # a restarted bw start goes on under the header its first run printed
        rep.header(project.worktree)
    if update and self_update and (config.get("updates") or {}).get("self_update", True):
        action = _self_update(rep, bw_root, run, env, restarted, restart, spawn_fetch)
        if action == "restart":
            return 0  # only when the restart hook returns (a test); a real restart does not come back
        if action == "stop":
            return 1

    # 1a. a lead runs here: the one question (a task worktree, a resume, or the checks only), then the sweep
    target = project
    named_ok = True
    if use:  # from disk, as the dry run does: a named lead refused now gets no task worktree made for it
        named_ok = _quota_and_lead(config, state, project, profile, plans, now, _Later(), use)[0].lead == use
    project, mode, code = _second_task(config, state, project, run, rep, stdin, offerable, now, bw, named_ok)
    if code is not None:
        return code
    if project is not target:  # the pin was copied first: plans_touched reads the new key's pin
        profile = (config.get("profiles") or {}).get(project.profile) or {}
        plans = rotation.plans_touched(config, profile, use or runner.read_pin(state, project.worktree_key))
    # A cwd that could not be resolved skips the sweep: it might be a task worktree a shell is in.
    swept = [] if cwd_skip is None else taskworktree.sweep(state, project, run, now, config,
                                                           {project.worktree, target.worktree} | cwd_skip)
    try:  # asks whose worktree is gone (a removed task worktree, a deleted folder) close as withdrawn
        inbox.expire(state, now=now)
    except OSError:
        pass

    # The lead first (option A, 2026-11-28): quota and the decision come before the checks, so only the
    # chosen lead's own runtime is checked in front; every other lead runtime is checked in the
    # background and its result goes to the lead's session. Checks stays open until the front checks
    # end, so the Quota lines are held and print after them, where they always did.
    if update:
        rep.begin("Updates")
    started = now
    later = _Later()  # the Quota lines print after the checks, in both layouts, as they always did
    decision, quota_rows = _refresh_and_decide(config, state, project, profile, plans, run, fetch, env, now, later, use)
    if use and decision.lead != use and mode != "checks":  # refused before any update or check
        later.replay(rep)
        rep.bad("Lead", _refusal(use, decision))
        return 1
    lead_rt = config["leads"][decision.lead]["runtime"] if decision.lead else None
    back = [rt for rt in runtimes if verify and lead_rt and rt != lead_rt and verifymod.items_for_runtime(config, rt)]
    all_runtimes, runtimes = runtimes, [rt for rt in runtimes if rt not in back]

    # 2 and 3. updates, and the re-verify pool fed as each tool finishes
    items_by_rt, updated_rts = {}, set()

    # Each part that can take minutes is named here; while any runs, a "still waiting" line repeats.
    # A heartbeat line goes to Checks: Report prints it under Updates while that section is open.
    progress = Progress(lambda text: rep.wait("Checks", text))

    def on_attack(rt, todo):
        progress.begin(("checks", rt), f"{rt} checks")
        rep.wait("Checks", _wait_text(rt, todo, updated_rts))

    def on_lock_wait(rt):
        progress.begin(("lock", rt), f"the {rt} lock")
        rep.wait("Checks", f"waiting for the {rt} lock: an update of {rt} holds it (another bw start, or a "
                           f"bw that updates {rt}, is running). The checks of {rt} start when it ends.")
        return lambda: progress.end(("lock", rt))

    def check(rt, version_ok):
        try:
            items = verifymod.reverify(config, state, rt, now, run=run, allow_run=verify, version_ok=version_ok,
                                       on_attack=on_attack, on_lock_wait=on_lock_wait)
        except Exception as e:  # one runtime's failure is its line, never the start's end
            items = [verifymod.Item(rt, "verify", "failed", f"{type(e).__name__}: {e}")]
        finally:
            progress.end(("checks", rt))
        items_by_rt[rt] = items
        for item in items:
            _item_line(rep, item)

    with progress:
        submitted = set()
        waiting = [rt for rt in runtimes if update and rt in rt_tool]
        last = read_json(os.path.join(state, "start.json"), {})
        previous = last.get("tools") if isinstance(last, dict) else None
        previous = previous if isinstance(previous, dict) else {}
        results = dict(previous)  # --no-update keeps each tool's history (last_update_at) for the next start
        try:
            with ThreadPoolExecutor(max_workers=max(1, len(runtimes))) as pool:
                def submit(rt, version_ok):
                    if rt not in submitted:
                        submitted.add(rt)
                        pool.submit(check, rt, version_ok)

                for rt in runtimes:
                    if rt not in waiting:
                        submit(rt, True)
                if update:
                    _no_lock_line(rep, config, all_runtimes, rt_tool, tools)
                    names = updates.will_update_names(config, previous, now)
                    if names:
                        rep.wait("Updates", f"updating {', '.join(names)}. This can take a minute.")

                    def on_done(res):
                        progress.end(("update", res.tool))
                        if res.result == "updated":
                            updated_rts.add(res.runtime)
                        _tool_line(rep, res)
                        if res.runtime in waiting:
                            submit(res.runtime, res.after != updates.UNREADABLE)

                    results = updates.update_all(config, state, now, run=run, on_done=on_done, previous=previous,
                                                 on_start=lambda name: progress.begin(("update", name), f"{name} update"))
                    for rt in waiting:  # a runtime whose tool never reported still gets its check
                        submit(rt, True)
        finally:
            rep.end("Updates")
        # The decision again, on what is on disk now: `bw lead` decides once more in a moment, and a cap
        # that came or went during the updates and checks can change it. A lead on a runtime sent to the
        # background would then be refused; check that runtime here too.
        decision, quota_rows = _redecide(config, state, project, profile, plans, clock(), decision, quota_rows, later, use)
        moved = config["leads"][decision.lead]["runtime"] if decision.lead else None
        if moved in back:
            back.remove(moved)
            runtimes.append(moved)
            check(moved, True)
        verify_items = [i for rt in runtimes for i in items_by_rt.get(rt, [])]
        _guard_evals(config, runtimes, state, verify, run, rep, profile=project.profile, progress=progress)
        for rt in back:
            for kind, _ in verifymod.items_for_runtime(config, rt):
                item = verifymod.Item(rt, kind, "background", "")
                verify_items.append(item)
                _item_line(rep, item)
    later.replay(rep)

    # 4. the quota and lead lines were decided above; they print here, after the checks
    orca_entry = results.get("orca")
    orca_version = (orca_entry.get("after") if isinstance(orca_entry, dict) else None) or (orca.app_version() if orca.in_use(config) else None)
    if decision.lead:
        opens = mode != "checks" and not _lead_running(state, project)
        if opens and not use and profile.get("lead_share"):  # the `bw lead` opened below starts this lead, not a later turn
            turns.reserve(state, project.worktree_key, decision.lead)
        startview.write_summary(state, project.worktree_key,
                                _summary_lines(decision, quota_rows, results if update else {}, verify_items, back, verify,
                                               task=taskworktree.is_task(state, project, run)),
                                unread=opens)
    write_json_atomic(os.path.join(state, "start.json"),
                      {"ts": started, "project": project.worktree, "tools": results,
                       "verify": [i._asdict() for i in verify_items], "orca_version": orca_version})

    # 5. the registry (derived; after start.json, which holds the versions it shows); its line prints last
    rep.begin("Lead")  # the epilogue (Also) waits for the lead's section
    try:
        registry.write(state, registry.build(config, state, clock(), run=run))
        registry_line = (rep.line, f"registry: {registry.path(state)}")
    except Exception as e:  # a derived file; never the start's end, and never the exception's text
        registry_line = (rep.bad, f"registry not written ({type(e).__name__})")

    if verify:
        try:
            interactive.maybe_offer(config, state, stdin or sys.stdin, out, profile=project.profile)
        except Exception as e:  # never the start's end, and never the exception's text
            rep.bad("Also", f"guard interactive check: failed to run ({type(e).__name__})")
        try:
            offer.maybe_offer(config, state, project.profile, stdin or sys.stdin, out, clock())
        except Exception as e:  # never the start's end, and never the exception's text
            rep.bad("Also", f"guard review offer: failed to run ({type(e).__name__})")

    # the instructions copies are refreshed before a lead can read them; their lines print with the checks
    instruction_lines = instructions.refresh(config, state, env=env, now=now)

    # 6. the workspace
    code, launch = _workspace(state, project, run, bw, env, rep, orca.canvas(config), decision, here, chdir, execve,
                              open_lead=mode != "checks", use=use)
    rep.end("Lead")

    # 7. the seats, in the background (a tab is already open by now; with the lead to start here, the check
    # spawns before the lead does, because the exec is the last step; no seat key is read here)
    _seats(config, state, verify, bw, rep, env)
    _background(state, project, back, env, rep)

    # 8. pointers and checks
    for line in swept:
        rep.line("Also", line)
    rep.line("Also", "cockpit: run `bw cockpit` to see all of this in a browser")
    orca_lines = checks.marked("orca", orca_checks(state, run)) if orca.in_use(config) else []
    for state_, text in orca_lines + checks.marked("cc-switch", ccswitch.check_settings()) \
            + instruction_lines:
        (rep.bad if state_ == "warn" else rep.line)("Also", text)  # only a warning is a failure
    registry_line[0]("Also", registry_line[1])
    if limits.shown(config):
        rep.line("Also", limits.shown(config))
    for w in config.get("warnings", []):
        rep.line("Also", f"config warning: {w}")
    return launch() if launch else code  # the exec is last: nothing after it would run


def guard_eval_results(config, state, runtimes, run=proc.run):
    """[(runtime, status)] of the guard evals for `runtimes`, for the background checks (no profile pin
    applies there: a pin is per worktree, and the eval result is per runtime)."""
    import io
    return _guard_evals(config, runtimes, state, True, run, Report(io.StringIO()))


def _guard_evals(config, runtimes, state, verify, run, rep, profile=None, progress=None):
    """The guard eval for each runtime with a guarded lead; it runs only when its key changed. With no
    judge model, or a profile pinned shadow, nothing can promote: no eval runs and no line prints.
    Returns [(runtime, status)] for the evals that ran."""
    results = []
    if not any_judge(config) or (profile and gate.pin(config, profile) == "shadow"):
        return results
    for rt in runtimes:
        if not judge_model(config, rt):
            continue
        if not any(kind == "guard" for kind, _ in verifymod.items_for_runtime(config, rt)):
            continue
        try:
            why = evaluate.will_run(config, state, rt, allow_run=verify)
            if why:
                rep.wait("Checks", f"testing the {rt} guard against the judge model. This takes about a minute and "
                                   f"uses a little model quota, because {why}. Please wait.")
        except Exception:  # a notice only: never the start's end
            pass
        if progress is not None:
            progress.begin(("guard", rt), f"the {rt} guard eval")
        try:
            status, line = evaluate.ensure(config, state, rt, allow_run=verify, run=run)
        except Exception as e:  # one runtime's failure is its line, never the start's end, and never the text
            status, line = "fail", f"guard eval {rt}: failed to run ({type(e).__name__})"
        finally:
            if progress is not None:
                progress.end(("guard", rt))
        mark = {"pass": OK, "fail": BAD}.get(status, INFO)
        rep.line("Checks", line, mark)
        results.append((rt, status))
    return results


def _seats(config, state, verify, bw, rep, env):
    if not verify:
        rep.line("Also", "seats: not checked (--no-verify)")
        return
    try:  # the child gets start()'s own config and state, as absolute paths (as the lead does)
        started = seat_verify.spawn_verify(config, state, bw=bw, env=dict(_passed(env)))
    except Exception as e:  # never the start's end, and never the exception's text
        rep.bad("Also", f"seats: could not start the check ({type(e).__name__})")
        return
    log = os.path.join(state, "seats", "verify-log.txt")
    rep.line("Also", f"seats: checking in the background. Log: {log}" if started else "seats: a verify is already running")


def _quota_and_lead(config, state, project, profile, plans, now, rep, use=None):
    """Print the plans' quota; return the lead decision (printed by `_announce`, once the lead is certain)."""
    snaps = quota.read_quota(state, config, now)
    rot = config.get("rotation") or {}
    rows, summary = _Rows(), []
    rows.summary = summary
    for p in plans:
        pcfg = config["plans"].get(p) or {}
        n = quota.notice(snaps.get(p), pcfg, now, rot.get("probe_every_min", 15))
        rows.append((p, quota.describe(snaps.get(p), pcfg) + (f" — {quota.plain_notice(n)}" if n else "")))
        summary.append((p, _summary_quota(snaps.get(p), pcfg)))
    rep.rows("Quota", rows, "quota")
    caps = quota.read_caps(state, now, rot.get("cap_expiry_hours", 5), include_expired=True)
    pinned = use or runner.read_pin(state, project.worktree_key)
    profile = rotation.with_turns(profile, turns.read(state, profile.get("lead_share") or []))
    d = decide(profile, config["leads"], rot, None, pinned, snaps, caps, now, "start")
    if use and d.reason == "pinned":
        d = d._replace(reason="chosen")
    return d._replace(reason=_lead_reason(d, profile)), rows  # words from here on


def _lead_running(state, project):
    """True when this worktree's lead lock is held: a lead runs, and bw start opens no other."""
    lock = runner.Lock(state, project.worktree_key)
    try:
        return not lock.acquire()
    finally:
        os.close(lock.fd)


def _redecide(config, state, project, profile, plans, now, decision, quota_rows, later, use=None):
    """The lead decision again from the files on disk (no probe: bw lead refreshes its own). When it
    changed, its Quota and decision lines replace the first ones."""
    trial = _Later()
    d2, rows2 = _quota_and_lead(config, state, project, profile, plans, now, trial, use)
    if d2.lead == decision.lead:
        return decision, quota_rows
    later.calls = [c for c in later.calls if c[0] != "rows"] + [c for c in trial.calls if c[0] == "rows"]
    return d2, rows2


class _Later:
    """Report calls kept for later: the Quota lines, decided before the checks, print after them."""

    def __init__(self):
        self.calls = []

    def line(self, *a, **kw):
        self.calls.append(("line", a, kw))

    def rows(self, *a, **kw):
        self.calls.append(("rows", a, kw))

    def replay(self, rep):
        for name, a, kw in self.calls:
            getattr(rep, name)(*a, **kw)
        self.calls = []


def _refresh_and_decide(config, state, project, profile, plans, run, fetch, env, now, rep, use=None):
    """Step 4 before the checks: refresh quota (probes, one Orca read; expired caps cleared), print its
    lines (held until Checks ends), and decide the lead. -> (decision, the quota rows)."""
    orca_version = orca.app_version() if orca.in_use(config) else None
    try:
        refreshed = probes.refresh(config, state, now, plans=plans, run=run, fetch=fetch, env=env,
                                   orca_version=orca_version)
    except Exception as e:  # never the text: it can carry a URL or a header
        refreshed = {"notes": [f"quota refresh failed ({type(e).__name__}); deciding on what is on disk"]}
    for line in refreshed["notes"]:
        rep.line("Quota", line)
    return _quota_and_lead(config, state, project, profile, plans, now, rep, use)


TASK_LINE = ("This is a bw task worktree on branch {branch}. bw removes it after the branch is merged into the "
             "default branch. Commit and push your work. Do not switch branches or detach HEAD here.")


def _summary_lines(decision, quota_rows, results, items, back, verify, task=None):
    """What the lead's start.md says: bw's own words, names, numbers, and paths only. `task`: the record
    entry when the worktree is a bw task worktree."""
    lines = [f"Lead: {decision.lead} ({decision.reason})"]
    if task:
        lines.append(TASK_LINE.format(branch=task["branch"]))
    lines += [f"Quota {name}: {text}" for name, text in quota_rows.summary]
    lines += [f"Update {tool}: {entry.get('result')}" for tool, entry in sorted(results.items())
              if isinstance(entry, dict) and entry.get("result")]
    lines += [startview.item_text(i) for i in items]
    if back:
        lines.append("The background results are added below when they finish.")
    lines.append("Seats: checking in the background" if verify else "Seats: not checked (--no-verify)")
    return lines


def _background(state, project, back, env, rep):
    """The lead checks bw start did not wait for, in one detached child (lead/bgchecks.py)."""
    if not back:
        return
    try:
        started = bgchecks.spawn(state, project.worktree_key, back, env=dict(_passed(env)))
    except Exception as e:  # never the start's end, and never the exception's text
        rep.bad("Also", f"lead checks ({', '.join(back)}): could not start in the background ({type(e).__name__})")
        bgchecks.not_run(state, project.worktree_key, back, f"the check could not start ({type(e).__name__})")
        return
    if started:
        rep.line("Also", f"lead checks ({', '.join(back)}): running in the background. Log: {bgchecks.log_path(state)}")
        return
    rep.line("Also", f"lead checks ({', '.join(back)}): another background check is running; "
                     "run `bw start` again when it ends")
    bgchecks.not_run(state, project.worktree_key, back, "another background check was running")


class _Rows(list):
    """The Quota rows as printed, with `summary`: the same plans in bw's own words for the lead."""
    summary = ()


def _summary_quota(snapshot, plan_cfg):
    """A plan's quota for start.md: the windows and the age, never a snapshot's notes or reason, which
    can carry a tool's text."""
    if not isinstance(snapshot, dict) or snapshot.get("unknown"):
        return "unknown (see `bw status`)"
    text = quota.describe({**snapshot, "note": None, "notes": None, "reason": None}, plan_cfg)
    return "unknown (see `bw status`)" if text.startswith("unknown") else text


def _pane_line(rep, config, lead):
    """The dry run's line for the live pane check that `bw lead` runs before every lead
    (`lead/claude_pane.ensure`); nothing is called here. Every runtime gets the source check, which
    uninstalls the pane when bw's checkout is unsafe; only a claude-code lead with `claude_pane` not
    false also gets the install or update."""
    if not lead:
        return
    if (config.get("leads") or {}).get(lead, {}).get("runtime") == "claude-code" and config.get("claude_pane") is not False:
        rep.line("Lead", "would ensure the live pane plugin")
    else:
        rep.line("Lead", "would check the live pane's source before the lead starts "
                         "(an unsafe bw checkout uninstalls the pane)")


def _refusal(use, d):
    return (f"{use} cannot start now ({d.notice or 'not available'}); no other lead starts. "
            f"Run bw start without a lead to rotate")


def _announce(rep, d, here=False):
    """The lead decision's lines (the Lead section opens here). `here`: the lead starts in this terminal."""
    if d.notice:
        rep.line("Lead", d.notice)
    if d.lead:
        rep.ok("Lead", f"{d.lead} ({d.reason})" + (", starting here" if here else ""),
               label="lead")
    else:
        rep.bad("Lead", f"no lead would start — {d.notice or 'no lead available'}")


def _start_here(project, bw, env, rep, chdir, execve, use=None):
    """The step that replaces this process with the lead: what the .command file does (`cd`, the
    exported config and state dir, `exec bw lead`). It returns only when `execve` does (a test's)
    or fails."""
    def launch():
        # Everything that reads the current directory comes before the chdir: a relative
        # BALANCEWHEEL_CONFIG or BW_STATE_DIR means the directory the user typed `bw start` in.
        lead_env = {**os.environ, **dict(_passed(env))}
        by_hand = f"cd {shlex.quote(project.worktree)} && {_lead_command(bw, env, use)}"
        try:
            chdir(project.worktree)
            execve(bw, [bw, *_lead_args(use)], lead_env)
        except OSError as e:
            rep.bad("Also", f"could not start the lead here ({type(e).__name__}); run it yourself: {by_hand}", raw=True)
            return 1
        return 0
    return launch


def _workspace(state, project, run, bw, env, rep, canvas, decision, here=False, chdir=os.chdir, execve=os.execve,
               open_lead=True, use=None):
    """Open the worktree. -> (exit code, the launch step when the lead starts in this terminal, else None).
    `open_lead` False (the user chose the checks only): nothing opens and nothing prints, even when the
    lead that held the lock has ended meanwhile."""
    if not open_lead:
        return 0, None
    lock = runner.Lock(state, project.worktree_key)
    try:
        if not lock.acquire():
            rep.line("Lead", f"{runner.holder_line(project.worktree, lock.path)}; not opening another")
            return 0, None
    finally:
        os.close(lock.fd)  # closing releases the flock taken just to test it
    if use and decision.lead != use:  # the decision after the checks: the named lead cannot start now
        rep.bad("Lead", _refusal(use, decision))
        return 1, None
    _announce(rep, decision, here)
    if here:
        return 0, _start_here(project, bw, env, rep, chdir, execve, use)
    code = _open_tab(state, project, run, bw, env, rep, canvas, use)
    return code, None


def _open_tab(state, project, run, bw, env, rep, canvas, use=None):
    cmd = _lead_command(bw, env, use)
    if canvas == "orca":
        up, why = orca.running(run)
        if up:
            r = run(_orca_argv(project, cmd), ORCA_CREATE_TIMEOUT_S)
            if r.rc == 0 and not r.timed_out:
                rep.ok("Lead", f"opened an Orca pane for {project.worktree}")
                return 0
            rep.bad("Lead", f"orca terminal create failed ({'timed out' if r.timed_out else _detail(r)}); opening a Terminal tab instead")
        else:
            rep.line("Lead", f"orca: {why}; opening a Terminal tab")
    path, content = _command_file(state, project, bw, env, use)
    _write_command_file(path, content)
    if canvas == "ghostty":
        r = run(_ghostty_argv(path, project.worktree), GHOSTTY_TIMEOUT_S)
        if r.rc == 0 and not r.timed_out:
            rep.ok("Lead", f"opened a Ghostty tab for {project.worktree}")
            return 0
        rep.bad("Lead", f"ghostty: could not open a tab ({_ghostty_detail(r)}); opening a Terminal tab instead")
    r = run(["open", "-a", "Terminal", path], OPEN_TIMEOUT_S)
    if r.rc == 0 and not r.timed_out:
        rep.ok("Lead", f"opened a Terminal tab for {project.worktree}")
        return 0
    rep.bad("Lead", f"could not open a Terminal tab ({'timed out' if r.timed_out else _detail(r)}); "
                    f"run it yourself: cd {shlex.quote(project.worktree)} && {cmd}", raw=True)
    return 1


def _self_update(rep, root, run, env, restarted, restart, spawn_fetch=selfupdate.spawn_fetch):
    """Fast-forward bw's own checkout to the last fetch and start the next fetch.
    Returns `"restart"` when bw start restarts on the new code (once: not after a restart),
    `"stop"` when the install checkout was left incomplete, else `"continue"`."""
    if restarted:
        before, _, after = restarted.partition(" ")
        rep.ok("Updates", f"bw: updated {before} → {after}")
        return "continue"
    with Progress(lambda text: rep.wait("Updates", text)) as progress:
        progress.begin("merge", "the bw update (git merge --ff-only)")
        res = selfupdate.update(root, run, environ=env, spawn=spawn_fetch)
    if res.fetch_error:
        rep.bad("Updates", f"bw: last background fetch failed ({res.fetch_error})")
    if res.state == "incomplete":
        rep.bad("Updates", f"bw: update failed ({res.detail})")
        return "stop"
    if res.spawn_error:
        rep.bad("Updates", f"bw: could not start background fetch ({res.spawn_error})")
    if res.state == "updated":
        note = f" ({res.detail})" if res.detail else ""
        rep.ok("Updates", f"bw: updated {res.before} → {res.after}{note}; starting again on the new version")
        if restart is not None:
            restart({**env, selfupdate.RESTARTED_ENV: f"{res.before} {res.after}"})
            return "restart"
        rep.line("Updates", "bw: the new version runs from the next command")
    elif res.state == "current":
        if res.spawn_error:
            rep.ok("Updates", f"bw: {res.after}, current as of the last fetch")
        else:
            rep.ok("Updates", f"bw: {res.after}, current as of the last fetch (the next one runs in the background)")
    elif res.state == "skipped":
        rep.line("Updates", f"bw: not updated: {res.detail}")
    else:
        rep.bad("Updates", f"bw: update failed ({res.detail})")
    return "continue"


def _dry_offer(state, project, run, now, held=True):
    """The dry run's lines: for a held target, or a main checkout with no lead (`held` False), the task worktree
    bw would offer (or why not), and the idle ones. Read-only: the lock probe opens no file that is not there,
    and nothing is made. A free main checkout with nothing to offer but here gets no lines."""
    short, why = _default_short(project, run)
    idle = taskworktree.idle(state, project, run)
    lines = []
    if not held:
        local = bool(short) and _local_default(project, run)
        if (why in taskworktree.NO_DEFAULTS or local) and not idle:
            return []
        head = _main_head(project, run)
        if local or not (short and head == f"refs/heads/{short}"):  # Enter works here; `n` (with a default branch) makes one
            lines.append((f"would ask; Enter would {_head_words(head)[1]}", False))
    if short:
        sha = run(["git", "-C", project.main_worktree, *handoff.SAFE, "rev-parse", "-q", "--verify",
                   f"refs/heads/{short}^{{commit}}"], taskworktree.GIT_TIMEOUT, env=handoff._env())
        if sha.rc != 0 or sha.timed_out or not sha.out.strip():
            short, why = None, COULD_NOT_CHECK_DEFAULT
    if short:
        tid = taskworktree.new_id(now, lambda t: False)
        folder = taskworktree.task_folder(project.main_worktree, tid)
        lines.append((f"would offer a {'second' if held else 'new'} task: {shlex.join(['git', 'worktree', 'add', '-b', 'bw/' + tid, folder, sha.out.strip()])}", True))
    else:
        lines.append((f"would offer no new task worktree: {why}", False))
    for e in idle:
        commits = "?" if e.get("commits") is None else e["commits"]
        lines.append((f"would offer to resume {e['id']} ({commits} commits, no lead)", False))
    return lines


def _dry_run(config, state, project, profile, runtimes, rt_tool, tools, plans, run, now, update, verify, bw, env, rep,
             here=False, bw_root=None, offerable=False, use=None):
    rep.header(project.worktree, dry_profile=project.profile)
    if update and bw_root and (config.get("updates") or {}).get("self_update", True):
        rep.line("Updates", f"would update bw: {shlex.join(selfupdate.merge_argv(bw_root))} (only when its checkout "
                            f"has no local changes), then {shlex.join(selfupdate.fetch_argv(bw_root))} in the background "
                            f"for the next start")
    for name, tcfg in tools.items():
        rep.line("Updates", _tool_plan_line(name, tcfg or {}, update))
    if update:
        _no_lock_line(rep, config, runtimes, rt_tool, tools)
    later = _Later()  # the decision comes first, as in a real start; its Quota lines print after Checks
    for p in plans:
        later.line("Quota", f"would read quota for plan {p}")
    decision, _ = _quota_and_lead(config, state, project, profile, plans, now, later, use)
    lead_rt = config["leads"][decision.lead]["runtime"] if decision.lead else None
    for rt in runtimes:
        kinds = [KIND_WORDS.get(k, k) for k, _ in verifymod.items_for_runtime(config, rt)]
        bg = verify and kinds and lead_rt and rt != lead_rt
        rep.line("Checks", f"would check {rt}: {', '.join(kinds) if kinds else 'nothing to check'}"
                 + (" (--no-verify: a changed key stays pending)" if kinds and not verify else "")
                 + (" in the background (not the lead's runtime)" if bg else ""))
    later.replay(rep)
    if use and decision.lead != use:
        rep.bad("Lead", "would refuse: " + _refusal(use, decision))
        return 1
    held = not taskworktree.lock_free(state, project.worktree_key)
    if offerable and (held or project.worktree == project.main_worktree):
        for text, raw in _dry_offer(state, project, run, now, held):
            rep.line("Lead", text, raw=raw)
    _announce(rep, decision)
    _pane_line(rep, config, decision.lead)
    cmd = _lead_command(bw, env, use)
    up, why = orca.running(run) if orca.canvas(config) == "orca" and not here else (False, None)
    if here:
        rep.line("Lead", f"would start the lead here: {cmd}", raw=True)
    elif up:
        rep.line("Lead", f"would run: {shlex.join(_orca_argv(project, cmd))}", raw=True)
    else:
        path, content = _command_file(state, project, bw, env, use)
        rep.line("Lead", f"orca: {why}; would write {path}:" if why else f"would write {path}:")
        for line in content.splitlines():
            rep.detail("Lead", line)
        if orca.canvas(config) == "ghostty":
            rep.line("Lead", f"would open a Ghostty tab: osascript <new-tab script> "
                             f"{shlex.join([_ghostty_command(path), project.worktree])}", raw=True)
        else:
            rep.line("Lead", f"would run: {shlex.join(['open', '-a', 'Terminal', path])}", raw=True)
    rep.line("Also", "would check seats in the background" if verify else "seats: would not check (--no-verify)")
    return 0
