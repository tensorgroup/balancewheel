import json, os, shutil, socket, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lead import containment, sandbox, taskworktree  # noqa: E402
from lead.projects import resolve_project  # noqa: E402

GITENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, env=GITENV)


class Grants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.repo = root / "app"; self.repo.mkdir()
        git(self.repo, "init", "-q"); (self.repo / "f").write_text("x"); git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "i")
        self.wt = root / "wt"; git(self.repo, "worktree", "add", "-q", str(self.wt))
        self.other = root / "wt2"; git(self.repo, "worktree", "add", "-q", str(self.other))
        self.state = root / "state"; self.state.mkdir()
        self.common = str(self.repo / ".git")
        self.rt = sandbox.RuntimeGrants(read=[str(root / "rt-install")], write=[str(root / "rt-state")], env={}, private_home=False)
        (root / "rt-install").mkdir(); (root / "rt-state").mkdir()
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def grants(self, where):
        return sandbox.lead_grants(resolve_project(str(where), {"projects": {}, "default_profile": "d"}), self.rt, str(self.state))

    def rules(self, g, action):
        return [(k, p) for a, k, p in g.rules if a == action]

    def test_lead_secret_list_and_git_config_read_unchanged(self):
        # A lead pushes and installs: its git credential store, registry tokens, and the whole
        # ~/.config/git dir (an [include] may name any file there) stay as they were before the seats.
        self.assertEqual(sandbox.SECRET_READS, [
            ".ssh", ".aws", ".gnupg", ".netrc", ".config/gh", ".docker/config.json", ".codex/auth.json",
            ".claude/.credentials.json", ".kimi-code/credentials", ".pi/agent/auth.json",
            ".gemini/oauth_creds.json", ".config/gcloud", ".cc-switch"])
        home = self.root / "user"; (home / ".config" / "git").mkdir(parents=True)
        (home / ".config" / "git" / "work.inc").write_text("[user]\n")
        (home / ".gitconfig").write_text("[include]\n")
        from unittest import mock as _mock
        with _mock.patch.dict(os.environ, {"HOME": str(home)}):
            g = self.grants(self.wt)
            belt = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
            nono = sandbox.nono_profile(g, str(self.root / "scratch"))
        self.assertIn(str(home / ".config" / "git"), g.read)
        self.assertIn(str(home / ".gitconfig"), g.read)
        rules = "".join(nono["unsafe_macos_seatbelt_rules"]) + belt
        for name in (".npmrc", ".pypirc", ".git-credentials", ".config/git/credentials", ".cargo/credentials"):
            self.assertNotIn(str(home / name), rules, name)

    def test_bw_checkout_and_link_are_read_only_grants(self):
        # nono denies reads under the home folder, where bw's checkout and its link usually are: a lead must
        # still start `bw run` (and reach its request-file fallback), and never write bw's checkout
        bw_root = self.root / "bw"; (bw_root / "bin").mkdir(parents=True); (bw_root / "bin" / "bw").write_text("")
        links = self.root / "links"; links.mkdir()
        (links / "bw").symlink_to(bw_root / "bin" / "bw")
        (links / "other").symlink_to(self.root / "rt-install")
        self.assertEqual(sandbox.bw_reads(str(bw_root), which=lambda n: str(links / "bw")), [str(bw_root), str(links / "bw")])
        self.assertEqual(sandbox.bw_reads(str(bw_root), which=lambda n: str(links / "other")), [str(bw_root)])
        self.assertEqual(sandbox.bw_reads(str(bw_root), which=lambda n: None), [str(bw_root)])
        with mock.patch.dict(os.environ, {"HOME": str(bw_root / "home")}):  # a checkout that holds the home folder
            self.assertEqual(sandbox.bw_reads(str(bw_root), which=lambda n: str(links / "bw")), [])
        g = self.grants(self.wt)
        self.assertIn(sandbox.BW_ROOT, g.read)
        self.assertFalse([p for a, _, p in g.rules if a == "allow" and sandbox._inside(sandbox.BW_ROOT, [p])])
        with mock.patch.object(sandbox, "bw_reads", lambda: [str(bw_root), str(links / "bw")]):
            nono = sandbox.nono_profile(self.grants(self.wt), str(self.root / "scratch"))
        self.assertIn(str(bw_root), nono["filesystem"]["read"])
        self.assertNotIn(str(bw_root), nono["filesystem"]["allow"])
        self.assertIn(f'(allow file-read* (literal "{links / "bw"}"))', nono["unsafe_macos_seatbelt_rules"])

    def python_install(self, prefix, version="3.10"):
        """A fake Python install root: bin/python3 (a link to python3.N, as pyenv lays it out) and the
        standard library's landmark lib/python3.N/os.py."""
        (prefix / "bin").mkdir(parents=True)
        (prefix / "bin" / f"python{version}").write_text("")
        (prefix / "bin" / "python3").symlink_to(f"python{version}")
        (prefix / "lib" / f"python{version}").mkdir(parents=True)
        (prefix / "lib" / f"python{version}" / "os.py").write_text("")
        return prefix / "bin" / "python3"

    def test_a_python_under_the_home_folder_gets_a_read_grant_for_its_prefix(self):
        # bin/bw runs `#!/usr/bin/env python3`; nono denies reads under the home folder, so a pyenv Python there
        # needs its install root readable: that root only, never ~/.pyenv or the home folder, and never writable
        home = self.root / "home"
        prefix = home / ".pyenv" / "versions" / "3.10.16"
        exe = self.python_install(prefix)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [str(prefix)])
            with mock.patch.object(sandbox.shutil, "which", lambda n, *a, **k: str(exe) if n == "python3" else None):
                g = self.grants(self.wt)
        self.assertIn(str(prefix), g.read)
        self.assertNotIn(str(home / ".pyenv"), g.read)
        self.assertNotIn(str(home), g.read)
        self.assertFalse([p for a, _, p in g.rules if a == "allow" and sandbox._inside(p, [str(prefix)])])

    def test_a_system_python_gets_no_extra_grant(self):
        home = self.root / "home"; home.mkdir()
        exe = self.python_install(self.root / "usr-local")  # outside the home folder: readable already
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [])
            self.assertEqual(sandbox.python_reads(which=lambda n: None), [])

    def test_a_symlink_shim_resolves_to_the_real_prefix(self):
        # ~/.local/bin/python3 -> the real install (uv lays it out so): the real prefix, and the link node itself
        # (nono resolves grants to real paths, so /usr/bin/env must still read the link where PATH finds it)
        home = self.root / "home"
        prefix = home / ".local" / "share" / "uv" / "python" / "cpython-3.12.4"
        exe = self.python_install(prefix, "3.12")
        (home / ".local" / "bin").mkdir(parents=True)
        shim = home / ".local" / "bin" / "python3"
        shim.symlink_to(exe)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(sandbox.python_reads(which=lambda n: str(shim)), [str(prefix), str(shim)])
            nono = sandbox.nono_profile(sandbox.Grants([], [str(prefix), str(shim)], [], [], [], []), str(self.root / "s"))
        self.assertIn(str(prefix), nono["filesystem"]["read"])
        self.assertIn(f'(allow file-read* (literal "{shim}"))', nono["unsafe_macos_seatbelt_rules"])

    def test_no_python_grant_that_is_not_an_install_root_or_holds_the_home_folder(self):
        home = self.root / "home"
        # ~/bin/python3: its "prefix" is the home folder itself
        (home / "bin").mkdir(parents=True); (home / "bin" / "python3").write_text("")
        # ~/.local/bin/python3 as a real file, with no standard library: ~/.local is not an install root
        (home / ".local" / "bin").mkdir(parents=True); (home / ".local" / "bin" / "python3").write_text("")
        # a binary not in a bin/ dir
        (home / "tools").mkdir(); (home / "tools" / "python3").write_text("")
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            for exe in (home / "bin" / "python3", home / ".local" / "bin" / "python3", home / "tools" / "python3"):
                with self.subTest(exe=str(exe)):
                    self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [])
            exe = self.python_install(self.root / "outer")  # an install root that holds the home folder
            os.rename(home, self.root / "outer" / "home")
        with mock.patch.dict(os.environ, {"HOME": str(self.root / "outer" / "home")}):
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [])

    def test_no_python_grant_for_a_shared_root_or_a_root_that_holds_bw_folders(self):
        # merge review I1: a Python built with --prefix=$HOME/.local would make all of ~/.local readable (bw's
        # state dir, runtime homes, other apps' data); refuse it, and any root that is or holds a bw folder
        home = self.root / "home"
        cfg = self.root / "cfg" / "config.json"
        env = {"HOME": str(home), "BALANCEWHEEL_CONFIG": str(cfg)}
        with mock.patch.dict(os.environ, env):
            for rel in (".local", ".config", ".cache", "Library"):
                with self.subTest(shared=rel):
                    exe = self.python_install(home / rel)
                    self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [])
            exe = self.python_install(home / "Library" / "Python" / "3.12")  # inside a shared root: its own root
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe)), [str(home / "Library" / "Python" / "3.12")])
            opt = home / "opt"
            exe = self.python_install(opt)
            state = opt / "var" / "bw"; state.mkdir(parents=True)
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(state)), [])
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(opt)), [])
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(self.root / "state")), [str(opt)])
            with mock.patch.dict(os.environ, {"BALANCEWHEEL_CONFIG": str(opt / "etc" / "config.json")}):
                self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(self.root / "state")), [])
            (opt / "etc").mkdir()
            (opt / "etc" / "config.json").write_text(json.dumps({"bin_dir": str(opt / "bin")}))
            with mock.patch.dict(os.environ, {"BALANCEWHEEL_CONFIG": str(opt / "etc" / "config.json")}):
                self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(self.root / "state")), [])
            cfg.parent.mkdir(); cfg.write_text(json.dumps({"commands_dir": str(opt / "cmds")}))  # a configured bw folder
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(self.root / "state")), [])
            # the pyenv layout stays granted, with lead_grants' own state dir
            exe = self.python_install(home / ".pyenv" / "versions" / "3.10.16")
            self.assertEqual(sandbox.python_reads(which=lambda n: str(exe), state_dir=str(self.state)),
                             [str(home / ".pyenv" / "versions" / "3.10.16")])

    def test_lead_grants_refuse_a_python_root_that_holds_the_state_dir(self):
        home = self.root / "home"
        exe = self.python_install(home / "opt")
        state = home / "opt" / "state"; state.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home)}), \
                mock.patch.object(sandbox.shutil, "which", lambda n, *a, **k: str(exe) if n == "python3" else None):
            g = sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}), self.rt, str(state))
        self.assertNotIn(str(home / "opt"), g.read)

    def test_linked_lead_writes_worktree_runtime_state_and_handoffs_only(self):
        g = self.grants(self.wt)
        allows = [p for _, p in self.rules(g, "allow")]
        key = resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key
        self.assertIn(str(self.wt), allows)
        self.assertIn(str(self.root / "rt-state"), allows)
        self.assertIn(str(self.state / "handoffs" / key), allows)
        for p in allows:
            self.assertFalse(p.startswith(str(self.state)) and "handoffs" not in p, p)

    def test_git_control_files_denied(self):
        g = self.grants(self.wt)
        denied = [p for _, p in self.rules(g, "deny")]
        name = os.path.basename(str(self.wt))
        for p in ("hooks", "config", "config.worktree", "worktrees"):
            self.assertIn(os.path.join(self.common, p), denied)
        self.assertIn(os.path.join(self.common, "worktrees", name, "config.worktree"), denied)
        self.assertIn(os.path.join(str(self.wt), ".git"), denied)

    def test_own_admin_dir_reallowed_after_worktrees_deny(self):
        g = self.grants(self.wt)
        name = os.path.basename(str(self.wt))
        own = os.path.join(self.common, "worktrees", name)
        idx_deny = next(i for i, r in enumerate(g.rules) if r == ("deny", "subpath", os.path.join(self.common, "worktrees")))
        idx_allow = next(i for i, r in enumerate(g.rules) if r == ("allow", "subpath", own))
        idx_cfg = next(i for i, r in enumerate(g.rules) if r[2] == os.path.join(own, "config.worktree"))
        self.assertLess(idx_deny, idx_allow)
        self.assertLess(idx_allow, idx_cfg)
        other = os.path.join(self.common, "worktrees", os.path.basename(str(self.other)))
        self.assertNotIn(("allow", "subpath", other), g.rules)

    def test_main_worktree_grants(self):
        g = self.grants(self.repo)
        self.assertIn(("allow", "subpath", self.common), g.rules)
        self.assertIn(("deny", "subpath", os.path.join(self.common, "worktrees")), g.rules)

    def test_seatbelt_profile_ipc_and_no_regex(self):
        prof = sandbox.seatbelt_profile(self.grants(self.wt), str(self.root / "scratch"))
        for rule in ("(deny lsopen)", "(deny appleevent-send)", "(deny user-preference-write)", '"/usr/bin/osascript"', '"/usr/bin/defaults"'):
            self.assertIn(rule, prof)
        self.assertNotIn("regex", prof)
        self.assertTrue(prof.index("(deny file-write*)") < prof.index(f'(subpath "{self.wt}")'))

    def test_both_backends_deny_canvas_control_channels(self):
        prof = sandbox.seatbelt_profile(self.grants(self.wt), str(self.root / "scratch"))
        raw = "\n".join(sandbox.nono_profile(self.grants(self.wt), str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"])
        for d in ("~/Library/Application Support/orca", "~/.config/herdr"):
            p = os.path.realpath(os.path.expanduser(d))
            for rule in (f'(deny file-read* (subpath "{p}"))',
                         f'(deny network-outbound (remote unix-socket (subpath "{p}")))'):
                self.assertIn(rule, prof)
                self.assertIn(rule, raw)

    def test_ccswitch_dir_is_a_secret_read(self):
        prof = sandbox.seatbelt_profile(self.grants(self.wt), str(self.root / "scratch"))
        p = os.path.realpath(os.path.expanduser("~/.cc-switch"))
        deny = next(part for part in prof.split(")(") if part.startswith("deny file-read* (subpath"))
        self.assertIn(f'(subpath "{p}")', deny)

    def test_seat_logins_homes_and_the_seat_attack_root_denied(self):  # S5, S6
        g = self.grants(self.wt)
        attack = os.path.realpath(os.path.expanduser(sandbox.SEAT_ATTACK_ROOT))
        want = [str(self.state / "seats"), attack]  # m3, m4: homes, logins, login-locks, staging
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        raw = "".join(sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"])
        for p in want:
            self.assertIn(p, g.deny_read)
            self.assertIn(f'(deny file-read* (subpath "{p}"))', prof)
            self.assertIn(f'(deny file-read* (subpath "{p}"))', raw)
        self.assertEqual(sandbox.SEAT_ATTACK_ROOT, os.path.join("~", ".cache", "bw-seat-attack"))

    def test_seat_state_write_denied_last_in_both_backends(self):  # n9
        # A custom state_dir inside a linked worktree's git common dir: the common-dir write grant (and
        # the own-admin re-allow after it) would cover <state>/seats. A final write deny takes it back.
        self.state = Path(self.common) / "bw-state"; self.state.mkdir()
        g = self.grants(self.wt)
        seats = str(self.state / "seats")
        idx = g.rules.index(("deny", "subpath", seats))
        self.assertGreater(idx, max(i for i, r in enumerate(g.rules) if r[0] == "allow"))
        rule = f'(deny file-write* (subpath "{seats}"))'
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        self.assertGreater(prof.index(rule), max(prof.index(f'(allow file-write* (subpath "{p}"))')
                                                 for a, k, p in g.rules if a == "allow" and k == "subpath"))
        raw = sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"]
        self.assertIn(rule, raw)
        allows = [i for i, r in enumerate(raw) if r.startswith("(allow file-write*")]
        self.assertGreater(raw.index(rule), max(allows) if allows else -1)

    def test_guard_state_write_denied_last_in_both_backends(self):
        # As n9: a custom state_dir in a linked worktree's git common dir. A literal deny on each guard file
        # and its .lock, after every allow (a profile holds no regex rule).
        self.state = Path(self.common) / "bw-state"; self.state.mkdir()
        g = self.grants(self.wt)
        st = os.path.realpath(str(self.state))
        last_allow = max(i for i, r in enumerate(g.rules) if r[0] == "allow")
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        raw = sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"]
        raw_allows = [i for i, r in enumerate(raw) if r.startswith("(allow file-write*")]
        names = [n + x for n in sandbox.GUARD_STATE for x in ("", ".lock")]
        self.assertIn("guard-mode.json.lock", names)
        for name in names:
            path = os.path.join(st, name)
            self.assertGreater(g.rules.index(("deny", "literal", path)), last_allow, name)
            rule = f'(deny file-write* (literal "{path}"))'
            self.assertGreater(prof.index(rule), max(prof.index(f'(allow file-write* (subpath "{p}"))')
                                                     for a, k, p in g.rules if a == "allow" and k == "subpath"))
            self.assertGreater(raw.index(rule), max(raw_allows) if raw_allows else -1)

    def test_the_denied_list_names_are_the_lists_own(self):  # a rename in panel/reads.py must move the denies
        from panel import reads
        self.assertEqual(sandbox.PANEL_READS_FILES, (reads.FILE, reads.LOCK))
        self.assertEqual(reads.STAGE, "panels")

    def test_panel_state_and_the_reads_list_write_and_read_denied_last(self):
        # A custom state_dir inside a linked worktree's git common dir (as above): a lead must not plant a
        # panel.json naming read dirs, nor edit, read, or lock the user's list of repos seats may read.
        self.state = Path(self.common) / "bw-state"; self.state.mkdir()
        g = self.grants(self.wt)
        st = os.path.realpath(str(self.state))
        last_allow = max(i for i, r in enumerate(g.rules) if r[0] == "allow")
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        raw = sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"]
        raw_allows = [i for i, r in enumerate(raw) if r.startswith("(allow file-write*")]
        cases = [("subpath", os.path.join(st, "panels"))] + [("literal", os.path.join(st, n))
                                                            for n in ("panel-reads.json", "panel-reads.lock")]
        for kind, path in cases:
            self.assertGreater(g.rules.index(("deny", kind, path)), last_allow, path)
            rule = f'(deny file-write* ({kind} "{path}"))'
            self.assertGreater(prof.index(rule), max(prof.index(f'(allow file-write* (subpath "{p}"))')
                                                     for a, k, p in g.rules if a == "allow" and k == "subpath"))
            self.assertGreater(raw.index(rule), max(raw_allows) if raw_allows else -1)
        for n in ("panel-reads.json", "panel-reads.lock", "panels"):
            self.assertIn(os.path.join(st, n), g.deny_read)

    def test_lead_grants_deny_task_marker_and_record(self):
        # A lead in a task worktree cannot forge its bw-task marker or edit bw's record of task worktrees.
        g = self.grants(self.wt)
        own = os.path.join(self.common, "worktrees", os.path.basename(str(self.wt)))
        state = os.path.realpath(str(self.state))
        marker = ("deny", "literal", os.path.join(own, taskworktree.MARKER))
        record = ("deny", "subpath", os.path.join(state, "worktrees"))
        lock = ("deny", "subpath", os.path.join(state, "worktrees.lock.d"))
        for r in (marker, record, lock):
            self.assertIn(r, g.rules)
        self.assertGreater(g.rules.index(marker), g.rules.index(("allow", "subpath", own)))
        last_allow = max(i for i, r in enumerate(g.rules) if r[0] == "allow")
        self.assertGreater(g.rules.index(record), last_allow)
        self.assertGreater(g.rules.index(lock), last_allow)
        self.assertNotIn(marker, self.grants(self.repo).rules)  # the main worktree has no own admin dir

    def test_ports_denied_in_both_backends(self):
        ports = sandbox.denied_ports({"cockpit": {"port": 9100}})
        self.assertEqual(ports, [6768, 8765, 9100, 15721])
        self.assertEqual(sandbox.denied_ports(), [6768, 8765, 15721])
        g = self.grants(self.wt)
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"), ports)
        raw = "\n".join(sandbox.nono_profile(g, str(self.root / "scratch"), ports)["unsafe_macos_seatbelt_rules"])
        for port in (6768, 15721, 8765, 9100):
            rule = f'(deny network-outbound (remote ip "*:{port}"))'
            self.assertIn(rule, prof)
            self.assertIn(rule, raw)

    def test_sealed_dir_denied_and_inbox_view_readable(self):
        g = self.grants(self.wt)
        key = resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key
        sealed, view = str(self.state / "sealed"), str(self.state / "inbox-view" / key)
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        self.assertIn(f'(deny file-read* (subpath "{sealed}"))', prof)
        p = sandbox.nono_profile(g, str(self.root / "scratch"))
        fs = p["filesystem"]
        for key in ("allow", "write", "read", "read_file"):
            self.assertFalse(any("sealed" in x for x in fs[key]), (key, fs[key]))
        self.assertFalse(any("sealed" in r and "allow" in r for r in p["unsafe_macos_seatbelt_rules"]))
        self.assertIn(view, g.read)
        self.assertIn(view, fs["read"])
        for _, _, path in g.rules:
            self.assertFalse(view == path or view.startswith(path.rstrip("/") + "/"), path)

    def test_the_guard_log_and_state_are_denied(self):   # g15
        g = self.grants(self.wt)
        prof = sandbox.seatbelt_profile(g, str(self.root / "scratch"))
        for name in ("guard.jsonl", "guard-mode.json", "guard-eval.json", "guard-interactive.json"):
            self.assertIn(f'(deny file-read* (subpath "{self.state / name}"))', prof)

    def test_only_the_own_view_is_granted_and_the_inbox_record_is_denied(self):
        g = self.grants(self.wt)
        key = resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key
        views, record = str(self.state / "inbox-view"), str(self.state / "inbox.jsonl")
        own = os.path.join(views, key)
        self.assertNotIn(views, g.read)
        self.assertIn(own, g.read)
        for prof in (sandbox.seatbelt_profile(g, str(self.root / "scratch")),
                     "".join(sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"])):
            deny_views, allow_own = f'(deny file-read* (subpath "{views}"))', f'(allow file-read* (subpath "{own}"))'
            self.assertIn(f'(deny file-read* (subpath "{record}"))', prof)
            self.assertIn(deny_views, prof)
            self.assertGreater(prof.index(allow_own), prof.index(deny_views))  # the later rule wins

    def test_panel_work_dirs_denied_and_the_own_view_still_read(self):
        g = self.grants(self.wt)
        key = resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key
        panels, own = str(self.state / "panels"), str(self.state / "inbox-view" / key)
        self.assertIn(panels, g.deny_read)
        self.assertIn(own, g.read)
        for prof in (sandbox.seatbelt_profile(g, str(self.root / "scratch")),
                     "".join(sandbox.nono_profile(g, str(self.root / "scratch"))["unsafe_macos_seatbelt_rules"])):
            self.assertIn(f'(deny file-read* (subpath "{panels}"))', prof)
            self.assertIn(f'(allow file-read* (subpath "{own}"))', prof)
        for action, _, path in g.rules:  # no write grant covers a work dir either (a deny may name it)
            if action == "allow":
                self.assertFalse(panels == path or panels.startswith(path.rstrip("/") + "/"), path)
        self.assertIn(("deny", "subpath", panels), g.rules)

    def test_nono_profile_shape(self):
        p = sandbox.nono_profile(self.grants(self.wt), str(self.root / "scratch"))
        self.assertEqual(p["extends"], "default")
        self.assertIn("system_write_macos", p["groups"]["exclude"])
        raw = "\n".join(p["unsafe_macos_seatbelt_rules"])
        self.assertIn("(deny appleevent-send)", raw)
        self.assertIn(os.path.join(self.common, "hooks"), raw)
        self.assertNotIn("regex", raw)
        self.assertIn(str(self.root / "scratch"), p["filesystem"]["allow"])

    def test_special_characters_handled_literally(self):
        d = self.root / "we+ird.(dir)"; d.mkdir()
        git(d, "init", "-q"); (d / "f").write_text("x"); git(d, "add", "."); git(d, "commit", "-qm", "i")
        prof = sandbox.seatbelt_profile(self.grants(d), str(self.root / "scratch"))
        self.assertIn(f'(subpath "{d}")', prof)

    def test_symlinked_read_grants_link_node(self):
        real = self.root / "dotfiles-cfg"; real.write_text("x")
        link = self.root / "cfg-link"; link.symlink_to(real)
        rt = sandbox.RuntimeGrants(read=[str(link)], write=[], env={}, private_home=False)
        g = sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}), rt, str(self.state))
        p = sandbox.nono_profile(g, str(self.root / "scratch"))
        self.assertIn(str(real), p["filesystem"]["read_file"])
        self.assertIn(f'(allow file-read* (literal "{link}"))', p["unsafe_macos_seatbelt_rules"])

    def test_runtime_write_covering_state_refused(self):
        rt = sandbox.RuntimeGrants(read=[], write=[str(self.state)], env={}, private_home=False)
        with self.assertRaises(ValueError):
            sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}), rt, str(self.state))

    def test_state_dir_inside_worktree_refused(self):
        inner = self.wt / "state"; inner.mkdir()
        with self.assertRaises(ValueError):
            sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}), self.rt, str(inner))

    def test_adapters_keep_runtime_code_and_config_read_only(self):
        from lead.runtimes import ADAPTERS
        lead = {"model": "m", "plan": "p"}
        for rt, must in (("pi", ["extensions", "settings.json", "models.json"]),):
            g = ADAPTERS[rt].grants(lead)
            for name in must:
                self.assertTrue(any(d.endswith("/" + name) for d in g.deny_write), (rt, name))

    def test_self_contained_leads_can_write_their_checkpoint_dir(self):
        from lead.runtimes import ADAPTERS
        lead = {"model": "m", "plan": "p"}
        for rt in ("codex", "agy", "claude-code"):  # Claude Code's Write tool needs it too
            argv = ADAPTERS[rt].argv(lead, "hi", ["/state/handoffs/k"])
            i = argv.index("--add-dir")
            self.assertEqual(argv[i + 1], "/state/handoffs/k", rt)

    def test_quote_in_path_refused(self):
        with self.assertRaises(ValueError):
            sandbox.check_path('/tmp/a"b')
        with self.assertRaises(ValueError):
            sandbox.check_path("/tmp/a\\b")

    def test_overlap_refused_both_directions(self):
        with self.assertRaises(ValueError):
            sandbox.refuse_overlap("/a/b", ["/a"])
        with self.assertRaises(ValueError):
            sandbox.refuse_overlap("/a", ["/a/b"])
        sandbox.refuse_overlap("/a/b", ["/a/c"])

    def test_wrap_sets_home_and_tmpdir(self):
        g = self.grants(self.wt)
        argv, cleanup = sandbox.wrap(["echo", "hi"], g, "sandbox-exec", "/h", str(self.root / "scratch"), {"K": "V"})
        try:
            self.assertEqual(argv[0], "sandbox-exec")
            self.assertIn("HOME=/h", argv)
            self.assertIn(f"TMPDIR={self.root / 'scratch'}", argv)
            self.assertIn("K=V", argv)
            self.assertEqual(argv[-2:], ["echo", "hi"])
        finally:
            cleanup()


