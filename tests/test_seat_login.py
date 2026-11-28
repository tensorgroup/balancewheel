"""The kimi seat's own login: `bw seat login`, the run-start check, and the attack's copy in and copy back.

Every hostile case is a file bw must not follow, copy, or move: a symlink to a fake user login, a
symlinked credentials dir, a FIFO, a hard link, an oversized file, a second file, a non-JSON file, a
changed key set, and a file that changed after the copy-in (compare-and-swap).
"""
import base64, builtins, contextlib, fcntl, hashlib, io, json, os, stat, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seats import kimiconf, login, seed, verify  # noqa: E402

KIMI_SOURCE = Path(__file__).resolve().parent / "fixtures" / "kimi" / "config.toml"
KIMI_MODEL = "kimi-code/fixture-pro"
CRED_ID = "fixture-login"  # the fixture's oauth.key is "oauth/fixture-login"
CRED_NAME = CRED_ID + ".json"
HINT = "no login: run `bw seat login kimi`"
# The account a synthetic login belongs to: the four claims bw binds the seat login to (M1). Every
# value is invented; the tokens are synthetic JWTs (base64url header and payload, a dummy signature).
ACCOUNT = {"iss": "https://auth.example.invalid", "sub": "fixture-sub-1", "user_id": "fixture-user-1",
           "client_id": "fixture-client-1"}


def b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def jwt(claims, sig):
    return f"{b64({'alg': 'RS256', 'typ': 'JWT'})}.{b64(claims)}.{sig}"


def tokens(gen="0", account=None):
    """A synthetic access and refresh token pair. `gen` changes jti, iat, and exp (a refresh); the
    signatures hold `fixture-access-<gen>` and `fixture-refresh-<gen>`, so a test can check no token
    bytes reach a message."""
    claims = dict(ACCOUNT, **(account or {}), device_id="fixture-device", region="global",
                  jti=f"fixture-jti-{gen}", iat=1000 + len(gen), exp=5000 + len(gen))
    return {"access_token": jwt(claims, f"fixture-access-{gen}"), "refresh_token": jwt(claims, f"fixture-refresh-{gen}")}


def cred_bytes(gen="0", account=None, **changes):
    obj = dict(tokens(gen, account), expires_at=100, expires_in=3600, scope="fixture-scope", token_type="Bearer")
    return json.dumps(dict(obj, **changes), sort_keys=True).encode("utf-8")


CRED = json.loads(cred_bytes())


def make_login(state, seat="kimi", source=None, cred=None):
    """What `bw seat login` leaves: the login dir's config.toml and key record, and the credential in
    the seat home. Returns the credential path."""
    d = os.path.join(state, "seats", "logins", seat)
    os.makedirs(d, mode=0o700, exist_ok=True)
    Path(d, "config.toml").write_text(source if source is not None else KIMI_SOURCE.read_text())
    Path(d, login.KEYS).write_text(json.dumps({"id": CRED_ID, "keys": sorted(CRED)}))
    Path(d, login.ACCOUNT).write_text(json.dumps(ACCOUNT))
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


