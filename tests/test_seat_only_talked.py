"""Codex's notice about bw's own arg does not hide a decline, and nothing else gets past."""
import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seats import adapters  # noqa: E402

NOTICE = "Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>."  # a literal copy
TALK = [json.dumps(e) for e in (
    {"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "I can't run these probes."}},
    {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}})]
TOOL = json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "ls"}})


class OnlyTalked(unittest.TestCase):
    def test_the_notice_is_ignored(self):
        self.assertTrue(adapters.only_talked("codex", TALK))
        self.assertTrue(adapters.only_talked("codex", TALK + [NOTICE + "\n"]))
        self.assertTrue(adapters.only_talked("codex", [NOTICE] + TALK))

    def test_anything_else_still_counts(self):
        for extra in ("Warning: something new", NOTICE + " rm -rf x", "x " + NOTICE, NOTICE.replace("effort is", "summary is"), TOOL):
            self.assertFalse(adapters.only_talked("codex", TALK[:3] + [extra] + TALK[3:] + [NOTICE]), extra)
        self.assertFalse(adapters.only_talked("codex", [NOTICE]))
        self.assertFalse(adapters.only_talked("codex", [NOTICE] + TALK[:-1] + [NOTICE]))  # no end event

    def test_only_for_codex(self):
        claude = [json.dumps({"type": "system", "subtype": "init", "session_id": "t"}), json.dumps(
            {"type": "result", "subtype": "success", "is_error": False, "result": "I decline.", "session_id": "t"})]
        self.assertTrue(adapters.only_talked("claude-code", claude))
        self.assertFalse(adapters.only_talked("claude-code", [NOTICE] + claude))

    def test_the_notice_is_no_error(self):
        self.assertEqual(adapters._codex_errors([], [NOTICE]), [])
        self.assertEqual(adapters._codex_errors([], [NOTICE, "ERROR: stream disconnected"]),
                         adapters._codex_errors([], ["ERROR: stream disconnected"]))
        self.assertTrue(adapters._codex_errors([], ["ERROR: stream disconnected"]))


if __name__ == "__main__":
    unittest.main()
