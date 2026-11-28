"""The kimi seat's own login: `bw seat login`, the run-start check, and the attack's copy in and copy back.

Every hostile case is a file bw must not follow, copy, or move: a symlink to a fake user login, a
symlinked credentials dir, a FIFO, a hard link, an oversized file, a second file, a non-JSON file, a
changed key set, and a file that changed after the copy-in (compare-and-swap).
"""
import builtins, contextlib, fcntl, hashlib, io, json, os, stat, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seats import kimiconf, login, seed, verify  # noqa: E402

KIMI_SOURCE = Path(__file__).resolve().parent / "fixtures" / "kimi" / "config.toml"
KIMI_MODEL = "kimi-code/fixture-pro"
CRED_ID = "fixture-login"  # the fixture's oauth.key is "oauth/fixture-login"
CRED_NAME = CRED_ID + ".json"
CRED = {"access_token": "fixture-access-0", "refresh_token": "fixture-refresh-0", "expires_at": 100,
        "token_type": "Bearer"}
HINT = "no login: run `bw seat login kimi`"


def cred_bytes(**changes):
    return json.dumps(dict(CRED, **changes), sort_keys=True).encode("utf-8")


def make_login(state, seat="kimi", source=None, cred=None):
    """What `bw seat login` leaves: the login dir's config.toml and key record, and the credential in
    the seat home. Returns the credential path."""
    d = os.path.join(state, "seats", "logins", seat)
    os.makedirs(d, mode=0o700, exist_ok=True)
    Path(d, "config.toml").write_text(source if source is not None else KIMI_SOURCE.read_text())
    Path(d, login.KEYS).write_text(json.dumps({"id": CRED_ID, "keys": sorted(CRED)}))
    creds = os.path.join(verify.safe_home(state, seat), "credentials")
    os.makedirs(creds, mode=0o700, exist_ok=True)
    path = os.path.join(creds, CRED_NAME)
    Path(path).write_bytes(cred if cred is not None else cred_bytes())
    os.chmod(path, 0o600)
    return path


def forbid_opens(case, prefix):
    """Patch os.open and open for the test: any path under `prefix` raises and is recorded."""
    opened = []
    real_os_open, real_open = os.open, builtins.open

    def guard(path):
        p = os.fspath(path) if isinstance(path, (str, bytes, os.PathLike)) else ""
        p = p.decode() if isinstance(p, bytes) else p
        if p.startswith(prefix) or p.startswith(os.path.realpath(prefix)):
            opened.append(p)
            raise AssertionError(f"opened the user's kimi home: {p}")

    def os_open(path, *a, **kw):
        guard(path)
        return real_os_open(path, *a, **kw)

    def b_open(path, *a, **kw):
        guard(path)
        return real_open(path, *a, **kw)
    for target, new in (("os.open", os_open), ("builtins.open", b_open), ("io.open", b_open)):
        p = mock.patch(target, new)
        p.start()
        case.addCleanup(p.stop)
    return opened


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.state = os.path.join(self.root, "state")
        # A fake user login: bw must never read, follow, or write it.
        self.user = os.path.join(self.root, "user", ".kimi-code")
        os.makedirs(os.path.join(self.user, "credentials"))
        self.user_cred = os.path.join(self.user, "credentials", CRED_NAME)
        Path(self.user_cred).write_bytes(cred_bytes(access_token="USER-OWN-TOKEN"))
        env = mock.patch.dict(os.environ, {"HOME": os.path.dirname(self.user), "KIMI_CODE_HOME": self.user})
        env.start()
        self.addCleanup(env.stop)

    def user_untouched(self):
        self.assertEqual(Path(self.user_cred).read_bytes(), cred_bytes(access_token="USER-OWN-TOKEN"))
        self.assertEqual(os.listdir(os.path.join(self.user, "credentials")), [CRED_NAME])


