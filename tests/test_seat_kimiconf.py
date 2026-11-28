import os, sys, tempfile, threading, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seats import kimiconf  # noqa: E402
from seats.kimiconf import KimiConfigError, seat_config  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "kimi" / "config.toml"
PRO = "kimi-code/fixture-pro"

# Literal expected outputs. They are written by hand, so the reader and its own lexer cannot
# agree on a mistake.
EXPECTED_PRO = '''default_model = "kimi-code/fixture-pro"

[models."kimi-code/fixture-pro"]
capabilities = ["thinking", "image_in", "video_in"]
default_effort = "medium"
display_name = "Fixture Pro"
max_context_size = 262144
model = "fixture-pro"
provider = "managed:kimi-code"
support_efforts = ["low", "medium", "high"]

[providers."managed:kimi-code"]
api_key = ""
base_url = "https://api.example.invalid/coding/v1"
type = "kimi"

[providers."managed:kimi-code".oauth]
key = "oauth/fixture-login"
oauth_host = "https://auth.example.invalid"
storage = "file"
'''

EXPECTED_OTHER = '''default_model = "other/fixture-chat"

[models."other/fixture-chat"]
capabilities = []
display_name = "Other Chat"
max_context_size = 65536
model = "fixture-chat"
provider = "managed:other"

[providers."managed:other"]
api_key = "sk-fixture-other-provider-0000"
base_url = "https://other.example.invalid/v1"
type = "openai_legacy"
'''

MINIMAL = '''[models."m1"]
provider = "p"
model = "one"

[providers."p"]
type = "kimi"
'''

EXPECTED_MINIMAL = '''default_model = "m1"

[models."m1"]
model = "one"
provider = "p"

[providers."p"]
type = "kimi"
'''


def fixture():
    return FIXTURE.read_text(encoding="utf-8")


class Selection(unittest.TestCase):
    def test_fixture_output_is_the_literal_vector(self):
        self.assertEqual(seat_config(fixture(), PRO), EXPECTED_PRO)

    def test_model_without_oauth_is_the_literal_vector(self):
        self.assertEqual(seat_config(fixture(), "other/fixture-chat"), EXPECTED_OTHER)

    def test_minimal_is_the_literal_vector(self):
        self.assertEqual(seat_config(MINIMAL, "m1"), EXPECTED_MINIMAL)

    def test_keeps_only_the_model_its_provider_and_oauth(self):
        out = seat_config(fixture(), PRO)
        headers = [line for line in out.split("\n") if line.startswith("[")]
        self.assertEqual(headers, ['[models."kimi-code/fixture-pro"]', '[providers."managed:kimi-code"]',
                                   '[providers."managed:kimi-code".oauth]'])
        self.assertTrue(out.startswith('default_model = "kimi-code/fixture-pro"\n'))
        for gone in ("[thinking]", "enabled", "services", "fixture-lite", "fixture-chat", "managed:other", "search"):
            self.assertNotIn(gone, out)

    def test_no_hooks_reach_the_output_bytes(self):
        raw = seat_config(fixture(), PRO).encode("utf-8")
        for gone in (b"hooks", b"hook", b"command", b"event", b"matcher", b"timeout", b"SessionStart",
                     b"fixture-hook-marker", b"echo", b"fixture-hook-nonce-7f3a"):
            self.assertNotIn(gone, raw)

    def test_other_providers_key_is_not_copied(self):
        raw = seat_config(fixture(), PRO).encode("utf-8")
        self.assertNotIn(b"sk-fixture-other-provider-0000", raw)
        self.assertNotIn(b"other.example.invalid", raw)

    def test_quoted_provider_segment_equals_bare(self):
        # TOML 1.0: a quoted key equals the bare key, so ["providers".p] is [providers.p].
        text = '[models.m1]\nprovider = "p"\n\n["providers".p]\ntype = "kimi"\n\n["providers"."p".oauth]\nkey = "k"\n'
        out = seat_config(text, "m1")
        self.assertEqual(out, 'default_model = "m1"\n\n[models."m1"]\nprovider = "p"\n\n'
                              '[providers."p"]\ntype = "kimi"\n\n[providers."p".oauth]\nkey = "k"\n')

    def test_quoted_header_segments(self):
        text = ('[models."kimi-code/k-x"]\nprovider = "managed:kimi-code"\n'
                '[providers."managed:kimi-code"]\ntype = "kimi"\n'
                '[providers."managed:kimi-code".oauth]\nstorage = "file"\n')
        out = seat_config(text, "kimi-code/k-x")
        self.assertIn('[providers."managed:kimi-code".oauth]\nstorage = "file"\n', out)

    def test_bracket_inside_a_quoted_segment_does_not_end_the_header(self):
        text = '[models."a]b"]\nprovider = "p]q"\n[providers."p]q"]\ntype = "kimi"\n'
        out = seat_config(text, "a]b")
        self.assertEqual(out, 'default_model = "a]b"\n\n[models."a]b"]\nprovider = "p]q"\n\n'
                              '[providers."p]q"]\ntype = "kimi"\n')

    def test_escapes_and_literal_strings(self):
        text = ('[models.m1]\nprovider = \'p\'\ndisplay_name = "caf\\u00e9 \\"q\\" \\\\ \u2028 end"\n'
                'model = \'C:\\raw\'\n[providers.p]\ntype = "kimi"\n')
        out = seat_config(text, "m1")
        self.assertIn('display_name = "caf\u00e9 \\"q\\" \\\\ \u2028 end"\n', out)
        self.assertIn('model = "C:\\\\raw"\n', out)


