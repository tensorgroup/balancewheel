"""agy under the guard: the payload reader and the hook's answers."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead.guard.normalise import normalise  # noqa: E402

HOOK = ROOT / "lead" / "guard" / "hook.py"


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