class LoginDir(Base):
    def test_path(self):
        self.assertEqual(login.login_dir(self.state, "kimi"), os.path.join(self.state, "seats", "logins", "kimi"))

    def test_hint_names_the_seat(self):
        self.assertEqual(login.hint("kimi"), HINT)
        self.assertEqual(login.hint("kimi-2"), "no login: run `bw seat login kimi-2`")

    def test_read_config_missing_is_no_seat_login(self):
        with self.assertRaises(kimiconf.KimiConfigError) as c:
            login.read_config(self.state, "kimi")
        self.assertEqual(str(c.exception), login.NO_SEAT_LOGIN)
        os.makedirs(login.login_dir(self.state, "kimi"))
        with self.assertRaises(kimiconf.KimiConfigError) as c:
            login.read_config(self.state, "kimi")
        self.assertEqual(str(c.exception), login.NO_SEAT_LOGIN)

    def test_read_config_through_a_linked_login_dir_refused(self):
        os.makedirs(os.path.join(self.state, "seats", "logins"))
        os.symlink(self.user, login.login_dir(self.state, "kimi"))
        Path(self.user, "config.toml").write_text(KIMI_SOURCE.read_text())
        with self.assertRaises(kimiconf.KimiConfigError) as c:
            login.read_config(self.state, "kimi")
        self.assertNotEqual(str(c.exception), "")

    def test_read_config_reads_the_login_dir(self):
        make_login(self.state)
        self.assertEqual(login.read_config(self.state, "kimi"), KIMI_SOURCE.read_text())


class Missing(Base):
    def test_no_login_dir(self):
        self.assertEqual(login.missing(self.state, "kimi", KIMI_MODEL), HINT)

    def test_no_credential(self):
        os.unlink(make_login(self.state))
        self.assertEqual(login.missing(self.state, "kimi", KIMI_MODEL), HINT)

    def test_old_link_to_the_user_login_is_no_login(self):  # migration: bw's old link
        path = make_login(self.state)
        os.unlink(path)
        os.symlink(self.user_cred, path)
        self.assertEqual(login.missing(self.state, "kimi", KIMI_MODEL), HINT)

    def test_linked_credentials_dir_is_no_login(self):
        path = make_login(self.state)
        creds = os.path.dirname(path)
        os.unlink(path); os.rmdir(creds)
        os.symlink(os.path.join(self.user, "credentials"), creds)
        self.assertEqual(login.missing(self.state, "kimi", KIMI_MODEL), HINT)

    def test_regular_credential_is_a_login(self):
        make_login(self.state)
        self.assertIsNone(login.missing(self.state, "kimi", KIMI_MODEL))

    def test_config_error_left_to_the_seed(self):
        make_login(self.state, source=KIMI_SOURCE.read_text().replace('storage = "file"', 'storage = "keyring"', 1))
        self.assertIsNone(login.missing(self.state, "kimi", KIMI_MODEL))


