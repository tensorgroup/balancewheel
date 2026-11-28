import errno, os, stat, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import sandbox  # noqa: E402
from lead.projects import resolve_project  # noqa: E402
from seats import adapters, grants, seed, verify  # noqa: E402

NEW = 'default_model = "m"\n[models."m"]\nprovider = "p"\n'
OLD = "old bytes\n"


class WriteSeeds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(os.path.realpath(self.tmp.name), "state")
        self.home = verify.safe_home(self.state, "kimi")
        self.target = os.path.join(self.home, "config.toml")

    def write(self, text=NEW):
        seed.write_seeds(self.state, "kimi", self.home, {"config.toml": text})

    def staged(self):
        return os.listdir(seed.staging_dir(self.state, "kimi"))

    def test_exact_bytes_mode_and_one_link(self):
        self.write()
        self.assertEqual(Path(self.target).read_bytes(), NEW.encode("utf-8"))
        st = os.lstat(self.target)
        self.assertTrue(stat.S_ISREG(st.st_mode))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertEqual(st.st_nlink, 1)
        self.assertEqual(self.staged(), [])

    def test_non_ascii_text_written_as_utf8(self):
        self.write('x = "café"\n')
        self.assertEqual(Path(self.target).read_bytes(), 'x = "café"\n'.encode("utf-8"))

    def test_staging_dir_under_state_not_home(self):
        d = seed.staging_dir(self.state, "kimi")
        self.assertEqual(d, os.path.join(self.state, "seats", "staging", "kimi"))
        self.assertEqual(stat.S_IMODE(os.lstat(d).st_mode), 0o700)
        self.assertFalse(sandbox._inside(d, [self.home]))

    def test_staged_file_created_in_staging_never_in_home(self):
        created = []
        real_open = os.open

        def spy(path, flags, *a, **kw):
            if flags & os.O_CREAT:
                fd = kw.get("dir_fd")
                created.append((path, os.fstat(fd).st_ino if fd is not None else None))
            return real_open(path, flags, *a, **kw)

        staging_ino = os.stat(seed.staging_dir(self.state, "kimi")).st_ino
        with mock.patch("seats.seed.os.open", spy):
            self.write()
        self.assertEqual(len(created), 1)
        name, dir_ino = created[0]
        self.assertNotIn("/", name)
        self.assertEqual(dir_ino, staging_ino)  # created through the staging dir fd
        self.assertNotEqual(dir_ino, os.stat(self.home).st_ino)

    def test_existing_regular_file_replaced_by_a_new_inode(self):
        Path(self.target).write_text(OLD)
        before = os.lstat(self.target).st_ino
        self.write()
        self.assertNotEqual(os.lstat(self.target).st_ino, before)
        self.assertEqual(Path(self.target).read_text(), NEW)

    def test_hard_link_to_the_old_target_keeps_old_bytes(self):
        Path(self.target).write_text(OLD)
        other = os.path.join(self.home, "keep")
        os.link(self.target, other)
        self.write()
        self.assertEqual(Path(other).read_text(), OLD)
        self.assertEqual(Path(self.target).read_text(), NEW)
        self.assertEqual(os.lstat(self.target).st_nlink, 1)

    def test_reader_open_before_reads_old_new_open_reads_new(self):
        Path(self.target).write_text(OLD)
        with open(self.target, "rb") as before:
            self.write()
            self.assertEqual(before.read(), OLD.encode())
        self.assertEqual(Path(self.target).read_text(), NEW)

    def _refused(self, make, check):
        make()
        with self.assertRaises(verify.Tampered) as cm:
            self.write()
        self.assertEqual(str(cm.exception), "config.toml")
        check()
        self.assertEqual(self.staged(), [])

    def test_symlink_at_target_refused_and_left(self):
        aim = os.path.join(self.tmp.name, "aim")
        Path(aim).write_text(OLD)
        self._refused(lambda: os.symlink(aim, self.target),
                      lambda: (self.assertEqual(os.readlink(self.target), aim),
                               self.assertEqual(Path(aim).read_text(), OLD)))

    def test_directory_at_target_refused_and_left(self):
        self._refused(lambda: os.mkdir(self.target), lambda: self.assertTrue(os.path.isdir(self.target)))

    def test_fifo_at_target_refused_and_left(self):
        self._refused(lambda: os.mkfifo(self.target),
                      lambda: self.assertTrue(stat.S_ISFIFO(os.lstat(self.target).st_mode)))

    def test_exdev_fails_cleanly(self):
        Path(self.target).write_text(OLD)

        def exdev(*a, **kw):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))

        with mock.patch("seats.seed.os.rename", exdev):
            with self.assertRaises(OSError) as cm:
                self.write()
        self.assertEqual(cm.exception.errno, errno.EXDEV)
        self.assertEqual(Path(self.target).read_text(), OLD)
        self.assertEqual(self.staged(), [])

    def test_extra_link_after_rename_refused(self):
        real = os.rename

        def rename_and_link(src, dst, **kw):
            real(src, dst, **kw)
            os.link(self.target, os.path.join(self.home, "planted"))

        with mock.patch("seats.seed.os.rename", rename_and_link):
            with self.assertRaises(verify.Tampered):
                self.write()

    def test_a_new_inode_with_one_link_after_the_rename_refused(self):
        real = os.rename

        def rename_and_swap(src, dst, **kw):
            real(src, dst, **kw)
            swap = os.path.join(self.home, "swap")
            Path(swap).write_text(NEW)
            os.replace(swap, self.target)  # nlink 1, but not the staged inode

        with mock.patch("seats.seed.os.rename", rename_and_swap):
            with self.assertRaises(verify.Tampered):
                self.write()
        self.assertEqual(os.lstat(self.target).st_nlink, 1)

    def test_stale_staged_files_removed(self):
        staging = seed.staging_dir(self.state, "kimi")
        stale = os.path.join(staging, ".config.toml.deadbeefdeadbeef.tmp")
        Path(stale).write_text('api_key = "left by a crash"\n')
        keep = os.path.join(staging, "keep")
        Path(keep).write_text("x")
        self.write()
        self.assertFalse(os.path.lexists(stale))
        self.assertTrue(os.path.exists(keep))  # only staged names are removed

    def test_concurrent_writers_serialize(self):
        """Two runs in two worktrees write one seat's seed at once: each one's check sees its own inode."""
        real = os.rename
        meet = threading.Barrier(2)

        def rename_then_meet(src, dst, **kw):
            real(src, dst, **kw)
            try:
                meet.wait(timeout=1)  # without a lock both renames happen before either check
            except threading.BrokenBarrierError:
                pass

        errors = []

        def writer():
            try:
                self.write()
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        with mock.patch("seats.seed.os.rename", rename_then_meet):
            threads = [threading.Thread(target=writer) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(Path(self.target).read_text(), NEW)
        self.assertEqual(self.staged(), [])

    def test_linked_staging_components_refused(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.mkdir(elsewhere)
        os.symlink(elsewhere, os.path.join(self.state, "seats", "staging"))
        with self.assertRaises(verify.Tampered):
            self.write()
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertFalse(os.path.exists(self.target))

    def test_linked_seat_staging_dir_refused(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.mkdir(elsewhere)
        os.makedirs(os.path.join(self.state, "seats", "staging"))
        os.symlink(elsewhere, os.path.join(self.state, "seats", "staging", "kimi"))
        with self.assertRaises(verify.Tampered):
            self.write()
        self.assertEqual(os.listdir(elsewhere), [])

    def test_linked_home_refused(self):
        other = os.path.join(self.tmp.name, "other-home")
        os.mkdir(other)
        with self.assertRaises(verify.Tampered):
            seed.write_seeds(self.state, "kimi", self._link(other), {"config.toml": NEW})
        self.assertEqual(os.listdir(other), [])

    def _link(self, aim):
        link = os.path.join(self.tmp.name, "home-link")
        os.symlink(aim, link)
        return link

    def test_no_files_writes_nothing(self):
        seed.write_seeds(self.state, "astra", verify.safe_home(self.state, "astra"), {})
        self.assertFalse(os.path.exists(os.path.join(self.state, "seats", "staging")))


class StagingOutsideTheSeatSandbox(unittest.TestCase):
    def test_staging_not_writable_and_read_denied(self):
        with tempfile.TemporaryDirectory() as t:
            root = os.path.realpath(t)
            repo = os.path.join(root, "app")
            os.makedirs(repo)
            for args in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                                          "--allow-empty", "-m", "i"]):
                subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)
            project = resolve_project(repo, {"projects": {}, "default_profile": "d"})
            state = os.path.join(root, "state")
            home = verify.safe_home(state, "kimi")
            staging = seed.staging_dir(state, "kimi")
            scratch = tempfile.mkdtemp(dir=grants.seat_scratch_root())
            try:
                rg = adapters.KIMI.grants({"model": "m"}, home)
                g = grants.seat_grants(project, home, rg, state, scratch)
            finally:
                os.rmdir(scratch)
        inside = sandbox._inside
        for kind, how, path in g.rules:
            if kind == "allow":
                self.assertFalse(inside(staging, [path]), path)
        for path in g.reread:
            self.assertFalse(inside(staging, [path]), path)
        self.assertTrue(any(inside(staging, [p]) for p in g.deny_read))


