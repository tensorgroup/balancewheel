"""sandbox.py — bw sandbox: OS-level containment for leads that have none of their own (pi).

A lead may write its worktree, the git data it needs to commit, its runtime's own state, and
its checkpoint dir — nothing else. Git control files stay write-denied, because a hook or
`core.hooksPath` planted there runs later outside any sandbox. Rules are ordered: Seatbelt
lets a later rule override an earlier one, which is how a linked worktree gets its own admin
dir back after the shared `worktrees/` dir is denied. Both backends also deny asking other
processes to act (LaunchServices opens, Apple Events, preference writes, launchctl): a payload
written to scratch could otherwise run unsandboxed. For the same reason they hide a canvas's
control token and refuse its socket (CANVAS_CONTROL_DIRS), and refuse connections to the
canvas and cockpit ports on any host (denied_ports). bw's sealed copies of third-party databases are
unreadable, and so are the inbox record (every project's asks and answers) and every other
worktree's answers view; the lead's own view dir is readable, and no write rule covers it. bw's own
checkout and the `bw` link on PATH that points into it are readable (`bw_reads`), never writable, so a
lead can start `bw run` and `bw-panel-wait` under nono, which denies reads under the home folder. For
the same reason the install root of the `python3` they run is readable when it is under the home folder
(`python_reads`).

    python3 -m lead.sandbox run --worktree DIR --state-dir DIR [--read P]... [--write P]...
        [--env K=V]... [--private-home] [--deny-port N]... [--backend nono|sandbox-exec] -- argv...
"""
import glob
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections import namedtuple

Grants = namedtuple("Grants", "rules read deny_read reread tool_read extra")    # rules: [(allow|deny, subpath|literal, path)]
# deny_read: paths no read grant reaches (bw's sealed copies, the inbox record, the answers views);
# reread: paths inside a deny_read that are readable again (the lead's own answers view), emitted after it;
# tool_read: a seat's toolchain reads (seats.grants). Unlike `read`, they never lift a secret deny;
# extra: raw Seatbelt deny rules that go last in both backends' profiles (seats.grants: agent sockets, keychain).
Grants.__new__.__defaults__ = ((), (), (), ())
RuntimeGrants = namedtuple("RuntimeGrants", "read write env private_home deny_write rewrite own_signals deny_node "
                                            "deny_keychain")
# deny_write: paths inside `write` that stay read-only; rewrite: paths inside a deny_write that the runtime
# writes again (its own state, not code), always inside `write`, so they cannot widen the grants.
# own_signals: a process may signal only itself and its direct children (OWN_SIGNALS), so a lead's command
# cannot kill or stop the guard's hook process, which agy reads as "allow" (measured 2026-12-05).
# deny_node: dirs inside `write` whose node is write-denied (no rename or removal), so the denies on the
# names inside them cannot be got around by renaming the dir.
# deny_keychain: no keychain service and no read of ~/Library/Keychains (a runtime whose login is a file; none today).
RuntimeGrants.__new__.__defaults__ = ((), (), False, (), False)
KEYCHAIN_SERVICES = ("com.apple.SecurityServer", "com.apple.securityd", "com.apple.securityd.xpc")


def keychain_denies(home):
    keychains = os.path.realpath(os.path.join(home, "Library", "Keychains"))
    return ["(deny mach-lookup " + " ".join(f'(global-name "{n}")' for n in KEYCHAIN_SERVICES) + ")",
            f'(deny file-read* (subpath "{check_path(keychains)}"))']
# Checked under sandbox-exec 2026-12-05: a sibling or an outside process gets EPERM; self and a child do not.
OWN_SIGNALS = ["(deny signal)", "(allow signal (target self))", "(allow signal (target children))"]
# Every other lead on sandbox-exec: signals stay inside its own sandbox (nono does the same by itself), so
# no lead can signal another session's hook or the user's processes; its own grandchildren stay killable.
SAME_SANDBOX_SIGNALS = ["(deny signal)", "(allow signal (target same-sandbox))"]
BW_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # bw's checkout (lead.paths.ROOT)

