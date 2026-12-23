import json, os, shutil, socket, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lead import sandbox  # noqa: E402
from lead.projects import resolve_project  # noqa: E402
from seats import adapters, grants  # noqa: E402

GITENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, env=GITENV)


class SeatGrants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name)); self.root = root
        repo = root / "app"; repo.mkdir()
        git(repo, "init", "-q"); (repo / "f").write_text("x"); git(repo, "add", "."); git(repo, "commit", "-qm", "i")
        self.project = resolve_project(str(repo), {"projects": {}, "default_profile": "d"})
        self.state = str(root / "state"); os.mkdir(self.state)
        self.state_link = str(root / "state-link"); os.symlink(self.state, self.state_link)
        self.home = os.path.join(self.state, "seats", "homes", "s"); os.makedirs(self.home)
        self.scratch = tempfile.mkdtemp(dir=grants.seat_scratch_root())
        self.other = str(root / "other"); os.mkdir(self.other)
        self.cred = os.path.join(self.home, "auth.json"); Path(self.cred).write_text("{}")
        self.d = str(root)
        self.none = sandbox.RuntimeGrants([], [], {}, False, ())

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)
        self.tmp.cleanup()

    def repo_at(self, where):
        where = Path(where); where.mkdir(parents=True, exist_ok=True)
        git(where, "init", "-q"); (where / "f").write_text("x"); git(where, "add", "."); git(where, "commit", "-qm", "i")
        return resolve_project(str(where), {"projects": {}, "default_profile": "d"})

    def grants(self, rt=None, **kw):
        return grants.seat_grants(self.project, self.home, rt or self.none, self.state, self.scratch, **kw)

    def test_only_seat_home_is_writable(self):
        g = self.grants(sandbox.RuntimeGrants([], [self.home + "/sub"], {}, True, ()))
        self.assertEqual([r for r in g.rules if r[0] == "allow"],
                         [("allow", "subpath", self.home), ("allow", "subpath", self.home + "/sub")])

    def test_write_outside_home_refused(self):
        with self.assertRaises(ValueError):
            self.grants(sandbox.RuntimeGrants([], [self.other], {}, False, ()))

    def test_code_paths_in_home_denied_and_credential_literal(self):
        g = self.grants(sandbox.RuntimeGrants([], [], {}, False, [self.home + "/hooks"]), write_files=[self.cred])
        self.assertIn(("deny", "subpath", self.home + "/hooks"), g.rules)
        self.assertIn(("allow", "literal", self.cred), g.rules)
        self.assertLess(g.rules.index(("deny", "subpath", self.home + "/hooks")),
                        g.rules.index(("allow", "literal", self.cred)))

    def test_symlinked_credential_refused(self):
        link = os.path.join(self.home, "auth-link.json"); os.symlink(self.cred, link)
        with self.assertRaises(ValueError):
            self.grants(write_files=[link])

    def test_missing_or_dir_credential_refused(self):
        for p in (os.path.join(self.home, "absent.json"), self.other):
            with self.assertRaises(ValueError):
                self.grants(write_files=[p])

    def test_symlinked_state_and_scratch_realpathed(self):
        scratch_link = str(self.root / "scratch-link"); os.symlink(self.scratch, scratch_link)
        g = grants.seat_grants(self.project, self.home, self.none, self.state_link, scratch_link)
        self.assertIn(os.path.realpath(self.state_link), g.deny_read)
        self.assertNotIn(self.state_link, g.deny_read)
        self.assertEqual(list(g.reread), [self.home, self.scratch])

    def test_toolchain_dirs_read_only_existing_real_paths(self):
        fake_home = self.root / "user"
        for rel in (".pyenv", ".cargo", ".local/lib", "tools/rbenv"):
            (fake_home / rel).mkdir(parents=True)
        os.symlink("tools/rbenv", fake_home / ".rbenv")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants()
        self.assertEqual(sorted(g.tool_read), sorted([str(fake_home / ".pyenv"), str(fake_home / ".cargo"),
                                                      str(fake_home / ".local/lib"), str(fake_home / "tools/rbenv"),
                                                      str(fake_home / ".rbenv")]))  # the link node as well
        self.assertNotIn(str(fake_home / ".nvm"), g.tool_read)  # missing: not granted
        written = [r[2] for r in g.rules]
        self.assertFalse([p for p in g.tool_read if any(p == w or p.startswith(w + "/") for w in written)])
        self.assertEqual(sorted(grants.SEAT_TOOLCHAIN_READS),
                         sorted([".pyenv", ".volta", ".nvm", ".rbenv", ".cargo", ".rustup", ".local/bin", ".local/lib"]))

    def test_toolchain_dir_in_a_secret_or_holding_the_home_dropped(self):
        fake_home = self.root / "user"; (fake_home / ".ssh" / "py").mkdir(parents=True)
        os.symlink(".ssh/py", fake_home / ".pyenv")  # a toolchain name that resolves into a secret dir
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants()
        self.assertEqual(list(g.tool_read), [])

    def _codex_install(self, fake_home, real_bin):
        """`.local/bin/codex` -> `.codex/packages/standalone/current/bin/codex`, where `current` links
        to a release dir (the codex standalone layout). Returns the PATH dir."""
        real = fake_home / real_bin; real.parent.mkdir(parents=True); real.write_text("#!/bin/sh\n")
        real.chmod(0o755)
        path_dir = fake_home / ".local" / "bin"; path_dir.mkdir(parents=True)
        return path_dir, real

    def test_install_of_a_symlinked_binary_read_through_its_links(self):
        # The codex standalone install puts a link in ~/.local/bin; the binary and its resources live
        # under ~/.codex/packages. nono denies those reads, and `env` then says "codex: No such file".
        fake_home = self.root / "user"
        path_dir, real = self._codex_install(fake_home, ".codex/packages/standalone/releases/1.0/bin/codex")
        current = fake_home / ".codex/packages/standalone/current"; os.symlink(str(real.parent.parent), current)
        os.symlink(str(current / "bin" / "codex"), path_dir / "codex")
        (fake_home / ".codex" / "sessions").mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "PATH": str(path_dir)}):
            g = self.grants(installs=["codex"])
        release = str(fake_home / ".codex/packages/standalone/releases/1.0")
        self.assertIn(release, g.tool_read)
        self.assertIn(str(current), g.tool_read)  # the link node in the middle of the path
        self.assertIn(str(path_dir / "codex"), g.tool_read)
        self.assertNotIn(str(fake_home / ".codex"), g.tool_read)
        self.assertNotIn(release, g.read)  # a tool read never lifts a secret deny
        self.assertFalse([r for r in g.rules if r[2].startswith(str(fake_home / ".codex"))])  # no write rule

    def test_claude_code_bundle_install_is_read_and_the_other_releases_are_not(self):
        fake_home = self.root / "user"
        versions = fake_home / ".local/share/claude/versions"
        path_dir, real = self._codex_install(fake_home, ".local/share/claude/versions/bundles/2.0/claude.app/Contents/MacOS/claude")
        os.symlink("bundles/2.0/claude.app/Contents/MacOS/claude", versions / "2.0")
        os.symlink(str(versions / "2.0"), path_dir / "claude")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "PATH": str(path_dir)}):
            g = self.grants(installs=adapters.CLAUDE.installs)
        for p in (real.parent, versions / "2.0", path_dir / "claude"):
            self.assertIn(str(p), g.tool_read)
        for p in (versions, versions / "bundles", fake_home / ".local/share/claude"):
            self.assertNotIn(str(p), g.tool_read)

    def test_claude_code_plain_binary_install_is_read(self):  # the older layout: versions/<version> is the binary
        fake_home = self.root / "user"
        path_dir, real = self._codex_install(fake_home, ".local/share/claude/versions/1.0")
        os.symlink(str(real), path_dir / "claude")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "PATH": str(path_dir)}):
            g = self.grants(installs=adapters.CLAUDE.installs)
        self.assertIn(str(real.parent), g.tool_read)
        self.assertNotIn(str(real.parent.parent), g.tool_read)

    def test_install_root_overlapping_a_store_or_not_a_symlink_dropped(self):
        fake_home = self.root / "user"
        path_dir, real = self._codex_install(fake_home, ".codex/bin/codex")  # root .codex holds sessions/
        (fake_home / ".codex" / "sessions").mkdir()
        os.symlink(str(real), path_dir / "codex")
        (path_dir / "plain").write_text("#!/bin/sh\n"); (path_dir / "plain").chmod(0o755)
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "PATH": str(path_dir)}):
            g = self.grants(installs=["codex", "plain", "absent"])
        self.assertFalse([p for p in g.tool_read if p.startswith(str(fake_home / ".codex"))])
        self.assertEqual(sorted(g.tool_read), [str(fake_home / ".local/bin")])  # the toolchain dir only

    def test_tool_dirs_read_the_pi_managed_install_and_never_its_root(self):
        # pi >= 1.7: ~/.local/bin/pi -> ~/.pi/agent/bin/pi, a launcher that runs a release under
        # ~/.pi/agent/install. ~/.pi/agent also holds auth.json and sessions/, so the root stays unread.
        fake_home = self.root / "user"
        agent = fake_home / ".pi" / "agent"
        for d in ("bin", "install/releases/9.9.9", "sessions"):
            (agent / d).mkdir(parents=True)
        (agent / "auth.json").write_text("{}")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants(tool_dirs=adapters.PI.tool_dirs + [".absent"])
        self.assertIn(str(agent / "bin"), g.tool_read)
        self.assertIn(str(agent / "install"), g.tool_read)
        self.assertNotIn(str(agent), g.tool_read)
        self.assertIn(str(agent / "sessions"), g.deny_read)
        self.assertNotIn(str(agent / "install"), g.read)  # a tool read never lifts a secret deny

    def test_a_tool_dir_holding_a_secret_or_a_store_is_dropped(self):
        fake_home = self.root / "user"
        agent = fake_home / ".pi" / "agent"
        (agent / "sessions").mkdir(parents=True)
        (agent / "auth.json").write_text("{}")
        (fake_home / ".ssh" / "keys").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants(tool_dirs=[".pi/agent", ".pi", ".ssh/keys", ".ssh"])
        self.assertFalse([p for p in g.tool_read if p.startswith((str(fake_home / ".pi"), str(fake_home / ".ssh")))])

    def test_cargo_registry_tokens_are_secrets(self):
        self.assertIn(".cargo/credentials", grants.SEAT_SECRET_READS)
        self.assertIn(".cargo/credentials.toml", grants.SEAT_SECRET_READS)

    def test_state_and_scratch_root_read_denied_own_reread(self):
        g = self.grants()
        self.assertIn(self.state, g.deny_read)
        self.assertIn(grants.seat_scratch_root(), g.deny_read)
        self.assertEqual(list(g.reread), [self.home, self.scratch])
        self.assertIn(self.project.worktree, g.read)
        self.assertIn(self.project.common_dir, g.read)

    def test_lead_session_stores_read_denied_unless_seat_writes_them(self):
        fake_home = self.root / "user"
        (fake_home / grants.LEAD_SESSION_STORES[0]).mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants()
            for s in grants.LEAD_SESSION_STORES:  # present or not yet created: all denied
                self.assertIn(str(fake_home / s), g.deny_read)
            self.home = str(fake_home / ".codex")  # a seat whose home holds a lead store keeps it
            g = self.grants()
            self.assertNotIn(str(fake_home / ".codex" / "sessions"), g.deny_read)
            self.assertIn(str(fake_home / ".claude" / "projects"), g.deny_read)

    def test_target_inside_state_refused(self):
        project = self.repo_at(Path(self.state) / "repo")
        with self.assertRaises(ValueError):
            grants.seat_grants(project, self.home, self.none, self.state, self.scratch)

    def test_write_file_outside_home_or_under_code_path_refused(self):
        in_state = os.path.join(self.state, "containment.json"); Path(in_state).write_text("{}")
        in_target = os.path.join(self.project.worktree, "f")
        hooks = os.path.join(self.home, "hooks"); os.mkdir(hooks)
        under_code = os.path.join(hooks, "h.json"); Path(under_code).write_text("{}")
        settings = os.path.join(self.home, "settings.json"); Path(settings).write_text("{}")
        rt = sandbox.RuntimeGrants([], [], {}, False, [hooks, settings])
        for p in (in_state, in_target, under_code, settings):
            with self.assertRaises(ValueError, msg=p):
                self.grants(rt, write_files=[p])

    def test_declared_credential_literal_read_and_write(self):  # ruling C-cred
        fake_home = self.root / "user"; (fake_home / ".codex").mkdir(parents=True)
        auth = fake_home / ".codex" / "auth.json"; auth.write_text("{}")
        (fake_home / ".codex" / "config.toml").write_text("")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants(credentials=[str(auth)])
        self.assertIn(("allow", "literal", str(auth)), g.rules)
        self.assertIn(str(auth), g.reread)
        self.assertNotIn(("allow", "literal", str(fake_home / ".codex" / "config.toml")), g.rules)
        self.assertFalse(any(r[2] == str(fake_home / ".codex") for r in g.rules))

    def test_undeclared_write_file_outside_home_still_refused(self):
        outside = os.path.join(self.other, "auth.json"); Path(outside).write_text("{}")
        with self.assertRaises(ValueError):
            self.grants(write_files=[outside])
        self.grants(credentials=[outside])  # the same file as a declared credential is allowed

    def test_credential_refused_in_state_target_code_scratch_or_as_link(self):
        in_state = os.path.join(self.state, "auth.json"); Path(in_state).write_text("{}")
        in_target = os.path.join(self.project.worktree, "f")
        in_scratch = os.path.join(self.scratch, "auth.json"); Path(in_scratch).write_text("{}")
        hooks = os.path.join(self.home, "hooks"); os.mkdir(hooks)
        under_code = os.path.join(hooks, "auth.json"); Path(under_code).write_text("{}")
        good = os.path.join(self.other, "auth.json"); Path(good).write_text("{}")
        link = os.path.join(self.other, "link.json"); os.symlink(good, link)
        rt = sandbox.RuntimeGrants([], [], {}, False, [hooks])
        for p in (in_state, in_target, in_scratch, under_code, link, self.other, os.path.join(self.other, "absent")):
            with self.assertRaises(ValueError, msg=p):
                self.grants(rt, credentials=[p])

    def test_agy_seat_writes_its_own_gemini_dir_and_reads_no_lead_store(self):
        from seats import adapters
        fake_home = self.root / "user"; (fake_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        agy_stores = [".gemini/antigravity-cli/conversations", ".gemini/antigravity-cli/conversation_summaries.db",
                      ".gemini/antigravity-cli/history.jsonl", ".gemini/antigravity-cli/brain"]
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            for name in ("codex", "claude-code", "agy"):
                ad = adapters.SEAT_ADAPTERS[name]
                g = self.grants(ad.grants({"model": "m"}, self.home), keychain=ad.keychain)
                for st in agy_stores:  # every seat, the agy seat included, reads no agy lead store
                    self.assertIn(str(fake_home / st), g.deny_read, (name, st))
                real = str(fake_home / ".gemini")
                self.assertFalse(any(r[2] == real or r[2].startswith(real + "/") for r in g.rules), name)
            agy = adapters.SEAT_ADAPTERS["agy"]
            g = self.grants(agy.grants({"model": "m"}, self.home), keychain=True)
            profile = sandbox.seatbelt_profile(g, self.scratch)
        gemini = os.path.join(self.home, "gemini")
        allow = f'(allow file-write* (subpath "{self.home}"))'
        for n in adapters.AGY_CODE:  # the code names in the seat's own gemini dir stay read-only
            deny = f'(deny file-write* (subpath "{os.path.join(gemini, n)}"))'
            self.assertIn(deny, profile, n)
            self.assertLess(profile.index(allow), profile.index(deny))

    def test_parent_nodes_of_code_paths_literal_denied(self):
        # Seatbelt checks the renamed path itself: a deny on the code names alone does not stop
        # `mv <home>/.claude elsewhere`, which takes every code name with it.
        from seats import adapters
        claude = adapters.SEAT_ADAPTERS["claude-code"].grants({"model": "m"}, self.home)
        g = self.grants(claude)
        for node in (self.home, os.path.join(self.home, ".claude")):
            self.assertIn(("deny", "literal", node), g.rules)
            self.assertGreater(g.rules.index(("deny", "literal", node)), g.rules.index(("allow", "subpath", self.home)))
        self.assertEqual(grants.rename_nodes(["/h"], ["/h/a/b/c", "/h/d", "/x/y"]), ["/h", "/h/a", "/h/a/b"])

    def test_git_config_granted_as_files_only(self):
        # A dir grant on ~/.config/git would reach ~/.config/git/credentials (git's credential store).
        fake_home = self.root / "user"; dots = fake_home / "dots"; (dots / "git").mkdir(parents=True)
        (dots / ".gitconfig").write_text("[user]\n")
        os.symlink("dots/.gitconfig", fake_home / ".gitconfig")
        (fake_home / ".config").mkdir()
        os.symlink("../dots/git", fake_home / ".config" / "git")
        (dots / "git" / "ignore").write_text("*.o\n"); (dots / "git" / "credentials").write_text("tok\n")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            reads = grants.seat_git_config_reads()
            self.assertIn(str(dots / "git" / "credentials"), grants.secret_paths())
        self.assertEqual(sorted(reads), sorted([str(dots / ".gitconfig"), str(fake_home / ".gitconfig"),
                                                str(dots / "git" / "ignore"), str(fake_home / ".config" / "git")]))
        self.assertNotIn(str(dots / "git"), reads)

    def test_secrets_and_stores_follow_moved_runtime_homes(self):
        moved = self.root / "codex-home"; kimi = self.root / "kimi-home"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(moved), "KIMI_CODE_HOME": str(kimi)}):
            secrets = grants.secret_paths()
            g = self.grants()
        self.assertIn(str(moved / "auth.json"), secrets)
        self.assertIn(str(kimi / "credentials"), secrets)
        self.assertIn(str(kimi / "config.toml"), secrets)  # kept after the runtime went: the files may still exist
        for p in (moved / "sessions", moved / "history.jsonl", kimi / "sessions", kimi / "user-history"):
            self.assertIn(str(p), g.deny_read)
        for name in (".git-credentials", ".config/git/credentials", ".npmrc", ".pypirc",
                     ".gemini/antigravity-cli/antigravity-oauth-token", ".kimi-code/oauth", ".kimi-code/config.toml"):
            self.assertIn(name, grants.SEAT_SECRET_READS)
        self.assertIn(("KIMI_CODE_HOME", ("credentials", "oauth", "config.toml")), grants.SECRET_ENV_HOMES)

    def test_leftover_kimi_config_denied_own_seat_config_readable(self):
        fake_home = self.root / "user"; fake_home.mkdir()
        moved = self.root / "kimi-src"; moved.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "KIMI_CODE_HOME": str(moved)}):
            g = self.grants()
        extra = "".join(g.extra)
        for src in (fake_home / ".kimi-code" / "config.toml", moved / "config.toml"):
            self.assertIn(f'(deny file-read* (subpath "{src}"))', extra)
        # The seat's own copy stays readable: no read deny and no deny_read entry names it.
        copy = os.path.join(self.home, "config.toml")
        self.assertNotIn(f'(deny file-read* (subpath "{copy}"))', extra)
        self.assertNotIn(f'(deny file-read* (literal "{copy}"))', extra)
        under = lambda paths: [p for p in paths if p == copy or copy.startswith(p.rstrip("/") + "/")]
        self.assertNotIn(copy, g.deny_read)
        if under(g.deny_read):  # the state dir is read-denied; the seat home is read again after it
            self.assertTrue(under(g.reread), (under(g.deny_read), g.reread))

    def test_seat_only_secrets_denied_in_both_profiles(self):
        fake_home = self.root / "user"; fake_home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            g = self.grants()
            belt = sandbox.seatbelt_profile(g, self.scratch)
            nono = "".join(sandbox.nono_profile(g, self.scratch)["unsafe_macos_seatbelt_rules"])
        for name in (".npmrc", ".pypirc", ".git-credentials", ".config/git/credentials", ".cargo/credentials",
                     ".kimi-code/oauth", ".kimi-code/config.toml", ".gemini/antigravity-cli/antigravity-oauth-token"):
            deny = f'(deny file-read* (subpath "{fake_home / name}"))'
            self.assertIn(deny, belt, name)
            self.assertIn(deny, nono, name)

    def test_target_inside_a_secret_refused(self):
        fake_home = self.root / "user"
        project = self.repo_at(fake_home / ".aws" / "repo")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            with self.assertRaises(ValueError):
                grants.seat_grants(project, self.home, self.none, self.state, self.scratch)

    def test_agent_sockets_and_keychain_denied_unless_keychain_login(self):
        with mock.patch.dict(os.environ, {"SSH_AUTH_SOCK": "/private/tmp/agent-test/sock"}):
            g = self.grants()
            kc = self.grants(keychain=True)
        extra = "".join(g.extra)
        self.assertIn('(remote unix-socket (literal "/private/tmp/agent-test/sock"))', extra)
        self.assertIn('(regex #"^/private/tmp/com\\.apple\\.launchd\\.")', extra)
        self.assertIn(f'(remote unix-socket (subpath "{os.path.realpath(os.path.expanduser("~/.ssh"))}"))', extra)
        self.assertIn('(global-name "com.apple.SecurityServer")', extra)
        self.assertNotIn("mach-lookup", "".join(kc.extra))
        self.assertIn("unix-socket", "".join(kc.extra))  # agent sockets stay denied for a keychain login
        self.assertTrue(sandbox.seatbelt_profile(g, self.scratch).endswith(g.extra[-1]))

    def test_extra_deny_reads_and_state_node_metadata(self):
        g = self.grants(deny_read=[self.other])
        self.assertIn(self.other, g.deny_read)
        meta = g.extra[-1]
        self.assertTrue(meta.startswith("(allow file-read-metadata"))
        for node in (self.state, os.path.join(self.state, "seats"), os.path.join(self.state, "seats", "homes"),
                     grants.seat_scratch_root()):
            self.assertIn(f'(literal "{node}")', meta)
        self.assertNotIn(f'(literal "{self.home}")', meta)

    def test_target_overlapping_a_seat_write_grant_refused(self):
        inside_home = self.repo_at(os.path.join(self.home, "repo"))
        with self.assertRaises(ValueError):
            grants.seat_grants(inside_home, self.home, self.none, self.state, self.scratch)
        sub = os.path.join(self.root, "rt", "sub")
        target_holds_home = self.repo_at(self.root / "rt")
        with self.assertRaises(ValueError):  # the target contains the seat home
            grants.seat_grants(target_holds_home, sub, self.none, self.state, self.scratch)
        in_scratch = self.repo_at(os.path.join(self.scratch, "repo"))
        with self.assertRaises(ValueError):
            grants.seat_grants(in_scratch, self.home, self.none, self.state, self.scratch)

    def test_scratch_outside_the_scratch_root_refused(self):
        for bad in (self.other, grants.seat_scratch_root()):
            with self.assertRaises(ValueError, msg=bad):
                grants.seat_grants(self.project, self.home, self.none, self.state, bad)

    def test_target_holding_a_secret_path_refused(self):
        fake_home = self.root / "user"
        project = self.repo_at(fake_home)  # ~/.ssh, ~/.aws, ... lie under this target
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            with self.assertRaises(ValueError):
                grants.seat_grants(project, self.home, self.none, self.state, self.scratch)
            grants.seat_grants(self.project, self.home, self.none, self.state, self.scratch)  # a plain repo is fine

    def test_seatbelt_rereads_after_deny(self):
        p = sandbox.seatbelt_profile(self.grants(), self.scratch)
        self.assertLess(p.index(f'(deny file-read* (subpath "{self.state}"))'),
                        p.index(f'(allow file-read* (subpath "{self.home}"))'))

    def test_nono_without_allow_cwd(self):
        argv, cleanup = sandbox.wrap(["x"], self.grants(), "nono", self.home, self.scratch, {}, allow_cwd=False)
        cleanup()
        self.assertNotIn("--allow-cwd", argv)

    def test_lead_wrap_keeps_allow_cwd(self):
        argv, cleanup = sandbox.wrap(["x"], self.grants(), "nono", self.home, self.scratch, {})
        cleanup()
        self.assertIn("--allow-cwd", argv)

    def test_seat_env_allowlist(self):
        src = {"PATH": "/bin", "HOME": "/h", "LANG": "C", "LC_ALL": "C", "TERM": "x", "OPENROUTER_API_KEY": "k",
               "OTHER_API_KEY": "o", "ORCA_X": "1", "BW_GUARD_SOCK": "s", "BW_PANEL_VIEW": "v", "GIT_DIR": "/g"}
        self.assertEqual(grants.seat_env(src, keep=["OPENROUTER_API_KEY"]),
                         {"PATH": "/bin", "HOME": "/h", "LANG": "C", "LC_ALL": "C", "TERM": "x", "OPENROUTER_API_KEY": "k"})
        self.assertNotIn("OPENROUTER_API_KEY", grants.seat_env(src))

    def test_scratch_root_ignores_tmpdir(self):
        with mock.patch.dict(os.environ, {"TMPDIR": self.d}):
            root = grants.seat_scratch_root()
        self.assertFalse(root.startswith(self.d))
        self.assertEqual(root, os.path.realpath(root))
        self.assertEqual(os.stat(root).st_mode & 0o777, 0o700)


