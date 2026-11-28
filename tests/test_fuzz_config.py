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
# The shipped example config is a seed too: it holds the schema 3 keys the small fixture does not.
EXAMPLE = ROOT / "balancewheel.example.json"
SEEDS = (FIXTURE, EXAMPLE)
LOG = ROOT / "metrics" / "log.py"
SUBPROCESS_RUNS = 20


def gen(rng):
    text = rng.choice(SEEDS).read_text()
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
        err = r.stderr
        if "Traceback" in err:
            self.fail_with(repr(text), f"Traceback on stderr: {err[-300:]!r}")
        if r.returncode == 0:
            return
        if r.returncode != 2:
            self.fail_with(repr(text), f"exit {r.returncode}, stderr {err[-300:]!r}")
        lines = err.rstrip("\n").split("\n") if err else []
        if not (len(lines) == 1 and lines[0].startswith("config error:")):
            self.fail_with(repr(text), f"exit 2 stderr is not one 'config error:' line: {err!r}")

    def test_load_config_returns_or_raises_config_error(self):
        self.each(gen, self.check)

    def test_cli_exits_0_or_2_with_one_line(self):
        # 20 files only, as specified.
        self.each(gen, self.check_cli, runs=SUBPROCESS_RUNS)

    def test_fixed_outcomes(self):
        for seed in SEEDS:
            self.assertEqual(run_cli(seed).returncode, 0, seed.name)
        obj = json.loads(FIXTURE.read_text())
        obj["schema_version"] = "x"
        Path(self.path).write_text(json.dumps(obj))
        r = run_cli(self.path)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.rstrip("\n").split("\n")), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)


if __name__ == "__main__":
    unittest.main()