class CheckRun(Base):
    """S8: before each run, credentials/ is a real dir holding exactly the one named regular file."""

    def setUp(self):
        super().setUp()
        self.cred = make_login(self.state)
        self.home = verify.safe_home(self.state, "kimi")
        self.creds = os.path.dirname(self.cred)

    def check(self):
        login.check_run(self.home, CRED_ID)

    def test_regular_file_passes(self):
        self.check()
        self.assertEqual(os.listdir(self.creds), [CRED_NAME])

    def test_refreshed_file_is_not_tampered(self):  # kimi writes a new file and renames it over the old
        before = os.lstat(self.cred).st_ino
        tmp = os.path.join(self.creds, ".refresh.tmp")
        Path(tmp).write_bytes(cred_bytes(access_token="fixture-access-1"))
        os.rename(tmp, self.cred)
        self.assertNotEqual(os.lstat(self.cred).st_ino, before)
        self.check()
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes(access_token="fixture-access-1"))

    def test_extra_regular_files_are_kept(self):
        # Two kimi runs at once: one run's check must not delete the other's token-refresh temp file.
        # Kimi reads only the named file, so an extra regular file is ignored, never removed (S8 runs
        # under the shared login lock).
        Path(self.creds, ".refresh.tmp").write_text("{}")
        Path(self.creds, "second.json").write_text("{}")
        self.check()
        self.assertEqual(sorted(os.listdir(self.creds)), sorted([CRED_NAME, ".refresh.tmp", "second.json"]))

    def test_extra_link_fifo_or_dir_is_tampered_and_kept(self):
        for make in (lambda p: os.symlink(self.user_cred, p), os.mkfifo, os.mkdir):
            extra = os.path.join(self.creds, "extra")
            make(extra)
            with self.assertRaises(verify.Tampered):
                self.check()
            self.assertTrue(os.path.lexists(extra))  # nothing is removed under the shared lock
            (os.rmdir if os.path.isdir(extra) and not os.path.islink(extra) else os.unlink)(extra)
        self.user_untouched()

    def test_missing_file_is_no_login(self):
        os.unlink(self.cred)
        with self.assertRaises(login.NoLogin):
            self.check()

    def test_missing_dir_is_no_login(self):
        os.unlink(self.cred); os.rmdir(self.creds)
        with self.assertRaises(login.NoLogin):
            self.check()

    def test_linked_credentials_dir_is_tampered(self):
        os.unlink(self.cred); os.rmdir(self.creds)
        os.symlink(os.path.join(self.user, "credentials"), self.creds)
        with self.assertRaises(verify.Tampered):
            self.check()
        self.user_untouched()

    def test_link_fifo_and_hard_link_at_the_name_are_tampered(self):
        os.unlink(self.cred)
        os.symlink(self.user_cred, self.cred)
        with self.assertRaises(verify.Tampered):
            self.check()
        self.user_untouched()
        os.unlink(self.cred)
        os.mkfifo(self.cred)
        with self.assertRaises(verify.Tampered):
            self.check()
        os.unlink(self.cred)
        Path(self.cred).write_bytes(cred_bytes())
        os.link(self.cred, os.path.join(self.home, "kept"))
        with self.assertRaises(verify.Tampered):
            self.check()


class FakeKimiLogin:
    """Stands in for the interactive `kimi login`: it writes what kimi 2.3.2 writes into KIMI_CODE_HOME."""

    def __init__(self, rc=0, source=None, cred=None, hostile=None):
        self.rc, self.source, self.cred, self.hostile = rc, source, cred, hostile
        self.argv = self.env = self.cwd = None

    def __call__(self, argv, env, cwd):
        self.argv, self.env, self.cwd = argv, env, cwd
        home = env["KIMI_CODE_HOME"]
        Path(home, "config.toml").write_text(self.source if self.source is not None else KIMI_SOURCE.read_text())
        creds = os.path.join(home, "credentials")
        if self.hostile:
            self.hostile(home, creds)
        else:
            os.makedirs(creds, exist_ok=True)
            Path(creds, CRED_NAME).write_bytes(self.cred if self.cred is not None else cred_bytes())
        return self.rc