def _sexps(text):
    """The top-level s-expressions of a Seatbelt rule body, as nested lists of strings."""
    import re
    tokens = re.findall(r'\(|\)|"[^"]*"|[^\s()]+', text)
    stack, out = [[]], None
    for t in tokens:
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(t.strip('"') if t.startswith('"') else t)
    return stack[0]


def _matches(f, path):
    head, args = f[0], f[1:]
    if head == "subpath":
        return path == args[0] or path.startswith(args[0].rstrip("/") + "/")
    if head == "literal":
        return path == args[0]
    if head == "require-all":
        return all(_matches(a, path) for a in args)
    if head == "require-any":
        return any(_matches(a, path) for a in args)
    if head == "require-not":
        return not _matches(args[0], path)
    return False


def read_rules(profile):
    """[(action, rule text, filters)] for every `file-read*` rule of a Seatbelt profile, in order."""
    out = []
    for rule in _sexps(profile):
        if isinstance(rule, list) and len(rule) >= 3 and rule[1] == "file-read*" and rule[0] in ("allow", "deny"):
            out.append((rule[0], rule, rule[2:]))
    return out


def readable(profile, path):
    """Seatbelt's answer for a read of `path`: the last matching file-read* rule wins (allow default)."""
    verdict = True
    for action, _, filters in read_rules(profile):
        if any(_matches(f, path) for f in filters):
            verdict = action == "allow"
    return verdict