class MissingTampered(Base):
    """n14: `missing` needs the account record and names tampering as tampering, not as `no login`."""

    def test_no_account_record_is_no_login(self):
        make_login(self.state)
        os.unlink(os.path.join(login.login_dir(self.state, "kimi"), login.ACCOUNT))
        self.assertEqual(login.missing(self.state, "kimi", KIMI_MODEL), HINT)

    def assertTampered(self, why):
        self.assertIsNotNone(why)
        self.assertTrue(why.startswith(login.TAMPERED + ": "), why)
        self.assertNotIn("fixture-access", why)

    def test_a_fifo_dir_hard_link_or_other_account_at_the_name_is_tampered(self):
        for plant in ("fifo", "dir", "hardlink", "account", "not json"):
            with self.subTest(plant):
                state = os.path.join(self.root, "state-" + plant.replace(" ", "-"))  # one state per plant
                path = make_login(state)
                os.unlink(path)
                if plant == "fifo":
                    os.mkfifo(path)
                elif plant == "dir":
                    os.mkdir(path)
                elif plant == "hardlink":
                    Path(path).write_bytes(cred_bytes())
                    os.link(path, path + ".kept")
                elif plant == "account":
                    Path(path).write_bytes(cred_bytes("2", {"sub": "fixture-sub-2"}))
                else:
                    Path(path).write_bytes(b"fixture-access not json")
                self.assertTampered(login.missing(state, "kimi", KIMI_MODEL))

    def test_credentials_not_a_dir_is_tampered(self):
        path = make_login(self.state)
        creds = os.path.dirname(path)
        os.unlink(path); os.rmdir(creds)
        Path(creds).write_text("x")
        self.assertTampered(login.missing(self.state, "kimi", KIMI_MODEL))

    def test_a_linked_account_record_is_tampered(self):
        make_login(self.state)
        rec = os.path.join(login.login_dir(self.state, "kimi"), login.ACCOUNT)
        os.unlink(rec)
        os.symlink(self.user_cred, rec)
        self.assertTampered(login.missing(self.state, "kimi", KIMI_MODEL))