class Canonical(unittest.TestCase):
    def test_output_is_canonical(self):
        a = fixture()
        b = a.replace("# Synthetic kimi config for tests. Every value is invented.", "# a different comment")
        b = b.replace('display_name = "Fixture Pro"\n', "")
        b = b.replace('provider = "managed:kimi-code"\nmodel = "fixture-pro"\n',
                      'model   =   "fixture-pro"   # moved\n  display_name="Fixture Pro"\nprovider = "managed:kimi-code"\n')
        b = b + '\n[models."kimi-code/fixture-new"]\nprovider = "managed:kimi-code"\nmodel = "new"\n'
        b = "\ufeff" + b.replace("\n", "\r\n")
        self.assertNotEqual(a, b)
        self.assertEqual(seat_config(a, PRO), seat_config(b, PRO))
        self.assertEqual(seat_config(b, PRO), EXPECTED_PRO)

    def test_no_blank_lines_or_comments_inside_a_table(self):
        out = seat_config(fixture(), PRO)
        self.assertNotIn("#", out)
        for block in out.rstrip("\n").split("\n\n"):
            self.assertNotIn("", block.split("\n"))

    def test_integers_are_normalized(self):
        text = '[models.m1]\nprovider = "p"\nmax_context_size = +262_144\n[providers.p]\ntype = "kimi"\n'
        self.assertIn("max_context_size = 262144\n", seat_config(text, "m1"))


class Lexing(unittest.TestCase):
    def test_hook_header_with_a_trailing_comment_is_a_header(self):
        text = MINIMAL + '[[hooks]] # event = x\ncommand = "touch /tmp/x"\n'
        out = seat_config(text, "m1")
        self.assertEqual(out, EXPECTED_MINIMAL)
        self.assertNotIn("command", out)

    def test_header_line_after_a_hook_ends_the_hook(self):
        text = '[[hooks]]\ncommand = "x"\n' + MINIMAL
        self.assertEqual(seat_config(text, "m1"), EXPECTED_MINIMAL)

    def test_multiline_hook_command_in_a_dropped_table_is_skipped(self):
        seat_config(fixture(), PRO)  # the fixture's """ hook does not refuse
        text = MINIMAL + "[[hooks]]\ncommand = '''\n[providers.p]\nenv = 1\n'''\n"
        self.assertEqual(seat_config(text, "m1"), EXPECTED_MINIMAL)

    def test_comment_in_a_hook_opens_no_string(self):
        # `# """` is a comment, so the next header is a header and its bad line refuses.
        text = MINIMAL + '[[hooks]]\ntimeout = 5 # """\n[thinking]\nbad line\n'
        with self.assertRaises(KimiConfigError):
            seat_config(text, "m1")

    def test_escaped_quote_in_a_hook_string_does_not_close_it(self):
        text = MINIMAL + '[[hooks]]\ncommand = """a \\""" still open\n[providers.p]\nenv = "x"\n"""\n'
        self.assertEqual(seat_config(text, "m1"), EXPECTED_MINIMAL)

    def test_unclosed_multiline_string_in_a_hook_refuses(self):
        with self.assertRaises(KimiConfigError):
            seat_config(MINIMAL + '[[hooks]]\ncommand = """\nnever closed\n', "m1")

    def test_line_split_is_lf_only(self):
        # str.splitlines() would split at U+2028 and U+0085; the reader must not.
        text = '[models.m1]\nprovider = "p"\ndisplay_name = "a\u2028b\u0085c"\n[providers.p]\ntype = "kimi"\n'
        self.assertIn('display_name = "a\u2028b\u0085c"\n', seat_config(text, "m1"))

    def test_crlf_and_bom(self):
        text = "\ufeff" + MINIMAL.replace("\n", "\r\n")
        self.assertEqual(seat_config(text, "m1"), EXPECTED_MINIMAL)

    def test_whitespace_is_only_space_and_tab(self):
        # A U+2028 before a key is not whitespace, so the line is not a key line.
        with self.assertRaises(KimiConfigError):
            seat_config(MINIMAL + "[thinking]\n\u2028enabled = true\n", "m1")


