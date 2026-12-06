"""paths.py — where lead state lives, and how lead code finds the config loader."""
import contextlib
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "metrics"))
import config as _config  # noqa: E402  (metrics/config.py; stdlib-only loader)

load_config = _config.load_config
freeze_config = _config.freeze_config
ConfigError = _config.ConfigError


def state_dir(config=None):
    """BW_STATE_DIR wins (tests, statusline hooks); otherwise the config's state_dir."""
    env = os.environ.get("BW_STATE_DIR")
    if env:
        return os.path.realpath(env)
    return (config or load_config())["state_dir"]


def _umask():
    m = os.umask(0)
    os.umask(m)
    return m


def write_json_atomic(path, obj):
    """Temp file in the same directory, then rename: readers never see a partial file. The temp file has a
    random name and is created exclusively (mkstemp), so a link or FIFO planted at a guessable name is never
    followed (a state dir can lie inside a lead's write grant)."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        os.fchmod(fd, 0o666 & ~_umask())  # the mode open() gave before: a user-chosen output stays readable
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


class locked_dir:
    """An exclusive flock on <dir>/.lock for a read-modify-write across processes."""

    def __init__(self, d):
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, ".lock")

    def __enter__(self):
        import fcntl
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        os.close(self.fd)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def guarded(lead):
    """True for a lead that runs behind `bw guard`: autonomy "guard" set in the config (a legacy
    lead never is). Here, a leaf module, so lead.runner and lead.verify import it without a cycle."""
    return lead.get("autonomy_source", "legacy") != "legacy" and lead.get("autonomy") == "guard"
