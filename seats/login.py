"""The seat's own login, for a CLI whose login is one file (kimi): `bw seat login`, the check before
each run, and the copy the seat attack works on.

bw never links, copies, or writes the user's own kimi login. `bw seat login <id>` runs `kimi login`
(device code, interactive, not sandboxed) with `KIMI_CODE_HOME`, `HOME`, and the cwd set to a NEW dir
`<state>/seats/logins/.new-<id>-<hex>`. Kimi writes its `config.toml` and `credentials/<cred id>.json`
there. bw validates all of it in that dir, then publishes it under the exclusive login lock: the
config and two records go to `<state>/seats/logins/<id>` (the config is the seat's seed source), and
the one file its `oauth.key` names goes to the seat home's `credentials/`, where the seat refreshes
its own token. A login that fails or is refused before the publish leaves the old login as it was.

Every read and write here goes through dir fds opened with O_NOFOLLOW from the state root
(`seed.open_dir`), and a credential is read only as one regular file of this user's, with one link,
under CRED_MAX (`seed.read_regular`). The login is bound to the account it was made for (ACCOUNT):
a token for another account is refused before every run and in the attack's copy in and copy back.
No message holds file bytes or claim values.

One writer per seat login (S4): a real run holds `<state>/seats/login-locks/<id>.lock` EXCLUSIVE from
its credential check to the CLI's exit (one kimi run at a time per seat: runs in two worktrees share
the seat home's `credentials/`); the attack holds it exclusive from the copy-in to the copy-back, and
`bw seat login` holds it exclusive while it publishes. The lock is per state dir, so the attack's own
runs (on the attack's state dir) never wait on it.
"""
import contextlib
import base64
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time

from seats import kimiconf, seed