IPC_DENIES = ["(deny lsopen)", "(deny appleevent-send)", "(deny user-preference-write)",
              '(deny process-exec (literal "/usr/bin/open") (literal "/usr/bin/osascript") '
              '(literal "/bin/launchctl") (literal "/usr/bin/defaults"))',
              # launchctl has no operation-level deny like lsopen; a copy of the binary would run
              # from a writable dir, so it is unreadable too.
              '(deny file-read* (literal "/bin/launchctl"))']
# Canvases that run commands on request: Orca (terminal create/send over a unix socket and a
# localhost WebSocket, token in its dir) and herdr (pane input/read over an unauthenticated
# socket under its config dir). A filesystem allow-list does not cover asking an uncontained
# process to write: hide the token and refuse the socket. Denied whether or not installed.
CANVAS_CONTROL_DIRS = ["Library/Application Support/orca", ".config/herdr"]
# The user's own Codex background server runs outside any sandbox and takes turns from local clients
# over sockets under ~/.codex: a lead must not read them or connect to them (a Codex bypass lead has its
# own home; this is for every lead's shell). Kept apart from CANVAS_CONTROL_DIRS, which the guard's
# rules version hashes.
SERVER_SOCKET_DIRS = [".codex/app-server-daemon", ".codex/app-server-control", ".codex/ipc",
                      f"/private/tmp/codex-daemon-{os.getuid()}"]  # the daemon socket's link target
# Loopback ports that take commands or hand out data: Orca's orcad WebSocket and cc-switch's
# proxy. The cockpit's port is denied too: cookies are not port-isolated (RFC 6265 §8.5).
CANVAS_CONTROL_PORTS = [6768, 15721]
DEFAULT_COCKPIT_PORT = 8765
# The secrets every lead profile denies. A lead pushes and installs, so its git credential store and
# package registry tokens stay readable to it: the seats' longer list is seats.grants.SEAT_SECRET_READS.
# Kimi Code's login stays on it after bw dropped that runtime: a user may still have the file.
SECRET_READS = [".ssh", ".aws", ".gnupg", ".netrc", ".config/gh", ".docker/config.json",
                ".codex/auth.json", ".claude/.credentials.json", ".kimi-code/credentials", ".pi/agent/auth.json",
                ".gemini/oauth_creds.json", ".config/gcloud",
                ".cc-switch"]  # its DB holds Codex auth and copies of every vendor config


def denied_ports(config=None):
    """Loopback ports every lead sandbox refuses: the canvas ports, the default cockpit port,
    and the configured cockpit port (read raw; the config loader validates it)."""
    ports = set(CANVAS_CONTROL_PORTS) | {DEFAULT_COCKPIT_PORT}
    port = ((config or {}).get("cockpit") or {}).get("port")
    if port is not None:
        ports.add(int(port))  # never a string spliced into a profile
    return sorted(ports)


# Where `bw seat verify` runs its attacks: each run dir holds a copy of a seat's login while it runs.
# A lead never reads it, and a seat reads only its own attack's target and home (seats.grants).
SEAT_ATTACK_ROOT = os.path.join("~", ".cache", "bw-seat-attack")
PANEL_READS_FILES = ("panel-reads.json", "panel-reads.lock")  # panel.reads FILE and LOCK
# bw's guard log and guard state files under state_dir: a lead never reads them
GUARD_STATE = ("guard.jsonl", "guard-mode.json", "guard-verify.json", "guard-eval.json", "guard-offer.json",
               "guard-interactive.json")


def linked_guard_files(state):
    """The guard state files in `state` that are a symlink or have more than one hard link: another name
    that a lead may have made, before bw denied writes there, to write bw's evidence through."""
    out = []
    for n in GUARD_STATE:
        p = os.path.join(state, n)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or st.st_nlink > 1:
            out.append(p)
    return out


def check_path(p):
    if '"' in p or "\\" in p:
        raise ValueError(f"refusing a sandbox path containing a quote or backslash: {p!r}")
    return p


def _real(p):
    return check_path(os.path.realpath(os.path.expanduser(p)))


def refuse_overlap(target, writable):
    t = _real(target)
    for w in writable:
        w = _real(w)
        if t == w or t.startswith(w.rstrip("/") + "/") or w.startswith(t.rstrip("/") + "/"):
            raise ValueError(f"refusing: {t} overlaps writable grant {w}")


