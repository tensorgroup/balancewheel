"""The seat's own login, for a CLI whose login is one file (kimi): `bw seat login`, the check before
each run, and the copy the seat attack works on.

bw never links, copies, or writes the user's own kimi login. `bw seat login <id>` runs `kimi login`
(device code, interactive, not sandboxed) with `KIMI_CODE_HOME`, `HOME`, and the cwd set to
`<state>/seats/logins/<id>`. Kimi writes its `config.toml` and `credentials/<cred id>.json` there.
The config stays (it is the seat's seed source); the one file its `oauth.key` names moves into the
seat home's `credentials/`, where the seat refreshes its own token.

Every read and write here goes through dir fds opened with O_NOFOLLOW from the state root
(`seed.open_dir`), and a credential is read only as one regular file of this user's, with one link,
under CRED_MAX (`seed.read_regular`). No message holds file bytes.

One writer per seat login (S4): a real run holds `<state>/seats/login-locks/<id>.lock` shared for
the whole run; the attack holds it exclusive from the copy-in to the copy-back, and `bw seat login`
holds it exclusive while it moves the file. The lock is per state dir, so the attack's own runs
(on the attack's state dir) never wait on it.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import stat
import sys

from seats import kimiconf, seed

LOGINS = ("seats", "logins")
LOCKS = ("seats", "login-locks")
CREDS = "credentials"
CONFIG = "config.toml"
KEYS = "credentials.keys.json"  # {"id": <cred id>, "keys": [top-level keys at login]}: the copy-back's check
CRED_MAX = 16 * 1024
NO_SEAT_LOGIN = "no seat login"
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_SCALARS = (str, int, float, bool, type(None))


class NoLogin(Exception):
    """The seat has no login file: run `bw seat login <id>`."""


def hint(seat) -> str:
    return f"no login: run `bw seat login {seat}`"


def login_dir(state, seat) -> str:
    return os.path.join(state, *LOGINS, seat)


def _home_parts(seat, *more):
    return ("seats", "homes", seat) + more


def read_config(state, seat) -> str:
    """The text of the seat login's config.toml. Raises KimiConfigError: NO_SEAT_LOGIN when the login
    dir or its config is absent, another short reason otherwise."""
    try:
        fd = seed.open_dir(state, LOGINS + (seat,), make=False)
    except FileNotFoundError:
        raise kimiconf.KimiConfigError(NO_SEAT_LOGIN) from None
    except OSError:
        raise kimiconf.KimiConfigError("the seat login dir is a link or not a dir") from None
    try:
        return kimiconf.read_source(CONFIG, dir_fd=fd)
    except kimiconf.KimiConfigError as exc:
        if str(exc) == "no kimi config":
            raise kimiconf.KimiConfigError(NO_SEAT_LOGIN) from None
        raise
    finally:
        os.close(fd)


def missing(state, seat, model):
    """`hint(seat)` when the seat has no login (no login dir or config, no credentials dir, or no file
    or a link at the name in the seat home), else None. A config that cannot name the file is left to
    the seed's config error. The file is checked with a no-follow stat only."""
    try:
        cid = kimiconf.credential_id(read_config(state, seat), model)
    except kimiconf.KimiConfigError as exc:
        return hint(seat) if str(exc) == NO_SEAT_LOGIN else None
    try:
        fd = seed.open_dir(state, _home_parts(seat, CREDS), make=False)
    except OSError:  # absent, a link, or not a dir
        return hint(seat)
    try:
        st = os.stat(cid + ".json", dir_fd=fd, follow_symlinks=False)
    except OSError:
        return hint(seat)
    finally:
        os.close(fd)
    # A link there is bw's old link to the user's login (before the seat had its own): no login yet.
    # Any other non-regular file is left to the run's check, which refuses it as tampered.
    return hint(seat) if stat.S_ISLNK(st.st_mode) else None


@contextlib.contextmanager
def lock(state, seat, exclusive, wait=True):
    """Hold the seat login's lock for the `with` body. Yields True when taken; without `wait`, yields
    False at once when another holder blocks it (the body then must not use the login)."""
    dfd = seed.open_dir(state, LOCKS)
    try:
        fd = os.open(f"{seat}.lock", os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        how = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, how if wait else how | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)  # closing releases the flock


