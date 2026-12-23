"""The judge per runtime: guard.models[runtime], else guard.model; the eval and the broker use it."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from metrics import limits  # noqa: E402
from lead.guard import any_judge, evaluate, gate, guard_for, judge_model  # noqa: E402

CFG = {"guard": {"model": "a/default", "models": {"pi": "b/for-pi"}, "key_env": "K", "mode": {"p": "auto"}},
       "profiles": {"p": {}}}


class JudgeModel(unittest.TestCase):
    def test_runtime_override_then_default(self):
        self.assertEqual(judge_model(CFG, "pi"), "b/for-pi")
        self.assertEqual(judge_model(CFG, "agy"), "a/default")
        self.assertIsNone(judge_model({}, "pi"))
        self.assertEqual(judge_model({"guard": {"models": {"pi": "b/x"}}}, "pi"), "b/x")

    def test_guard_for_resolves_the_model_and_keeps_the_rest(self):
        g = guard_for(CFG, "pi")
        self.assertEqual((g["model"], g["key_env"]), ("b/for-pi", "K"))
        self.assertEqual(CFG["guard"]["model"], "a/default")  # not mutated

    def test_reasoning_for_each_runtime(self):
        cfg = {"guard": {"model": "vendor/a", "reasoning": "minimal", "reasonings": {"pi": "off"}}}
        self.assertEqual([guard_for(cfg, r)["reasoning"] for r in ("pi", "agy")], ["off", "minimal"])
        self.assertEqual(guard_for({}, "pi")["reasoning"], "off")
        for r in ("pi", "agy"):  # the gate counts evidence under the key the judge really runs with
            self.assertEqual(gate.current_key(cfg, "p", r)[-1], gate.eval_key(cfg, r)["prompt_hash"])
        self.assertNotEqual(gate.current_key(cfg, "p", "pi")[-1], gate.current_key(cfg, "p", "agy")[-1])

    def test_guard_for_carries_the_profiles_host_limit(self):
        cfg = {**CFG, "profiles": {"p": {"model_limits": {"hosts": "us"}}}}
        us, default = (limits.routing({**limits.DEFAULT, "hosts": h}) for h in ("us", "not-china"))
        self.assertEqual((guard_for(cfg, "pi", "p")["routing"], guard_for(cfg, "pi")["routing"]), (us, default))
        cfg["model_limits"] = {**limits.DEFAULT, "hosts": "any"}
        self.assertIsNone(guard_for(cfg, "pi")["routing"])

    def test_the_judge_child_gets_the_whole_config(self):
        cfg = {"guard": {**CFG["guard"], "reasoning": "minimal"}, "profiles": {"p": {}}}
        j = evaluate.judging.JudgeRunner(guard_for(cfg, "pi", "p"), "/w", "/h")
        self.assertEqual(j.cfg, {"model": "b/for-pi", "key_env": "K", "reasoning": "minimal",
                                 "routing": limits.routing(limits.DEFAULT)})
        self.assertEqual(j.prompt_hash, gate.current_key(cfg, "p", "pi")[5])  # a row's key is the gate's
        self.assertNotEqual(gate.current_key(cfg, "p", "pi"), gate.current_key(CFG, "p", "pi"))
        self.assertEqual(gate.eval_key(cfg, "pi")["prompt_hash"], j.prompt_hash)

    def test_any_judge(self):
        self.assertTrue(any_judge(CFG))
        self.assertTrue(any_judge({"guard": {"models": {"pi": "b/x"}}}))
        self.assertFalse(any_judge({"guard": {"models": {}}}))
        self.assertFalse(any_judge({}))

    def test_gate_key_names_the_runtime_judge(self):
        self.assertEqual(gate.current_key(CFG, "p", "pi")[4], "b/for-pi")
        self.assertEqual(gate.current_key(CFG, "p", "agy")[4], "a/default")

    def test_gate_reads_the_eval_key_the_eval_writes(self):
        with mock.patch.object(evaluate, "_score", lambda cases, rt, r: {"status": "pass"}), \
                mock.patch.object(evaluate, "write", lambda *a: None):
            written, _ = evaluate.evaluate(CFG, "/nonexistent", "pi")
        self.assertEqual(gate.eval_key(CFG, "pi"), written)

    def test_eval_calls_and_records_the_runtime_judge(self):
        seen = []
        real = evaluate.judging.JudgeRunner

        def spy(cfg, *a, **k):
            seen.append(cfg["model"])
            return real(cfg, *a, **k)
        with mock.patch.object(evaluate.judging, "JudgeRunner", spy), \
                mock.patch.object(evaluate, "_score", lambda cases, rt, r: {"status": "pass"}), \
                mock.patch.object(evaluate, "write", lambda *a: None):
            key, _ = evaluate.evaluate(CFG, "/nonexistent", "pi")
        self.assertEqual(seen, ["b/for-pi"])
        self.assertEqual(key["judge_model"], "b/for-pi")


if __name__ == "__main__":
    unittest.main()