class WriteSeedsIntoADirFd(unittest.TestCase):
    """The copy-back and the login move write bytes into a dir bw opened itself (S3)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(os.path.realpath(self.tmp.name), "state")
        verify.safe_home(self.state, "kimi")

    def test_bytes_into_a_dir_fd(self):
        fd = seed.open_dir(self.state, ("seats", "homes", "kimi", "credentials"))
        try:
            seed.write_seeds(self.state, "kimi", None, {"x.json": b"{}"}, home_fd=fd)
        finally:
            os.close(fd)
        path = os.path.join(self.state, "seats", "homes", "kimi", "credentials", "x.json")
        self.assertEqual(Path(path).read_bytes(), b"{}")
        self.assertEqual(stat.S_IMODE(os.lstat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(os.path.dirname(path)).st_mode), 0o700)
        self.assertEqual(os.listdir(seed.staging_dir(self.state, "kimi")), [])

    def test_open_dir_without_make(self):
        with self.assertRaises(FileNotFoundError):
            seed.open_dir(self.state, ("seats", "logins", "kimi"), make=False)
        self.assertFalse(os.path.lexists(os.path.join(self.state, "seats", "logins")))

    def test_open_dir_refuses_a_link(self):
        other = os.path.join(os.path.realpath(self.tmp.name), "other")
        os.makedirs(other)
        os.symlink(other, os.path.join(self.state, "seats", "logins"))
        for make in (True, False):
            with self.assertRaises(verify.Tampered):
                seed.open_dir(self.state, ("seats", "logins", "kimi"), make=make)
        self.assertEqual(os.listdir(other), [])


class ReadRegular(unittest.TestCase):
    """S1: a credential read never follows a link, never blocks on a FIFO, and takes one regular file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = os.path.realpath(self.tmp.name)
        self.fd = os.open(self.d, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        Path(self.d, "ok.json").write_bytes(b'{"a": 1}')

    def read(self, name, limit=64):
        return seed.read_regular(self.fd, name, limit)

    def test_reads_bytes_and_stat(self):
        data, st = self.read("ok.json")
        self.assertEqual(data, b'{"a": 1}')
        self.assertEqual(st.st_ino, os.lstat(os.path.join(self.d, "ok.json")).st_ino)

    def test_mode_set_on_the_open_file(self):
        os.chmod(os.path.join(self.d, "ok.json"), 0o644)
        seed.read_regular(self.fd, "ok.json", 64, mode=0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(os.path.join(self.d, "ok.json")).st_mode), 0o600)

    def test_missing(self):
        with self.assertRaises(FileNotFoundError):
            self.read("nope.json")

    def test_hostile(self):
        secret = os.path.join(self.d, "secret")
        Path(secret).write_text("secret-bytes")
        os.symlink(secret, os.path.join(self.d, "link.json"))
        os.mkfifo(os.path.join(self.d, "fifo.json"))
        os.mkdir(os.path.join(self.d, "dir.json"))
        Path(self.d, "hard.json").write_text("{}")
        os.link(os.path.join(self.d, "hard.json"), os.path.join(self.d, "hard2"))
        Path(self.d, "big.json").write_bytes(b"x" * 65)
        for name in ("link.json", "fifo.json", "dir.json", "hard.json", "big.json"):
            with self.assertRaises(seed.Unsafe, msg=name) as c:
                self.read(name)
            self.assertNotIn("secret-bytes", str(c.exception))
            self.assertNotIn("xxxx", str(c.exception))

    def test_other_owner_refused(self):
        real = os.fstat
        def fake(fd):
            st = real(fd)
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid + 1) + tuple(st[5:10]))
        with mock.patch("seats.seed.os.fstat", fake):
            with self.assertRaises(seed.Unsafe):
                self.read("ok.json")