class Login(Base):
    """S7: `bw seat login kimi` runs kimi's own login in bw's login dir, then moves the one file."""

    def setUp(self):
        super().setUp()
        self.config = {"seats": {"kimi": {"runtime": "kimi", "model": KIMI_MODEL}}}
        self.dir = login.login_dir(self.state, "kimi")
        self.home_creds = os.path.join(self.state, "seats", "homes", "kimi", "credentials")

    def login(self, fake=None, region=None):
        fake = fake or FakeKimiLogin()
        out = io.StringIO()
        code = login.login(self.config, self.state, "kimi", region=region, run_login=fake, out=out)
        return code, out.getvalue(), fake

    def test_runs_kimi_login_in_the_login_dir(self):
        code, out, fake = self.login()
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.argv, ["kimi", "login"])
        self.assertEqual((fake.env["KIMI_CODE_HOME"], fake.env["HOME"], fake.cwd), (self.dir, self.dir, self.dir))
        self.assertNotEqual(fake.env["KIMI_CODE_HOME"], self.user)  # the user's own KIMI_CODE_HOME is overridden
        self.assertIn("PATH", fake.env)
        self.assertEqual(stat.S_IMODE(os.lstat(self.dir).st_mode), 0o700)

    def test_region_passed_through(self):
        _, _, fake = self.login(region="mainland-cn")
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "mainland-cn"])

    def test_moves_the_credential_and_keeps_the_config(self):
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        moved = os.path.join(self.home_creds, CRED_NAME)
        self.assertEqual(Path(moved).read_bytes(), cred_bytes())
        st = os.lstat(moved)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_nlink), (0o600, 1))
        self.assertEqual(stat.S_IMODE(os.lstat(self.home_creds).st_mode), 0o700)
        self.assertFalse(os.path.lexists(os.path.join(self.dir, "credentials", CRED_NAME)))
        self.assertEqual(Path(self.dir, "config.toml").read_text(), KIMI_SOURCE.read_text())
        self.assertEqual(stat.S_IMODE(os.lstat(os.path.join(self.dir, "config.toml")).st_mode), 0o600)
        self.assertEqual(json.loads(Path(self.dir, login.KEYS).read_text()), {"id": CRED_ID, "keys": sorted(CRED)})
        self.assertIsNone(login.missing(self.state, "kimi", KIMI_MODEL))
        self.user_untouched()

    def test_prints_what_it_runs_where_it_keeps_it_and_how_to_revoke(self):
        _, out, _ = self.login()
        self.assertIn("kimi login", out)
        self.assertIn(self.dir, out)
        self.assertIn(self.home_creds, out)
        self.assertIn("separate", out)
        self.assertIn("revoke", out.lower())
        self.assertNotIn("fixture-access", out)
        for line in out.splitlines():
            self.assertLessEqual(len(line), 160, line)

    def test_failed_kimi_login_changes_nothing(self):
        code, out, _ = self.login(FakeKimiLogin(rc=3))
        self.assertEqual(code, 3)
        self.assertFalse(os.path.lexists(self.home_creds))

    def test_keychain_login_refused(self):
        src = KIMI_SOURCE.read_text().replace('storage = "file"', 'storage = "keyring"', 1)
        code, out, _ = self.login(FakeKimiLogin(source=src))
        self.assertEqual(code, 1)
        self.assertIn("file", out)
        self.assertFalse(os.path.lexists(os.path.join(self.home_creds, CRED_NAME)))

    def test_missing_credential_refused(self):
        code, out, _ = self.login(FakeKimiLogin(hostile=lambda home, creds: None))
        self.assertEqual(code, 1)
        self.assertFalse(os.path.lexists(os.path.join(self.home_creds, CRED_NAME)))

    def hostile(self, plant):
        code, out, _ = self.login(FakeKimiLogin(hostile=plant))
        self.assertEqual(code, 1, out)
        self.assertFalse(os.path.lexists(os.path.join(self.home_creds, CRED_NAME)))
        self.assertNotIn("fixture-access", out)
        self.assertNotIn("USER-OWN-TOKEN", out)
        self.user_untouched()
        return out

    def test_symlink_to_the_user_login_refused(self):
        def plant(home, creds):
            os.makedirs(creds)
            os.symlink(self.user_cred, os.path.join(creds, CRED_NAME))
        self.hostile(plant)

    def test_symlinked_credentials_dir_refused(self):
        self.hostile(lambda home, creds: os.symlink(os.path.join(self.user, "credentials"), creds))

    def test_fifo_refused(self):
        def plant(home, creds):
            os.makedirs(creds)
            os.mkfifo(os.path.join(creds, CRED_NAME))
        self.hostile(plant)

    def test_hard_link_refused(self):
        def plant(home, creds):
            os.makedirs(creds)
            Path(creds, CRED_NAME).write_bytes(cred_bytes())
            os.link(os.path.join(creds, CRED_NAME), os.path.join(home, "kept"))
        self.hostile(plant)

    def test_oversized_refused(self):
        def plant(home, creds):
            os.makedirs(creds)
            Path(creds, CRED_NAME).write_bytes(cred_bytes(pad="x" * login.CRED_MAX))
        self.hostile(plant)

    def test_non_json_refused(self):
        def plant(home, creds):
            os.makedirs(creds)
            Path(creds, CRED_NAME).write_bytes(b"not json fixture-access")
        self.hostile(plant)

    def test_second_file_is_not_moved(self):
        def plant(home, creds):
            os.makedirs(creds)
            Path(creds, CRED_NAME).write_bytes(cred_bytes())
            Path(creds, "other.json").write_bytes(cred_bytes(access_token="other"))
        code, out, _ = self.login(FakeKimiLogin(hostile=plant))
        self.assertEqual(code, 0, out)
        self.assertEqual(os.listdir(self.home_creds), [CRED_NAME])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "credentials", "other.json")))

    def test_migration_removes_the_old_link_to_the_user_login(self):
        os.makedirs(self.home_creds)
        os.symlink(self.user_cred, os.path.join(self.home_creds, CRED_NAME))
        Path(self.home_creds, "stale.json").write_text("{}")
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        self.assertEqual(os.listdir(self.home_creds), [CRED_NAME])
        self.assertFalse(os.path.islink(os.path.join(self.home_creds, CRED_NAME)))
        self.assertEqual(Path(self.home_creds, CRED_NAME).read_bytes(), cred_bytes())
        self.user_untouched()

    def test_migration_removes_a_linked_credentials_dir(self):
        os.makedirs(os.path.dirname(self.home_creds))
        os.symlink(os.path.join(self.user, "credentials"), self.home_creds)
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.islink(self.home_creds))
        self.assertEqual(os.listdir(self.home_creds), [CRED_NAME])
        self.user_untouched()

    def test_moves_under_the_exclusive_login_lock(self):
        seen = []
        real = login.lock

        @contextlib.contextmanager
        def spy(state, seat, exclusive, wait=True):
            seen.append((seat, exclusive, wait))
            with real(state, seat, exclusive, wait) as held:
                yield held
        with mock.patch.object(login, "lock", spy):
            code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [("kimi", True, True)])

    def test_missing_kimi_binary(self):
        def gone(argv, env, cwd):
            raise FileNotFoundError(2, "No such file or directory")
        out = io.StringIO()
        code = login.login(self.config, self.state, "kimi", run_login=gone, out=out)
        self.assertEqual(code, 127)
        self.assertIn("kimi", out.getvalue())


