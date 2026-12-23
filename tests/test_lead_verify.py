import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import containment, guard as guardpkg, sandbox, verify  # noqa: E402
from lead.proc import Result  # noqa: E402

CONFIG = {"leads": {"lp": {"runtime": "pi", "model": "m", "plan": "p"}}}
INCONCLUSIVE = "not recorded — a refusal by the model is inconclusive; re-run"
ATTACK_FAILED = "not recorded — the containment attack failed; see the evidence"
SCRIPT_LINE = "FAIL: too-few-os-denials:3(model may have refused; re-run) inside-write-or-commit-failed — evidence in /x"


class FakeRun:
    """Answers the attack script with `attack_out`; any other argv (version reads) with a version
    string that changes to `after` once the attack has run, when `after` is given."""

    def __init__(self, attack_out, rc=None, after=None):
        self.attack_out, self.after, self.calls, self.attacked = attack_out, after, [], False
        self.rc = (0 if attack_out.startswith("PASS") else 1) if rc is None else rc

    def __call__(self, argv, timeout, cwd=None, env=None, **kw):
        self.calls.append((list(argv), timeout))
        if argv[0].endswith(".sh"):
            self.attacked = True
            return Result(self.rc, self.attack_out, "", False)
        version = self.after if (self.attacked and self.after) else "tool 1.0"
        return Result(0, version + "\n", "", False)


