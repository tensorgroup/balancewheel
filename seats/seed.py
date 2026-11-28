"""Writing a seat's seeded files (kimi's generated config.toml) into its home before a run.

Each file is staged in `<state>/seats/staging/<seat>` (mode 0700, bw-only: the seat sandbox reads no
part of bw's state and writes only its home), then renamed over the name in the home. Both dirs are
opened as dir fds with O_NOFOLLOW. bw never truncates or writes through an existing file: the target
is replaced by a new inode, and a link, a dir, or a FIFO there is refused (Tampered). The staging dir
and the home are both under the state root, so the rename stays on one filesystem; an EXDEV rename
fails and leaves no staged file.
"""
import fcntl
import os
import re
import secrets
import stat
from typing import Dict

STAGING = ("seats", "staging")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_STAGED = re.compile(r"^\..+\.[0-9a-f]{16}\.tmp$")  # _write_one's staged names


def _tampered(name):
    from seats.verify import Tampered  # late: verify may import this module
    return Tampered(name)


def _child_dir(fd, name):
    """The dir `name` under the dir fd `fd`, made 0700 when absent, opened with O_NOFOLLOW."""
    try:
        os.mkdir(name, 0o700, dir_fd=fd)
    except FileExistsError:
        pass
    try:
        return os.open(name, _DIR, dir_fd=fd)
    except OSError:
        raise _tampered(name)


def _open_staging(state, seat):
    """A dir fd on `<state>/seats/staging/<seat>`, through a dir-fd chain from the state root."""
    os.makedirs(state, exist_ok=True)
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)  # the root may be a link, as in safe_home
    try:
        for part in STAGING + (seat,):
            nxt = _child_dir(fd, part)
            os.close(fd)
            fd = nxt
        os.fchmod(fd, 0o700)
        return fd
    except BaseException:
        os.close(fd)
        raise


def staging_dir(state, seat) -> str:
    """`<state>/seats/staging/<seat>`, made 0700. Raises Tampered when a component is a link."""
    os.close(_open_staging(state, seat))
    return os.path.join(state, *STAGING, seat)


def _check_target(name, home_fd):
    """The target is absent or a regular file; anything else raises Tampered."""
    try:
        st = os.stat(name, dir_fd=home_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode):
        raise _tampered(name)


def _remove_stale(staging_fd):
    """Remove staged files a crashed write left (one may hold a provider's api_key). Under the lock."""
    for entry in os.listdir(staging_fd):
        if not _STAGED.match(entry):
            continue
        try:
            st = os.stat(entry, dir_fd=staging_fd, follow_symlinks=False)
            if stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                os.unlink(entry, dir_fd=staging_fd)
        except FileNotFoundError:
            pass


def _write_one(name, text, staging_fd, home_fd):
    tmp = f".{name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=staging_fd)
    try:
        try:
            data = text.encode("utf-8")
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fchmod(fd, 0o600)
            os.fsync(fd)
            staged = os.fstat(fd)
        finally:
            os.close(fd)
        _check_target(name, home_fd)
        os.rename(tmp, name, src_dir_fd=staging_fd, dst_dir_fd=home_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=staging_fd)
        except OSError:
            pass
        raise
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=home_fd)
    except OSError:
        raise _tampered(name)
    try:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    if (st.st_dev, st.st_ino) != (staged.st_dev, staged.st_ino) or st.st_nlink != 1:
        raise _tampered(name)


def write_seeds(state, seat, home, files: Dict[str, str]) -> None:
    """Write each {name: text} into the seat home through the staging dir and one rename per file.
    No files: nothing is made. Writers of one seat take turns (an exclusive flock on the staging dir).
    Raises Tampered (a link or a non-regular file in the way, or not the staged inode after the rename)
    or OSError (a failed write; EXDEV included)."""
    if not files:
        return
    for name in files:
        if not name or "/" in name or name in (".", ".."):
            raise ValueError(f"refusing a seed name that is not one plain name: {name!r}")
    staging_fd = _open_staging(state, seat)
    try:
        # One writer per seat at a time: two runs in two worktrees share the seat home, and each one's
        # after-rename check must see its own inode. The lock ends when the fd closes.
        fcntl.flock(staging_fd, fcntl.LOCK_EX)
        _remove_stale(staging_fd)
        try:
            home_fd = os.open(home, _DIR)
        except OSError:
            raise _tampered(os.path.basename(home))
        try:
            for name, text in sorted(files.items()):
                _write_one(name, text, staging_fd, home_fd)
        finally:
            os.close(home_fd)
    finally:
        os.close(staging_fd)