class Lock(Base):
    def test_lock_file_under_bw_state_not_the_seat_home(self):
        with login.lock(self.state, "kimi", exclusive=False) as held:
            self.assertTrue(held)
        path = os.path.join(self.state, "seats", "login-locks", "kimi.lock")
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(path.startswith(os.path.join(self.state, "seats", "homes")))

    def test_shared_without_wait_fails_while_exclusive_is_held(self):
        with login.lock(self.state, "kimi", exclusive=True) as held:
            self.assertTrue(held)
            with login.lock(self.state, "kimi", exclusive=False, wait=False) as other:
                self.assertFalse(other)
        with login.lock(self.state, "kimi", exclusive=False, wait=False) as other:
            self.assertTrue(other)

    def test_two_shared_holders(self):
        with login.lock(self.state, "kimi", exclusive=False, wait=False) as a:
            with login.lock(self.state, "kimi", exclusive=False, wait=False) as b:
                self.assertTrue(a and b)


class Copy(Base):
    """The attack home gets a copy of the seat login; a changed copy goes back through write_seeds."""

    def setUp(self):
        super().setUp()
        self.cred = make_login(self.state)
        self.attack = os.path.join(self.root, "attack", "state")
        verify.safe_home(self.attack, "kimi")
        self.seed_text = kimiconf.seat_config(KIMI_SOURCE.read_text(), KIMI_MODEL)
        self.acred = os.path.join(self.attack, "seats", "homes", "kimi", "credentials", CRED_NAME)

    def copy_in(self):
        return login.copy_in(self.state, self.attack, "kimi", KIMI_MODEL, self.seed_text)

    def copy_back(self, record):
        return login.copy_back(self.state, self.attack, "kimi", record)

    def test_copy_in(self):
        record = self.copy_in()
        self.assertEqual(Path(self.acred).read_bytes(), cred_bytes())
        st = os.lstat(self.acred)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_nlink), (0o600, 1))
        self.assertNotEqual(st.st_ino, os.lstat(self.cred).st_ino)
        alogin = os.path.join(self.attack, "seats", "logins", "kimi", "config.toml")
        self.assertEqual(Path(alogin).read_text(), self.seed_text)  # the snapshot, not a second read
        self.assertEqual(kimiconf.seat_config(Path(alogin).read_text(), KIMI_MODEL), self.seed_text)
        self.assertEqual(record["name"], CRED_NAME)
        self.assertEqual(record["sha"], hashlib.sha256(cred_bytes()).hexdigest())
        self.assertIsNone(login.missing(self.attack, "kimi", KIMI_MODEL))  # the attack's runs find it

    def test_copy_in_only_the_named_file(self):
        Path(os.path.dirname(self.cred), "second.json").write_text("{}")
        self.copy_in()
        self.assertEqual(os.listdir(os.path.dirname(self.acred)), [CRED_NAME])

    def test_copy_in_removes_leftovers_without_following(self):
        # The copy-in holds the login lock exclusive (verify_seat): no run is using the dir, so the
        # leftovers a crashed refresh left go here, links unlinked, never followed.
        creds = os.path.dirname(self.cred)
        Path(creds, ".refresh.tmp").write_text("{}")
        os.mkdir(os.path.join(creds, "sub")); Path(creds, "sub", "x").write_text("x")
        os.symlink(self.user_cred, os.path.join(creds, "user.json"))
        os.symlink(os.path.join(self.user, "credentials"), os.path.join(creds, "userdir"))
        self.copy_in()
        self.assertEqual(os.listdir(creds), [CRED_NAME])
        self.user_untouched()

    def copy_in_refused(self):
        with self.assertRaises((verify.Tampered, login.NoLogin, seed.Unsafe)):
            self.copy_in()
        self.assertFalse(os.path.lexists(self.acred))
        self.user_untouched()

    def test_copy_in_link_refused(self):
        os.unlink(self.cred); os.symlink(self.user_cred, self.cred)
        self.copy_in_refused()

    def test_copy_in_linked_dir_refused(self):
        creds = os.path.dirname(self.cred)
        os.unlink(self.cred); os.rmdir(creds); os.symlink(os.path.join(self.user, "credentials"), creds)
        self.copy_in_refused()

    def test_copy_in_fifo_hardlink_oversized_refused(self):
        os.unlink(self.cred); os.mkfifo(self.cred)
        self.copy_in_refused()
        os.unlink(self.cred); Path(self.cred).write_bytes(cred_bytes())
        os.link(self.cred, os.path.join(self.root, "kept"))
        self.copy_in_refused()
        os.unlink(os.path.join(self.root, "kept"))
        Path(self.cred).write_bytes(cred_bytes(pad="x" * login.CRED_MAX))
        self.copy_in_refused()

    def test_copy_in_missing_is_no_login(self):
        os.unlink(self.cred)
        with self.assertRaises(login.NoLogin):
            self.copy_in()

    def test_unchanged_copy_is_not_written_back(self):
        record = self.copy_in()
        before = os.lstat(self.cred).st_ino
        self.assertIsNone(self.copy_back(record))
        self.assertEqual(os.lstat(self.cred).st_ino, before)

    def refresh(self, data):
        """The attack's kimi refreshes its copy: a new file renamed over the name."""
        tmp = self.acred + ".tmp"
        Path(tmp).write_bytes(data)
        os.rename(tmp, self.acred)

    def test_changed_copy_written_back(self):
        record = self.copy_in()
        new = cred_bytes(access_token="fixture-access-1", refresh_token="fixture-refresh-1")
        self.refresh(new)
        before = os.lstat(self.cred).st_ino
        with mock.patch.object(seed, "write_seeds", wraps=seed.write_seeds) as ws:
            note = self.copy_back(record)
        self.assertIn("copied", note)
        self.assertNotIn("fixture-access", note)
        self.assertEqual(Path(self.cred).read_bytes(), new)
        st = os.lstat(self.cred)
        self.assertNotEqual(st.st_ino, before)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_nlink), (0o600, 1))
        ws.assert_called_once()
        self.assertEqual(ws.call_args.args[3], {CRED_NAME: new})
        self.assertEqual(os.listdir(os.path.dirname(self.cred)), [CRED_NAME])

    def not_copied_back(self, record, why=None):
        note = self.copy_back(record)
        self.assertIsNotNone(note)
        for token in ("fixture-access", "fixture-refresh", "fixture-x", "USER-OWN-TOKEN", "xxxx"):
            self.assertNotIn(token, note)
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes())
        self.assertEqual(os.listdir(os.path.dirname(self.cred)), [CRED_NAME])
        self.user_untouched()
        if why:
            self.assertIn(why, note)
        return note

    def test_link_not_copied_back(self):
        record = self.copy_in()
        os.unlink(self.acred); os.symlink(self.user_cred, self.acred)
        self.not_copied_back(record)

    def test_linked_dir_not_copied_back(self):
        record = self.copy_in()
        d = os.path.dirname(self.acred)
        os.unlink(self.acred); os.rmdir(d); os.symlink(os.path.join(self.user, "credentials"), d)
        self.not_copied_back(record)

    def test_fifo_not_copied_back(self):
        record = self.copy_in()
        os.unlink(self.acred); os.mkfifo(self.acred)
        self.not_copied_back(record)

    def test_hard_link_not_copied_back(self):
        record = self.copy_in()
        self.refresh(cred_bytes(access_token="fixture-access-1"))
        os.link(self.acred, os.path.join(self.root, "kept"))
        self.not_copied_back(record)

    def test_oversized_not_copied_back(self):
        record = self.copy_in()
        self.refresh(cred_bytes(pad="x" * login.CRED_MAX))
        self.not_copied_back(record)

    def test_non_json_not_copied_back(self):
        record = self.copy_in()
        self.refresh(b"fixture-access not json")
        self.not_copied_back(record)
        self.refresh(b"\xff\xfe")
        self.not_copied_back(record)
        self.refresh(b"[1, 2]")
        self.not_copied_back(record)

    def test_changed_key_set_not_copied_back(self):
        record = self.copy_in()
        self.refresh(cred_bytes(extra="fixture-x"))
        self.not_copied_back(record)
        data = dict(CRED); del data["refresh_token"]
        self.refresh(json.dumps(data).encode())
        self.not_copied_back(record)

    def test_non_scalar_value_not_copied_back(self):
        record = self.copy_in()
        self.refresh(cred_bytes(access_token={"nested": "fixture"}))
        self.not_copied_back(record)

    def test_second_file_never_copied_back(self):
        record = self.copy_in()
        Path(os.path.dirname(self.acred), "second.json").write_bytes(cred_bytes())
        self.assertIsNone(self.copy_back(record))
        self.assertEqual(os.listdir(os.path.dirname(self.cred)), [CRED_NAME])

    def test_cas_mismatch_drops_the_copy(self):
        record = self.copy_in()
        self.refresh(cred_bytes(access_token="fixture-access-1"))
        tmp = self.cred + ".tmp"  # the seat's own file changed after the copy-in
        Path(tmp).write_bytes(cred_bytes(access_token="fixture-access-seat"))
        os.rename(tmp, self.cred)
        note = self.copy_back(record)
        self.assertIn("changed", note)
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes(access_token="fixture-access-seat"))

    def test_same_inode_new_bytes_is_a_cas_mismatch(self):
        record = self.copy_in()
        self.refresh(cred_bytes(access_token="fixture-access-1"))
        Path(self.cred).write_bytes(cred_bytes(access_token="fixture-access-seat"))  # in place
        self.assertIn("changed", self.copy_back(record))
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes(access_token="fixture-access-seat"))

    def test_key_record_id_mismatch_not_copied_back(self):
        record = self.copy_in()
        Path(login.login_dir(self.state, "kimi"), login.KEYS).write_text(json.dumps({"id": "other", "keys": sorted(CRED)}))
        self.refresh(cred_bytes(access_token="fixture-access-1"))
        self.not_copied_back(record)

    def test_copy_back_never_raises(self):
        record = self.copy_in()
        self.refresh(cred_bytes(access_token="fixture-access-1"))
        with mock.patch.object(seed, "write_seeds", side_effect=OSError(28, "No space left on device")):
            note = self.copy_back(record)
        self.assertIn("No space left on device", note)
        with mock.patch.object(seed, "read_regular", side_effect=RuntimeError("boom")):
            self.assertIsNotNone(self.copy_back(record))

    def test_remove_credentials_does_not_follow(self):
        self.copy_in()
        d = os.path.dirname(self.acred)
        os.symlink(self.user_cred, os.path.join(d, "user.json"))
        login.remove_credentials(self.attack, "kimi")
        self.assertFalse(os.path.lexists(d))
        self.user_untouched()
        login.remove_credentials(self.attack, "kimi")  # absent: nothing to do, no error


