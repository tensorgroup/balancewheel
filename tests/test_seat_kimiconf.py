import errno, os, sys, tempfile, threading, unittest
from unittest import mock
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

    def test_hook_strings_are_not_checked_for_content(self):
        # Escapes, a raw tab, or DEL in a dropped hook string are valid TOML and must not refuse.
        for body in ('command = "printf \'a\\tb\'"', 'command = "a\tb"', "command = 'a\tb'",
                     'command = "a\x7fb \\q"', 'command = """a\tb\\n"""'):
            with self.subTest(repr(body)):
                self.assertEqual(seat_config(MINIMAL + "[[hooks]]\n" + body + "\n", "m1"), EXPECTED_MINIMAL)

    def test_control_chars_still_refuse_in_a_dropped_standard_table(self):
        with self.assertRaises(KimiConfigError):
            seat_config(MINIMAL + '[thinking]\nnote = "a\\tb"\n', "m1")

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
    # Every case puts the nonce zq9nonce in its offending line, so the echo test checks the
    # line that refuses.
    CASES = {
        "multi-line string in a kept table": '[models.m1]\nprovider = "p"\nmodel = """zq9nonce\n"""\n[providers.p]\ntype = "k"\n',
        "multi-line literal in a kept table": "[models.m1]\nprovider = \"p\"\nmodel = '''zq9nonce'''\n[providers.p]\ntype = \"k\"\n",
        "inline table": '[models.m1]\nprovider = "p"\nmodel = {zq9nonce = 1}\n[providers.p]\ntype = "k"\n',
        "array spanning lines": '[models.m1]\nprovider = "p"\ncapabilities = ["zq9nonce",\n"a"]\n[providers.p]\ntype = "k"\n',
        "array of non-strings": '[models.m1]\nprovider = "p"\ncapabilities = [1, zq9nonce]\n[providers.p]\ntype = "k"\n',
        "float": '[models.m1]\nprovider = "p"\nmax_context_size = 1.5 # zq9nonce\n[providers.p]\ntype = "k"\n',
        "non-ascii digits": '[models.m1]\nprovider = "p"\nmax_context_size = ١٢ # zq9nonce\n[providers.p]\ntype = "k"\n',
        "leading zero": '[models.m1]\nprovider = "p"\nmax_context_size = 012 # zq9nonce\n[providers.p]\ntype = "k"\n',
        "dotted key in a kept table": '[models.m1]\nprovider = "p"\nzq9nonce.key = "x"\n[providers.p]\ntype = "k"\n',
        "dotted key in a dropped table": MINIMAL + '[thinking]\nzq9nonce.b = true\n',
        "unknown key in the provider": '[models.m1]\nprovider = "p"\n[providers.p]\ntype = "k"\nzq9nonce = "x"\n',
        "unknown key in the model": '[models.m1]\nprovider = "p"\nhooks = "zq9nonce"\n[providers.p]\ntype = "k"\n',
        "unknown key in oauth": MINIMAL + '[providers.p.oauth]\ncommand = "zq9nonce"\n',
        "sub-table of the model": MINIMAL + '[models.m1.zq9nonce]\na = 1\n',
        "sub-table of the provider": MINIMAL + '[providers.p.zq9nonce]\na = "x"\n',
        "sub-table of oauth": MINIMAL + '[providers.p.oauth.zq9nonce]\na = "x"\n',
        "array table under the provider": MINIMAL + '[[providers.p.zq9nonce]]\ncommand = "x"\n',
        "array table at the oauth path": MINIMAL + '[[providers.p.oauth]] # zq9nonce\nkey = "x"\n',
        "standard table under an array of models": '[[models]]\n[models.m1] # zq9nonce\nprovider = "p"\n[providers.p]\ntype = "k"\n',
        "standard table under an array of providers": '[models.m1]\nprovider = "p"\n[[providers]]\n[providers.p] # zq9nonce\ntype = "k"\n',
        "array of tables over a defined table": MINIMAL + '[[models]] # zq9nonce\n',
        "table over a key in its parent": '[models]\nm1 = "x"\n[models."m1"] # zq9nonce\nprovider = "p"\n[providers.p]\ntype = "k"\n',
        "key over a defined table": MINIMAL + '[models]\nm1 = "zq9nonce"\n',
        "table over a top-level key": 'models = "x"\n' + MINIMAL.replace('[models."m1"]', '[models."m1"] # zq9nonce'),
        "array table over a key in its parent": MINIMAL + '[thinking]\nhooks = "x"\n[[thinking.hooks]] # zq9nonce\n',
        "missing model": MINIMAL.replace('[models."m1"]', '[models."zq9nonce"]'),
        "model without provider": '[models.m1]\nmodel = "zq9nonce"\n[providers.p]\ntype = "k"\n',
        "provider not a string": '[models.m1]\nprovider = ["zq9nonce"]\n[providers.p]\ntype = "k"\n',
        "missing provider table": '[models.m1]\nprovider = "p"\n[providers.zq9nonce]\ntype = "k"\n',
        "a line that is none of the kinds": MINIMAL + "just zq9nonce words\n",
        "key without value": MINIMAL + "[thinking]\nzq9nonce =\n",
        "bad line in a dropped table": MINIMAL + "[services.x]\nnot zq9nonce\n",
        "date in a dropped table": MINIMAL + "[thinking]\nzq9nonce = 2026-11-27\n",
        "duplicate key": '[models.m1]\nprovider = "p"\nprovider = "zq9nonce"\n[providers.p]\ntype = "k"\n',
        "duplicate key once quoted": '[models.m1]\n"provider" = "p"\nprovider = "zq9nonce"\n[providers.p]\ntype = "k"\n',
        "duplicate table": MINIMAL + '[providers.p] # zq9nonce\nbase_url = "x"\n',
        "duplicate table by quoting": MINIMAL + '["providers"."p"] # zq9nonce\nbase_url = "x"\n',
        "control char escape": '[models.m1]\nprovider = "p"\nmodel = "zq9nonce\\nb"\n[providers.p]\ntype = "k"\n',
        "raw tab in a string": '[models.m1]\nprovider = "p"\nmodel = "zq9nonce\tb"\n[providers.p]\ntype = "k"\n',
        "raw DEL": '[models.m1]\nprovider = "p"\nmodel = "zq9nonce\x7fb"\n[providers.p]\ntype = "k"\n',
        "surrogate escape": '[models.m1]\nprovider = "p"\nmodel = "zq9nonce\\ud800"\n[providers.p]\ntype = "k"\n',
        "bad escape": '[models.m1]\nprovider = "p"\nmodel = "zq9nonce\\q"\n[providers.p]\ntype = "k"\n',
        "unclosed string": '[models.m1]\nprovider = "zq9nonce\n[providers.p]\ntype = "k"\n',
        "trailing text after value": '[models.m1]\nprovider = "p" zq9nonce\n[providers.p]\ntype = "k"\n',
        "unclosed header": MINIMAL + "[zq9nonce\n",
        "empty header": MINIMAL + "[] # zq9nonce\n",
        "array header closed by one bracket": MINIMAL + "[[zq9nonce]\n",
        "lone CR inside a line": '[models.m1]\nprovider = "p"\rmodel = "zq9nonce"\n[providers.p]\ntype = "k"\n',
        "unclosed string in a hook": MINIMAL + '[[hooks]]\ncommand = "zq9nonce\n',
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
            with self.subTest(name):
                self.assertIn(nonce, text)
                with self.assertRaises(KimiConfigError) as caught:
                    seat_config(text, "m1")
                self.assertNotIn(nonce, str(caught.exception))
        with self.assertRaises(KimiConfigError) as caught:
            seat_config(MINIMAL, nonce + "\n")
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

    def test_io_error_after_open_is_a_config_error(self):
        Path(self.path()).write_text(MINIMAL, encoding="utf-8")
        real_fdopen = os.fdopen

        class Broken:
            def __init__(self, *a, **kw):
                self.f = real_fdopen(*a, **kw)
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.f.close()
            def read(self, n):
                raise OSError(errno.EIO, "I/O error")
        for target, patch in (("seats.kimiconf.os.fstat", {"side_effect": OSError(errno.EIO, "I/O error")}),
                              ("seats.kimiconf.os.fdopen", {"new": Broken})):
            with self.subTest(target=target), mock.patch(target, **patch):
                with self.assertRaises(KimiConfigError) as caught:
                    kimiconf.read_source(self.path())
                self.assertNotIn("default_model", str(caught.exception))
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


class CredentialId(unittest.TestCase):
    """S2: the seat's login file is the one its provider's `oauth.key` names, `oauth/<id>`."""

    def src(self, old=None, new=None):
        text = FIXTURE.read_text()
        return text.replace(old, new, 1) if old else text

    def test_the_fixture_id(self):
        self.assertEqual(kimiconf.credential_id(self.src(), PRO), "fixture-login")

    def test_same_id_from_the_generated_config(self):
        self.assertEqual(kimiconf.credential_id(seat_config(self.src(), PRO), PRO), "fixture-login")

    def test_generated_config_regenerates_itself(self):  # the attack's login dir holds the seed text
        out = seat_config(self.src(), PRO)
        self.assertEqual(seat_config(out, PRO), out)

    def test_refusals(self):
        cases = [('storage = "file"', 'storage = "keyring"'),
                 ('key = "oauth/fixture-login"', 'key = "oauth/../x"'),
                 ('key = "oauth/fixture-login"', 'key = "fixture-login"'),
                 ('key = "oauth/fixture-login"', 'key = "oauth/a/b"'),
                 ('key = "oauth/fixture-login"', 'key = "oauth/"'),
                 ('key = "oauth/fixture-login"', 'key = 3'),
                 ('[providers."managed:kimi-code".oauth]', '[providers."managed:kimi-code".x]')]
        for old, new in cases:
            with self.assertRaises(KimiConfigError, msg=new) as c:
                kimiconf.credential_id(self.src(old, new), PRO)
            self.assertNotIn("fixture", str(c.exception))
        with self.assertRaises(KimiConfigError):
            kimiconf.credential_id(self.src(), "kimi-code/absent")
        text = self.src().replace('storage = "file"\n', "", 1)
        with self.assertRaises(KimiConfigError):
            kimiconf.credential_id(text, PRO)


class ReadSourceFromADirFd(unittest.TestCase):
    def test_name_relative_to_a_dir_fd(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.toml").write_text("x = 1\n")
            os.symlink(os.path.join(d, "config.toml"), os.path.join(d, "link.toml"))
            fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
            try:
                self.assertEqual(kimiconf.read_source("config.toml", dir_fd=fd), "x = 1\n")
                with self.assertRaises(KimiConfigError) as c:
                    kimiconf.read_source("link.toml", dir_fd=fd)
                self.assertEqual(str(c.exception), "kimi config is a link")
                with self.assertRaises(KimiConfigError) as c:
                    kimiconf.read_source("absent.toml", dir_fd=fd)
                self.assertEqual(str(c.exception), "no kimi config")
            finally:
                os.close(fd)



class IntegerBound(unittest.TestCase):
    """n10: an integer literal is at most 19 digits, in a kept table and in a dropped one; never a plain
    ValueError (Python's int-string limit) out of seed_texts."""

    def source(self, kept, dropped):
        text = FIXTURE.read_text()
        assert "max_context_size = 262144" in text
        return text.replace("max_context_size = 262144", f"max_context_size = {kept}", 1) + (
            f"\n[services.bound]\ncount = {dropped}\n")

    def test_nineteen_digits_are_kept(self):
        out = kimiconf.seat_config(self.source("1" * 19, "2" * 19), PRO)
        self.assertIn("max_context_size = " + "1" * 19, out)

    def test_twenty_digits_are_refused_in_a_kept_table(self):
        with self.assertRaises(kimiconf.KimiConfigError) as c:
            kimiconf.seat_config(self.source("1" * 20, "2"), PRO)
        self.assertNotIn("1" * 20, str(c.exception))

    def test_twenty_digits_are_refused_in_a_dropped_table(self):
        with self.assertRaises(kimiconf.KimiConfigError):
            kimiconf.seat_config(self.source("1", "2" * 20), PRO)

    def test_five_thousand_digits_are_a_config_error(self):
        for kept, dropped in (("9" * 5000, "1"), ("1", "9" * 5000), ("1_" * 2500 + "1", "1")):
            with self.subTest(len(kept)):
                with self.assertRaises(kimiconf.KimiConfigError):
                    kimiconf.seat_config(self.source(kept, dropped), PRO)

if __name__ == "__main__":
    unittest.main()