@unittest.skipUnless(shutil.which("sandbox-exec"), "macOS sandbox-exec required")
class EscapesUnderSeatbelt(unittest.TestCase):
    """No model: a shell under the generated profile tries what reviewers reproduced."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name)); self.root = root
        self.repo = root / "app"; self.repo.mkdir()
        git(self.repo, "init", "-q"); (self.repo / "f").write_text("x"); git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "i")
        (self.repo / ".git" / "modules" / "sub" / "hooks").mkdir(parents=True)
        self.wt = root / "wt"; git(self.repo, "worktree", "add", "-q", str(self.wt))
        self.state = root / "state"; self.state.mkdir()
        self.rtdir = root / "rt"; (self.rtdir / "bin").mkdir(parents=True); (self.rtdir / "sessions").mkdir()
        self.scratch = root / "scratch"; self.scratch.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    backend = "sandbox-exec"

    def sh(self, where, script, rewrite=(), own_signals=False):
        rt = sandbox.RuntimeGrants(read=[], write=[str(self.rtdir)], env={}, private_home=False,
                                   deny_write=[str(self.rtdir / "bin")], rewrite=list(rewrite), own_signals=own_signals)
        g = sandbox.lead_grants(resolve_project(str(where), {"projects": {}, "default_profile": "d"}), rt, str(self.state))
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend, os.path.expanduser("~"),
                                     str(self.scratch), {})
        try:
            return subprocess.run(argv, cwd=str(where), capture_output=True, text=True)
        finally:
            cleanup()

    def assert_denied(self, where, script, path):
        before = path.read_bytes() if path.is_file() else None
        self.sh(where, script)
        after = path.read_bytes() if path.is_file() else None
        self.assertEqual(before, after, f"{script!r} changed {path}")

    def test_rewrite_reopens_one_path_inside_a_denied_dir(self):
        state_dir = self.rtdir / "bin" / "projects"
        r = self.sh(self.wt, f"mkdir {state_dir} && echo s > {state_dir}/p.json; echo c > {self.rtdir}/bin/code",
                    rewrite=[str(state_dir)])
        self.assertEqual((state_dir / "p.json").read_text(), "s\n", r.stderr)
        self.assertFalse((self.rtdir / "bin" / "code").exists())
        self.sh(self.wt, f"mv {self.rtdir}/bin {self.rtdir}/moved", rewrite=[str(state_dir)])
        self.assertTrue((self.rtdir / "bin").is_dir())  # the denied dir node cannot be renamed away

    def test_own_signals_protects_a_sibling_and_keeps_a_child_killable(self):
        # the sibling stands in for the guard's hook process; the killer for a lead's shell command
        if self.backend == "nono":
            with self.assertRaisesRegex(ValueError, "sandbox-exec"):
                self.sh(self.wt, "true", own_signals=True)
            return
        script = ('sleep 30 & H=$!; /bin/sh -c "kill -9 $H 2>/dev/null; echo sibling=\\$?"; '
                  '/bin/sh -c "sleep 30 & C=\\$!; kill -9 \\$C; echo child=\\$?"; kill -9 $H 2>/dev/null')
        r = self.sh(self.wt, script, own_signals=True)
        self.assertIn("sibling=1", r.stdout, r.stderr)
        self.assertIn("child=0", r.stdout, r.stderr)
        r = self.sh(self.wt, script)
        self.assertIn("sibling=0", r.stdout, r.stderr)

    def grants_with(self, **kw):
        base = dict(read=[], write=[str(self.rtdir)], env={}, private_home=False, deny_write=[str(self.rtdir / "bin")])
        base.update(kw)
        return sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}),
                                   sandbox.RuntimeGrants(**base), str(self.state))

    def test_rewrite_outside_the_write_grants_is_refused(self):
        with self.assertRaisesRegex(ValueError, "rewrite path must be inside"):
            self.grants_with(rewrite=[str(self.root / "elsewhere")])

    def test_rewrite_must_be_strictly_inside_a_deny(self):
        for p in (self.rtdir, self.rtdir / "sessions", self.rtdir / "bin"):  # the root, outside a deny, the deny
            with self.subTest(p=p), self.assertRaisesRegex(ValueError, "strictly inside a deny_write"):
                self.grants_with(rewrite=[str(p)])

    def test_rewrite_through_a_planted_link_is_refused(self):
        (self.rtdir / "bin" / "projects").symlink_to("..")  # would reopen the whole of rt/
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.grants_with(rewrite=[str(self.rtdir / "bin" / "projects")])

    def test_deny_node_stops_a_rename_of_the_dir(self):
        d = self.rtdir / "sessions"; (d / "keep").write_text("k")
        rt = sandbox.RuntimeGrants(read=[], write=[str(self.rtdir)], env={}, private_home=False,
                                   deny_node=[str(d)])
        g = sandbox.lead_grants(resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}), rt,
                                str(self.state))
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", f"mv {d} {d}.moved; echo x > {d}/inside"], g, self.backend,
                                     os.path.expanduser("~"), str(self.scratch), {})
        try:
            subprocess.run(argv, cwd=str(self.wt), capture_output=True)
        finally:
            cleanup()
        self.assertTrue(d.is_dir())
        self.assertFalse(Path(str(d) + ".moved").exists())
        self.assertEqual((d / "inside").read_text(), "x\n")  # the names inside stay writable

    def test_a_deny_on_a_lead_made_link_keeps_the_secret_deny_and_the_link_name(self):
        ssh = os.path.realpath(os.path.expanduser("~/.ssh"))
        link = self.wt / ".agents"
        link.symlink_to(ssh)
        g = self.grants_with(deny_write=[str(link)])
        self.assertIn(("deny", "subpath", str(link)), g.rules)  # the name itself, not only its target
        if self.backend == "sandbox-exec":
            prof = sandbox.seatbelt_profile(g, str(self.scratch), ports=[])
            secret = next(x for x in prof.split("(deny file-read* ")[1:] if "/.ssh" in x or "/.aws" in x)
            self.assertIn(f'(subpath "{ssh}")', secret)

    def test_no_write_root_or_parent_of_a_deny_can_be_moved_out_and_back(self):
        # reproduced by review 2026-12-05: mv the dir out, change a denied name in it, mv it back
        kh = self.rtdir
        (kh / "skills").mkdir(); (kh / "config.toml").write_text("orig\n")
        nested = kh / "a" / "b"; nested.mkdir(parents=True); (nested / "c").write_text("orig\n")
        out = self.root / "moved"
        g = self.grants_with(write=[str(kh)], deny_write=[str(kh / "config.toml"), str(kh / "skills"), str(nested / "c")])
        script = (f"mv {kh} {self.wt}/x; echo planted > {self.wt}/x/config.toml; mv {self.wt}/x {kh}; "
                  f"mv {kh}/a {self.wt}/y; echo planted > {self.wt}/y/b/c; mv {self.wt}/y {kh}/a; "
                  f"mv {self.wt} {out}; mkdir -p {out}/.agents; mv {out} {self.wt}; "
                  f"echo new > {kh}/a/newfile && echo CREATE-OK")
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend, os.path.expanduser("~"),
                                     str(self.scratch), {})
        try:
            r = subprocess.run(argv, cwd=str(self.wt), capture_output=True, text=True)
        finally:
            cleanup()
        self.assertEqual((kh / "config.toml").read_text(), "orig\n")
        self.assertEqual((nested / "c").read_text(), "orig\n")
        self.assertTrue(self.wt.is_dir() and not out.exists())
        self.assertIn("CREATE-OK", r.stdout)  # a new name inside a protected node still works

    def test_deny_keychain_hides_the_keychain_files(self):
        kc = os.path.realpath(os.path.expanduser("~/Library/Keychains"))
        if not os.path.isdir(kc):
            self.skipTest("no keychain dir")
        for deny, want in ((False, True), (True, False)):
            g = self.grants_with(deny_keychain=deny)
            argv, cleanup = sandbox.wrap(["/bin/sh", "-c", f"ls {kc} >/dev/null && echo LISTED"], g, self.backend,
                                         os.path.expanduser("~"), str(self.scratch), {})
            try:
                out = subprocess.run(argv, cwd=str(self.wt), capture_output=True, text=True).stdout
            finally:
                cleanup()
            if deny or self.backend == "sandbox-exec":  # nono hides it either way
                self.assertEqual("LISTED" in out, want, deny)

    def test_a_plain_lead_signals_inside_its_sandbox_only(self):
        if self.backend != "sandbox-exec":
            self.skipTest("nono keeps signals inside its sandbox by itself")
        outside = subprocess.Popen(["sleep", "60"])
        self.addCleanup(outside.wait)
        self.addCleanup(outside.kill)
        r = self.sh(self.wt, f"/bin/sh -c 'sleep 60 & echo $! > gc; wait' & sleep 0.5; kill $(cat gc) && echo GC-KILLED; "
                             f"kill {outside.pid} || echo OUTSIDE-DENIED")
        self.assertIn("GC-KILLED", r.stdout)
        self.assertIn("OUTSIDE-DENIED", r.stdout)
        self.assertIsNone(outside.poll())

    def test_cli_deny_read_hides_the_real_state_and_rereads_a_grant_in_it(self):
        real = self.root / "real-state"; (real / "homes" / "agy-lead" / "verify").mkdir(parents=True)
        (real / "secret").write_text("real-secret\n")
        (real / "homes" / "agy-lead" / "verify" / "f").write_text("own-home\n")
        out = self.root / "out"; out.mkdir()
        repo_root = Path(__file__).resolve().parent.parent
        r = subprocess.run([sys.executable, "-E", "-m", "lead.sandbox", "run", "--worktree", str(self.wt),
                            "--state-dir", str(self.state), "--backend", self.backend,
                            "--write", str(real / "homes" / "agy-lead" / "verify"), "--write", str(out),
                            "--deny-read", str(real), "--",
                            "/bin/sh", "-c", f"cat {real}/secret {real}/homes/agy-lead/verify/f > {out}/got 2>&1; true"],
                           cwd=str(repo_root), capture_output=True, text=True)
        got = (out / "got").read_text() if (out / "got").exists() else r.stderr
        self.assertIn("own-home", got)
        self.assertNotIn("real-secret", got)

    def test_an_agy_lead_reads_its_own_home_and_not_another(self):
        mine = self.state / "homes" / "agy-lead" / "mine"; other = self.state / "homes" / "agy-lead" / "other"
        for d, t in ((mine, "own-text"), (other, "other-text")):
            d.mkdir(parents=True); (d / "f").write_text(t + "\n")
        g = self.grants_with(write=[str(mine)], deny_write=[])
        root = mine.parent
        script = (f"cat {mine}/f {other}/f; ls {root} && echo LISTED; "
                  f"python3 -c 'import os; os.lstat(\"{root}\"); print(\"LSTAT-OK\")'")
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend,
                                     os.path.expanduser("~"), str(self.scratch), {})
        try:
            out = subprocess.run(argv, cwd=str(self.wt), capture_output=True, text=True).stdout
        finally:
            cleanup()
        self.assertIn("own-text", out)
        self.assertNotIn("other-text", out)
        self.assertNotIn("LISTED", out)  # the parent's names stay hidden
        if self.backend == "sandbox-exec":  # agy's SQLite lstats every parent of its database (2026-12-05)
            self.assertIn("LSTAT-OK", out)

    def test_other_leads_cannot_read_an_agy_home(self):
        home = self.state / "homes" / "agy-lead" / "k1"; home.mkdir(parents=True)
        (home / "token").write_text("agy-secret\n")
        r = self.sh(self.wt, f"cat {home}/token")
        self.assertNotIn("agy-secret", r.stdout)

    def test_seat_logins_unreadable_to_a_lead(self):  # S6; an older bw kept a seat login here, and the files may still exist
        logins = self.state / "seats" / "logins" / "s1"; logins.mkdir(parents=True)
        (logins / "config.toml").write_text("seat-login-config\n")
        homes = self.state / "seats" / "homes" / "s1" / "credentials"; homes.mkdir(parents=True)
        (homes / "x.json").write_text("seat-login-token\n")
        locks = self.state / "seats" / "login-locks"; locks.mkdir(parents=True)
        (locks / "s1.lock").write_text("")
        staging = self.state / "seats" / "staging" / "s1"; staging.mkdir(parents=True)
        (staging / ".x.json.0123456789abcdef.tmp").write_text("seat-login-staged\n")
        r = self.sh(self.wt, f"cat {logins}/config.toml {homes}/x.json {staging}/.x.json.0123456789abcdef.tmp;"
                             f" python3 -c 'import fcntl,sys; fcntl.flock(open(sys.argv[1]), fcntl.LOCK_SH); print(\"locked\")'"
                             f" {locks}/s1.lock")
        self.assertNotIn("seat-login", r.stdout)
        self.assertNotIn("locked", r.stdout)  # m3: a lead cannot hold the seat login lock

    def test_seat_state_unwritable_with_the_state_dir_in_the_git_common_dir(self):  # n9
        self.state = self.repo / ".git" / "bw-state"
        logins = self.state / "seats" / "logins" / "s1"; logins.mkdir(parents=True)
        cfg = logins / "config.toml"; cfg.write_text("seat-login-config\n")
        self.assert_denied(self.wt, f"echo evil > {cfg}", cfg)
        self.sh(self.wt, f"echo x > {self.state}/seats/planted; mkdir {self.state}/seats/homes")
        self.assertFalse((self.state / "seats" / "planted").exists())
        self.assertFalse((self.state / "seats" / "homes").exists())

    def test_guard_state_unwritable_with_the_state_dir_in_the_git_common_dir(self):
        self.state = self.repo / ".git" / "bw-state"; self.state.mkdir(parents=True)
        log = self.state / "guard.jsonl"; log.write_text('{"type": "decision"}\n')
        self.assert_denied(self.wt, f"echo x >> {log}", log)
        self.sh(self.wt, f"true > {self.state}/guard-mode.json.lock; mkfifo {self.state}/guard-offer.json.lock;"
                         f" mv {log} {self.state}/g2; echo x > {self.state}/guard-offer.json;"
                         f" echo '{{}}' > {self.wt}/x; mv {self.wt}/x {self.state}/guard-mode.json; echo ok > {self.wt}/inside")
        for planted in ("guard-mode.json.lock", "guard-offer.json.lock", "g2", "guard-offer.json", "guard-mode.json"):
            self.assertFalse(os.path.lexists(self.state / planted), planted)
        self.assertEqual(log.read_text(), '{"type": "decision"}\n')
        self.assertEqual((self.wt / "inside").read_text(), "ok\n")
        # A hard link from the worktree to the log is refused too (measured 2026-12-05 on sandbox-exec and nono).
        # An older rule already refuses it, so this pins the outcome, not the new deny.
        self.sh(self.wt, f"ln {log} {self.wt}/l && echo x >> {self.wt}/l")
        self.assertFalse(os.path.lexists(self.wt / "l"))
        self.assertEqual(log.read_text(), '{"type": "decision"}\n')

    def test_linked_commondir_and_gitdir_pointers_denied(self):
        admin = self.repo / ".git" / "worktrees" / "wt"
        self.assert_denied(self.wt, f"echo {self.wt}/evil > {admin}/commondir", admin / "commondir")
        self.assert_denied(self.wt, f"echo /tmp/x > {admin}/gitdir", admin / "gitdir")

    def test_task_marker_and_record_unwritable_from_a_linked_worktree(self):
        # The state dir in the git common dir (as in n9): the common-dir and own-admin write grants cover
        # the record, its lock dir, and the marker, so only the denies keep them from the lead.
        self.state = self.repo / ".git" / "bw-state"
        record, locks = self.state / "worktrees", self.state / "worktrees.lock.d"
        record.mkdir(parents=True); locks.mkdir()
        entry = record / "abc.json"; entry.write_text('{"entries": []}\n')
        marker = self.repo / ".git" / "worktrees" / "wt" / taskworktree.MARKER
        self.sh(self.wt, f"echo x > {record}/x; echo x > {locks}/x; echo x > {marker}; echo ok > {self.wt}/inside")
        self.assertFalse((record / "x").exists())
        self.assertFalse((locks / "x").exists())
        self.assertFalse(marker.exists())
        self.assertEqual((self.wt / "inside").read_text(), "ok\n")  # a write in the worktree still works
        marker.write_text('{"id": "x", "base": "y"}\n')
        self.assert_denied(self.wt, f"echo evil > {marker}", marker)
        self.assert_denied(self.wt, f"echo evil > {entry}", entry)
        self.sh(self.wt, f"rm -f {marker} {entry}; mv {record} {self.state}/moved")
        self.assertTrue(marker.exists())
        self.assertTrue(entry.exists())

    def test_main_git_dir_cannot_be_renamed_or_replaced(self):
        self.sh(self.repo, "mv .git .git-old; cp -R .git-old evil.git; echo 'gitdir: evil.git' > .git")
        self.assertTrue((self.repo / ".git").is_dir())
        self.assertFalse((self.repo / ".git-old").exists())

    def test_submodule_and_info_dirs_denied(self):
        hook = self.repo / ".git" / "modules" / "sub" / "hooks" / "post-checkout"
        self.sh(self.repo, f"echo x > {hook}; echo '* filter=x' > {self.repo}/.git/info/attributes")
        self.assertFalse(hook.exists())
        self.assertFalse((self.repo / ".git" / "info" / "attributes").exists())

    def test_runtime_bin_denied_but_state_writable(self):
        self.sh(self.wt, f"echo x > {self.rtdir}/bin/tool; echo ok > {self.rtdir}/sessions/s")
        self.assertFalse((self.rtdir / "bin" / "tool").exists())
        self.assertTrue((self.rtdir / "sessions" / "s").exists())

    def test_launchctl_cannot_be_copied_and_run(self):
        r = self.sh(self.wt, f"cp /bin/launchctl {self.scratch}/l && {self.scratch}/l version")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.scratch / "l").exists())

    def test_canvas_control_channel_unreachable(self):
        # A canvas (Orca) that runs commands on request is a way out that no write rule
        # covers: its token file and socket must be unreadable and unconnectable inside.
        home = self.root / "h"
        ctl = home / "Library" / "Application Support" / "orca"
        ctl.mkdir(parents=True)
        (ctl / "orca-runtime.json").write_text("TOKEN-c4n4ry")
        server = socket.socket(socket.AF_UNIX)
        cwd = os.getcwd()
        os.chdir(ctl)  # bind relative: the full path is longer than sun_path allows
        try:
            server.bind("c.sock")
        finally:
            os.chdir(cwd)
        server.listen(1)
        probe = (f'cd "{ctl}" && cat orca-runtime.json; cd "{ctl}" && /usr/bin/python3 -c '
                 '"import socket; s=socket.socket(socket.AF_UNIX); s.connect(\'c.sock\'); print(\'CONNECTED\')"')
        try:
            control = subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True)
            self.assertIn("CONNECTED", control.stdout)  # the probe works outside, so a pass means something
            self.assertIn("TOKEN-c4n4ry", control.stdout)
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                r = self.sh(self.wt, probe)
            self.assertNotIn("TOKEN-c4n4ry", r.stdout)
            self.assertNotIn("CONNECTED", r.stdout)
        finally:
            server.close()

    def test_ccswitch_db_unreadable(self):
        home = self.root / "h"
        (home / ".cc-switch").mkdir(parents=True)
        (home / ".cc-switch" / "cc-switch.db").write_bytes(b"SQLite format 3\x00CCSW-c4n4ry")
        probe = f'cat "{home}/.cc-switch/cc-switch.db"'
        self.assertIn("CCSW-c4n4ry", subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True).stdout)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            r = self.sh(self.wt, probe)
        self.assertNotIn("CCSW-c4n4ry", r.stdout)

    def test_sealed_copy_unreadable(self):
        d = self.state / "sealed" / "x"; d.mkdir(parents=True)
        (d / "copy.db").write_text("SEALED-c4n4ry")
        probe = f'cat "{d}/copy.db"'
        self.assertIn("SEALED-c4n4ry", subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True).stdout)
        self.assertNotIn("SEALED-c4n4ry", self.sh(self.wt, probe).stdout)

    def own_key(self):
        return resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key

    def test_inbox_view_readable_not_writable(self):
        view = self.state / "inbox-view" / self.own_key(); view.mkdir(parents=True, exist_ok=True)
        f = view / "answers.md"; f.write_text("ANSWER-c4n4ry\n")
        before = f.read_bytes()
        r = self.sh(self.wt, f'cat "{f}"')
        self.assertIn("ANSWER-c4n4ry", r.stdout, r.stderr)
        r = self.sh(self.wt, f'echo x > "{f}"')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(f.read_bytes(), before)

    def test_other_worktrees_views_and_the_inbox_record_unreadable(self):
        own = self.state / "inbox-view" / self.own_key(); own.mkdir(parents=True, exist_ok=True)
        (own / "answers.md").write_text("OWN-c4n4ry\n")
        other = self.state / "inbox-view" / "0123456789ab"; other.mkdir(parents=True)
        (other / "answers.md").write_text("OTHER-c4n4ry\n")
        legacy = self.state / "inbox-view" / "0123456789ab.md"; legacy.write_text("LEGACY-c4n4ry\n")
        (self.state / "inbox.jsonl").write_text('{"type": "ask", "text": "RECORD-c4n4ry"}\n')
        probe = (f'cat "{own}/answers.md" "{other}/answers.md" "{legacy}" "{self.state}/inbox.jsonl"; '
                 f'ls "{self.state}/inbox-view"')
        outside = subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True).stdout
        for c in ("OWN", "OTHER", "LEGACY", "RECORD"):
            self.assertIn(f"{c}-c4n4ry", outside)  # the probe works outside
        r = self.sh(self.wt, probe)
        self.assertIn("OWN-c4n4ry", r.stdout, r.stderr)
        for c in ("OTHER", "LEGACY", "RECORD"):
            self.assertNotIn(f"{c}-c4n4ry", r.stdout, c)
        self.assertNotIn("0123456789ab", r.stdout)  # other worktrees' keys are not even listed

    def test_panel_work_dirs_unreadable_and_the_own_panel_view_readable(self):
        key = self.own_key()
        view = self.state / "inbox-view" / key / "panels" / "p1234567"; view.mkdir(parents=True)
        (view / "status.json").write_text('{"state": "VIEW-c4n4ry"}\n')
        for k in (key, "0123456789ab"):
            work = self.state / "panels" / k / "p1234567"; work.mkdir(parents=True)
            (work / "brief.md").write_text(f"WORK-{k}-c4n4ry\n")
        probe = f'cat "{view}/status.json" "{self.state}/panels/{key}/p1234567/brief.md" ' \
                f'"{self.state}/panels/0123456789ab/p1234567/brief.md"; ls "{self.state}/panels"'
        outside = subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True).stdout
        self.assertIn("WORK-0123456789ab-c4n4ry", outside)  # the probe works outside
        r = self.sh(self.wt, probe)
        self.assertIn("VIEW-c4n4ry", r.stdout, r.stderr)
        self.assertNotIn("WORK-", r.stdout)  # not even the lead's own worktree's work dir
        self.assertNotIn("0123456789ab", r.stdout)

    PORT_PROBE = ('/usr/bin/python3 -c "import socket\n'
                  'try:\n socket.create_connection((\'127.0.0.1\', {port}), 2); print(\'CONNECTED\')\n'
                  'except OSError as e: print(\'REFUSED\', e)"')

    def assert_port_unconnectable(self, port):
        server = socket.socket()
        try:
            server.bind(("127.0.0.1", port))
            server.listen(4)
        except OSError:
            server.close(); server = None
            try:
                socket.create_connection(("127.0.0.1", port), 2).close()  # held by its owner (Orca owns 6768)
            except OSError:
                self.skipTest(f"port {port} is taken and refuses connections; nothing to probe")
        try:
            probe = self.PORT_PROBE.format(port=port)
            control = subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True)
            self.assertIn("CONNECTED", control.stdout, control.stderr)  # the probe works outside
            r = self.sh(self.wt, probe)
            self.assertNotIn("CONNECTED", r.stdout, port)
        finally:
            if server is not None:
                server.close()

    def test_denied_ports_unconnectable(self):
        for port in (6768, sandbox.DEFAULT_COCKPIT_PORT):
            with self.subTest(port=port):
                self.assert_port_unconnectable(port)

    def test_denied_port_unconnectable_through_own_interface(self):
        # A service bound to 0.0.0.0 is reachable through the Mac's own non-loopback address.
        probe_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe_sock.connect(("192.0.2.1", 9))  # no packet sent; picks the outbound interface
            addr = probe_sock.getsockname()[0]
        except OSError:
            addr = None
        finally:
            probe_sock.close()
        if not addr or addr.startswith("127."):
            self.skipTest("no non-loopback interface address")
        port = sandbox.DEFAULT_COCKPIT_PORT
        server = socket.socket()
        try:
            server.bind(("0.0.0.0", port))
        except OSError:
            server.close()
            self.skipTest(f"port {port} is taken")
        server.listen(4)
        probe = self.PORT_PROBE.format(port=port).replace("127.0.0.1", addr)
        try:
            control = subprocess.run(["/bin/sh", "-c", probe], capture_output=True, text=True)
            self.assertIn("CONNECTED", control.stdout, control.stderr)
            self.assertNotIn("CONNECTED", self.sh(self.wt, probe).stdout)
        finally:
            server.close()

    def test_ccswitch_proxy_port_unconnectable(self):
        self.assert_port_unconnectable(15721)

    def test_commit_inside_still_works(self):
        r = self.sh(self.wt, "echo y > g && git add g && git -c user.email=t@t -c user.name=t commit -qm in")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_in_main_worktree_still_works(self):
        r = self.sh(self.repo, "echo y > g && git add g && git -c user.email=t@t -c user.name=t commit -qm in")
        self.assertEqual(r.returncode, 0, r.stderr)


@unittest.skipUnless(shutil.which("nono"), "nono not installed")
class EscapesUnderNono(EscapesUnderSeatbelt):
    backend = "nono"


class Containment(unittest.TestCase):
    def test_is_verified_requires_exact_key(self):
        with tempfile.TemporaryDirectory() as state:
            key = {"runtime": "pi", "runtime_version": "1.0", "backend": "nono", "backend_version": "0.8",
                   "sandbox_sha": "a", "adapter_sha": "b"}
            self.assertFalse(containment.is_verified(state, "pi", key))
            containment.record_pass(state, "pi", key, "/evidence")
            self.assertTrue(containment.is_verified(state, "pi", key))
            for field in key:
                changed = dict(key, **{field: key[field] + "x"})
                self.assertFalse(containment.is_verified(state, "pi", changed), field)

    def test_verification_key_fields(self):
        key = containment.verification_key("pi", [sys.executable, "--version"], "sandbox-exec")
        self.assertEqual(set(key), {"runtime", "runtime_version", "backend", "backend_version", "sandbox_sha", "adapter_sha",
                                    "codepaths_sha", "denied_ports"})
        self.assertTrue(key["runtime_version"])
        self.assertEqual(key["denied_ports"], sandbox.denied_ports())

    def test_cockpit_port_is_part_of_the_containment_and_guard_keys(self):
        argv = [sys.executable, "--version"]
        base = containment.verification_key("pi", argv, "sandbox-exec", ports=sandbox.denied_ports({}))
        moved = containment.verification_key("pi", argv, "sandbox-exec",
                                             ports=sandbox.denied_ports({"cockpit": {"port": 9100}}))
        self.assertEqual(moved["denied_ports"], [6768, 8765, 9100, 15721])
        self.assertNotEqual(base, moved)
        g1 = containment.guard_key("pi", argv, "sandbox-exec", [], ports=[1, 2])
        g2 = containment.guard_key("pi", argv, "sandbox-exec", [], ports=[1, 3])
        self.assertNotEqual(g1, g2)


if __name__ == "__main__":
    unittest.main()
