"""Tests for tests/privacy_check.py. All data here is synthetic."""
import hashlib
import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import privacy_check  # noqa: E402


# Leak-shaped strings are built from parts so this file holds none verbatim.
USERS = "/Us" + "ers/"
HOME = "/ho" + "me/"
WIN = "C:" + "\\Us" + "ers\\"
VAR = "/va" + "r/folders/"
ROOT = "/ro" + "ot/"
AT = "@"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def scan_text(text, path="docs/x.md", terms=None, allow=None):
    files = {path: text.encode("utf-8")}
    return privacy_check.scan([path], files.__getitem__, terms or set(), allow or set())


def rules(text, **kw):
    return [h.rule for h in scan_text(text, **kw)]


class PrivacyCheckTests(unittest.TestCase):
    def test_flags_home_path(self):
        for line in [USERS + "carol/x", 'cd "' + USERS + 'carol"', "ls " + HOME + "carol/", WIN + "carol\\x"]:
            self.assertEqual(rules(line), ["home-path"], line)

    def test_flags_home_path_in_urls_firmlinks_and_escaped_windows_paths(self):
        for line in ["file://" + USERS + "carol/x", "see https://host.example" + USERS + "carol/x",
                     "vscode://file" + HOME + "carol/x", "/System/Volumes/Data" + USERS + "carol/x",
                     '"' + WIN.replace("\\", "\\\\") + 'carol\\\\x"']:
            self.assertEqual(rules(line), ["home-path"], repr(line))

    def test_flags_windows_home_path_in_any_case(self):
        for line in ["c:" + "\\us" + "ers\\carol\\x", "D:" + "\\US" + "ERS\\carol", "c:" + "\\\\Us" + "ers\\\\carol"]:
            self.assertEqual(rules(line), ["home-path"], repr(line))

    def test_synthetic_names_stay_allowed_in_the_new_forms(self):
        for line in ["file://" + USERS + "alice/x", "/System/Volumes/Data" + USERS + "bob/x",
                     "c:" + "\\us" + "ers\\runner\\x", "c:" + "\\\\Us" + "ers\\\\user\\\\x"]:
            self.assertEqual(rules(line), [], repr(line))

    def test_flags_temp_path(self):
        for line in [VAR + "ab/xyz/T/", "/private" + VAR + "ab/", "see " + ROOT]:
            self.assertTrue(set(rules(line)) & {"temp-path", "home-path"}, line)
            self.assertTrue(rules(line), line)

    def test_allows_synthetic_homes(self):
        for line in ["/synthetic/home/.ssh/", "/Users/<name>/", "~/.config/balancewheel",
                     "$HOME/x", "/Users/bob/", "/home/user/", "/Users/alice/y",
                     "/home/runner/work"]:
            self.assertEqual(rules(line), [], line)

    def test_flags_email(self):
        self.assertEqual(rules("carol" + AT + "realcorp.io"), ["email"])

    def test_allows_reserved_email(self):
        for line in ["x@example.com", "x@example.org", "x@example.net", "t@example.invalid",
                     "x@y.example", "x@a.test", "1+u@users.noreply.github.com"]:
            self.assertEqual(rules(line), [], line)

    def test_flags_private_term(self):
        self.assertEqual(rules("see SecretProj/run.py", terms={sha("secretproj")}), ["private-term"])
        self.assertEqual(rules("see other/run.py", terms={sha("secretproj")}), [])

    def test_private_term_inside_underscore_name(self):
        self.assertEqual(rules("x = secretproj_cfg", terms={sha("secretproj")}), ["private-term"])

    def test_hash_refuses_multi_token_term(self):
        for term in ("acme corp", "realcorp.io", "   ", "", "secretproj.", " acme ", "_acme", "acme\n", ".acme"):
            out = io.StringIO()
            with redirect_stdout(out):
                code = privacy_check.main(["--hash", term])
            self.assertEqual(code, 2, term)
            self.assertNotIn(sha(term.lower()), out.getvalue())

    def test_flags_log_shape(self):
        line = '{"ts": 1732700000, "type": "panel", "panel_id": "p1"}'
        self.assertEqual(rules(line, path="metrics/x.json"), ["log-shape"])
        self.assertEqual(rules(line, path="tests/fixtures/log.jsonl"), [])

    def test_allow_entry_is_bound_to_content(self):
        line = USERS + "carol/x"
        hit = scan_text(line)[0]
        allow = {(hit.path, hit.rule, hit.line_hash)}
        self.assertEqual(scan_text(line, allow=allow), [])
        self.assertEqual(len(scan_text(USERS + "carol/y", allow=allow)), 1)

    def test_unused_allow_entry_fails_main(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            allow = os.path.join(d, "allow.txt")
            with open(allow, "w") as f:
                f.write("docs/x.md  home-path  " + "0" * 64 + "  # stale\n")
            terms = os.path.join(d, "terms.sha256")
            open(terms, "w").close()
            out = io.StringIO()
            with redirect_stdout(out):
                code = privacy_check.main(
                    ["--files", "tests/test_privacy_check.py", "--allow", allow, "--terms", terms])
            self.assertEqual(code, 1)
            self.assertIn("docs/x.md", out.getvalue())

    def test_nul_bytes(self):
        data = ("fine line\n" + USERS + "carol/x\x00tail\nok\n").encode()
        hits = privacy_check.scan(["a.txt"], {"a.txt": data}.__getitem__, set(), set())
        self.assertEqual([h.rule for h in hits], ["home-path"])
        self.assertEqual(hits[0].line_no, 2)

    def test_binary_is_skipped(self):
        data = bytes(range(0, 32)) * 100 + (USERS + "carol/x").encode()
        hits = privacy_check.scan(["a.bin"], {"a.bin": data}.__getitem__, set(), set())
        self.assertEqual(hits, [])

    def test_hash_flag(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = privacy_check.main(["--hash", "SecretProj"])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), sha("secretproj"))


if __name__ == "__main__":
    unittest.main()
