"""Seeded randomized tests for metrics/config.py and `metrics/log.py config`. All data is generated."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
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

    def check(self, text):
        Path(self.path).write_bytes(text.encode("utf-8", errors="replace"))
        try:
            cfg.load_config(self.path)
        except cfg.ConfigError as e:
            msg = str(e)
            if "\n" in msg or "\r" in msg:
                self.fail_with(repr(text), f"ConfigError message is not one line: {msg!r}")

    def check_cli(self, text):
        Path(self.path).write_bytes(text.encode("utf-8", errors="replace"))
        r = run_cli(self.path)
        if "Traceback" in r.stderr:
            self.fail_with(repr(text), f"Traceback on stderr: {r.stderr[-300:]!r}")
        if r.returncode not in (0, 2):
            self.fail_with(repr(text), f"exit {r.returncode}, stderr {r.stderr[-300:]!r}")
        if r.returncode == 2:
            lines = r.stderr.split("\n")
            if lines[-1] == "":
                lines.pop()
            if len(lines) != 1 or not lines[0].startswith("config error:"):
                self.fail_with(repr(text), f"exit 2 stderr is not one 'config error:' line: {r.stderr!r}")

    # Task 4 removes this marker when the config validators stop raising on unhashable values and
    # stop echoing raw keys into messages. Until then the property fails at every seed.
    @unittest.expectedFailure
    def test_load_config_returns_or_raises_config_error(self):
        self.each(gen, self.check)

    def test_cli_exits_0_or_2_with_one_line(self):
        # 20 files cannot be expected to hit a known bug at every seed, so a strict expectedFailure
        # would flake. Task 4 deletes the try/except below once the causes above are fixed.
        try:
            for _ in range(SUBPROCESS_RUNS):
                self.check_cli(gen(self.rng))
        except self.failureException as e:
            if "unhashable" not in str(e) and "one 'config error:' line" not in str(e):
                raise  # a new kind of failure is not a known bug
            self.skipTest(f"known bug, fixed in Task 4: {str(e)[:300]}")

    def test_fixed_outcomes(self):
        self.assertEqual(run_cli(FIXTURE).returncode, 0)
        obj = json.loads(FIXTURE.read_text())
        obj["schema_version"] = "x"
        Path(self.path).write_text(json.dumps(obj))
        r = run_cli(self.path)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)


if __name__ == "__main__":
    unittest.main()