def _git_dir(worktree):
    r = subprocess.run(["git", "-C", worktree, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True, check=True)
    return os.path.realpath(r.stdout.strip())


def git_config_reads():
    """A lead's read of the user's global git config: `~/.gitconfig` and the `~/.config/git` dir, when
    they exist, as real paths, plus the link node of each symlinked one (dotfiles). git dies when one
    exists but is unreadable, and an [include] may name any file in the dir. Read only. A seat reads
    the config files only (seats.grants.seat_git_config_reads)."""
    home = os.path.expanduser("~")
    cfg = [os.path.join(home, ".gitconfig"), os.path.join(home, ".config", "git")]
    return ([_real(p) for p in cfg if os.path.exists(p)]
            + [check_path(os.path.abspath(p)) for p in cfg if os.path.islink(p)])


def bw_reads(root=BW_ROOT, which=shutil.which):
    """Read grants that let a contained lead start `bw` (`bw run` and its request-file fallback): bw's
    checkout, and the `bw` link on PATH when it points into the checkout (the link node itself; nono
    resolves grants to real paths). Nothing when the checkout holds the home folder: a read grant there
    would lift the secret denies."""
    real = os.path.realpath(root)
    if _inside(os.path.realpath(os.path.expanduser("~")), [real]):
        return []
    out = [check_path(real)]
    link = which("bw")
    if link and os.path.islink(link) and _inside(os.path.realpath(link), [real]):
        out.append(check_path(os.path.abspath(link)))
    return out


# Folders under the home folder that many tools share: a Python whose root is one of them (or holds one) gets no
# read grant, because the grant would cover bw's state dir, runtime homes, and other apps' data.
SHARED_ROOTS = (".local", ".config", ".cache", "Library")


def bw_folders(state_dir=None):
    """bw's own folders, real paths: the state dir, bw's checkout, the config file's folder, and the
    configured `state_dir`, `metrics_log` folder, `commands_dir`, and `bin_dir` (read best-effort from the
    config file; an unreadable config adds nothing)."""
    from metrics.config import config_path
    path = config_path()
    out = [p for p in (state_dir, BW_ROOT, os.path.dirname(path)) if p]
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        obj = {}
    if isinstance(obj, dict):
        for k in ("state_dir", "commands_dir", "bin_dir", "metrics_log"):
            v = obj.get(k)
            if isinstance(v, str) and v:
                out.append(os.path.dirname(os.path.expanduser(v)) if k == "metrics_log" else os.path.expanduser(v))
    return [os.path.realpath(p) for p in out]


def python_reads(which=None, state_dir=None):
    """Read grants that let a contained lead run the `python3` that `bw` runs: `bin/bw` starts with
    `#!/usr/bin/env python3`, so that is the first `python3` on the lead's PATH (bw's own). nono denies
    reads under the home folder, so a Python installed there (pyenv, uv, asdf) needs its install root.
    The path is resolved to its real file; the root is the parent of its `bin/` dir and must hold the
    standard library (`lib/python3.N/os.py`, the landmark Python itself uses). Also the link node where
    PATH finds it, when that is a link under the home folder (nono resolves grants to real paths). Nothing
    for a Python outside the home folder (it is readable already), and nothing for a root that is not a
    Python install or that holds the home folder: a read grant there would lift the secret denies. Nothing
    either for a root that is one of SHARED_ROOTS or holds one, or that is or holds one of `bw_folders`
    (`--prefix=$HOME/.local` would make bw's state dir readable): use a `python3` outside the home folder."""
    exe = (which or shutil.which)("python3")
    if not exe:
        return []
    home = os.path.realpath(os.path.expanduser("~"))
    real = os.path.realpath(exe)
    bin_dir = os.path.dirname(real)
    prefix = os.path.dirname(bin_dir)
    if os.path.basename(bin_dir) != "bin" or prefix == home or not _inside(prefix, [home]) or _inside(home, [prefix]):
        return []
    if not glob.glob(os.path.join(glob.escape(prefix), "lib", "python3.*", "os.py")):
        return []
    shared = [os.path.realpath(os.path.join(home, r)) for r in SHARED_ROOTS]
    if any(_inside(f, [prefix]) for f in shared + bw_folders(state_dir)):  # a shared root, or holds one or a bw folder
        return []
    out = [check_path(prefix)]
    link = os.path.abspath(exe)
    if os.path.islink(link) and _inside(link, [home]) and not _inside(link, [prefix]):
        out.append(check_path(link))
    return out


def lead_grants(project, runtime, state_dir):
    """Ordered write rules and read grants for a lead working in `project.worktree`."""
    common, wt = project.common_dir, project.worktree
    state = _real(state_dir)
    # bw's own control files (locks, pins, quota, containment) must stay out of every write grant.
    refuse_overlap(state, [wt])
    homes = os.path.join(state, "homes")
    for p in runtime.write:
        rp = _real(p)
        if not rp.startswith(homes.rstrip("/") + "/"):
            refuse_overlap(rp, [state])
    handoffs = os.path.join(state, "handoffs", project.worktree_key)
    os.makedirs(handoffs, exist_ok=True)
    # The answers views are bw's: the lead reads only its own worktree's, inside no write grant.
    views = os.path.join(state, "inbox-view")
    own_view = os.path.join(views, project.worktree_key)
    os.makedirs(own_view, mode=0o700, exist_ok=True)
    rules = [("allow", "subpath", wt), ("allow", "subpath", common), ("allow", "subpath", handoffs)]
    rules += [("allow", "subpath", _real(p)) for p in runtime.write]
    # Each deny names the path as written and as resolved: a lead-made link in the worktree (`.agents` ->
    # elsewhere) must not leave the link's own name writable, nor move the deny off it.
    for p in runtime.deny_write:
        lit = os.path.normpath(os.path.abspath(os.path.expanduser(p)))
        rules += [("deny", "subpath", q) for q in dict.fromkeys((_real(p), lit))]
    rules += [("deny", "literal", _real(p)) for p in runtime.deny_node]
    denies = [_real(p) for p in runtime.deny_write]
    for p in runtime.rewrite:  # after the denies: Seatbelt takes the last rule that matches
        rp = os.path.normpath(os.path.abspath(os.path.expanduser(p)))
        if _real(rp) != rp:  # a link anywhere in it could point the allow at a denied name
            raise ValueError(f"a rewrite path must not pass through a symlink: {rp}")
        if not _inside(rp, [_real(w) for w in runtime.write]):
            raise ValueError(f"a rewrite path must be inside the runtime's write grants: {rp}")
        if not any(rp != d and _inside(rp, [d]) for d in denies):
            raise ValueError(f"a rewrite path must be strictly inside a deny_write path: {rp}")
        rules.append(("allow", "subpath", rp))
    # Anything git reads as configuration or runs as code stays read-only: hooks, config,
    # attributes (info/), submodule git dirs (modules/), other worktrees' admin dirs, and the
    # pointers that say where the git dir is — rewriting those aims git at a planted config.
    rules += [("deny", "subpath", os.path.join(common, "hooks")),
              ("deny", "literal", os.path.join(common, "config")),
              ("deny", "literal", os.path.join(common, "config.worktree")),
              ("deny", "subpath", os.path.join(common, "info")),
              ("deny", "subpath", os.path.join(common, "modules")),
              ("deny", "subpath", os.path.join(common, "worktrees")),
              ("deny", "literal", os.path.join(wt, ".git"))]  # main: the dir node (no rename); linked: the gitdir file
    own_admin = _git_dir(wt)
    if own_admin != common:  # linked worktree: give back its own admin dir, minus its pointers and config
        rules += [("allow", "subpath", own_admin),
                  ("deny", "literal", os.path.join(own_admin, "config.worktree")),
                  ("deny", "literal", os.path.join(own_admin, "commondir")),
                  ("deny", "literal", os.path.join(own_admin, "gitdir")),
                  ("deny", "literal", os.path.join(own_admin, "bw-task"))]  # the task worktree marker is bw's
    # Last, after every allow: bw's seat state (logins, homes, locks, staging) is never writable, even
    # when a custom state_dir lies inside a write grant (a linked worktree's git common dir).
    rules.append(("deny", "subpath", os.path.join(state, "seats")))
    # bw's record of task worktrees and its lock: a lead must not mark another folder for removal.
    rules += [("deny", "subpath", os.path.join(state, "worktrees")),
              ("deny", "subpath", os.path.join(state, "worktrees.lock.d"))]
    # bw's guard log, its state files, and their locks: a lead must not plant a decision, a mark, or a rule,
    # or a link or FIFO where bw opens next. (bw's atomic writer makes its temp file with mkstemp: a random
    # name, O_EXCL, so no planted link is followed. A profile holds no regex rule.)
    rules += [("deny", "literal", os.path.join(state, n + x)) for n in GUARD_STATE for x in ("", ".lock")]
    # The panels' state (a planted panel.json would name read dirs the user never allowed) and the user's
    # list of repos seats may read, with its lock (2026-12-05): bw's own, even when a custom state_dir lies
    # inside a write grant.
    rules.append(("deny", "subpath", os.path.join(state, "panels")))
    rules += [("deny", "literal", os.path.join(state, n)) for n in PANEL_READS_FILES]
    # Seatbelt checks a rename against the renamed path only, not the names inside it: a lead could move a
    # writable dir out, change a denied name inside it, and move it back (reproduced 2026-12-05 on
    # a runtime's home and on a worktree). So the node of every write root, and of every dir between a root
    # and a denied path, cannot be renamed or removed. A literal rule matches the node only: names inside
    # stay writable.
    # A rewrite path is not a root here: the runtime makes it, and it holds only the runtime's own state
    # inside a denied dir (agy's config/projects), so moving it gains nothing.
    rewrites = [os.path.normpath(os.path.abspath(os.path.expanduser(p))) for p in runtime.rewrite]
    roots = list(dict.fromkeys(p for a, k, p in rules if a == "allow" and k == "subpath" and p not in rewrites))
    nodes = list(roots)
    for _, _, d in [r for r in rules if r[0] == "deny"]:
        for root in roots:
            if d != root and _inside(d, [root]):
                up = os.path.dirname(d)
                while _inside(up, [root]) and up not in nodes:
                    nodes.append(up)
                    up = os.path.dirname(up)
    rules += [("deny", "literal", n) for n in nodes]
    for _, _, p in rules:
        check_path(p)
    # git needs the user's global config (identity, includes) to commit; read-only.
    reads = [_real(p) for p in runtime.read] + git_config_reads()
    # A symlinked path (dotfiles) is read through its link: grant the link node as well.
    reads += [check_path(os.path.abspath(os.path.expanduser(p))) for p in runtime.read
              if os.path.islink(os.path.expanduser(p))]
    reads.append(check_path(own_view))
    reads += bw_reads()  # read-only: no write rule names bw's checkout (refuse_inside keeps it out of the worktree)
    reads += python_reads(state_dir=state)  # read-only: the install root of the python3 that bw runs, when it is under the home folder
    # Copies of third-party databases (cc-switch, Orca) bw reads, the inbox record, the answers
    # views, every panel work dir (briefs, raw seat output), and the guard's log and state (every
    # project's redacted calls and judge reasons): never readable by a lead, except its own view
    # (which holds its panels' view dirs and the wait helper).
    denied = [os.path.join(state, "sealed"), os.path.join(state, "inbox.jsonl"), views, os.path.join(state, "panels")]
    denied += [os.path.join(state, n) for n in PANEL_READS_FILES]  # a lead neither reads the list nor holds its lock
    denied += [os.path.join(state, n + x) for n in GUARD_STATE for x in ("", ".lock")]  # a lock, too: no contention
    # All of bw's seat state (homes and logins hold a seat's own OAuth login; staging may hold staged
    # token bytes; a lead that opened the login lock could hold it), and the seat attack's run dirs.
    denied += [os.path.join(state, "seats"), _real(SEAT_ATTACK_ROOT)]
    # A Codex bypass lead's private home holds its login: readable to that lead only (its write grant).
    codex_lead = os.path.join(state, "homes", "codex-lead")
    if not any(_real(p) == codex_lead for p in runtime.write):
        denied.append(codex_lead)
    # Every agy lead's private gemini dir (conversations, and a refreshed token when the keychain save
    # fails): unreadable to every other lead; an agy lead reads its own again.
    agy_root = os.path.join(state, "homes", "agy-lead")
    denied.append(agy_root)
    reread = [own_view] + [_real(p) for p in runtime.write if _inside(_real(p), [agy_root]) and _real(p) != agy_root]
    return Grants(rules, reads, [check_path(p) for p in denied], [check_path(p) for p in reread],
                  extra=(OWN_SIGNALS if runtime.own_signals else SAME_SANDBOX_SIGNALS)
                  + (keychain_denies(os.path.expanduser("~")) if runtime.deny_keychain else []))


def _inside(p, roots):
    p = os.path.normpath(p)
    return any(p == r or p.startswith(r.rstrip("/") + "/") for r in map(os.path.normpath, roots))


def _rule(action, kind, path):
    return f'({action} file-write* ({kind} "{path}"))'


def canvas_denies(ports):
    home = os.path.expanduser("~")
    out = []
    for d in CANVAS_CONTROL_DIRS + SERVER_SOCKET_DIRS:
        p = check_path(os.path.realpath(d if os.path.isabs(d) else os.path.join(home, d)))
        out += [f'(deny file-read* (subpath "{p}"))',
                f'(deny network-outbound (remote unix-socket (subpath "{p}")))']
    # Any host, not just localhost: a service bound to 0.0.0.0 is also reachable through the
    # Mac's own interface addresses (checked by connect, not docs).
    out += [f'(deny network-outbound (remote ip "*:{int(p)}"))' for p in ports]
    return out


def _read_denies(grants):
    # A reread path's parents inside a denied path get metadata only (lstat; no listing, no file in them):
    # agy's SQLite lstats every parent of its database path and fails without it (measured 2026-12-05).
    meta = []
    for r in grants.reread:
        roots = [d for d in grants.deny_read if _inside(r, [d]) and r != d]
        up = os.path.dirname(r)
        while roots and _inside(up, roots) and up not in meta:
            meta.append(up)
            up = os.path.dirname(up)
    return ([f'(deny file-read* (subpath "{check_path(p)}"))' for p in grants.deny_read]
            + [f'(allow file-read* (subpath "{check_path(p)}"))' for p in grants.reread]
            + [f'(allow file-read-metadata (literal "{check_path(p)}"))' for p in meta])


def seatbelt_profile(grants, scratch, ports=None):
    home = os.path.expanduser("~")
    parts = ["(version 1)", "(allow default)", "(deny file-write*)",
             f'(allow file-write* (subpath "/dev") (subpath "{check_path(os.path.realpath(scratch))}"))']
    parts += [_rule(*r) for r in grants.rules]
    # a runtime still reads its own login: positive grants only, never a deny (a deny on a lead-made link
    # to ~/.ssh must not lift the secret read deny there)
    own = [p for a, _, p in grants.rules if a == "allow"] + list(grants.read)
    paths = [os.path.realpath(os.path.join(home, s)) for s in SECRET_READS]
    paths = [p for p in paths if not any(p == o or p.startswith(o.rstrip("/") + "/") for o in own)]
    secrets = " ".join(f'(subpath "{check_path(p)}")' for p in paths)
    parts.append(f"(deny file-read* {secrets})")
    parts += _read_denies(grants)
    parts += IPC_DENIES + canvas_denies(denied_ports() if ports is None else ports)
    parts += list(grants.extra)
    return "".join(parts)


def nono_profile(grants, scratch, ports=None):
    reads = list(grants.read) + list(grants.tool_read)
    first_allows, ordered = [], []
    seen_deny = False
    for r in grants.rules:
        if r[0] == "deny":
            seen_deny = True
        if r[0] == "allow" and r[1] == "subpath" and not seen_deny:
            first_allows.append(r[2])
        else:
            ordered.append(_rule(*r))
    if OWN_SIGNALS[-1] in grants.extra:
        # nono 0.80 writes its own signal allows after bw's rules (checked 2026-12-05: a sibling was killed
        # with OWN_SIGNALS in the profile), so it cannot keep this promise; such a lead runs on sandbox-exec.
        raise ValueError("own_signals needs the sandbox-exec backend; nono cannot enforce it")
    return {
        "extends": "default",
        "meta": {"name": "bw-lead"},
        "groups": {"exclude": ["system_write_macos"]},
        "filesystem": {"allow": [check_path(os.path.realpath(scratch))] + first_allows,
                       "write": ["/dev"],
                       "read": [p for p in reads if not os.path.islink(p) and not os.path.isfile(p)],
                       "read_file": [p for p in reads if not os.path.islink(p) and os.path.isfile(p)]},
        # nono resolves grants to real paths; the link node itself needs a raw read rule.
        "unsafe_macos_seatbelt_rules": [f'(allow file-read* (literal "{p}"))' for p in reads if os.path.islink(p)]
                                       + ordered + _read_denies(grants)  # nono's default reads $TMPDIR
                                       + IPC_DENIES + canvas_denies(denied_ports() if ports is None else ports)
                                       + [r for r in grants.extra if r not in SAME_SANDBOX_SIGNALS],  # nono keeps its own
    }


def backend():
    return "nono" if shutil.which("nono") else "sandbox-exec"


def wrap(argv, grants, which, home, scratch, env, ports=None, allow_cwd=True):
    """The argv that runs `argv` contained, and a cleanup for any profile file written.
    `ports`: ports to refuse on any host (default `denied_ports()`). `allow_cwd=False` (seats)
    leaves out nono's `--allow-cwd`: the seat's grants name the target read-only."""
    envs = [f"HOME={home}", f"TMPDIR={scratch}"] + [f"{k}={v}" for k, v in env.items()]
    if which == "nono":
        fd, path = tempfile.mkstemp(prefix="bw-lead-", suffix=".json", dir=scratch)
        with os.fdopen(fd, "w") as f:
            json.dump(nono_profile(grants, scratch, ports), f)
        cwd = ["--allow-cwd"] if allow_cwd else []
        return (["nono", "run", "--silent", *cwd, "--profile", path, "--", "/usr/bin/env", *envs, *argv],
                lambda: os.path.exists(path) and os.remove(path))
    return (["sandbox-exec", "-p", seatbelt_profile(grants, scratch, ports), "/usr/bin/env", *envs, *argv], lambda: None)


def _cli(args):
    import argparse
    from .projects import resolve_project
    ap = argparse.ArgumentParser(prog="python3 -m lead.sandbox")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--worktree", required=True)
    run.add_argument("--state-dir", required=True)
    run.add_argument("--read", action="append", default=[])
    run.add_argument("--write", action="append", default=[])
    run.add_argument("--deny-write", action="append", default=[])
    run.add_argument("--rewrite", action="append", default=[])
    run.add_argument("--own-signals", action="store_true")
    run.add_argument("--deny-node", action="append", default=[])
    run.add_argument("--deny-keychain", action="store_true")
    run.add_argument("--deny-read", action="append", default=[],
                     help="unreadable too (the attacks pass bw's real state dir); a write grant inside it is read again")
    run.add_argument("--deny-write-wt", action="append", default=[], help="a deny_write path relative to --worktree")
    run.add_argument("--env", action="append", default=[])
    run.add_argument("--private-home", action="store_true")
    run.add_argument("--deny-port", action="append", type=int, default=[])
    run.add_argument("--backend", choices=["nono", "sandbox-exec"])
    run.add_argument("argv", nargs=argparse.REMAINDER)
    a = ap.parse_args(args)
    argv = a.argv[1:] if a.argv and a.argv[0] == "--" else a.argv
    project = resolve_project(a.worktree, {"projects": {}, "default_profile": "none"})
    env = dict(e.split("=", 1) for e in a.env)
    scratch = tempfile.mkdtemp(prefix="bw-lead-scratch-")
    scratch = os.path.realpath(scratch)
    writes = list(a.write)
    home = os.path.expanduser("~")
    if a.private_home:
        from .runner import _link_git_identity
        home = os.path.join(os.path.realpath(a.state_dir), "homes", project.worktree_key)
        os.makedirs(home, exist_ok=True)
        _link_git_identity(home)
        writes.append(home)
    deny_write = list(a.deny_write) + [os.path.join(project.worktree, p) for p in a.deny_write_wt]
    grants = lead_grants(project, RuntimeGrants(a.read, writes, env, a.private_home, deny_write, a.rewrite,
                                                 a.own_signals, a.deny_node, a.deny_keychain),
                         a.state_dir)
    if a.deny_read:
        dr = [_real(p) for p in a.deny_read]
        grants = grants._replace(deny_read=list(grants.deny_read) + [check_path(p) for p in dr],
                                 reread=list(grants.reread) + [check_path(_real(w)) for w in writes if _inside(_real(w), dr)])
    full, _ = wrap(argv, grants, a.backend or backend(), home, scratch, env, a.deny_port or denied_ports())
    os.chdir(project.worktree)
    os.execvp(full[0], full)


if __name__ == "__main__":
    _cli(sys.argv[1:])