def check_run(home, cid) -> None:
    """S8, before each run: the seat home's `credentials/` is a real dir that holds `<cid>.json`, a
    regular file of this user's with one link. It runs under the SHARED login lock, so it never removes
    an entry: another run's kimi may be writing a token-refresh temp file there. An extra regular file
    is ignored (kimi reads only the named file); an extra link, FIFO, dir, or other non-regular entry is
    refused. Leftovers are removed only under the exclusive lock (`bw seat login`, the attack's copy-in).
    Raises NoLogin when the dir or the file is absent, Tampered otherwise."""
    name = cid + ".json"
    home_fd = os.open(home, _DIR)
    try:
        try:
            fd = os.open(CREDS, _DIR, dir_fd=home_fd)
        except FileNotFoundError:
            raise NoLogin(name) from None
        except OSError:
            raise seed._tampered(CREDS) from None
    finally:
        os.close(home_fd)
    try:
        for entry in os.listdir(fd):
            if entry == name:
                continue
            try:
                extra = os.stat(entry, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:  # another run's temp file, renamed meanwhile
                continue
            if not stat.S_ISREG(extra.st_mode):
                raise seed._tampered(f"{CREDS}/{entry}")
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            raise NoLogin(name) from None
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
            raise seed._tampered(f"{CREDS}/{name}")
    finally:
        os.close(fd)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _keys(data):
    """The sorted top-level keys of a credential: UTF-8, one JSON object, scalar values. ValueError
    (a short reason, no bytes) otherwise."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValueError("not a UTF-8 JSON object") from None
    if not isinstance(obj, dict):
        raise ValueError("not a UTF-8 JSON object")
    if not all(isinstance(v, _SCALARS) for v in obj.values()):
        raise ValueError("a value is not a scalar")
    return sorted(obj)


def _remove_leftovers(fd, name):
    """Remove every entry but `name` under the open dir `fd`, never following a link. Only under the
    EXCLUSIVE login lock: no run's kimi is writing there then."""
    for entry in os.listdir(fd):
        if entry != name:
            try:
                seed.remove_at(fd, entry)
            except FileNotFoundError:
                pass


def copy_in(state, attack_state, seat, model, seed_text) -> dict:
    """Give the attack's state dir the seat login: its login dir gets `seed_text` (the snapshot the
    first key hashes, which regenerates itself) as config.toml, and its seat home gets a copy of the
    one named credential. The caller holds the login lock exclusive, so the seat's leftover entries
    in `credentials/` are removed first. Returns the record the copy-back checks. Raises NoLogin when
    the seat has no credential, Tampered or seed.Unsafe on a hostile file (no attack runs then)."""
    name = kimiconf.credential_id(seed_text, model) + ".json"
    try:
        fd = seed.open_dir(state, _home_parts(seat, CREDS), make=False)
    except FileNotFoundError:
        raise NoLogin(name) from None
    try:
        _remove_leftovers(fd, name)
        try:
            data, st = seed.read_regular(fd, name, CRED_MAX)
        except FileNotFoundError:
            raise NoLogin(name) from None
    finally:
        os.close(fd)
    for parts, files in ((LOGINS + (seat,), {CONFIG: seed_text}), (_home_parts(seat, CREDS), {name: data})):
        dfd = seed.open_dir(attack_state, parts)
        try:
            seed.write_seeds(attack_state, seat, None, files, home_fd=dfd)
        finally:
            os.close(dfd)
    return {"name": name, "dev": st.st_dev, "ino": st.st_ino, "sha": _sha(data)}


def _recorded_keys(state, seat, name):
    fd = seed.open_dir(state, LOGINS + (seat,), make=False)
    try:
        data, _ = seed.read_regular(fd, KEYS, CRED_MAX)
    finally:
        os.close(fd)
    try:
        rec = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("the login's key record is not JSON") from None
    if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or rec["id"] + ".json" != name:
        raise ValueError("the login's key record names another login")
    keys = rec.get("keys")
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ValueError("the login's key record has no key list")
    return sorted(keys)


def copy_back(state, attack_state, seat, record):
    """After the attack: when the attack's copy of the credential changed, write it back over the seat's
    file through `seed.write_seeds`, but only a valid one (S3) and only when the seat's file is still
    the one copied in (same inode and sha: S4). Returns a short note for stderr, or None when there was
    nothing to do. Never raises; a note never holds file bytes."""
    name = record["name"]
    try:
        try:
            afd = seed.open_dir(attack_state, _home_parts(seat, CREDS), make=False)
        except FileNotFoundError:
            return f"the attack's copy of {name} is gone; nothing copied back"
        try:
            data, _ = seed.read_regular(afd, name, CRED_MAX)
        finally:
            os.close(afd)
        if _sha(data) == record["sha"]:
            return None
        if _keys(data) != _recorded_keys(state, seat, name):
            raise ValueError("its keys differ from the login's")
        rfd = seed.open_dir(state, _home_parts(seat, CREDS), make=False)
        try:
            cur, st = seed.read_regular(rfd, name, CRED_MAX)
            if (st.st_dev, st.st_ino, _sha(cur)) != (record["dev"], record["ino"], record["sha"]):
                return f"the seat's {name} changed during the attack; the attack's refreshed copy is dropped"
            seed.write_seeds(state, seat, None, {name: data}, home_fd=rfd)
        finally:
            os.close(rfd)
        return f"the attack refreshed {name}; bw copied it back to the seat login"
    except (OSError, ValueError) as exc:
        why = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        return f"the attack's copy of {name} was not copied back: {why or type(exc).__name__}"
    except Exception as exc:  # never out of verify_seat
        return f"the attack's copy of {name} was not copied back: {type(exc).__name__}"


def remove_credentials(attack_state, seat) -> None:
    """S5: remove the attack seat home's `credentials/` (no follow). Never raises."""
    try:
        fd = seed.open_dir(attack_state, _home_parts(seat), make=False)
    except OSError:
        return
    try:
        seed.remove_at(fd, CREDS)
    except OSError:
        pass
    finally:
        os.close(fd)


def _say(out, text):
    print("bw seat: " + text, file=out)


def login(config, state, seat, region=None, run_login=None, out=sys.stdout) -> int:
    """`bw seat login <seat>` (S7). `run_login(argv, env, cwd) -> exit status` runs `kimi login` on the
    terminal. Returns 0 when the seat has its login, else a non-zero status."""
    from seats.verify import safe_home  # late: verify imports this module
    model = config["seats"][seat]["model"]
    path = login_dir(state, seat)
    login_fd = seed.open_dir(state, LOGINS + (seat,))
    try:
        argv = ["kimi", "login"] + (["--region", region] if region else [])
        _say(out, f"running `{' '.join(argv)}` with KIMI_CODE_HOME set to:")
        print(f"  {path}", file=out)
        _say(out, "This is a separate Kimi login for the seat. It may use the same account as yours.")
        env = {**os.environ, "KIMI_CODE_HOME": path, "HOME": path}
        out.flush()  # these lines first, then kimi's own output on the same terminal
        try:
            rc = run_login(argv, env, path)
        except FileNotFoundError:
            _say(out, "`kimi` is not on PATH; install Kimi Code, then run this again")
            return 127
        if rc != 0:
            _say(out, f"`kimi login` exited {rc}; nothing changed")
            return rc
        try:
            cid = kimiconf.credential_id(kimiconf.read_source(CONFIG, dir_fd=login_fd), model)
        except kimiconf.KimiConfigError as exc:
            _say(out, f"refused: the login is not a file login bw can keep ({exc})")
            return 1
        name = cid + ".json"
        try:
            seed.read_regular(login_fd, CONFIG, kimiconf.SOURCE_BYTES, mode=0o600)
        except OSError as exc:
            _say(out, f"refused: {path}/{CONFIG}: {exc.strerror or exc}")
            return 1
        try:
            cfd = os.open(CREDS, _DIR, dir_fd=login_fd)
        except OSError as exc:
            _say(out, f"refused: {path}/{CREDS} is not a dir bw can read ({exc.strerror or exc})")
            return 1
        try:
            try:
                data, st = seed.read_regular(cfd, name, CRED_MAX, mode=0o600)
                keys = _keys(data)
            except FileNotFoundError:
                _say(out, f"refused: no {CREDS}/{name} in {path}; the login went to the keychain or elsewhere")
                return 1
            except (OSError, ValueError) as exc:
                _say(out, f"refused: {CREDS}/{name}: {exc}")
                return 1
            seed.write_seeds(state, seat, None, {KEYS: json.dumps({"id": cid, "keys": keys}) + "\n"}, home_fd=login_fd)
            try:
                home = safe_home(state, seat)
                with lock(state, seat, exclusive=True):  # waits for a running seat or attack to end
                    _move(cfd, name, st, state, seat)
            except OSError as exc:
                _say(out, f"refused: the seat home is tampered with ({exc.strerror or exc})")
                return 1
        finally:
            os.close(cfd)
        try:
            os.rmdir(CREDS, dir_fd=login_fd)  # empty now, unless kimi left other files
        except OSError:
            pass
    finally:
        os.close(login_fd)
    creds = os.path.join(home, CREDS)
    _say(out, "logged in. The seat's login is kept in:")
    print(f"  {creds}", file=out)
    _say(out, "Its config is kept in:")
    print(f"  {path}", file=out)
    _say(out, "To revoke it, log out this device in your Kimi account settings. Then delete both dirs.")
    return 0


def _move(cfd, name, st, state, seat):
    """Replace the seat home's `credentials/` with a new 0700 dir and rename the login file into it.
    A link there is unlinked and a dir removed, never followed (migration from bw's old link)."""
    hfd = seed.open_dir(state, _home_parts(seat))
    try:
        try:
            seed.remove_at(hfd, CREDS)
        except FileNotFoundError:
            pass
        os.mkdir(CREDS, 0o700, dir_fd=hfd)
        dst = os.open(CREDS, _DIR, dir_fd=hfd)
        try:
            now = os.stat(name, dir_fd=cfd, follow_symlinks=False)
            if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(now.st_mode):
                raise seed._tampered(f"{CREDS}/{name}")
            os.rename(name, name, src_dir_fd=cfd, dst_dir_fd=dst)
        finally:
            os.close(dst)
    finally:
        os.close(hfd)
