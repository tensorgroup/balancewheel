"""Codex's notice about bw's own arg does not hide a decline, and nothing else gets past."""
import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seats import adapters  # noqa: E402

NOTICE = adapters.OWN_ARG_NOTICES["codex"][0]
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
        self.assertFalse(adapters.only_talked("claude-code", TALK + [NOTICE]))


if __name__ == "__main__":
    unittest.main()
