"""Writing a seat's seeded files (kimi's generated config.toml) into its home before a run, and the
no-follow file helpers the seat login uses (`open_dir`, `read_regular`, `remove_at`).

Each file is staged in `<state>/seats/staging/<seat>` (mode 0700, bw-only: the seat sandbox reads no
part of bw's state and writes only its home), then renamed over the name in the home. Both dirs are
opened as dir fds with O_NOFOLLOW. bw never truncates or writes through an existing file: the target
is replaced by a new inode, and a link, a dir, or a FIFO there is refused (Tampered). The staging dir
and the home are both under the state root, so the rename stays on one filesystem; an EXDEV rename
fails and leaves no staged file.
"""
import errno
import fcntl
import os
import re
import secrets
import stat
from typing import Dict, Optional, Union

STAGING = ("seats", "staging")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_STAGED = re.compile(r"^\..+\.[0-9a-f]{16}\.tmp$")  # _write_one's staged names


def _tampered(name):
    from seats.verify import Tampered  # late: verify may import this module
    return Tampered(name)


class Unsafe(OSError):
    """A file bw will not read as a credential: a link, not a regular file, a second link, another
    owner, or too big. The message names the reason only, never the bytes."""


def _child_dir(fd, name, make=True):
    """The dir `name` under the dir fd `fd`, made 0700 when absent (`make`), opened with O_NOFOLLOW.
    Without `make`, an absent dir raises FileNotFoundError."""
    if make:
        try:
            os.mkdir(name, 0o700, dir_fd=fd)
        except FileExistsError:
            pass
    try:
        return os.open(name, _DIR, dir_fd=fd)
    except FileNotFoundError:
        if make:
            raise _tampered(name)
        raise
    except OSError:
        raise _tampered(name)


def open_dir(state, parts, make=True) -> int:
    """A dir fd on `<state>/<parts...>`, through a dir-fd chain from the state root: each part is opened
    with O_NOFOLLOW, and a made one is 0700 (the last one is set 0700 when `make`). Raises Tampered
    when a part is a link or not a dir; without `make`, FileNotFoundError when one is absent."""
    if make:
        os.makedirs(state, exist_ok=True)
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)  # the root may be a link, as in safe_home
    try:
        for part in parts:
            nxt = _child_dir(fd, part, make)
            os.close(fd)
            fd = nxt
        if make:
            os.fchmod(fd, 0o700)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _open_staging(state, seat):
    """A dir fd on `<state>/seats/staging/<seat>`, through a dir-fd chain from the state root."""
    return open_dir(state, STAGING + (seat,))


def read_regular(dir_fd, name, limit, mode=None):
    """(bytes, fstat) of `name` under `dir_fd`: one regular file of this user's, with one link, at
    most `limit` bytes, opened with O_NOFOLLOW and O_NONBLOCK (a FIFO never blocks). `mode`: set on
    the open file. Raises FileNotFoundError when absent, Unsafe otherwise."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise Unsafe(f"{name} is a link" if exc.errno == errno.ELOOP else f"{name} cannot be opened") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Unsafe(f"{name} is not a regular file")
        if st.st_nlink != 1:
            raise Unsafe(f"{name} has more than one link")
        if st.st_uid != os.getuid():
            raise Unsafe(f"{name} is not owned by this user")
        if st.st_size > limit:
            raise Unsafe(f"{name} is over {limit} bytes")
        chunks, left = [], limit + 1
        while left > 0:
            chunk = os.read(fd, left)
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        data = b"".join(chunks)
        if len(data) > limit:
            raise Unsafe(f"{name} is over {limit} bytes")
        if mode is not None:
            os.fchmod(fd, mode)
        return data, st
    finally:
        os.close(fd)


def _open_owned_dir(parent_fd, name):
    """Open the dir `name` under `parent_fd` (O_NOFOLLOW) and make it 0700. bw owns it: a seat that ran
    `chmod 0` or `chmod 500` on it does not keep bw from removing it."""
    try:
        fd = os.open(name, _DIR, dir_fd=parent_fd)
    except PermissionError:
        os.chmod(name, 0o700, dir_fd=parent_fd, follow_symlinks=False)
        fd = os.open(name, _DIR, dir_fd=parent_fd)
    try:
        os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


def remove_at(dir_fd, name):
    """Remove `name` under the open dir `dir_fd`, a whole tree, never through a symlink: a link is
    unlinked, not followed. Iterative, with two dir fds open at most: each sub-dir's own sub-dirs are
    moved up into the top dir before the sub-dir goes, so a deep tree never recurses."""
    st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(name, dir_fd=dir_fd)
        return
    top = _open_owned_dir(dir_fd, name)
    try:
        while True:
            entries = os.listdir(top)
            if not entries:
                break
            for entry in entries:
                try:
                    est = os.stat(entry, dir_fd=top, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not stat.S_ISDIR(est.st_mode):
                    os.unlink(entry, dir_fd=top)
                    continue
                sub = _open_owned_dir(top, entry)
                try:
                    for child in os.listdir(sub):
                        cst = os.stat(child, dir_fd=sub, follow_symlinks=False)
                        if stat.S_ISDIR(cst.st_mode):
                            os.chmod(child, 0o700, dir_fd=sub, follow_symlinks=False)  # a moved dir needs w
                            os.rename(child, f".bw-rm-{secrets.token_hex(8)}", src_dir_fd=sub, dst_dir_fd=top)
                        else:
                            os.unlink(child, dir_fd=sub)
                finally:
                    os.close(sub)
                os.rmdir(entry, dir_fd=top)
    finally:
        os.close(top)
    os.rmdir(name, dir_fd=dir_fd)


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
            data = text if isinstance(text, bytes) else text.encode("utf-8")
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


def write_seeds(state, seat, home, files: Dict[str, Union[str, bytes]], home_fd: Optional[int] = None) -> None:
    """Write each {name: text or bytes} into the seat home (or into the open dir `home_fd`, which the
    caller keeps and closes) through the staging dir and one rename per file. No files: nothing is made.
    Writers of one seat take turns (an exclusive flock on the staging dir). Raises Tampered (a link or a
    non-regular file in the way, or not the staged inode after the rename) or OSError (a failed write;
    EXDEV included)."""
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
        own = home_fd is None
        if own:
            try:
                home_fd = os.open(home, _DIR)
            except OSError:
                raise _tampered(os.path.basename(home))
        try:
            for name, text in sorted(files.items()):
                _write_one(name, text, staging_fd, home_fd)
        finally:
            if own:
                os.close(home_fd)
    finally:
        os.close(staging_fd)