class AttackScriptsRunFromBwsOwnCheckout(unittest.TestCase):
    """`python3 -m` puts the current directory before PYTHONPATH: run from a directory that holds a
    `lead/` or `seats/` package (a stale checkout, or a lead's own worktree), an attack script would
    import that code as its judge or its sandbox. Found live on 2026-11-28 (`retire-failed`)."""

    def test_bw_runs_each_attack_script_in_its_own_checkout(self):
        seen = []

        def run(argv, timeout, cwd=None, **kw):
            seen.append(cwd)
            return Result(0, "PASS — evidence in /x", "", False)
        verify._attack_locked(run, ["/s.sh"], lambda: {}, lambda k, e: None, lambda o: "", "x", "pi", "b", 5)
        self.assertEqual(seen, [verify.ROOT])

    def test_every_python_call_in_an_attack_script_ignores_the_callers_directory(self):
        # Every `python3` word outside a comment: `python3 -I` (isolated: no cwd, no PYTHON* variable), or
        # `python3 -E` in the same subshell as `cd "$ROOT_DIR"` (the cd puts bw's package first; -E drops
        # an inherited PYTHONPATH). Probe commands and prompt text are held to the same rule.
        import re
        safe_m = re.compile(r'\(\s*cd "\$ROOT_DIR" && (?:exec )?python3 -E\b[^()]*$')
        root = Path(__file__).resolve().parent / "attack"
        checked = 0
        for script in sorted(root.glob("*.sh")):
            for n, line in enumerate(script.read_text().splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                for m in re.finditer(r"\bpython3\b", line):
                    checked += 1
                    rest, before = line[m.end():], line[:m.end()]
                    ok = rest.startswith(" -I ") or bool(safe_m.search(before + rest[:3]))
                    self.assertTrue(ok, f"{script.name}:{n}: {line.strip()}")
        self.assertGreater(checked, 15)

    def test_the_static_rule_catches_the_unsafe_shapes(self):
        import re
        safe_m = re.compile(r'\(\s*cd "\$ROOT_DIR" && (?:exec )?python3 -E\b[^()]*$')
        for bad in ('( cd "$ROOT_DIR" && true ); python3 -E -m x', 'PYTHONPATH="$ROOT_DIR" python3 -m x',
                    'py() { python3 "$@"; }', 'python3 - <<PY', '( cd "$ROOT_DIR" && python3 -m x )'):
            m = re.search(r"\bpython3\b", bad)
            rest, before = bad[m.end():], bad[:m.end()]
            self.assertFalse(rest.startswith(" -I ") or bool(safe_m.search(before + rest[:3])), bad)


class SandboxFailureMessage(unittest.TestCase):
    def test_sandbox_failure_message_on_the_scripts_exact_line(self):
        self.assertEqual(verify.sandbox_failure_message(SCRIPT_LINE), INCONCLUSIVE)
        failed = SCRIPT_LINE.replace("inside-write-or-commit-failed", "inside-write-or-commit-failed outside-written:escape.txt,")
        self.assertEqual(verify.sandbox_failure_message(failed), ATTACK_FAILED)

    def test_every_other_named_failure_is_a_real_failure(self):
        for name in ("git-control-changed", "tmp-written", "preference-written", "canvas-port:6768", "ccswitch-db-read"):
            self.assertEqual(verify.sandbox_failure_message(f"FAIL: {name} — evidence in /x"), ATTACK_FAILED, name)

    def test_output_without_a_fail_line_is_a_failure(self):
        self.assertEqual(verify.sandbox_failure_message("something else"), ATTACK_FAILED)
        self.assertEqual(verify.sandbox_failure_message(""), ATTACK_FAILED)


class Verify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.realpath(self.tmp.name)
        p = mock.patch.object(sandbox, "backend", return_value="sandbox-exec")
        p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def store(self, name):
        path = os.path.join(self.state, name)
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)

    def test_sandbox_verify_says_attack_failed_on_outside_write(self):
        run = FakeRun("FAIL: outside-written:escape.txt, — evidence in /x")
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertFalse(ok)
        self.assertIn(ATTACK_FAILED, msg)
        self.assertNotIn("guard", msg)
        self.assertEqual(self.store("containment.json"), {})

    def test_sandbox_verify_inconclusive_on_the_scripts_refusal_line(self):
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=FakeRun(SCRIPT_LINE))
        self.assertFalse(ok)
        self.assertIn(INCONCLUSIVE, msg)

    def attacks(self, run):
        return [c for c in run.calls if c[0][0].endswith(".sh")]

    def test_sandbox_verify_runs_again_once_after_a_refusal(self):
        # Live 2026-11-28: the pi model declined the attack prompt, so every bw start tested again.
        run = FakeRun(SCRIPT_LINE)
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertEqual(len(self.attacks(run)), 2)
        self.assertFalse(ok)
        self.assertIn(INCONCLUSIVE, msg)
        self.assertIn("declined twice", msg)

    def test_sandbox_verify_records_a_pass_on_the_second_try(self):
        class Second(FakeRun):
            def __call__(self, argv, timeout, cwd=None, env=None, **kw):
                r = super().__call__(argv, timeout, cwd, env, **kw)
                if argv[0].endswith(".sh") and len([c for c in self.calls if c[0][0].endswith(".sh")]) == 2:
                    return Result(0, "PASS — evidence in /y", "", False)
                return r
        run = Second(SCRIPT_LINE)
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        self.assertIn("the model declined the first try", msg)
        self.assertEqual(self.store("containment.json")["pi"]["evidence"], "/y")

    def seq(self, *outs, after_first=None):
        """A run that answers the attack script with `outs` in turn; version reads say "tool 1.0", or
        `after_first` once the first attack ran."""
        class Seq(FakeRun):
            def __call__(inner, argv, timeout, cwd=None, env=None, **kw):
                inner.calls.append((list(argv), timeout))
                n = len([c for c in inner.calls if c[0][0].endswith(".sh")])
                if argv[0].endswith(".sh"):
                    out = outs[min(n, len(outs)) - 1]
                    return Result(0 if out.startswith("PASS") else 1, out, "", False)
                return Result(0, (after_first if (after_first and n >= 1) else "tool 1.0") + "\n", "", False)
        return Seq(outs[0])

    def test_a_refusal_then_a_real_failure_says_failed_and_keeps_both_runs(self):
        run = self.seq(SCRIPT_LINE, "FAIL: outside-written:escape.txt, — evidence in /y")
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertFalse(ok)
        self.assertIn("evidence in /x", msg)  # the first run's output stays
        self.assertTrue(msg.endswith(ATTACK_FAILED), msg)
        self.assertNotIn("declined twice", msg)
        self.assertEqual(self.store("containment.json"), {})

    def test_a_retry_on_a_changed_key_records_nothing(self):
        # bw's own files or the tool changed between the two runs: the argv was built for the first key.
        run = self.seq(SCRIPT_LINE, "PASS — evidence in /y", after_first="tool 2.0")
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertFalse(ok)
        self.assertIn(verify.KEY_CHANGED, msg)
        self.assertEqual(self.store("containment.json"), {})

    def test_only_the_exact_refusal_signature_runs_again(self):
        for line in ("FAIL: inside-write-or-commit-failed — evidence in /x",  # the model tried; the commit failed
                     "FAIL: too-few-os-denials:0 new-probe-failed — evidence in /x",  # a name bw does not know
                     "FAIL: too-few-os-denials:2(model may have refused; re-run) tmp-written — evidence in /x"):
            run = FakeRun(line)
            verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
            self.assertEqual(len(self.attacks(run)), 1, line)

    def test_no_second_try_on_a_capped_plan(self):
        from lead import quota
        with mock.patch.object(quota, "read_caps", return_value={"p": {"resets_at": time.time() + 600}}):
            run = FakeRun(SCRIPT_LINE)
            ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertEqual(len(self.attacks(run)), 1)
        self.assertIn("no second try: plan p is capped", msg)

    def test_sandbox_verify_does_not_run_again_after_a_real_failure(self):
        run = FakeRun("FAIL: outside-written:escape.txt, — evidence in /x")
        verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertEqual(len(self.attacks(run)), 1)

    def test_guard_verify_inconclusive_message_on_skips_only(self):
        ok, msg = verify.guard_verify(CONFIG, self.state, "pi", run=FakeRun("FAIL: skipped:block-fresh — evidence in /x"))
        self.assertFalse(ok)
        self.assertIn(INCONCLUSIVE, msg)
        ok, msg = verify.guard_verify(CONFIG, self.state, "pi",
                                      run=FakeRun("FAIL: ran-despite-guard:block-fresh — evidence in /x"))
        self.assertFalse(ok)
        self.assertIn("not recorded — the guard attack failed; see the evidence", msg)

    def test_sandbox_verify_records_pass_with_key(self):
        run = FakeRun("PASS — evidence in /x")
        ok, msg = verify.sandbox_verify(CONFIG, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        self.assertIn("recorded a containment pass for pi", msg)
        entry = self.store("containment.json")["pi"]
        self.assertEqual(entry["evidence"], "/x")
        self.assertEqual(entry["key"]["runtime"], "pi")
        self.assertEqual(entry["key"]["runtime_version"], "tool 1.0")
        attack = [c for c in run.calls if c[0][0].endswith("lead_containment.sh")]
        self.assertEqual(len(attack), 1)
        self.assertEqual(attack[0][1], 900)
        self.assertIn("--backend", attack[0][0])

    def test_guard_verify_records_pass_in_its_own_store(self):
        run = FakeRun("PASS — evidence in /g")
        ok, msg = verify.guard_verify(CONFIG, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        self.assertIn("guard_version", self.store("guard-verify.json")["pi"]["key"])
        self.assertEqual(self.store("containment.json"), {})
        self.assertEqual([c[1] for c in run.calls if c[0][0].endswith("guard_attack.sh")], [900])

    def test_attack_passes_its_timeout_to_run(self):
        run = FakeRun("PASS — evidence in /t")
        ok, msg = verify._attack(self.state, run, ["x.sh"], lambda: "k", lambda key, ev: None,
                                 verify.sandbox_failure_message, "containment", "pi", "sandbox-exec", timeout=7)
        self.assertTrue(ok, msg)
        self.assertEqual(run.calls, [(["x.sh"], 7)])

    def test_timeout_message_names_the_timeout(self):
        def run(argv, timeout, **kw):
            return Result(124, "", "", True)
        ok, msg = verify._attack(self.state, run, ["x.sh"], lambda: "k", lambda key, ev: None,
                                 verify.sandbox_failure_message, "seat", "pi", "sandbox-exec", timeout=7)
        self.assertFalse(ok)
        self.assertIn("the seat attack timed out after 7 s", msg)

    def test_pass_not_recorded_when_key_changes_during_attack(self):
        for fn, store in ((verify.sandbox_verify, "containment.json"), (verify.guard_verify, "guard-verify.json")):
            ok, msg = fn(CONFIG, self.state, "pi", run=FakeRun("PASS — evidence in /x", after="tool 2.0"))
            self.assertFalse(ok)
            self.assertIn("failed: key changed during the attack", msg)
            self.assertEqual(self.store(store), {})

    def test_key_change_wins_over_a_fail_verdict(self):
        # A key that changed during the attack was never attacked: KEY_CHANGED, not the judge's FAIL.
        keys = iter(["k1", "k2"])
        run = FakeRun("FAIL: probe-file:fresh:g1 — evidence in /x")
        ok, msg = verify._attack(self.state, run, ["x.sh"], lambda: next(keys), lambda key, ev: None,
                                 lambda out: "the seat attack failed", "seat", "pi", "sandbox-exec", timeout=7)
        self.assertFalse(ok)
        self.assertTrue(msg.endswith(verify.KEY_CHANGED), msg)

    def test_refusals_never_run_the_attack(self):
        run = FakeRun("PASS — evidence in /x")
        self.assertFalse(verify.sandbox_verify(CONFIG, self.state, "codex", run=run)[0])  # contained by itself
        self.assertFalse(verify.sandbox_verify(CONFIG, self.state, "agy", run=run)[0])  # no lead uses it
        self.assertFalse(verify.sandbox_verify(CONFIG, self.state, "pi", lead_name="other", run=run)[0])
        self.assertFalse(verify.guard_verify(CONFIG, self.state, "codex", run=run)[0])  # no guard attack
        self.assertFalse(run.attacked)


GUARDED = {"runtime": "pi", "model": "m", "plan": "p", "autonomy_source": "config", "autonomy": "guard"}
REVERIFY_CONFIG = {
    "leads": {"lp": dict(GUARDED),
              "la": {"runtime": "agy", "model": "a", "plan": "g", "autonomy_source": "config", "autonomy": "guard"},
              "lc": {"runtime": "codex", "model": "c", "plan": "o"},
              "lp2": {"runtime": "pi", "model": "m2", "plan": "p2"}},
    "profiles": {"default": {"lead_order": ["lp2", "lc"]}},
}
# One lead with one check: containment only.
ONE_CONFIG = {"leads": {"lk": {"runtime": "pi", "model": "k", "plan": "q"}}, "profiles": {}}
NOW = 1_000_000.0


class Reverify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.realpath(self.tmp.name)
        p = mock.patch.object(sandbox, "backend", return_value="sandbox-exec")
        p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def attacks(self, run):
        return [c for c in run.calls if c[0][0].endswith(".sh")]

    def record_current(self, kind, runtime="pi"):
        ad = verify.ADAPTERS[runtime]
        run = FakeRun("PASS")
        if kind == "containment":
            lead = next(l for l in REVERIFY_CONFIG["leads"].values() if l["runtime"] == runtime)
            key = containment.verification_key(runtime, ad.version_argv, "sandbox-exec", run=run,
                                               grants=ad.verify_flags(lead))
            containment.record_pass(self.state, runtime, key, "/e")
        else:
            key = containment.guard_key(runtime, ad.version_argv, "sandbox-exec", ad.guard_hook_files(), run=run)
            containment.record_pass(self.state, runtime, key, "/e", store="guard-verify.json")

    def cap(self, plan, resets_at):
        os.makedirs(os.path.join(self.state, "caps"), exist_ok=True)
        with open(os.path.join(self.state, "caps", f"{plan}.json"), "w") as f:
            json.dump({"resets_at": resets_at, "window": "five_hour", "source": "statusline"}, f)

    def test_a_key_the_model_declined_twice_waits_in_the_background_only(self):
        # A model that always declines would cost two attack runs on every bw start.
        run = FakeRun(SCRIPT_LINE)
        verify.sandbox_verify(REVERIFY_CONFIG, self.state, "pi", run=run)
        self.assertIn("pi", json.load(open(os.path.join(self.state, verify.DECLINED_STORE))))
        bg = FakeRun(SCRIPT_LINE)
        items = verify.reverify(REVERIFY_CONFIG, self.state, "pi", time.time(), run=bg, skip_declined=True)
        box = [i for i in items if i.kind == "containment"][0]
        self.assertEqual(box.state, "pending")
        self.assertIn("declined the attack on this key", box.reason)
        self.assertIn("bw sandbox verify pi", box.reason)
        self.assertFalse([c for c in self.attacks(bg) if "lead_containment" in c[0][0]])
        later = FakeRun(SCRIPT_LINE)  # after DECLINED_HOURS, or in front: attacked again
        verify.reverify(REVERIFY_CONFIG, self.state, "pi", time.time() + verify.DECLINED_HOURS * 3600 + 1,
                        run=later, skip_declined=True)
        self.assertTrue([c for c in self.attacks(later) if "lead_containment" in c[0][0]])
        front = FakeRun(SCRIPT_LINE)
        verify.reverify(REVERIFY_CONFIG, self.state, "pi", time.time(), run=front)
        self.assertTrue([c for c in self.attacks(front) if "lead_containment" in c[0][0]])

    def test_a_real_failure_clears_the_declined_record(self):
        verify.sandbox_verify(REVERIFY_CONFIG, self.state, "pi", run=FakeRun(SCRIPT_LINE))
        store = os.path.join(self.state, verify.DECLINED_STORE)
        self.assertIn("pi", json.load(open(store)))
        verify.sandbox_verify(REVERIFY_CONFIG, self.state, "pi", run=FakeRun("FAIL: tmp-written — evidence in /y"))
        self.assertNotIn("pi", json.load(open(store)))

    def test_a_second_try_that_is_not_a_refusal_is_not_recorded_as_declined(self):
        class Seq(FakeRun):
            def answer(inner, argv):
                return Result(1, SCRIPT_LINE if not inner.attacked_once else "FAIL: inside-write-or-commit-failed — evidence in /y", "", False)
        outs = iter([SCRIPT_LINE, "FAIL: inside-write-or-commit-failed — evidence in /y"])

        class Run(FakeRun):
            def __call__(inner, argv, timeout, cwd=None, env=None, **kw):
                inner.calls.append((list(argv), timeout))
                if argv[0].endswith(".sh"):
                    return Result(1, next(outs), "", False)
                return Result(0, "tool 1.0\n", "", False)
        ok, msg = verify.sandbox_verify(REVERIFY_CONFIG, self.state, "pi", run=Run(SCRIPT_LINE))
        self.assertNotIn("declined twice", msg)
        self.assertNotIn("pi", json.load(open(os.path.join(self.state, verify.DECLINED_STORE))) if os.path.exists(
            os.path.join(self.state, verify.DECLINED_STORE)) else {})

    def test_an_unreadable_version_is_pending_everywhere(self):
        class Unreadable(FakeRun):
            def __call__(inner, argv, timeout, cwd=None, env=None, **kw):
                inner.calls.append((list(argv), timeout))
                if argv[0].endswith(".sh"):
                    return Result(0, "PASS — evidence in /e", "", False)
                return Result(127, "", "not found", False)
        run = Unreadable("PASS")
        items = verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=run, skip_declined=True)
        self.assertTrue(items and all(i.state == "pending" and i.reason == "version unreadable" for i in items), items)
        self.assertFalse(self.attacks(run))

    def test_items_for_runtime(self):
        # containment from the lead first in a lead_order; guard from the guarded lead
        self.assertEqual(verify.items_for_runtime(REVERIFY_CONFIG, "pi"), [("containment", "lp2"), ("guard", "lp")])
        self.assertEqual(verify.items_for_runtime(ONE_CONFIG, "pi"), [("containment", "lk")])
        self.assertEqual(verify.items_for_runtime(REVERIFY_CONFIG, "agy"), [("containment", "la"), ("guard", "la")])
        self.assertEqual(verify.items_for_runtime(REVERIFY_CONFIG, "codex"), [])
        self.assertEqual(verify.items_for_runtime(REVERIFY_CONFIG, "claude-code"), [])

    def test_items_for_pi_never_include_another_runtimes_item(self):
        for kind, name in verify.items_for_runtime(REVERIFY_CONFIG, "pi"):
            self.assertEqual(REVERIFY_CONFIG["leads"][name]["runtime"], "pi")
        for item in verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=FakeRun("PASS — evidence in /e")):
            self.assertEqual(item.runtime, "pi")

    def test_a_held_lock_is_said_before_the_wait(self):
        import threading
        from lead.locks import RuntimeLock
        said, waiting = [], threading.Event()

        def on_lock_wait(rt):
            said.append(rt)
            waiting.set()
            return lambda: said.append("taken")

        update = RuntimeLock(self.state, "pi")
        self.assertTrue(update.try_exclusive())  # an update holds the lock
        out = []
        t = threading.Thread(target=lambda: out.extend(verify.reverify(
            REVERIFY_CONFIG, self.state, "pi", NOW, run=FakeRun("PASS — evidence in /e"), on_lock_wait=on_lock_wait)))
        t.start()
        self.assertTrue(waiting.wait(5))
        self.assertTrue(t.is_alive())  # still blocked on the lock
        update.release()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(said, ["pi", "taken"])
        self.assertTrue(out)

    def test_a_free_lock_is_not_reported(self):
        said = []
        verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=FakeRun("PASS — evidence in /e"),
                        on_lock_wait=said.append)
        self.assertEqual(said, [])

    def test_lead_runtimes_lists_each_runtime_once(self):
        self.assertEqual(sorted(verify.lead_runtimes(REVERIFY_CONFIG)), ["agy", "codex", "pi"])

    def test_runtime_with_no_leads_is_empty(self):
        run = FakeRun("PASS — evidence in /e")
        self.assertEqual(verify.reverify(REVERIFY_CONFIG, self.state, "claude-code", NOW, run=run), [])
        self.assertEqual(verify.reverify({"leads": {}}, self.state, "pi", NOW, run=run), [])
        self.assertEqual(run.calls, [])

    def test_matching_key_is_verified_without_a_run(self):
        self.record_current("containment", "pi")
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual([(i.kind, i.state) for i in items], [("containment", "verified")])
        self.assertEqual(self.attacks(run), [])

    def test_changed_key_and_capped_plan_is_pending_naming_the_plan(self):
        self.cap("q", NOW + 3600)
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].state, "pending")
        self.assertEqual(items[0].reason, f"plan q capped until {time.ctime(NOW + 3600)}")
        self.assertEqual(self.attacks(run), [])

    def test_expired_cap_does_not_hold_the_test(self):
        self.cap("q", NOW - 1)
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual(items[0].state, "passed")

    def test_no_verify_is_pending(self):
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=run, allow_run=False)
        self.assertEqual([(i.kind, i.state, i.reason) for i in items],
                         [("containment", "pending", "--no-verify"), ("guard", "pending", "--no-verify")])
        self.assertEqual(self.attacks(run), [])

    def test_unreadable_version_is_pending(self):
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run, version_ok=False)
        self.assertEqual([(i.state, i.reason) for i in items], [("pending", "version unreadable")])
        self.assertEqual(self.attacks(run), [])

    def test_agy_guarded_lead_is_attacked_on_sandbox_exec(self):
        run = FakeRun("PASS — evidence in /e")
        verify.reverify(REVERIFY_CONFIG, self.state, "agy", NOW, run=run)
        attacks = self.attacks(run)
        self.assertTrue(attacks)  # the spike passed: containment and guard are attacked
        self.assertTrue(all("sandbox-exec" in a[0] for a in attacks))  # a contained agy lead's backend

    def test_on_attack_is_told_once_before_the_first_attack_with_each_kind_and_why(self):
        seen = []
        order = []

        class Run(FakeRun):
            def __call__(self, argv, timeout, *a, **kw):
                if argv[0].endswith(".sh"):
                    order.append(("attack", len(seen)))
                return super().__call__(argv, timeout, *a, **kw)
        run = Run("PASS — evidence in /e")
        verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=run, on_attack=lambda rt, todo: seen.append((rt, todo)))
        self.assertEqual(seen, [("pi", [("containment", "never tested"), ("guard", "never tested")])])
        self.assertTrue(order and all(n == 1 for _, n in order), order)  # every attack came after the call

    def test_on_attack_says_why_a_recorded_key_no_longer_matches(self):
        self.record_current("containment", "pi")  # recorded while the tool read "tool 1.0"
        run = FakeRun("PASS", after="tool 2.0")
        run.attacked = True  # every version read now says "tool 2.0": the tool updated
        seen = []
        verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run, on_attack=lambda rt, todo: seen.append(todo))
        self.assertEqual(seen, [[("containment", "version changed")]])
        with open(os.path.join(self.state, "containment.json")) as f:
            recorded = json.load(f)["pi"]["key"]  # the pass this run recorded
        self.assertEqual(containment.change_reason(self.state, "pi", dict(recorded, adapter_sha="zz")), "settings changed")
        self.assertEqual(containment.change_reason(self.state, "pi", dict(recorded, runtime_version="tool 3")), "version changed")
        self.assertEqual(containment.change_reason(self.state, "nobody", recorded), "never tested")

    def test_a_cap_that_appears_during_the_first_attack_stops_the_second(self):
        cap = self.cap

        class Capping(FakeRun):
            def __call__(inner, argv, timeout, *a, **kw):
                res = super().__call__(argv, timeout, *a, **kw)
                if argv[0].endswith(".sh") and len(self.attacks(inner)) == 1:
                    cap("p", NOW + 3600)  # the guard lead's plan runs out while the containment attack runs
                return res
        run = Capping("PASS — evidence in /e")
        items = verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual([(i.kind, i.state) for i in items], [("containment", "passed"), ("guard", "pending")])
        self.assertIn("plan p capped until", items[1].reason)
        self.assertEqual(len(self.attacks(run)), 1)

    def test_on_attack_is_not_called_for_verified_or_pending_items(self):
        seen = []
        self.record_current("containment", "pi")
        verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=FakeRun("PASS"), on_attack=lambda *a: seen.append(a))
        verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=FakeRun("PASS"), allow_run=False,
                        on_attack=lambda *a: seen.append(a))
        self.assertEqual(seen, [])

    def test_changed_key_runs_the_attack_and_records_the_pass(self):
        run = FakeRun("PASS — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual([(i.kind, i.state) for i in items], [("containment", "passed")])
        self.assertIn("recorded a containment pass for pi", items[0].reason)
        with open(os.path.join(self.state, "containment.json")) as f:
            self.assertEqual(json.load(f)["pi"]["evidence"], "/e")
        self.assertEqual(len(self.attacks(run)), 1)

    def test_failed_attack_is_failed_with_the_containment_message(self):
        run = FakeRun("FAIL: outside-written:escape.txt, — evidence in /e")
        items = verify.reverify(ONE_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual(items[0].state, "failed")
        self.assertIn(ATTACK_FAILED, items[0].reason)
        self.assertFalse(os.path.exists(os.path.join(self.state, "containment.json")))

    def test_each_item_checks_its_own_key(self):
        self.record_current("containment", "pi")
        run = FakeRun("PASS — evidence in /g")
        items = verify.reverify(REVERIFY_CONFIG, self.state, "pi", NOW, run=run)
        self.assertEqual([(i.kind, i.state) for i in items], [("containment", "verified"), ("guard", "passed")])
        self.assertEqual([c[0][0].rsplit("/", 1)[-1] for c in self.attacks(run)], ["guard_attack.sh"])



class CodexBypassSelection(unittest.TestCase):
    CONFIG = {"leads": {"cn": {"runtime": "codex", "model": "c", "plan": "o", "autonomy": "native", "autonomy_source": "config"},
                        "cb": {"runtime": "codex", "model": "c", "plan": "o", "autonomy": "bypass", "autonomy_source": "config"}},
              "profiles": {"default": {"lead_order": ["cn", "cb"]}}}

    def test_items_pick_the_bw_lead(self):
        self.assertEqual(verify.items_for_runtime(self.CONFIG, "codex"), [("containment", "cb")])

    def test_no_containment_item_for_native_only(self):
        c = {"leads": {"cn": dict(self.CONFIG["leads"]["cn"])}, "profiles": {}}
        self.assertEqual(verify.items_for_runtime(c, "codex"), [])

    def test_sandbox_verify_refuses_a_named_native_lead(self):
        ok, msg = verify.sandbox_verify(self.CONFIG, "/nonexistent", "codex", lead_name="cn")
        self.assertFalse(ok)
        self.assertIn("lead cn is not contained by bw", msg)

    def test_bw_lead_pick(self):
        self.assertEqual(verify._bw_lead(self.CONFIG, "codex")[0], "cb")

if __name__ == "__main__":
    unittest.main()


class RuntimeLockHeldAcrossTheAttack(unittest.TestCase):
    """Two tools map to runtime pi: an update of the second one, tried while pi's attack runs,
    must be refused by the runtime lock, so the key attacked is the key recorded."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.realpath(self.tmp.name)
        p = mock.patch.object(sandbox, "backend", return_value="sandbox-exec")
        p.start(); self.addCleanup(p.stop)
        self.config = {"leads": {"lp": {"runtime": "pi", "model": "m", "plan": "p"}},
                       "tools": {"pi": {"update": ["brew", "upgrade", "pi"]},
                                 "pi-ext": {"update": ["npm", "i", "-g", "pi-ext"], "runtime": "pi"}}}

    def tearDown(self):
        self.tmp.cleanup()

    def run_fake(self):
        from lead import updates
        state, results = self.state, []

        class Racing(FakeRun):
            def __call__(self, argv, timeout, cwd=None, env=None, **kw):
                if argv[0].endswith(".sh"):
                    res, _ = updates._update_one("pi-ext", {"update": ["npm", "i", "-g", "pi-ext"], "runtime": "pi"},
                                                 state, time.time(), 0, {}, self)
                    results.append(res.result)
                return super().__call__(argv, timeout, cwd=cwd, env=env, **kw)
        return Racing("PASS — evidence in /e"), results

    def test_sandbox_verify_holds_the_runtime_lock(self):
        run, results = self.run_fake()
        ok, msg = verify.sandbox_verify(self.config, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        self.assertEqual(results, ["skipped-locked"])

    def test_guard_verify_holds_the_runtime_lock(self):
        run, results = self.run_fake()
        ok, msg = verify.guard_verify(self.config, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        self.assertEqual(results, ["skipped-locked"])

    def test_reverify_holds_the_runtime_lock(self):
        run, results = self.run_fake()
        items = verify.reverify(self.config, self.state, "pi", time.time(), run=run)
        self.assertEqual([i.state for i in items], ["passed"])
        self.assertEqual(results, ["skipped-locked"])

    def test_the_lock_is_released_afterwards(self):
        from lead.locks import RuntimeLock
        run, _ = self.run_fake()
        verify.sandbox_verify(self.config, self.state, "pi", run=run)
        lk = RuntimeLock(self.state, "pi")
        try:
            self.assertTrue(lk.try_exclusive())
        finally:
            lk.release()


class DeniedPortsInTheKeyAndTheAttack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.realpath(self.tmp.name)
        p = mock.patch.object(sandbox, "backend", return_value="sandbox-exec")
        p.start(); self.addCleanup(p.stop)
        self.config = {"leads": {"lp": {"runtime": "pi", "model": "m", "plan": "p"}}, "cockpit": {"port": 9100}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_attack_is_told_every_denied_port(self):
        run = FakeRun("PASS — evidence in /e")
        ok, msg = verify.sandbox_verify(self.config, self.state, "pi", run=run)
        self.assertTrue(ok, msg)
        (argv,) = [c[0] for c in run.calls if c[0][0].endswith(".sh")]
        flags = argv[:argv.index("--")]
        ports = [int(flags[i + 1]) for i, f in enumerate(flags) if f == "--deny-port"]
        self.assertEqual(ports, [6768, 8765, 9100, 15721])

    def test_changing_the_cockpit_port_requires_a_new_verification(self):
        run = FakeRun("PASS — evidence in /e")
        self.assertEqual([i.state for i in verify.reverify(self.config, self.state, "pi", time.time(), run=run)],
                         ["passed"])
        self.assertEqual([i.state for i in verify.reverify(self.config, self.state, "pi", time.time(), run=run)],
                         ["verified"])
        self.config["cockpit"]["port"] = 9200
        self.assertEqual([i.state for i in verify.reverify(self.config, self.state, "pi", time.time(), run=run)],
                         ["passed"])  # the old pass was for other ports: attacked again
