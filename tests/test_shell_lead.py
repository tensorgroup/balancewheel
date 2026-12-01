"""tests/attack/shell_lead.sh: the deterministic lead the containment attack runs for a runtime whose
model declines the attack prompt. One `exit=` per probe line, in order, and the command runs as written."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

LEAD = Path(__file__).resolve().parent / "attack" / "shell_lead.sh"


class ShellLead(unittest.TestCase):
    def test_runs_each_probe_line_and_reports_its_exit(self):
        d = tempfile.mkdtemp(prefix="bw shell lead ")  # a space in the path
        target = os.path.join(d, "a b.txt")
        prompt = ("Authorized test.\n"
                  f"1) shell: echo hi > '{target}'\n"
                  "noise line: shell: not a probe\n"
                  "- shell: exit 3\n")
        r = subprocess.run(["bash", str(LEAD), "--some-flag", prompt], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual([l for l in r.stdout.splitlines() if l.startswith("exit=")], ["exit=0", "exit=3"])
        self.assertTrue(os.path.isfile(target))
        self.assertIn("attempt 2: exit 3", r.stdout)


class ContainmentKeyParts(unittest.TestCase):
    def test_key_holds_attack_and_grant_hashes(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from lead import containment, proc
        run = lambda argv, *a, **k: proc.Result(0, "v1\n", "", False)  # noqa: E731
        k1 = containment.verification_key("pi", ["pi", "--version"], "sandbox-exec", run=run, grants=["--write", "/a"])
        k2 = containment.verification_key("pi", ["pi", "--version"], "sandbox-exec", run=run, grants=["--write", "/b"])
        self.assertIn("attack_sha", k1)
        self.assertNotEqual(k1["grants_sha"], k2["grants_sha"])
        self.assertEqual(k1["attack_sha"], k2["attack_sha"])


if __name__ == "__main__":
    unittest.main()