LOGINS = ("seats", "logins")
LOCKS = ("seats", "login-locks")
CREDS = "credentials"
CONFIG = "config.toml"
KEYS = "credentials.keys.json"  # {"id": <cred id>, "keys": [top-level keys at login]}: the copy-back's check
# The account the login belongs to (M1): these claims of both tokens, read at `bw seat login`. A seat
# could write another account's token (same keys) into its own login file; every check below refuses
# a token whose claims differ. The signature is not verified: a forged token fails at Kimi's server,
# and this check only stops a swap. No message holds a token or a claim value.
ACCOUNT = "credentials.account.json"
ACCOUNT_CLAIMS = ("iss", "sub", "user_id", "client_id")
TOKENS = ("access_token", "refresh_token")
LOCK_WAIT_S = 120  # a wait for the login lock ends here (a stuck run, or a lead that holds it)
LOGIN_ENV = ("PATH", "LANG", "TERM")  # with LC_*: all of the user's env that `kimi login` gets
CRED_MAX = 16 * 1024
NO_SEAT_LOGIN = "no seat login"
TAMPERED = "seat home tampered"  # seats.verify.TAMPERED: the first words of a tampered reason
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_SCALARS = (str, int, float, bool, type(None))
_B64URL = re.compile(r"[A-Za-z0-9_-]+")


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
    """Why the seat cannot use its login now, else None (n14): `hint(seat)` when it has none (no login
    dir or config, no credentials dir, no file at the name, bw's old link there, or no account record),
    `seat home tampered: <name>` when a file is there but is not one bw accepts (a FIFO, a dir, a hard
    link, too big, not JSON, another account's token; a non-dir `credentials`; a bad account record).
    A config that cannot name the file is left to the seed's config error. Nothing here blocks: the
    file is read with O_NONBLOCK, bounded (`seed.read_regular`)."""
    try:
        cid = kimiconf.credential_id(read_config(state, seat), model)
    except kimiconf.KimiConfigError as exc:
        return hint(seat) if str(exc) == NO_SEAT_LOGIN else None
    name = cid + ".json"
    try:
        fd = seed.open_dir(state, _home_parts(seat, CREDS), make=False)
    except FileNotFoundError:
        return hint(seat)
    except OSError:  # a link (bw's old link to the user's login: no login yet) or not a dir (tampered)
        try:
            linked = stat.S_ISLNK(os.lstat(os.path.join(state, *_home_parts(seat, CREDS))).st_mode)
        except OSError:
            linked = False
        return hint(seat) if linked else f"{TAMPERED}: {CREDS}"
    try:
        try:
            if stat.S_ISLNK(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                return hint(seat)  # bw's old link to the user's login, before the seat had its own
            data, _ = seed.read_regular(fd, name, CRED_MAX)
        except FileNotFoundError:
            return hint(seat)
        except OSError:
            return f"{TAMPERED}: {CREDS}/{name}"
    finally:
        os.close(fd)
    try:
        account = recorded_account(state, seat)
    except NoLogin:
        return hint(seat)
    except OSError:
        return f"{TAMPERED}: {ACCOUNT}"
    try:
        check_account(data, account)
    except ValueError:
        return f"{TAMPERED}: {CREDS}/{name}"
    return None


@contextlib.contextmanager
def lock(state, seat, exclusive, wait=True):
    """Hold the seat login's lock for the `with` body. Yields True when taken. Yields False (the body
    then must not use the login) at once without `wait`, or after LOCK_WAIT_S seconds with `wait`.
    The wait starts before the open. The lock file is opened with O_NOFOLLOW and O_NONBLOCK and must
    be a regular file: a link, a FIFO, or a dir there raises Tampered (never a block, never a follow)."""
    deadline = time.monotonic() + (LOCK_WAIT_S if wait else 0)
    name = f"{seat}.lock"
    dfd = seed.open_dir(state, LOCKS)
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o600,
                         dir_fd=dfd)
        except OSError:
            raise seed._tampered(f"login-locks/{name}") from None
    finally:
        os.close(dfd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise seed._tampered(f"login-locks/{name}")
        how = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
        while True:
            try:
                fcntl.flock(fd, how)
                taken = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    taken = False
                    break
                time.sleep(0.1)
        yield taken
    finally:
        os.close(fd)  # closing releases the flock


def check_run(state, seat, home, cid) -> None:
    """S8, before each run: the seat home's `credentials/` is a real dir that holds `<cid>.json`, a
    regular file of this user's with one link, whose tokens belong to the account recorded at login
    (M1). It never removes an entry: kimi may have left a token-refresh temp file there. An extra regular file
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
            data, _ = seed.read_regular(fd, name, CRED_MAX)
        except FileNotFoundError:
            raise NoLogin(name) from None
        except OSError:
            raise seed._tampered(f"{CREDS}/{name}") from None
    finally:
        os.close(fd)
    account = recorded_account(state, seat)
    try:
        check_account(data, account)
    except ValueError:
        raise seed._tampered(f"{CREDS}/{name}") from None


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


def _claims(token):
    """The payload claims of a JWT, decoded WITHOUT checking its signature. ValueError otherwise."""
    parts = token.split(".") if isinstance(token, str) else []
    if len(parts) != 3 or not all(_B64URL.fullmatch(p) for p in parts[:2]):
        raise ValueError("a token is not a JWT")
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError("a token's claims cannot be read") from None
    if not isinstance(claims, dict):
        raise ValueError("a token's claims cannot be read")
    return claims


def account_of(data) -> dict:
    """The account a login file belongs to: ACCOUNT_CLAIMS of its access token, which its refresh
    token must share. ValueError (a short reason, no values) otherwise."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValueError("not a UTF-8 JSON object") from None
    if not isinstance(obj, dict):
        raise ValueError("not a UTF-8 JSON object")
    found = []
    for name in TOKENS:
        claims = _claims(obj.get(name))
        acct = {k: claims.get(k) for k in ACCOUNT_CLAIMS}
        if not all(isinstance(v, (str, int)) and not isinstance(v, bool) and v != "" for v in acct.values()):
            raise ValueError("a token has no account claims")
        found.append(acct)
    if found[0] != found[1]:
        raise ValueError("the tokens belong to two accounts")
    return found[0]


def check_account(data, account) -> None:
    """ValueError when the login file's tokens do not belong to `account`."""
    if account_of(data) != account:
        raise ValueError("the login belongs to another account")


def recorded_account(state, seat) -> dict:
    """The account recorded at `bw seat login`. NoLogin when there is none, Tampered when it is not
    one regular JSON file with exactly ACCOUNT_CLAIMS."""
    try:
        fd = seed.open_dir(state, LOGINS + (seat,), make=False)
    except FileNotFoundError:
        raise NoLogin(ACCOUNT) from None
    try:
        try:
            data, _ = seed.read_regular(fd, ACCOUNT, CRED_MAX)
        except FileNotFoundError:
            raise NoLogin(ACCOUNT) from None
        except OSError:
            raise seed._tampered(ACCOUNT) from None
    finally:
        os.close(fd)
    try:
        rec = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise seed._tampered(ACCOUNT) from None
    if not isinstance(rec, dict) or sorted(rec) != sorted(ACCOUNT_CLAIMS):
        raise seed._tampered(ACCOUNT)
    return rec


def _remove_leftovers(fd, name):
    """Remove every entry but `name` (None: every entry) under the open dir `fd`, never following a
    link. Only under the EXCLUSIVE login lock, or in `bw seat login` before kimi writes its login."""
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
    in `credentials/` are removed, but only after the named file was read and checked. Returns the
    record the copy-back checks. Raises NoLogin when
    the seat has no credential, Tampered or seed.Unsafe on a hostile file (no attack runs then)."""
    name = kimiconf.credential_id(seed_text, model) + ".json"
    try:
        fd = seed.open_dir(state, _home_parts(seat, CREDS), make=False)
    except FileNotFoundError:
        raise NoLogin(name) from None
    try:
        try:
            data, st = seed.read_regular(fd, name, CRED_MAX)
        except FileNotFoundError:
            raise NoLogin(name) from None
        account = recorded_account(state, seat)
        try:
            check_account(data, account)  # M1: never attack (or copy back) another account's login
        except ValueError:
            raise seed._tampered(f"{CREDS}/{name}") from None
        _remove_leftovers(fd, name)  # only once the named file is the seat's login (n2)
    finally:
        os.close(fd)
    login_files = {CONFIG: seed_text, ACCOUNT: json.dumps(account, sort_keys=True) + "\n"}
    for parts, files in ((LOGINS + (seat,), login_files), (_home_parts(seat, CREDS), {name: data})):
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
        try:
            check_account(data, recorded_account(state, seat))
        except (NoLogin, OSError):
            raise ValueError("the login's account record cannot be read") from None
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


def remove_secrets(attack_state, seat, names) -> None:
    """S5: remove each of `names` (the runtime's secret names: kimi's credentials/, oauth/, and its
    config) from the attack's seat home, never following a link. Never raises; a name it could not
    remove is a short line on stderr (no bytes), so a token copy is never left behind in silence."""
    home = os.path.join(attack_state, *_home_parts(seat))
    try:
        fd = seed.open_dir(attack_state, _home_parts(seat), make=False)
    except FileNotFoundError:
        return
    except Exception:
        failed = list(names)
    else:
        failed = []
        try:
            for name in names:
                try:
                    seed.remove_at(fd, name)
                except FileNotFoundError:
                    pass
                except Exception:
                    failed.append(name)
        finally:
            os.close(fd)
    if failed:
        print(f"bw seat: {seat}: could not remove {', '.join(failed)} from the attack home; delete {home} "
              "by hand", file=sys.stderr)


def remove_attack_login(attack_state, seat) -> None:
    """S5, n6: remove the attack's copy of the seat login dir (`<attack state>/seats/logins/<seat>`: the
    generated config holds the provider's api_key, and the account record). Never follows a link and
    never raises; a dir it could not remove is a short line on stderr."""
    try:
        fd = seed.open_dir(attack_state, LOGINS, make=False)
    except FileNotFoundError:
        return
    except Exception:
        fd = None
    try:
        if fd is not None:
            seed.remove_at(fd, seat)
        else:
            raise OSError("the logins dir is a link or not a dir")
    except FileNotFoundError:
        pass
    except Exception:
        print(f"bw seat: {seat}: could not remove the attack's login copy; delete "
              f"{os.path.join(attack_state, *LOGINS, seat)} by hand", file=sys.stderr)
    finally:
        if fd is not None:
            os.close(fd)


def _say(out, text):
    print("bw seat: " + text, file=out)


NEW_PREFIX = ".new-"  # `bw seat login` runs kimi in `logins/.new-<seat>-<hex>`; a seat id never starts with "."
_NEW = re.compile(r"\.new-[a-z0-9-]+-[0-9a-f]{16}")
LOGIN_FILES = (KEYS, ACCOUNT, CONFIG)  # what a seat login dir holds; the config goes last (it names the file)


def _remove_stale_new(logins_fd, seat):
    """Remove the new-login dirs a crashed `bw seat login <seat>` left (one may hold a token). A dir
    whose flock another login holds is still in use and stays."""
    for entry in os.listdir(logins_fd):
        if not (entry.startswith(f"{NEW_PREFIX}{seat}-") and _NEW.fullmatch(entry)):
            continue
        try:
            fd = os.open(entry, _DIR, dir_fd=logins_fd)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            seed.remove_at(logins_fd, entry)
        except OSError:
            pass
        finally:
            os.close(fd)


def _write_new(dir_fd, name, text):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        view = memoryview(text.encode("utf-8"))
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


class _Refused(Exception):
    """`bw seat login` stops before it publishes anything: the message, and the exit status."""

    def __init__(self, msg, rc=1):
        super().__init__(msg)
        self.rc = rc


def _validate(new_fd, path, model):
    """Everything bw keeps of the new login in `new_fd`, checked before anything is published: the
    config names a file login (`oauth.storage`, the credential id) and makes a seat config, and the
    named file is one regular file with scalar keys and the claims of one account. Returns (cred id,
    the creds dir fd, the file's fstat, the record files). Raises _Refused."""
    try:
        text = kimiconf.read_source(CONFIG, dir_fd=new_fd)
        cid = kimiconf.credential_id(text, model)
        kimiconf.seat_config(text, model)  # an unknown provider key is refused here, not at the first run
    except kimiconf.KimiConfigError as exc:
        raise _Refused(f"refused: the login is not a file login bw can keep ({exc})") from None
    try:
        seed.read_regular(new_fd, CONFIG, kimiconf.SOURCE_BYTES, mode=0o600)
    except OSError as exc:
        raise _Refused(f"refused: {path}/{CONFIG}: {exc.strerror or exc}") from None
    name = cid + ".json"
    try:
        cfd = os.open(CREDS, _DIR, dir_fd=new_fd)
    except FileNotFoundError:
        raise _Refused(f"refused: no {CREDS}/{name} in {path}; the login went to the keychain or elsewhere") from None
    except OSError as exc:
        raise _Refused(f"refused: {path}/{CREDS} is not a dir bw can read ({exc.strerror or exc})") from None
    try:
        data, st = seed.read_regular(cfd, name, CRED_MAX, mode=0o600)
        keys = _keys(data)
        account = account_of(data)  # M1: the login is bound to this account from now on
    except FileNotFoundError:
        os.close(cfd)
        raise _Refused(f"refused: no {CREDS}/{name} in {path}; the login went to the keychain or elsewhere") from None
    except (OSError, ValueError) as exc:
        os.close(cfd)
        raise _Refused(f"refused: {CREDS}/{name}: {exc}") from None
    records = {KEYS: json.dumps({"id": cid, "keys": keys}) + "\n", ACCOUNT: json.dumps(account, sort_keys=True) + "\n"}
    return cid, cfd, st, records


def _same_file(fd, name, st):
    """Tampered unless `name` under `fd` is still the regular file `st` names (no follow)."""
    try:
        now = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        raise seed._tampered(f"{CREDS}/{name}") from None
    if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(now.st_mode):
        raise seed._tampered(f"{CREDS}/{name}")


DEFAULT_REGION = "global"  # `kimi login --region`: global is kimi.ai, mainland-cn is kimi.com


def login(config, state, seat, region=None, run_login=None, out=sys.stdout) -> int:
    """`bw seat login <seat>` (S7, n1). `run_login(argv, env, cwd) -> exit status` runs `kimi login` on
    the terminal, in a NEW dir `<state>/seats/logins/.new-<seat>-<hex>` (0700, flocked while in use).
    Everything is validated there. Then, under the EXCLUSIVE login lock, the new login is published:
    the credential into the seat home and the records and config into the login dir, by renames
    through dir fds; old files go only after the new ones are in place. Before the publish the old
    login is never touched, and the new dir is removed on every exit. Returns 0 when the seat has its
    new login, else a non-zero status."""
    from seats.verify import safe_home  # late: verify imports this module
    model = config["seats"][seat]["model"]
    logins = os.path.join(state, *LOGINS)
    try:
        logins_fd = seed.open_dir(state, LOGINS)
    except OSError as exc:
        _say(out, f"refused: {logins} is tampered with ({exc.strerror or exc}); nothing changed")
        return 1
    new = f"{NEW_PREFIX}{seat}-{secrets.token_hex(8)}"
    new_fd = None
    try:
        try:
            _remove_stale_new(logins_fd, seat)
            os.mkdir(new, 0o700, dir_fd=logins_fd)
            new_fd = os.open(new, _DIR, dir_fd=logins_fd)
            fcntl.flock(new_fd, fcntl.LOCK_EX)  # in use: another login's stale sweep keeps it
        except OSError as exc:
            _say(out, f"refused: cannot make a new login dir in {logins} ({exc.strerror or exc}); nothing changed")
            return 1
        path = os.path.join(logins, new)
        return _login_in(config, state, seat, model, region, run_login, out, new_fd, path, safe_home)
    finally:
        if new_fd is not None:
            try:
                seed.remove_at(logins_fd, new)
            except FileNotFoundError:
                pass
            except OSError:
                _say(out, f"could not remove {os.path.join(logins, new)}; delete it by hand")
            os.close(new_fd)
        os.close(logins_fd)


def _login_in(config, state, seat, model, region, run_login, out, new_fd, path, safe_home):
    if region is None:  # kimi's own default is mainland-cn (kimi.com); bw never reads the user's kimi home
        region = DEFAULT_REGION
        _say(out, f"region {region} (kimi.ai); for a kimi.com account, run this again with --region mainland-cn")
    argv = ["kimi", "login", "--region", region]
    _say(out, f"running `{' '.join(argv)}` with KIMI_CODE_HOME set to:")
    print(f"  {path}", file=out)
    _say(out, "This is a separate Kimi login for the seat. It may use the same account as yours.")
    env = {k: v for k, v in os.environ.items() if k in LOGIN_ENV or k.startswith("LC_")}
    env.update({"KIMI_CODE_HOME": path, "HOME": path})  # never the user's own kimi home
    out.flush()  # these lines first, then kimi's own output on the same terminal
    try:
        rc = run_login(argv, env, path)
    except FileNotFoundError:
        _say(out, "`kimi` is not on PATH; install Kimi Code, then run this again; nothing changed")
        return 127
    if rc != 0:
        _say(out, f"`kimi login` exited {rc}; nothing changed")
        return rc
    try:
        cid, cfd, st, records = _validate(new_fd, path, model)
    except _Refused as exc:
        _say(out, f"{exc}; nothing changed")
        return exc.rc
    name = cid + ".json"
    try:
        try:
            for rec, text in records.items():
                _write_new(new_fd, rec, text)
            home = safe_home(state, seat)
        except OSError as exc:
            _say(out, f"refused: {exc.strerror or exc}; nothing changed")
            return 1
        try:
            with lock(state, seat, exclusive=True) as held:  # waits for a running seat or attack
                if not held:
                    _say(out, f"busy: a kimi seat run or `bw seat verify` held the seat login for over "
                              f"{LOCK_WAIT_S} s; the new login was discarded; nothing changed; run this again later")
                    return 1
                try:
                    _same_file(cfd, name, st)  # the file read above, before any old file goes
                except OSError as exc:
                    _say(out, f"refused: the new login changed after bw read it ({exc}); nothing changed")
                    return 1
                _publish(state, seat, new_fd, cfd, name, st)
        except OSError as exc:
            _say(out, f"the new login could not be put in place ({exc.strerror or exc}); "
                      f"run `bw seat login {seat}` again")
            return 1
    finally:
        os.close(cfd)
    creds = os.path.join(home, CREDS)
    _say(out, "logged in. The seat's login is kept in:")
    print(f"  {creds}", file=out)
    _say(out, "Its config is kept in:")
    print(f"  {login_dir(state, seat)}", file=out)
    _say(out, "To revoke it, log out this device in your Kimi account settings. Then delete both dirs.")
    return 0


def _creds_dir(hfd):
    """A dir fd on the seat home's `credentials/`, a real 0700 dir. bw's old link there (or any other
    non-dir) is unlinked, never followed, and a new dir is made (migration)."""
    try:
        st = os.stat(CREDS, dir_fd=hfd, follow_symlinks=False)
    except FileNotFoundError:
        st = None
    if st is not None and not stat.S_ISDIR(st.st_mode):
        seed.remove_at(hfd, CREDS)
        st = None
    if st is None:
        os.mkdir(CREDS, 0o700, dir_fd=hfd)
    fd = os.open(CREDS, _DIR, dir_fd=hfd)
    try:
        os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _publish(state, seat, new_fd, cfd, name, st):
    """Under the EXCLUSIVE login lock: rename the new credential into the seat home's `credentials/`
    and the records and config into the login dir (each over the old name), then remove every other
    entry of both. Raises OSError; Tampered when the file renamed is not the one read."""
    hfd = seed.open_dir(state, _home_parts(seat))
    try:
        lfd = seed.open_dir(state, LOGINS + (seat,))
        try:
            dst = _creds_dir(hfd)
            try:
                for fd, n in ((dst, name),) + tuple((lfd, f) for f in LOGIN_FILES):
                    try:
                        old = os.stat(n, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISDIR(old.st_mode):  # a rename never replaces a dir
                        seed.remove_at(fd, n)
                os.rename(name, name, src_dir_fd=cfd, dst_dir_fd=dst)
                _same_file(dst, name, st)
                for f in LOGIN_FILES:
                    os.rename(f, f, src_dir_fd=new_fd, dst_dir_fd=lfd)
                _remove_leftovers(dst, name)
                for entry in os.listdir(lfd):
                    if entry not in LOGIN_FILES:
                        seed.remove_at(lfd, entry)
            finally:
                os.close(dst)
        finally:
            os.close(lfd)
    finally:
        os.close(hfd)