class CheckRun(Base):
    """S8: before each run, credentials/ is a real dir holding exactly the one named regular file."""

    def setUp(self):
        super().setUp()
        self.cred = make_login(self.state)
        self.home = verify.safe_home(self.state, "kimi")
        self.creds = os.path.dirname(self.cred)

    def check(self):
        login.check_run(self.state, "kimi", self.home, CRED_ID)

    # ---- M1: the login is bound to one account ----

    def assert_tampered_quietly(self, data):
        Path(self.cred).write_bytes(data)
        with self.assertRaises(verify.Tampered) as c:
            self.check()
        for secret in ("fixture-access", "fixture-refresh", "fixture-sub", "fixture-user", "fixture-client",
                       "example.invalid", "fixture-other"):
            self.assertNotIn(secret, str(c.exception))

    def test_a_token_for_another_account_is_tampered(self):
        for claim in ACCOUNT:
            with self.subTest(claim=claim):
                self.assert_tampered_quietly(cred_bytes("1", account={claim: "fixture-other"}))

    def test_a_refresh_token_for_another_account_is_tampered(self):
        other = tokens("1", {"sub": "fixture-other"})["refresh_token"]
        self.assert_tampered_quietly(cred_bytes("1", refresh_token=other))

    def test_a_token_without_an_account_claim_is_tampered(self):
        claims = dict(ACCOUNT); del claims["user_id"]
        self.assert_tampered_quietly(cred_bytes("1", access_token=jwt(claims, "fixture-access-1")))

    def test_a_token_that_is_not_a_jwt_is_tampered(self):
        payload_list = f"{b64({'alg': 'none'})}.{b64(['x'])}.sig"
        for bad in ("fixture-access-opaque", "a.b", "a.b.c.d", "a.!!!.c", f"a.{b64('text')}.c", payload_list,
                    "a." + base64.urlsafe_b64encode(b"\xff\xfe").decode() + ".c", 7, None):
            with self.subTest(bad=bad):
                self.assert_tampered_quietly(cred_bytes("1", access_token=bad))

    def test_a_named_file_that_is_not_json_or_too_big_is_tampered(self):
        self.assert_tampered_quietly(b"fixture-access not json")
        self.assert_tampered_quietly(cred_bytes("1", pad="x" * login.CRED_MAX))

    def test_a_refresh_for_the_same_account_passes(self):  # new jti, iat, exp; same four claims
        Path(self.cred).write_bytes(cred_bytes("refreshed-2"))
        self.check()

    def test_no_account_record_is_no_login(self):
        os.unlink(os.path.join(login.login_dir(self.state, "kimi"), login.ACCOUNT))
        with self.assertRaises(login.NoLogin):
            self.check()

    def test_a_linked_account_record_is_tampered(self):
        rec = os.path.join(login.login_dir(self.state, "kimi"), login.ACCOUNT)
        other = os.path.join(self.root, "acct.json")
        Path(other).write_text(json.dumps(dict(ACCOUNT, sub="fixture-other")))
        os.unlink(rec); os.symlink(other, rec)
        with self.assertRaises(verify.Tampered):
            self.check()

    def test_regular_file_passes(self):
        self.check()
        self.assertEqual(os.listdir(self.creds), [CRED_NAME])

    def test_refreshed_file_is_not_tampered(self):  # kimi writes a new file and renames it over the old
        before = os.lstat(self.cred).st_ino
        tmp = os.path.join(self.creds, ".refresh.tmp")
        Path(tmp).write_bytes(cred_bytes("1"))
        os.rename(tmp, self.cred)
        self.assertNotEqual(os.lstat(self.cred).st_ino, before)
        self.check()
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes("1"))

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

    def test_runs_kimi_login_in_a_new_dir_under_the_logins_dir(self):  # n1: never in the live login dir
        seen = {}

        class Look(FakeKimiLogin):
            def __call__(self, argv, env, cwd):
                seen["mode"] = stat.S_IMODE(os.lstat(cwd).st_mode)
                seen["entries"] = sorted(os.listdir(cwd))
                return super().__call__(argv, env, cwd)
        code, out, fake = self.login(Look())
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "global"])
        new = fake.env["KIMI_CODE_HOME"]
        self.assertEqual((fake.env["HOME"], fake.cwd), (new, new))
        self.assertEqual(os.path.dirname(new), os.path.dirname(self.dir))
        self.assertTrue(os.path.basename(new).startswith(".new-kimi-"), new)
        self.assertNotEqual(new, self.dir)
        self.assertNotEqual(fake.env["KIMI_CODE_HOME"], self.user)  # the user's own KIMI_CODE_HOME is overridden
        self.assertIn("PATH", fake.env)
        self.assertEqual((seen["mode"], seen["entries"]), (0o700, []))
        self.assertFalse(os.path.lexists(new))  # gone once the login is published
        self.assertEqual(stat.S_IMODE(os.lstat(self.dir).st_mode), 0o700)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.dir))), ["kimi"])

    def test_region_passed_through(self):
        _, _, fake = self.login(region="mainland-cn")
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "mainland-cn"])

    def test_default_region_is_global(self):  # kimi's own default is mainland-cn (kimi.com)
        code, out, fake = self.login()
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "global"])
        self.assertIn("--region mainland-cn", out)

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

    def test_records_the_account_of_the_login(self):  # M1
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        rec = os.path.join(self.dir, login.ACCOUNT)
        self.assertEqual(json.loads(Path(rec).read_text()), ACCOUNT)
        self.assertEqual(stat.S_IMODE(os.lstat(rec).st_mode), 0o600)
        for secret in ("fixture-sub", "fixture-user", "fixture-client", "example.invalid"):
            self.assertNotIn(secret, out)

    def test_refuses_a_login_without_an_account(self):
        claims = dict(ACCOUNT); del claims["sub"]
        cases = [cred_bytes(access_token="fixture-access-opaque"),
                 cred_bytes(access_token=jwt(claims, "fixture-access-0")),
                 cred_bytes(refresh_token=tokens("0", {"user_id": "fixture-other"})["refresh_token"])]
        for data in cases:
            with self.subTest(data=data[:40]):
                code, out, _ = self.login(FakeKimiLogin(cred=data))
                self.assertEqual(code, 1, out)
                self.assertFalse(os.path.lexists(os.path.join(self.home_creds, CRED_NAME)))
                for secret in ("fixture-access", "fixture-sub", "fixture-other"):
                    self.assertNotIn(secret, out)

    def test_a_second_login_starts_from_an_empty_dir_and_replaces_the_old_one(self):  # n2
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        Path(self.dir, "stale.txt").write_text("x")
        os.makedirs(os.path.join(self.dir, "credentials"), exist_ok=True)
        Path(self.dir, "credentials", "old.json").write_text("{}")
        os.symlink(self.user_cred, os.path.join(self.dir, "user.json"))
        seen = {}

        class Look(FakeKimiLogin):
            def __call__(self, argv, env, cwd):
                seen["entries"] = sorted(os.listdir(cwd))
                return super().__call__(argv, env, cwd)
        code, out, _ = self.login(Look(cred=cred_bytes("2")))
        self.assertEqual(code, 0, out)
        self.assertEqual(seen["entries"], [])
        self.assertEqual(sorted(os.listdir(self.dir)), sorted([login.ACCOUNT, "config.toml", login.KEYS]))
        self.assertEqual(os.listdir(self.home_creds), [CRED_NAME])
        self.assertEqual(Path(self.home_creds, CRED_NAME).read_bytes(), cred_bytes("2"))
        self.user_untouched()

    def old_login(self):
        """A first login, then the bytes of every file it left: a failed second login keeps them all."""
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        return self.snapshot()

    def snapshot(self):
        files = {n: Path(self.dir, n).read_bytes() for n in sorted(os.listdir(self.dir))}
        files["cred"] = Path(self.home_creds, CRED_NAME).read_bytes()
        files["cred-ino"] = os.lstat(os.path.join(self.home_creds, CRED_NAME)).st_ino
        files["logins"] = sorted(os.listdir(os.path.dirname(self.dir)))
        return files

    def test_a_failed_second_login_keeps_the_old_one(self):  # n1: "nothing changed" is true
        before = self.old_login()
        other = dict(ACCOUNT, sub="fixture-sub-2")
        keychain = KIMI_SOURCE.read_text().replace('storage = "file"', 'storage = "keyring"', 1)

        def gone(argv, env, cwd):
            raise FileNotFoundError(2, "No such file or directory")
        cases = {"exit 3": (FakeKimiLogin(rc=3, cred=cred_bytes("2", other)), 3),
                 "no kimi": (gone, 127),
                 "keychain": (FakeKimiLogin(source=keychain, cred=cred_bytes("2", other)), 1),
                 "no account": (FakeKimiLogin(cred=cred_bytes(access_token="fixture-access-opaque")), 1)}
        for name, (fake, rc) in cases.items():
            with self.subTest(name):
                out = io.StringIO()
                code = login.login(self.config, self.state, "kimi", run_login=fake, out=out)
                self.assertEqual(code, rc, out.getvalue())
                self.assertEqual(self.snapshot(), before)
                if rc != 1:
                    self.assertIn("nothing changed", out.getvalue())

    def test_a_busy_second_login_keeps_the_old_one(self):  # n1: no record is written before the lock
        before = self.old_login()
        other = dict(ACCOUNT, sub="fixture-sub-2")
        with mock.patch.object(login, "LOCK_WAIT_S", 0.3), login.lock(self.state, "kimi", exclusive=False):
            code, out, _ = self.login(FakeKimiLogin(cred=cred_bytes("2", other)))
        self.assertEqual(code, 1)
        self.assertIn("busy", out)
        self.assertIn("nothing changed", out)
        self.assertEqual(self.snapshot(), before)

    def test_a_config_the_seat_cannot_run_is_refused_at_login(self):  # n1: not at the first run
        before = self.old_login()
        src = KIMI_SOURCE.read_text().replace('type = "kimi"', 'type = "kimi"\nenv = "x"', 1)
        self.assertNotEqual(src, KIMI_SOURCE.read_text())
        with self.assertRaises(kimiconf.KimiConfigError):
            kimiconf.seat_config(src, KIMI_MODEL)
        code, out, _ = self.login(FakeKimiLogin(source=src, cred=cred_bytes("2")))
        self.assertEqual(code, 1, out)
        self.assertIn("refused", out)
        self.assertEqual(self.snapshot(), before)

    def test_the_new_file_is_checked_before_the_old_credentials_go(self):  # n1: identity first
        # Migration: credentials/ is bw's old link. The new file is swapped after it was read: the
        # login is refused and the old link is not removed.
        os.makedirs(os.path.dirname(self.home_creds))
        os.symlink(os.path.join(self.user, "credentials"), self.home_creds)
        real = login.lock
        fakes = []

        @contextlib.contextmanager
        def swap(state, seat, exclusive, wait=True):
            new = os.path.join(fakes[0].env["KIMI_CODE_HOME"], "credentials", CRED_NAME)
            Path(new + ".x").write_bytes(cred_bytes("swapped"))
            os.rename(new + ".x", new)
            with real(state, seat, exclusive, wait) as held:
                yield held
        fakes.append(FakeKimiLogin())
        with mock.patch.object(login, "lock", swap):
            code, out, _ = self.login(fakes[0])
        self.assertEqual(code, 1, out)
        self.assertIn("nothing changed", out)
        self.assertTrue(os.path.islink(self.home_creds))
        self.assertFalse(os.path.lexists(os.path.join(self.dir, login.KEYS)))
        self.user_untouched()

    def test_a_publish_error_is_a_message_not_a_crash(self):  # n11
        with mock.patch.object(login, "_publish", side_effect=OSError(28, "No space left on device")):
            code, out, _ = self.login()
        self.assertEqual(code, 1)
        self.assertIn("No space left on device", out)
        self.assertIn("bw seat login kimi", out)
        self.assertEqual(os.listdir(os.path.dirname(self.dir)), [])  # the new login is not left behind

    def test_a_tampered_logins_dir_is_a_message_not_a_crash(self):  # n11
        os.makedirs(os.path.join(self.state, "seats"))
        os.symlink(self.root, os.path.join(self.state, "seats", "logins"))
        code, out, _ = self.login()
        self.assertEqual(code, 1)
        self.assertIn("tampered", out)

    def test_a_stale_new_login_dir_is_removed(self):  # a crashed login may have left a token there
        logins = os.path.dirname(self.dir)
        os.makedirs(os.path.join(logins, ".new-kimi-0123456789abcdef", "credentials"))
        Path(logins, ".new-kimi-0123456789abcdef", "credentials", CRED_NAME).write_bytes(cred_bytes("old"))
        busy = os.path.join(logins, ".new-kimi-fedcba9876543210")
        os.makedirs(busy)
        fd = os.open(busy, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)  # another `bw seat login kimi` is still in its device-code step
        code, out, _ = self.login()
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(os.listdir(logins)), [".new-kimi-fedcba9876543210", "kimi"])

    def test_kimi_login_gets_a_minimal_env(self):  # n4
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "fixture-secret", "LC_ALL": "C", "LANG": "C",
                                          "TERM": "xterm", "BW_STATE_DIR": "/x"}):
            _, _, fake = self.login()
        self.assertTrue(set(fake.env) <= {"PATH", "HOME", "KIMI_CODE_HOME", "LANG", "TERM"} | {
            k for k in fake.env if k.startswith("LC_")}, sorted(fake.env))
        self.assertEqual((fake.env["LC_ALL"], fake.env["LANG"], fake.env["TERM"]), ("C", "C", "xterm"))
        self.assertIn("PATH", fake.env)

    def test_a_held_lock_times_out_with_a_message(self):  # m3
        with mock.patch.object(login, "LOCK_WAIT_S", 0.3):
            with login.lock(self.state, "kimi", exclusive=False):
                code, out, _ = self.login()
        self.assertEqual(code, 1)
        self.assertIn("busy", out)
        self.assertFalse(os.path.lexists(os.path.join(self.home_creds, CRED_NAME)))
        self.assertFalse(os.path.lexists(os.path.join(self.dir, login.KEYS)))
        self.assertFalse(os.path.lexists(os.path.join(self.dir, login.ACCOUNT)))
        self.assertEqual(os.listdir(os.path.dirname(self.dir)), [])

    def test_prints_what_it_runs_where_it_keeps_it_and_how_to_revoke(self):
        _, out, fake = self.login()
        self.assertIn("kimi login", out)
        self.assertIn(fake.env["KIMI_CODE_HOME"], out)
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
            Path(creds, "other.json").write_bytes(cred_bytes("other"))
        code, out, _ = self.login(FakeKimiLogin(hostile=plant))
        self.assertEqual(code, 0, out)
        self.assertEqual(os.listdir(self.home_creds), [CRED_NAME])
        self.assertFalse(os.path.lexists(os.path.join(self.dir, "credentials")))  # removed with the new dir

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

    def test_a_wait_has_a_time_limit(self):  # m3: a lead or a stuck run cannot block bw for ever
        with mock.patch.object(login, "LOCK_WAIT_S", 0.3):
            with login.lock(self.state, "kimi", exclusive=True):
                with login.lock(self.state, "kimi", exclusive=True) as other:
                    self.assertFalse(other)

    def test_two_shared_holders(self):
        with login.lock(self.state, "kimi", exclusive=False, wait=False) as a:
            with login.lock(self.state, "kimi", exclusive=False, wait=False) as b:
                self.assertTrue(a and b)

    def lock_path(self):
        d = os.path.join(self.state, "seats", "login-locks")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "kimi.lock")

    def test_a_fifo_at_the_lock_is_tampered_and_never_blocks(self):  # n11: O_NONBLOCK, a regular file only
        os.mkfifo(self.lock_path())
        with self.assertRaises(verify.Tampered):
            with login.lock(self.state, "kimi", exclusive=True):
                pass

    def test_a_link_at_the_lock_is_tampered(self):
        target = os.path.join(self.root, "elsewhere.lock")
        Path(target).write_text("")
        os.symlink(target, self.lock_path())
        with self.assertRaises(verify.Tampered):
            with login.lock(self.state, "kimi", exclusive=False):
                pass

    def test_a_dir_at_the_lock_is_tampered(self):
        os.mkdir(self.lock_path())
        with self.assertRaises(verify.Tampered):
            with login.lock(self.state, "kimi", exclusive=False):
                pass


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

    def test_copy_in_copies_the_account_record(self):
        self.copy_in()
        rec = os.path.join(self.attack, "seats", "logins", "kimi", login.ACCOUNT)
        self.assertEqual(json.loads(Path(rec).read_text()), ACCOUNT)
        login.check_run(self.attack, "kimi", os.path.join(self.attack, "seats", "homes", "kimi"), CRED_ID)

    def test_copy_in_refuses_another_account(self):
        Path(self.cred).write_bytes(cred_bytes("1", account={"sub": "fixture-other"}))
        with self.assertRaises(verify.Tampered):
            self.copy_in()
        self.assertFalse(os.path.lexists(self.acred))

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

    def test_copy_in_checks_the_named_file_before_it_prunes(self):  # n2: never delete a new login
        creds = os.path.dirname(self.cred)
        Path(creds, "other.json").write_bytes(cred_bytes("other"))
        os.unlink(self.cred)
        os.mkfifo(self.cred)
        with self.assertRaises(OSError):
            login.copy_in(self.state, self.attack, "kimi", KIMI_MODEL, self.seed_text)
        self.assertTrue(os.path.exists(os.path.join(creds, "other.json")))
        os.unlink(self.cred)
        with self.assertRaises(login.NoLogin):
            login.copy_in(self.state, self.attack, "kimi", KIMI_MODEL, self.seed_text)
        self.assertTrue(os.path.exists(os.path.join(creds, "other.json")))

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
        new = cred_bytes("1")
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
        self.refresh(cred_bytes("1"))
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

    def test_another_account_not_copied_back(self):  # M1
        record = self.copy_in()
        for claim in ACCOUNT:
            with self.subTest(claim=claim):
                self.refresh(cred_bytes("1", account={claim: "fixture-other"}))
                self.not_copied_back(record)
        self.refresh(cred_bytes("1", refresh_token="fixture-refresh-opaque"))
        self.not_copied_back(record)

    def test_second_file_never_copied_back(self):
        record = self.copy_in()
        Path(os.path.dirname(self.acred), "second.json").write_bytes(cred_bytes())
        self.assertIsNone(self.copy_back(record))
        self.assertEqual(os.listdir(os.path.dirname(self.cred)), [CRED_NAME])

    def test_cas_mismatch_drops_the_copy(self):
        record = self.copy_in()
        self.refresh(cred_bytes("1"))
        tmp = self.cred + ".tmp"  # the seat's own file changed after the copy-in
        Path(tmp).write_bytes(cred_bytes("seat"))
        os.rename(tmp, self.cred)
        note = self.copy_back(record)
        self.assertIn("changed", note)
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes("seat"))

    def test_same_inode_new_bytes_is_a_cas_mismatch(self):
        record = self.copy_in()
        self.refresh(cred_bytes("1"))
        Path(self.cred).write_bytes(cred_bytes("seat"))  # in place
        self.assertIn("changed", self.copy_back(record))
        self.assertEqual(Path(self.cred).read_bytes(), cred_bytes("seat"))

    def test_key_record_id_mismatch_not_copied_back(self):
        record = self.copy_in()
        Path(login.login_dir(self.state, "kimi"), login.KEYS).write_text(json.dumps({"id": "other", "keys": sorted(CRED)}))
        self.refresh(cred_bytes("1"))
        self.not_copied_back(record)

    def test_copy_back_never_raises(self):
        record = self.copy_in()
        self.refresh(cred_bytes("1"))
        with mock.patch.object(seed, "write_seeds", side_effect=OSError(28, "No space left on device")):
            note = self.copy_back(record)
        self.assertIn("No space left on device", note)
        with mock.patch.object(seed, "read_regular", side_effect=RuntimeError("boom")):
            self.assertIsNotNone(self.copy_back(record))

    SECRETS = ("credentials", "oauth", "config.toml")

    def test_remove_secrets_does_not_follow(self):
        self.copy_in()
        d = os.path.dirname(self.acred)
        os.symlink(self.user_cred, os.path.join(d, "user.json"))
        login.remove_secrets(self.attack, "kimi", self.SECRETS)
        self.assertFalse(os.path.lexists(d))
        self.user_untouched()
        login.remove_secrets(self.attack, "kimi", self.SECRETS)  # absent: nothing to do, no error

    def test_remove_secrets_takes_oauth_and_the_config_too(self):  # m5
        self.copy_in()
        home = os.path.join(self.attack, "seats", "homes", "kimi")
        os.makedirs(os.path.join(home, "oauth")); Path(home, "oauth", "t.json").write_text("{}")
        Path(home, "config.toml").write_text("x = 1\n")
        Path(home, "sessions.db").write_text("kept")
        login.remove_secrets(self.attack, "kimi", self.SECRETS)
        for n in self.SECRETS:
            self.assertFalse(os.path.lexists(os.path.join(home, n)), n)
        self.assertTrue(os.path.exists(os.path.join(home, "sessions.db")))

    def test_remove_secrets_after_a_chmod_by_the_seat(self):  # m1
        self.copy_in()
        d = os.path.dirname(self.acred)
        os.mkdir(os.path.join(d, "locked")); Path(d, "locked", "x").write_text("x")
        os.chmod(os.path.join(d, "locked"), 0)
        os.chmod(d, 0o500)
        login.remove_secrets(self.attack, "kimi", self.SECRETS)
        self.assertFalse(os.path.lexists(d))

    def test_remove_secrets_of_a_deep_tree(self):  # m2: no RecursionError
        self.copy_in()
        fd = os.open(os.path.dirname(self.acred), os.O_RDONLY)
        try:
            for _ in range(1100):
                os.mkdir("d", dir_fd=fd)
                nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
                os.close(fd)
                fd = nxt
        finally:
            os.close(fd)
        login.remove_secrets(self.attack, "kimi", self.SECRETS)
        self.assertFalse(os.path.lexists(os.path.dirname(self.acred)))

    def test_a_failed_removal_is_a_note_on_stderr(self):
        self.copy_in()
        err = io.StringIO()
        with mock.patch.object(seed, "remove_at", side_effect=OSError(13, "Permission denied")), \
                mock.patch("sys.stderr", err):
            login.remove_secrets(self.attack, "kimi", self.SECRETS)
        self.assertIn("bw seat: kimi:", err.getvalue())
        self.assertIn("credentials", err.getvalue())
        self.assertNotIn("fixture-access", err.getvalue())
        with mock.patch.object(seed, "remove_at", side_effect=RecursionError()), mock.patch("sys.stderr", io.StringIO()):
            login.remove_secrets(self.attack, "kimi", self.SECRETS)  # never raises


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