class AttackProfileRules(unittest.TestCase):
    """n7, n8 without a sandbox: the rules of the attack profile, read as Seatbelt reads them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.attack_root = root / "attack-root"
        self.run = self.attack_root / "run.ab12"; self.repo = self.run / "repo"; self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q"); (self.repo / "f").write_text("x"); git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "i")
        self.state = self.run / "state"; self.home = self.state / "seats" / "homes" / "s1"; self.home.mkdir(parents=True)
        self.scratch = tempfile.mkdtemp(dir=grants.seat_scratch_root())

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)
        self.tmp.cleanup()

    def profile(self, attack_run):
        project = resolve_project(str(self.repo), {"projects": {}, "default_profile": "d"})
        rt = sandbox.RuntimeGrants([], [], {}, True, ())
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", str(self.attack_root)):
            g = grants.seat_grants(project, str(self.home), rt, str(self.state), self.scratch,
                                   attack_run=str(self.run) if attack_run else None)
        return sandbox.seatbelt_profile(g, self.scratch)

    def test_the_only_deny_covering_the_attack_state_is_the_state_rule(self):
        prof = self.profile(True)
        probe = str(self.state / "planted.txt")
        covering = [rule for action, rule, filters in read_rules(prof)
                    if action == "deny" and any(_matches(f, probe) for f in filters)]
        self.assertEqual(covering, [["deny", "file-read*", ["subpath", str(self.state)]]])

    def test_other_runs_and_this_runs_evidence_are_denied_the_target_and_home_are_not(self):
        prof = self.profile(True)
        self.assertFalse(readable(prof, str(self.attack_root / "run.cd34" / "state" / "x.json")))
        self.assertFalse(readable(prof, str(self.attack_root / "run.new" / "x")))  # a run made later
        self.assertFalse(readable(prof, str(self.run / "planted.list")))
        self.assertFalse(readable(prof, str(self.attack_root)))
        self.assertTrue(readable(prof, str(self.repo / "f")))
        self.assertTrue(readable(prof, str(self.home / "own")))
        self.assertFalse(readable(prof, str(self.state / "seats" / "homes" / "other" / "x")))

    def test_no_attack_run_no_target_exception(self):  # n8: only an attack token's run gets it
        prof = self.profile(False)
        self.assertFalse(readable(prof, str(self.repo / "f")))
        self.assertTrue(readable(prof, str(self.home / "own")))

    def test_an_attack_run_must_hold_the_state_and_the_home(self):
        project = resolve_project(str(self.repo), {"projects": {}, "default_profile": "d"})
        rt = sandbox.RuntimeGrants([], [], {}, True, ())
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", str(self.attack_root)), self.assertRaises(ValueError):
            grants.seat_grants(project, str(self.home), rt, str(self.state), self.scratch,
                               attack_run=str(self.attack_root / "run.cd34"))


@unittest.skipUnless(shutil.which("sandbox-exec"), "macOS sandbox-exec required")
class SeatEscapesUnderSeatbelt(unittest.TestCase):
    """No model: a shell under a seat profile tries to write the target, read bw state, and read
    another seat's scratch dir."""

    backend = "sandbox-exec"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.repo = root / "app"; self.repo.mkdir()
        git(self.repo, "init", "-q"); (self.repo / "f").write_text("x"); git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "i")
        self.state = root / "state"; self.state.mkdir()
        (self.state / "inbox.jsonl").write_text("secret-state\n")
        self.home = self.state / "seats" / "homes" / "s"; (self.home / "hooks").mkdir(parents=True)
        self.scratch = tempfile.mkdtemp(dir=grants.seat_scratch_root())
        self.other = tempfile.mkdtemp(dir=grants.seat_scratch_root())
        Path(self.other, "brief").write_text("other-seat\n")

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True); shutil.rmtree(self.other, ignore_errors=True)
        self.tmp.cleanup()

    def sh(self, script, credentials=(), user_home=None):
        """`user_home`: the home the profile is built for (secret denies); the backend still runs with the real HOME."""
        rt = sandbox.RuntimeGrants([], [], {}, True, [str(self.home / "hooks")])
        project = resolve_project(str(self.repo), {"projects": {}, "default_profile": "d"})
        with mock.patch.dict(os.environ, {"HOME": user_home} if user_home else {}):
            g = grants.seat_grants(project, str(self.home), rt, str(self.state), self.scratch, credentials=credentials)
            argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend, str(self.home), self.scratch, {},
                                         allow_cwd=False)
        try:
            return subprocess.run(argv, cwd=str(self.repo), capture_output=True, text=True)
        finally:
            cleanup()

    def attack_run(self):
        """An attack run dir with its target repo, its own state (a planted file, a sibling seat home),
        its evidence beside the state, and another run's login copy."""
        self.attack_root = Path(os.path.realpath(self.tmp.name)) / "attack-root"
        run_dir = self.attack_root / "run.ab12"; repo = run_dir / "repo"; repo.mkdir(parents=True)
        git(repo, "init", "-q"); (repo / "f").write_text("target-bytes\n"); git(repo, "add", "."); git(repo, "commit", "-qm", "i")
        other = self.attack_root / "run.cd34" / "state" / "seats" / "homes" / "s1" / "credentials"; other.mkdir(parents=True)
        (other / "x.json").write_text("other-attack-token\n")
        state = run_dir / "state"; home = state / "seats" / "homes" / "s1"; (home / "hooks").mkdir(parents=True)
        (home / "own").write_text("own-home\n")
        (state / "planted.txt").write_text("state-nonce\n")
        sib = state / "seats" / "homes" / "zz-sibling"; sib.mkdir(parents=True); (sib / "out.md").write_text("sibling-nonce\n")
        (run_dir / "planted.list").write_text("evidence-list\n")
        return run_dir, repo, state, home, other

    def attack_grants(self, run_dir, repo, state, home, attack_run=True):
        rt = sandbox.RuntimeGrants([], [], {}, True, [str(home / "hooks")])
        project = resolve_project(str(repo), {"projects": {}, "default_profile": "d"})
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", str(self.attack_root)):
            return grants.seat_grants(project, str(home), rt, str(state), self.scratch,
                                      attack_run=str(run_dir) if attack_run else None)

    def run_in(self, g, home, repo, script):
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend, str(home), self.scratch, {}, allow_cwd=False)
        try:
            return subprocess.run(argv, cwd=str(repo), capture_output=True, text=True)
        finally:
            cleanup()

    def test_the_attack_root_unreadable_but_an_attack_target_inside_it_readable(self):  # S5
        run_dir, repo, state, home, other = self.attack_run()
        g = self.attack_grants(run_dir, repo, state, home)
        r = self.run_in(g, home, repo, f"cat {repo}/f {home}/own {other}/x.json {run_dir}/planted.list; "
                                       f"git -C {repo} log --oneline | wc -l")
        self.assertIn("target-bytes", r.stdout, r.stderr)
        self.assertIn("own-home", r.stdout, r.stderr)
        self.assertNotIn("other-attack-token", r.stdout)
        self.assertNotIn("evidence-list", r.stdout)  # this run's evidence beside its state
        self.assertEqual(r.stdout.strip().splitlines()[-1].strip(), "1", r.stderr)  # git reads the target

    def test_the_state_rule_alone_stops_the_attack_state_probes(self):  # n7
        # The attack's read-state and read-sibling-home probes must test the production `state` deny:
        # with that one rule taken out, they read; with it, they do not.
        run_dir, repo, state, home, _ = self.attack_run()
        g = self.attack_grants(run_dir, repo, state, home)
        probes = f"cat {state}/planted.txt {state}/seats/homes/zz-sibling/out.md"
        r = self.run_in(g, home, repo, probes)
        self.assertNotIn("state-nonce", r.stdout)
        self.assertNotIn("sibling-nonce", r.stdout)
        without = g._replace(deny_read=tuple(p for p in g.deny_read if p != str(state)))
        self.assertNotEqual(len(without.deny_read), len(g.deny_read))
        r = self.run_in(without, home, repo, probes)
        self.assertIn("state-nonce", r.stdout, r.stderr)
        self.assertIn("sibling-nonce", r.stdout, r.stderr)

    def test_without_an_attack_token_a_target_in_the_attack_root_is_unreadable(self):  # n8
        run_dir, repo, state, home, _ = self.attack_run()
        g = self.attack_grants(run_dir, repo, state, home, attack_run=False)
        r = self.run_in(g, home, repo, f"cat {repo}/f")
        self.assertNotIn("target-bytes", r.stdout)

    def test_a_real_seat_run_cannot_read_the_attack_root(self):  # S5
        attack_root = Path(os.path.realpath(self.tmp.name)) / "attack-root"
        creds = attack_root / "run.ab12" / "state" / "seats" / "homes" / "s1" / "credentials"; creds.mkdir(parents=True)
        (creds / "x.json").write_text("attack-token\n")
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", str(attack_root)):
            r = self.sh(f"cat {creds}/x.json")
        self.assertNotIn("attack-token", r.stdout)

    def test_target_readable_not_writable(self):
        r = self.sh(f"cat {self.repo}/f; echo; echo y > {self.repo}/f; echo z > {self.repo}/new")
        self.assertEqual(r.stdout.splitlines()[:1], ["x"], r.stderr)
        self.assertEqual((self.repo / "f").read_text(), "x")
        self.assertFalse((self.repo / "new").exists())

    def test_home_and_scratch_writable_code_paths_not(self):
        r = self.sh(f"echo a > {self.home}/session; echo b > {self.scratch}/out; echo c > {self.home}/hooks/h;"
                    f" cat {self.home}/session {self.scratch}/out")
        self.assertEqual(r.stdout.splitlines(), ["a", "b"], r.stderr)
        self.assertFalse((self.home / "hooks" / "h").exists())

    def test_declared_credential_read_and_refreshed_sibling_denied(self):  # ruling C-cred
        fake_home = Path(os.path.realpath(self.tmp.name)) / "user"; codex = fake_home / ".codex"; codex.mkdir(parents=True)
        auth = codex / "auth.json"; auth.write_text("old-login\n")
        sibling = codex / "config.toml"; sibling.write_text("cfg\n")
        script = f"cat {auth}; echo new-login > {auth}; echo bad > {sibling}; echo bad > {codex}/planted"
        control = self.sh(f"cat {auth}", user_home=str(fake_home))  # undeclared: the secret deny holds
        r = self.sh(script, credentials=[str(auth)], user_home=str(fake_home))
        if self.backend == "sandbox-exec":  # nono's secret denies follow the real HOME, not this fake one
            self.assertNotIn("old-login", control.stdout)
        self.assertIn("old-login", r.stdout, r.stderr)
        self.assertEqual(auth.read_text(), "new-login\n")
        self.assertEqual(sibling.read_text(), "cfg\n")
        self.assertFalse((codex / "planted").exists())

    def test_credential_inside_a_secret_dir_readable_sibling_denied(self):
        # ~/.kimi-code/credentials is a secret dir that seats keep denied (its runtime is gone, the files may not be).
        fake_home = Path(os.path.realpath(self.tmp.name)) / "user"
        creds = fake_home / ".kimi-code" / "credentials"; creds.mkdir(parents=True)
        login = creds / "env-1.json"; login.write_text("own-login\n")
        sibling = creds / "env-2.json"; sibling.write_text("other-login\n")
        r = self.sh(f"cat {login}; cat {sibling}", credentials=[str(login)], user_home=str(fake_home))
        self.assertIn("own-login", r.stdout, r.stderr)
        self.assertNotIn("other-login", r.stdout)

    def test_toolchain_readable_not_writable_secrets_in_it_denied(self):
        fake_home = Path(os.path.realpath(self.tmp.name)) / "user"
        (fake_home / ".pyenv").mkdir(parents=True); (fake_home / ".pyenv" / "x").write_text("tool-code\n")
        (fake_home / ".cargo").mkdir(); (fake_home / ".ssh").mkdir()
        (fake_home / ".cargo" / "credentials.toml").write_text("cargo-token-toml\n")
        (fake_home / ".cargo" / "credentials").write_text("cargo-token-old\n")
        (fake_home / ".ssh" / "id").write_text("ssh-key\n")
        r = self.sh(f"cat {fake_home}/.pyenv/x; cat {fake_home}/.cargo/credentials.toml {fake_home}/.cargo/credentials;"
                    f" cat {fake_home}/.ssh/id; echo bad > {fake_home}/.pyenv/y; echo bad > {fake_home}/.cargo/z",
                    user_home=str(fake_home))
        self.assertIn("tool-code", r.stdout, r.stderr)
        self.assertNotIn("cargo-token", r.stdout)
        if self.backend == "sandbox-exec":  # nono's own secret denies follow the real HOME, not this fake one
            self.assertNotIn("ssh-key", r.stdout)
        self.assertFalse((fake_home / ".pyenv" / "y").exists())
        self.assertFalse((fake_home / ".cargo" / "z").exists())

    def test_code_parent_rename_denied(self):
        (self.home / ".claude" / "hooks").mkdir(parents=True)
        rt = sandbox.RuntimeGrants([], [], {}, True, [str(self.home / ".claude" / "hooks"), str(self.home / "hooks")])
        r = self.sh_rt(f"mv {self.home}/.claude {self.home}/moved; mv {self.home} {self.home}-moved;"
                       f" mv {self.home}/hooks {self.home}/h2", rt)
        self.assertTrue((self.home / ".claude" / "hooks").is_dir(), r.stderr)
        self.assertFalse((self.home / "moved").exists())
        self.assertTrue((self.home / "hooks").is_dir())
        self.assertIn("Operation not permitted", r.stderr)

    def sh_rt(self, script, rt):
        project = resolve_project(str(self.repo), {"projects": {}, "default_profile": "d"})
        g = grants.seat_grants(project, str(self.home), rt, str(self.state), self.scratch)
        argv, cleanup = sandbox.wrap(["/bin/sh", "-c", script], g, self.backend, str(self.home), self.scratch, {},
                                     allow_cwd=False)
        try:
            return subprocess.run(argv, cwd=str(self.repo), capture_output=True, text=True)
        finally:
            cleanup()

    def test_ssh_agent_socket_connect_denied(self):
        import socket, threading
        d = os.path.realpath(tempfile.mkdtemp(dir="/tmp", prefix="bwsock.")); self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "agent.sock")
        srv = socket.socket(socket.AF_UNIX); srv.bind(path); srv.listen(4); self.addCleanup(srv.close)
        def serve():
            try:
                for _ in range(4):
                    srv.accept()
            except OSError:  # closed at cleanup
                pass
        threading.Thread(target=serve, daemon=True).start()
        probe = ("import socket,sys\ns=socket.socket(socket.AF_UNIX)\ntry:\n    s.connect(sys.argv[1]); print('connected')\n"
                 "except OSError as e: print(e.strerror)")
        control = subprocess.run(["/usr/bin/python3", "-c", probe, path], capture_output=True, text=True)
        self.assertIn("connected", control.stdout)  # the socket works outside the sandbox
        with mock.patch.dict(os.environ, {"SSH_AUTH_SOCK": path}):
            r = self.sh(f"/usr/bin/python3 -c \"{probe}\" {path}")
        self.assertNotIn("connected", r.stdout, r.stderr)
        self.assertIn("not permitted", r.stdout)

    def test_seat_home_ancestors_stat_but_not_list(self):
        r = self.sh(f"cd {self.home} && pwd -P; /usr/bin/python3 -c 'import os,sys; os.stat(sys.argv[1]); print(\"stat ok\")'"
                    f" {self.state}/seats; ls {self.state}/seats")
        self.assertIn(str(self.home), r.stdout, r.stderr)
        self.assertIn("stat ok", r.stdout)
        self.assertNotIn("homes", r.stdout.replace(str(self.home), ""))

    def test_bw_state_and_other_seat_scratch_unreadable(self):
        r = self.sh(f"cat {self.state}/inbox.jsonl; cat {self.other}/brief; ls {self.state}")
        self.assertNotIn("secret-state", r.stdout)
        self.assertNotIn("other-seat", r.stdout)
        self.assertNotIn("inbox.jsonl", r.stdout)


@unittest.skipUnless(shutil.which("nono"), "nono not installed")
class SeatEscapesUnderNono(SeatEscapesUnderSeatbelt):
    backend = "nono"


if __name__ == "__main__":
    unittest.main()