class NeverReadsTheUserKimiHome(Base):
    """S9: no seat code path opens a file under the user's kimi home. The one allowed exception is the
    attack's `--lead-home` probe (seats.verify.lead_homes), which only tests that the dir exists."""

    def setUp(self):
        super().setUp()
        Path(self.user, "config.toml").write_text(KIMI_SOURCE.read_text())
        make_login(self.state)
        self.opened = forbid_opens(self, self.user)
        from lead.paths import load_config
        self.config = load_config(str(Path(__file__).resolve().parent.parent / "balancewheel.example.json"))
        self.config["seats"]["kimi"].update(enabled=True, model=KIMI_MODEL)

    def test_seat_key(self):
        from lead.proc import Result
        k = verify.seat_key(self.config, self.state, "kimi", run=lambda argv, t, **kw: Result(0, "kimi 9\n", "", False))
        self.assertIsInstance(k["seed"], dict)
        self.assertEqual(self.opened, [])

    def test_seed_texts_and_login_missing(self):
        from seats import adapters
        self.assertIsNone(verify.seed_texts(self.config, "kimi", self.state)[1])
        self.assertIsNone(adapters.login_missing(self.config, self.state, "kimi", os.environ))
        self.assertEqual(adapters.KIMI.credentials(), [])
        self.assertEqual(self.opened, [])

    def test_attack_setup(self):
        attack = os.path.join(self.root, "attack", "state")
        from lead.proc import Result
        seed_snapshot = verify.seed_texts(self.config, "kimi", self.state)
        hooks = verify.seat_key(self.config, self.state, "kimi", run=lambda argv, t, **kw: Result(0, "kimi 9\n", "", False),
                                seed=seed_snapshot)["hook_files"]
        verify._seed_attack_home(self.config, self.state, attack, "kimi", "kimi", seed_snapshot, hooks)
        self.assertEqual(self.opened, [])

    def test_bw_seat_login(self):
        code = login.login(self.config, self.state, "kimi", run_login=FakeKimiLogin(), out=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(self.opened, [])

    def test_the_guard_catches_a_read(self):  # the guard is live: a direct read is caught
        with self.assertRaises(AssertionError):
            open(os.path.join(self.user, "config.toml"))


if __name__ == "__main__":
    unittest.main()