class RemoveAt(unittest.TestCase):
    """remove_at is iterative and takes back a dir the seat made unwritable (m1, m2)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = os.path.realpath(self.tmp.name)
        self.fd = os.open(self.d, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)

    def test_deep_tree(self):
        fd = os.open(self.d, os.O_RDONLY)
        os.mkdir(os.path.join(self.d, "top"))
        fd2 = os.open("top", os.O_RDONLY, dir_fd=fd); os.close(fd); fd = fd2
        try:
            for i in range(1100):
                os.mkdir("d", dir_fd=fd)
                nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
                os.close(fd)
                fd = nxt
            os.close(os.open("leaf", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd))
        finally:
            os.close(fd)
        seed.remove_at(self.fd, "top")
        self.assertEqual(os.listdir(self.d), [])

    def test_unwritable_and_unreadable_dirs(self):
        top = os.path.join(self.d, "top")
        os.makedirs(os.path.join(top, "a", "b"))
        Path(top, "a", "b", "f").write_text("x")
        os.chmod(os.path.join(top, "a", "b"), 0)
        os.chmod(os.path.join(top, "a"), 0o500)
        os.chmod(top, 0o500)
        seed.remove_at(self.fd, "top")
        self.assertEqual(os.listdir(self.d), [])

    def test_links_unlinked_not_followed(self):
        other = os.path.join(self.d, "other"); os.mkdir(other); Path(other, "keep").write_text("k")
        top = os.path.join(self.d, "top"); os.makedirs(os.path.join(top, "sub"))
        os.symlink(other, os.path.join(top, "sub", "link"))
        os.symlink(other, os.path.join(self.d, "toplink"))
        seed.remove_at(self.fd, "top")
        seed.remove_at(self.fd, "toplink")
        self.assertEqual(os.listdir(self.d), ["other"])
        self.assertEqual(Path(other, "keep").read_text(), "k")


if __name__ == "__main__":
    unittest.main()
