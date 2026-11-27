import json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "metrics"))
import config as cfg  # noqa: E402

FIXTURE = HERE / "fixtures" / "config.json"


def write(tmp, obj):
    p = Path(tmp) / "config.json"
    p.write_text(json.dumps(obj))
    return str(p)


def load_fixture():
    with open(FIXTURE) as f:
        return json.load(f)


class LoadConfig(unittest.TestCase):
    def test_fixture_loads_with_defaults_and_absolute_paths(self):
        c = cfg.load_config(str(FIXTURE))
        self.assertEqual(c["schema_version"], 1)
        self.assertTrue(os.path.isabs(c["state_dir"]))
        self.assertEqual(c["metrics_log"], os.path.join(c["state_dir"], "metrics.jsonl"))
        self.assertEqual(c["watches"]["bloat_total"], 30)
        self.assertEqual(c["watches"]["redundant_window_panels"], 10)
        self.assertTrue(c["seats"]["alpha"]["enabled"])
        self.assertEqual(c["seats"]["alpha"]["roles"], ["review"])
        self.assertEqual(c["seats"]["alpha"]["args"], [])

    def test_env_var_overrides_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = write(tmp, load_fixture())
            os.environ["BALANCEWHEEL_CONFIG"] = p
            try:
                self.assertEqual(cfg.config_path(), p)
            finally:
                del os.environ["BALANCEWHEEL_CONFIG"]

    def test_unknown_top_level_key_names_key_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["metric_log"] = "x"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("metric_log", str(e.exception))

    def test_unknown_seat_key_names_key_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["efort"] = "high"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.efort", str(e.exception))

    def test_unknown_runtime_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["runtime"] = "mystery"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.runtime", str(e.exception))

    def test_effort_rejected_for_agy_and_claude_code(self):
        for rt in ("agy", "claude-code"):
            with tempfile.TemporaryDirectory() as tmp:
                obj = load_fixture()
                obj["seats"]["alpha"].update({"runtime": rt, "effort": "high"})
                with self.assertRaises(cfg.ConfigError) as e:
                    cfg.load_config(write(tmp, obj))
                self.assertIn("seats.alpha.effort", str(e.exception))

    def test_effort_level_validated_per_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture()
            obj["seats"]["alpha"].update({"runtime": "pi", "effort": "max"})
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("xhigh", str(e.exception))

    def test_bad_seat_name_and_bad_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["Bad Name"] = obj["seats"]["alpha"]
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(write(tmp, obj))
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["roles"] = ["review", "qa"]
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.roles", str(e.exception))

    def test_types_are_checked_not_coerced(self):
        for patch, key in (({"schema_version": True}, "schema_version"), ({"state_dir": None}, "state_dir"),
                           ({"watches": {"bloat_total": True}}, "watches.bloat_total"),
                           ({"watches": {"redundant_min_panels": 0}}, "redundant_min_panels")):
            with tempfile.TemporaryDirectory() as tmp:
                obj = load_fixture(); obj.update(patch)
                with self.assertRaises(cfg.ConfigError) as e:
                    cfg.load_config(write(tmp, obj))
                self.assertIn(key, str(e.exception))

    def test_json_syntax_error_reports_line_and_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text('{"seats": {,}}')
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertRegex(str(e.exception), r"line \d+ column \d+")

    def _raw_with(self, old, new):
        raw = FIXTURE.read_text()
        self.assertEqual(raw.count(old), 1)
        return raw.replace(old, new)

    def test_duplicate_top_level_key(self):
        # the fixture has no "tools" key, so "state_dir" stands in
        raw = self._raw_with('"state_dir": "/work/state/balancewheel"',
                             '"state_dir": "/work/a", "state_dir": "/work/state/balancewheel"')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text(raw)
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertIn("state_dir", str(e.exception))
            self.assertIn("duplicate key", str(e.exception))

    def test_duplicate_nested_key(self):
        raw = self._raw_with('"runtime": "codex",', '"runtime": "codex", "runtime": "pi",')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text(raw)
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertIn("runtime", str(e.exception))
            self.assertIn("duplicate key", str(e.exception))

    def test_log_config_duplicate_exits_2(self):
        import subprocess
        log_py = str(HERE.parent / "metrics" / "log.py")

        def run_log(path):
            return subprocess.run([sys.executable, log_py, "config"], capture_output=True, text=True,
                                  env=dict(os.environ, BALANCEWHEEL_CONFIG=str(path)))
        raw = self._raw_with('"runtime": "codex",', '"runtime": "codex", "runtime": "pi",')
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"; good.write_text(FIXTURE.read_text())
            bad = Path(tmp) / "bad.json"; bad.write_text(raw)
            self.assertEqual(run_log(good).returncode, 0)
            r = run_log(bad)
            self.assertEqual(r.returncode, 2)
            self.assertIn("duplicate key", r.stderr)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)
            self.assertNotIn("Traceback", r.stderr)

    def test_example_config_is_valid(self):
        c = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))
        self.assertGreaterEqual(len(c["seats"]), 3)


class FoundByRandomizedTests(unittest.TestCase):
    """Smallest inputs the randomized tests found. Task 4 fixes each and removes its marker."""

    def seat_config(self, tmp, **seat):
        obj = load_fixture()
        obj["seats"]["alpha"].update(seat)
        return write(tmp, obj)

    @unittest.expectedFailure  # Task 4: TypeError (unhashable list) in the runtime check
    def test_list_runtime_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.seat_config(tmp, runtime=[]))

    @unittest.expectedFailure  # Task 4: TypeError (unhashable list) in the effort check
    def test_list_effort_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.seat_config(tmp, effort=[]))

    @unittest.expectedFailure  # Task 4: an unknown key with a newline splits the message over two lines
    def test_unknown_key_with_a_newline_gives_a_one_line_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(self.seat_config(tmp, **{"mo\ndel": 1}))
        self.assertNotIn("\n", str(cm.exception))

    @unittest.expectedFailure  # Task 4: a seat name with a newline splits the message over two lines
    def test_bad_seat_name_with_a_newline_gives_a_one_line_message(self):
        obj = load_fixture()
        obj["seats"]["al\npha"] = obj["seats"].pop("alpha")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(write(tmp, obj))
        self.assertNotIn("\n", str(cm.exception))

    @unittest.expectedFailure  # Task 4: the CLI prints a Traceback and exits 1 for a list runtime
    def test_cli_list_runtime_exits_2_with_one_line(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            p = self.seat_config(tmp, runtime=[])
            r = subprocess.run([sys.executable, str(HERE.parent / "metrics" / "log.py"), "config"],
                               env=dict(os.environ, BALANCEWHEEL_CONFIG=p), capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.strip().split("\n")), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)


if __name__ == "__main__":
    unittest.main()
