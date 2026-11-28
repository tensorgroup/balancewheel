"""Tests for metrics/config_diff.py. All data here is synthetic."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "metrics"))
import config_diff  # noqa: E402

SECRET = "sk-synthetic-not-a-real-key"


class ConfigDiff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)

    def write(self, name, obj):
        p = os.path.join(self.tmp, name)
        Path(p).write_text(obj if isinstance(obj, str) else json.dumps(obj))
        return p

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = config_diff.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_prints_key_paths_never_values(self):
        old = {"seats": {"a": {"model": "m1", "args": ["--key", "old-" + SECRET]}, "b": {"model": "m2"}},
               "plans": {"p": {"billing": "flat"}}}
        new = {"seats": {"a": {"model": "m3", "args": ["--key", SECRET]}, "c": {"model": "m2"}},
               "plans": {"p": {"billing": "flat"}}, "cockpit": {"port": 1}}
        code, out, err = self.run_main(self.write("old.json", old), self.write("new.json", new))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["+ cockpit", "~ seats.a.args", "~ seats.a.model", "- seats.b", "+ seats.c"])
        for value in (SECRET, "m1", "m3", "flat"):
            self.assertNotIn(value, out + err)

    def test_a_missing_old_file_is_a_first_setup(self):
        code, out, _ = self.run_main(os.path.join(self.tmp, "absent.json"), self.write("new.json", {"seats": {}}))
        self.assertEqual((code, out), (0, "+ seats\n"))

    def test_no_change_and_a_type_change(self):
        same = self.write("a.json", {"x": 1})
        self.assertEqual(self.run_main(same, same)[1], "no change\n")
        self.assertEqual(self.run_main(same, self.write("b.json", {"x": True}))[1], "~ x\n")
        self.assertEqual(self.run_main(same, self.write("c.json", {"x": 1.0}))[1], "~ x\n")

    def test_an_odd_key_prints_quoted_on_one_line(self):
        code, out, _ = self.run_main(self.write("a.json", {}), self.write("b.json", {"a.b\nc": 1}))
        self.assertEqual((code, out), (0, '+ "a.b\\nc"\n'))

    def test_a_bad_file_is_one_error_line_with_no_value(self):
        good = self.write("good.json", {})
        for name, text, why in (("bad.json", '{"k": "' + SECRET + '",}', "invalid JSON at line 1"),
                                ("list.json", '["' + SECRET + '"]', "the top level is not an object"),
                                ("deep.json", "[" * 200000 + "]" * 200000, "nested too deep"),
                                ("huge.json", '{"k": ' + "9" * 5000 + "}", "more than 4300 digits")):   # B4
            with self.subTest(name=name):
                code, out, err = self.run_main(good, self.write(name, text))
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertEqual(err.count("\n"), 1, err)
                self.assertIn(why, err)
                self.assertNotIn(SECRET, err)
        self.assertEqual(self.run_main(good)[0], 2)
        self.assertEqual(self.run_main(good, os.path.join(self.tmp, "absent.json"))[0], 2)


if __name__ == "__main__":
    unittest.main()
