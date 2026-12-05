"""Kimi under the guard: the hook's answers, the payload reader, and the config.toml block."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead.guard import install  # noqa: E402
from lead.guard.normalise import normalise  # noqa: E402

HOOK = ROOT / "lead" / "guard" / "hook.py"


class KimiHookAnswers(unittest.TestCase):
    def run_hook(self, env, stdin="{}"):
        e = {k: v for k, v in os.environ.items() if not k.startswith("BW_GUARD_")}
        e.update(env)
        return subprocess.run([sys.executable, "-I", str(HOOK), "kimi"], input=stdin, capture_output=True, text=True,
                              env=e, timeout=10)

    def test_inert_without_a_mode(self):
        r = self.run_hook({})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_acting_with_no_broker_denies(self):
        r = self.run_hook({"BW_GUARD_MODE": "acting", "BW_GUARD_SOCKET": "/nonexistent/sock", "BW_GUARD_TOKEN": "t"},
                          stdin=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))

    def test_shadow_with_no_broker_allows_silently(self):
        r = self.run_hook({"BW_GUARD_MODE": "shadow", "BW_GUARD_SOCKET": "/nonexistent/sock", "BW_GUARD_TOKEN": "t"})
        self.assertEqual(r.stdout, "")

    def test_answer_shapes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("hook_kimi", HOOK)
        sys.argv, saved = ["hook.py", "kimi"], sys.argv
        try:
            h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
        finally:
            sys.argv = saved
        self.assertEqual(h.answer("allow", "x"), "")
        self.assertIn("unattended", json.loads(h.answer("ask", "gray"))["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(json.loads(h.answer("block", "no"))["hookSpecificOutput"]["permissionDecision"], "deny")


class KimiNormalise(unittest.TestCase):
    def test_shapes(self):
        wt = os.path.realpath(tempfile.mkdtemp())
        c = normalise("kimi", {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}, wt, wt)
        self.assertEqual((c.tool, c.kind, c.command), ("bash", "shell", "ls -la"))
        c = normalise("kimi", {"tool_name": "Write", "tool_input": {"path": "a.txt", "content": "x"}}, wt, wt)
        self.assertEqual((c.tool, c.kind), ("write", "write"))
        self.assertTrue(any(p.endswith("/a.txt") for p in c.paths))
        c = normalise("kimi", {"tool_name": "Read", "tool_input": {"path": "a.txt"}}, wt, wt)
        self.assertEqual(c.kind, "read")
        c = normalise("kimi", {"tool_name": "WebFetch", "tool_input": {"url": "x"}}, wt, wt)
        self.assertEqual(c.kind, "other")


class KimiInstall(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "config.toml")
        Path(self.path).write_text('default_model = "k"\n\n[[hooks]]\nevent = "StopFailure"\ncommand = "x"\n')

    def test_install_is_idempotent_and_keeps_the_rest(self):
        install.install_kimi(self.path); install.install_kimi(self.path)
        text = Path(self.path).read_text()
        self.assertEqual(text.count(install.KIMI_BEGIN), 1)
        self.assertIn('event = "StopFailure"', text)
        self.assertTrue(install.kimi_installed(self.path))

    def test_uninstall_restores(self):
        before = Path(self.path).read_text()
        install.install_kimi(self.path); install.uninstall_kimi(self.path)
        self.assertEqual(Path(self.path).read_text().rstrip("\n"), before.rstrip("\n"))
        self.assertFalse(install.kimi_installed(self.path))

    def test_reinstall_writes_the_same_bytes(self):
        install.install_kimi(self.path); first = Path(self.path).read_bytes()
        install.install_kimi(self.path)
        self.assertEqual(Path(self.path).read_bytes(), first)  # a changed file would change the guard key

    def test_crlf_markers_are_found(self):
        install.install_kimi(self.path)
        Path(self.path).write_bytes(Path(self.path).read_bytes().replace(b"\n", b"\r\n"))
        install.install_kimi(self.path)
        self.assertEqual(Path(self.path).read_text().count(install.KIMI_BEGIN), 1)
        install.uninstall_kimi(self.path)
        self.assertNotIn(install.KIMI_BEGIN, Path(self.path).read_text())

    def test_planted_temp_links_are_never_followed(self):
        d = os.path.dirname(self.path); victim = os.path.join(d, "victim")
        Path(victim).write_text("keep")
        for pid in range(os.getpid() - 5, os.getpid() + 5):  # the old predictable names
            os.symlink(victim, f"{self.path}.{pid}.tmp")
        install.install_kimi(self.path); install.uninstall_kimi(self.path)
        self.assertEqual(Path(victim).read_text(), "keep")
        self.assertFalse(os.path.islink(self.path))
        self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp") and not os.path.islink(os.path.join(d, n))], [])

    def test_staging_is_bw_own_dir_and_left_empty(self):
        install.install_kimi(self.path)
        st = os.path.join(os.path.dirname(self.path), install.STAGING)
        self.assertEqual((os.stat(st).st_mode & 0o777, os.listdir(st)), (0o700, []))
        from lead.codepaths import KIMI_CODE
        self.assertIn(install.STAGING, KIMI_CODE)  # a Kimi lead may not write it

    def test_a_planted_staging_link_is_refused(self):
        d = os.path.dirname(self.path); victim = os.path.join(d, "victim"); os.makedirs(victim)
        os.symlink(victim, os.path.join(d, install.STAGING))
        with self.assertRaises((ValueError, OSError)):
            install.install_kimi(self.path)
        self.assertEqual(os.listdir(victim), [])

    def test_a_crlf_saved_install_still_counts(self):
        install.install_kimi(self.path)
        Path(self.path).write_bytes(Path(self.path).read_bytes().replace(b"\n", b"\r\n"))
        self.assertTrue(install.kimi_installed(self.path))

    def test_a_linked_config_is_refused(self):
        real = self.path + ".real"; os.rename(self.path, real); os.symlink(real, self.path)
        with self.assertRaisesRegex(ValueError, "symlink"):
            install.install_kimi(self.path)
        self.assertFalse(install.kimi_installed(self.path))

    def test_config_path_ignores_the_callers_kimi_home(self):
        with mock.patch.dict(os.environ, {"KIMI_CODE_HOME": "/elsewhere"}):
            os.environ.pop("BW_KIMI_CONFIG", None)
            self.assertEqual(install.kimi_config_path(),
                             os.path.join(os.path.realpath(os.path.expanduser("~/.kimi-code")), "config.toml"))

    def test_a_block_with_no_end_refuses(self):
        Path(self.path).write_text(install.KIMI_BEGIN + "\n[[hooks]]\n")
        with self.assertRaises(ValueError):
            install.install_kimi(self.path)



class AgyNormalise(unittest.TestCase):
    def test_shapes(self):
        wt = os.path.realpath(tempfile.mkdtemp())
        def tc(name, args):
            return {"hookEventName": "PreToolUse", "cwd": wt, "toolCall": {"name": name, "args": args, "id": "c1"}}
        c = normalise("agy", tc("run_command", {"CommandLine": "ls -la", "WaitMsBeforeAsync": 5000}), wt, wt)
        self.assertEqual((c.tool, c.kind, c.command), ("bash", "shell", "ls -la"))
        c = normalise("agy", tc("write_file", {"Path": wt + "/a.txt", "Content": "x"}), wt, wt)
        self.assertEqual((c.tool, c.kind), ("write", "write"))
        c = normalise("agy", tc("replace_file_content", {"TargetFile": wt + "/a.txt"}), wt, wt)
        self.assertEqual(c.kind, "write")
        c = normalise("agy", tc("multi_replace_file_content", {"Weird": "x"}), wt, wt)
        self.assertEqual(c.kind, "other")  # no known path key: gray
        c = normalise("agy", tc("browser_click_element", {}), wt, wt)
        self.assertEqual(c.kind, "other")


class AgyHookAnswers(unittest.TestCase):
    def test_answer_shapes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("hook_agy", HOOK)
        sys.argv, saved = ["hook.py", "agy"], sys.argv
        try:
            h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
        finally:
            sys.argv = saved
        self.assertEqual(json.loads(h.answer("allow", "x")), {"decision": "allow"})  # explicit (agy denies on "{}")
        self.assertEqual(json.loads(h.answer("block", "no")), {"decision": "deny", "reason": "no"})
        self.assertIn("unattended", json.loads(h.answer("ask", "gray"))["reason"])

if __name__ == "__main__":
    unittest.main()