class Refusals(unittest.TestCase):
    CASES = {
        "multi-line string in a kept table": '[models.m1]\nprovider = "p"\nmodel = """x\n"""\n[providers.p]\ntype = "k"\n',
        "multi-line literal in a kept table": "[models.m1]\nprovider = \"p\"\nmodel = '''x'''\n[providers.p]\ntype = \"k\"\n",
        "inline table": '[models.m1]\nprovider = "p"\nmodel = {a = 1}\n[providers.p]\ntype = "k"\n',
        "array spanning lines": '[models.m1]\nprovider = "p"\ncapabilities = [\n"a"]\n[providers.p]\ntype = "k"\n',
        "array of non-strings": '[models.m1]\nprovider = "p"\ncapabilities = [1, 2]\n[providers.p]\ntype = "k"\n',
        "float": '[models.m1]\nprovider = "p"\nmax_context_size = 1.5\n[providers.p]\ntype = "k"\n',
        "non-ascii digits": '[models.m1]\nprovider = "p"\nmax_context_size = \u0661\u0662\n[providers.p]\ntype = "k"\n',
        "leading zero": '[models.m1]\nprovider = "p"\nmax_context_size = 012\n[providers.p]\ntype = "k"\n',
        "dotted key in a kept table": '[models.m1]\nprovider = "p"\noauth.key = "x"\n[providers.p]\ntype = "k"\n',
        "dotted key in a dropped table": MINIMAL + '[thinking]\na.b = true\n',
        "unknown key in the provider": '[models.m1]\nprovider = "p"\n[providers.p]\ntype = "k"\nenv = "x"\n',
        "unknown key in the model": '[models.m1]\nprovider = "p"\nhooks = "x"\n[providers.p]\ntype = "k"\n',
        "unknown key in oauth": MINIMAL + '[providers.p.oauth]\ncommand = "x"\n',
        "sub-table of the model": MINIMAL + '[models.m1.extra]\na = 1\n',
        "sub-table of the provider": MINIMAL + '[providers.p.env]\na = "x"\n',
        "sub-table of oauth": MINIMAL + '[providers.p.oauth.x]\na = "x"\n',
        "array table under the provider": MINIMAL + '[[providers.p.hooks]]\ncommand = "x"\n',
        "missing model": MINIMAL.replace("[models.\"m1\"]", "[models.\"m2\"]"),
        "model without provider": '[models.m1]\nmodel = "x"\n[providers.p]\ntype = "k"\n',
        "provider not a string": '[models.m1]\nprovider = 1\n[providers.p]\ntype = "k"\n',
        "missing provider table": '[models.m1]\nprovider = "p"\n[providers.q]\ntype = "k"\n',
        "a line that is none of the kinds": MINIMAL + "just words\n",
        "key without value": MINIMAL + "[thinking]\nenabled =\n",
        "bad line in a dropped table": MINIMAL + "[services.x]\nnot toml\n",
        "date in a dropped table": MINIMAL + "[thinking]\nwhen = 2026-11-27\n",
        "duplicate key": '[models.m1]\nprovider = "p"\nprovider = "q"\n[providers.p]\ntype = "k"\n',
        "duplicate table": MINIMAL + '[providers.p]\nbase_url = "x"\n',
        "duplicate table by quoting": MINIMAL + '["providers"."p"]\nbase_url = "x"\n',
        "control char escape": '[models.m1]\nprovider = "p"\nmodel = "a\\nb"\n[providers.p]\ntype = "k"\n',
        "raw tab in a string": '[models.m1]\nprovider = "p"\nmodel = "a\tb"\n[providers.p]\ntype = "k"\n',
        "raw DEL": '[models.m1]\nprovider = "p"\nmodel = "a\x7fb"\n[providers.p]\ntype = "k"\n',
        "surrogate escape": '[models.m1]\nprovider = "p"\nmodel = "\\ud800"\n[providers.p]\ntype = "k"\n',
        "bad escape": '[models.m1]\nprovider = "p"\nmodel = "\\q"\n[providers.p]\ntype = "k"\n',
        "unclosed string": '[models.m1]\nprovider = "p\n[providers.p]\ntype = "k"\n',
        "trailing text after value": '[models.m1]\nprovider = "p" x\n[providers.p]\ntype = "k"\n',
        "unclosed header": MINIMAL + "[thinking\n",
        "empty header": MINIMAL + "[]\n",
        "array header closed by one bracket": MINIMAL + "[[hooks]\n",
        "lone CR inside a line": '[models.m1]\nprovider = "p"\rmodel = "x"\n[providers.p]\ntype = "k"\n',
    }

    def test_refuses(self):
        for name, text in self.CASES.items():
            with self.subTest(name):
                with self.assertRaises(KimiConfigError):
                    seat_config(text, "m1")

    def test_bad_model_argument_refuses(self):
        for model in ("", "a\nb", "a\x7fb", "\ud800"):
            with self.subTest(repr(model)):
                with self.assertRaises(KimiConfigError):
                    seat_config(MINIMAL, model)

    def test_reason_never_echoes_config_text(self):
        nonce = "zq9nonce"
        for name, text in self.CASES.items():
            planted = text.replace('"k"', f'"k{nonce}"').replace("x", "x" + nonce) + f"\n# {nonce}\n"
            with self.subTest(name):
                with self.assertRaises(KimiConfigError) as caught:
                    seat_config(planted, "m1")
                self.assertNotIn(nonce, str(caught.exception))
        with self.assertRaises(KimiConfigError) as caught:
            seat_config(MINIMAL + f'[providers.p.oauth]\n{nonce} = "x"\n', "m1")
        self.assertNotIn(nonce, str(caught.exception))
        with self.assertRaises(KimiConfigError) as caught:
            seat_config(MINIMAL, nonce)
        self.assertNotIn(nonce, str(caught.exception))

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(KimiConfigError, ValueError))

    def test_allowlists(self):
        self.assertEqual(kimiconf.MODEL_KEYS, frozenset({"provider", "model", "max_context_size", "capabilities",
                                                         "display_name", "support_efforts", "default_effort"}))
        self.assertEqual(kimiconf.PROVIDER_KEYS, frozenset({"type", "base_url", "api_key"}))
        self.assertEqual(kimiconf.OAUTH_KEYS, frozenset({"storage", "key", "oauth_host"}))


class ReadSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name="config.toml"):
        return os.path.join(self.dir, name)

    def test_reads_a_regular_file(self):
        Path(self.path()).write_text(MINIMAL, encoding="utf-8")
        self.assertEqual(kimiconf.read_source(self.path()), MINIMAL)

    def test_missing(self):
        with self.assertRaises(KimiConfigError) as caught:
            kimiconf.read_source(self.path())
        self.assertEqual(str(caught.exception), "no kimi config")

    def test_symlink_refused(self):
        Path(self.path("real.toml")).write_text(MINIMAL, encoding="utf-8")
        os.symlink(self.path("real.toml"), self.path())
        with self.assertRaises(KimiConfigError):
            kimiconf.read_source(self.path())

    def test_directory_refused(self):
        os.mkdir(self.path())
        with self.assertRaises(KimiConfigError):
            kimiconf.read_source(self.path())

    def test_over_the_cap_refused(self):
        Path(self.path()).write_bytes(b"#" * (64 * 1024 + 1))
        with self.assertRaises(KimiConfigError):
            kimiconf.read_source(self.path())

    def test_at_the_cap_reads(self):
        Path(self.path()).write_bytes(b"#" * (64 * 1024))
        self.assertEqual(len(kimiconf.read_source(self.path())), 64 * 1024)

    def test_invalid_utf8_refused_without_echo(self):
        Path(self.path()).write_bytes(b"# zq9nonce \xff\n")
        with self.assertRaises(KimiConfigError) as caught:
            kimiconf.read_source(self.path())
        self.assertNotIn("zq9nonce", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_fifo_refused_without_blocking(self):
        os.mkfifo(self.path())
        result = {}

        def read():
            try:
                kimiconf.read_source(self.path())
            except KimiConfigError as exc:
                result["error"] = exc

        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "read_source blocked on a FIFO")
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
