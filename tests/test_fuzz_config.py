"""Seeded randomized tests for metrics/config.py and `metrics/log.py config`. All data is generated."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "metrics"))
import config as cfg  # noqa: E402
import fuzzing  # noqa: E402

FIXTURE = HERE / "fixtures" / "config.json"
LOG = ROOT / "metrics" / "log.py"
SUBPROCESS_RUNS = 20


def gen(rng):
    text = FIXTURE.read_text()
    if rng.random() < 0.5:
        for _ in range(rng.randint(1, 3)):
            text = fuzzing.mutate(rng, text)
        return text
    obj = json.loads(text)
    for _ in range(rng.randint(1, 2)):
        obj = fuzzing.swap_types(rng, obj)
    return json.dumps(obj, ensure_ascii=rng.random() < 0.5)


def run_cli(path):
    env = dict(os.environ, BALANCEWHEEL_CONFIG=str(path))
    return subprocess.run([sys.executable, str(LOG), "config"], env=env, capture_output=True, text=True, timeout=30)


class FuzzConfig(fuzzing.FuzzCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "config.json")

    @staticmethod
    def newline_key_message(msg):
        """The one known multi-line shape: a key or seat name with a newline echoed raw into the message."""
        lines = msg.strip("\n").split("\n")
        return len(lines) >= 2 and (lines[-1].endswith(": unknown key") or ": seat name must match" in lines[-1])

    def check(self, text):
        Path(self.path).write_bytes(text.encode("utf-8", errors="replace"))
        try:
            cfg.load_config(self.path)
        except cfg.ConfigError as e:
            msg = str(e)
            if "\n" not in msg and "\r" not in msg:
                return None
            if "\r" not in msg and self.newline_key_message(msg):
                return "newline in key"
            self.fail_with(repr(text), f"ConfigError message is not one line: {msg!r}")
        except TypeError as e:
            tb = traceback.extract_tb(e.__traceback__)
            if "unhashable type" in str(e) and tb[-1].filename.endswith("config.py"):
                return "unhashable"
            raise
        return None

    def check_cli(self, text):
        Path(self.path).write_bytes(text.encode("utf-8", errors="replace"))
        r = run_cli(self.path)
        err = r.stderr
        lines = err.rstrip("\n").split("\n") if err else []
        if r.returncode == 0 and "Traceback" not in err:
            return None
        if "Traceback" in err:
            if r.returncode == 1 and lines[-1].startswith("TypeError: unhashable type") and "config.py" in err:
                return "unhashable"
            self.fail_with(repr(text), f"Traceback on stderr: {err[-300:]!r}")
        if r.returncode != 2:
            self.fail_with(repr(text), f"exit {r.returncode}, stderr {err[-300:]!r}")
        if len(lines) == 1 and lines[0].startswith("config error:"):
            return None
        if lines and lines[0].startswith("config error:") and self.newline_key_message(err):
            return "newline in key"
        self.fail_with(repr(text), f"exit 2 stderr is not one 'config error:' line: {err!r}")

    def test_load_config_returns_or_raises_config_error(self):
        # Two known causes (unhashable runtime/effort; a newline in a key echoed raw). Task 4 deletes the
        # known-shape filter in check() once they are fixed. Any other failure fails at once.
        self.each_known(gen, self.check, "unhashable runtime/effort, newline in a key")

    def test_cli_exits_0_or_2_with_one_line(self):
        # 20 files only, as specified. Same known shapes, filtered the same way.
        known = []
        for _ in range(SUBPROCESS_RUNS):
            label = self.check_cli(gen(self.rng))
            if label:
                known.append(label)
        if known:
            self.skipTest(f"known bug, fixed in Task 4: {len(known)} of {SUBPROCESS_RUNS} files hit {sorted(set(known))}")

    def test_fixed_outcomes(self):
        self.assertEqual(run_cli(FIXTURE).returncode, 0)
        obj = json.loads(FIXTURE.read_text())
        obj["schema_version"] = "x"
        Path(self.path).write_text(json.dumps(obj))
        r = run_cli(self.path)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.rstrip("\n").split("\n")), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)


if __name__ == "__main__":
    unittest.main()
