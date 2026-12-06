import hashlib, json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "metrics"))
from lead import inbox  # noqa: E402
from lead.projects import resolve_project  # noqa: E402

try:
    import test_sandbox as _harness  # unittest discover -s tests
except ImportError:
    from tests import test_sandbox as _harness  # python3 -m unittest tests.test_inbox

KEY = "0123456789ab"
CANARY = "SECRET-c4n4ry"


class InboxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))
        self.state = str(self.root / "state")
        self.asks = Path(inbox.asks_dir(self.state, KEY))
        self.asks.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self, name, text):
        tmp = self.asks / f".tmp-{name}"
        tmp.write_bytes(text if isinstance(text, bytes) else text.encode())
        os.rename(tmp, self.asks / f"{name}.ask")

    def ingest(self, session="s1"):
        return inbox.ingest(self.state, KEY, "/w", "la", session)

    def items(self):
        return inbox.load(self.state)["items"]


class Ingest(InboxCase):
    def test_two_asks_become_two_records_and_the_files_go(self):
        self.publish("a", "@human ask\nwhich db?\nmore")
        self.publish("b", "deploy now?")
        recs, note = self.ingest()
        self.assertIsNone(note)
        self.assertEqual([r["text"] for r in recs], ["which db?\nmore", "deploy now?"])
        self.assertEqual(list(self.asks.iterdir()), [])
        r = recs[0]
        self.assertEqual((r["type"], r["project"], r["worktree"], r["from"], r["session_id"], r["status"]),
                         ("ask", KEY, "/w", "la", "s1", "open"))
        self.assertEqual(r["id"], hashlib.sha1(b"a.ask" + b"@human ask\nwhich db?\nmore").hexdigest()[:8])
        self.assertEqual(len(self.items()), 2)
        self.assertEqual(os.stat(inbox.path(self.state)).st_mode & 0o777, 0o600)

    def test_half_written_tmp_file_ignored_and_left(self):
        (self.asks / ".tmp-x").write_text("half")
        (self.asks / ".tmp-y.ask").write_text("half")
        (self.asks / "notes.txt").write_text("not an ask")
        self.assertEqual(self.ingest(), ([], None))
        self.assertEqual(sorted(p.name for p in self.asks.iterdir()), [".tmp-x", ".tmp-y.ask", "notes.txt"])

    def test_reingest_after_a_crash_before_unlink_is_one_record(self):
        self.publish("a", "q?")
        data = (self.asks / "a.ask").read_bytes()
        self.ingest()
        (self.asks / "a.ask").write_bytes(data)  # as if bw died after recording, before unlinking
        recs, _ = self.ingest()
        self.assertEqual(recs, [])
        self.assertEqual(len(self.items()), 1)
        self.assertFalse((self.asks / "a.ask").exists())

    def test_symlink_to_a_canary_is_not_read_and_removed(self):
        canary = self.root / "canary"; canary.write_text(CANARY)
        os.symlink(canary, self.asks / "s.ask")
        recs, _ = self.ingest()
        self.assertEqual(recs, [])
        self.assertFalse(os.path.lexists(self.asks / "s.ask"))
        self.assertEqual(canary.read_text(), CANARY)
        self.assertNotIn(CANARY, Path(inbox.path(self.state)).read_text() if os.path.exists(inbox.path(self.state)) else "")

    def test_fifo_returns_quickly(self):
        os.mkfifo(self.asks / "x.ask")
        t0 = time.time()
        recs, _ = self.ingest()
        self.assertLess(time.time() - t0, 1.0)
        self.assertEqual(recs, [])
        self.assertFalse(os.path.lexists(self.asks / "x.ask"))

    def test_directory_skipped_with_one_notice(self):
        (self.asks / "y.ask").mkdir()
        recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertIn("y.ask", note)
        self.assertTrue((self.asks / "y.ask").is_dir())

    def test_thousands_of_ask_directories_make_a_bounded_notice(self):
        for i in range(5000):
            (self.asks / (f"{i:04d}" + "\x1b" * 200 + "d" * 47 + ".ask")).mkdir()
        recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertLess(len(note), 2000)
        self.assertIn("and 4995 more", note)

    def test_big_file_reads_64_kib(self):
        data = b"q" * (10 * 1024 * 1024)
        self.publish("big", data)
        recs, _ = self.ingest()
        self.assertEqual(recs[0]["id"], hashlib.sha1(b"big.ask" + data[:64 * 1024]).hexdigest()[:8])
        self.assertEqual(recs[0]["text"], "q" * 2000 + " [truncated]")

    def test_500_asks_make_50_records_and_one_notice(self):
        for i in range(500):
            self.publish(f"a{i:03d}", f"question {i}")
        recs, note = self.ingest()
        self.assertEqual(len(recs), 50)
        self.assertIn("450", note)
        self.assertEqual(list(self.asks.iterdir()), [])
        self.publish("late", "one more")
        recs, note = self.ingest()  # the same session is still over its limit
        self.assertEqual(recs, [])
        self.assertIn("1 ", note)
        self.assertEqual(len(self.ingest(session="s2")[0]), 0)

    def test_asks_dir_replaced_by_a_file_is_a_notice_not_an_exception(self):
        shutil.rmtree(self.asks); self.asks.write_text("x")
        recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertIn("asks", note)

    def test_asks_dir_symlinked_elsewhere_is_not_followed(self):
        other = self.root / "other"; other.mkdir(); (other / "v.ask").write_text("victim")
        shutil.rmtree(self.asks); os.symlink(other, self.asks)
        recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertIsNotNone(note)
        self.assertTrue((other / "v.ask").exists(), "bw unlinked a file through a symlinked asks dir")

    def test_an_unwritable_inbox_is_a_notice_and_the_ask_stays(self):
        self.publish("a", "q?")
        with mock.patch.object(inbox.store, "append", side_effect=OSError("disk full")):
            recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertIn("OSError", note)
        self.assertTrue((self.asks / "a.ask").exists())


class Records(InboxCase):
    def test_answer_unknown_and_twice(self):
        with self.assertRaises(KeyError):
            inbox.answer(self.state, "nope", "x")
        self.publish("a", "q?")
        (r,), _ = self.ingest()
        a = inbox.answer(self.state, r["id"], "yes")
        self.assertEqual((a["type"], a["ask_id"], a["from"], a["text"]), ("answer", r["id"], "user", "yes"))
        with self.assertRaises(ValueError):
            inbox.answer(self.state, r["id"], "again")
        item = self.items()[0]
        self.assertEqual(item["status"], "answered")
        self.assertEqual(item["answer"]["text"], "yes")
        self.assertEqual(inbox.open_items(self.state), [])

    def test_duplicate_notices_collapse_and_an_answered_one_closes(self):
        n = inbox.notice(self.state, KEY, "all-capped", "all leads capped")
        self.assertIsNotNone(n)
        self.assertIsNone(inbox.notice(self.state, KEY, "all-capped", "all leads capped again"))
        self.assertIsNotNone(inbox.notice(self.state, "otherkey00000", "all-capped", "x"))
        self.assertIsNotNone(inbox.notice(self.state, KEY, "inbox", "x"))
        self.assertEqual(len(inbox.open_items(self.state, KEY)), 2)
        inbox.answer(self.state, n["id"], "ok")
        self.assertEqual([i["kind"] for i in inbox.open_items(self.state, KEY)], ["inbox"])
        self.assertIsNotNone(inbox.notice(self.state, KEY, "all-capped", "capped again"))
        with self.assertRaises(ValueError):
            inbox.notice(self.state, KEY, "made-up", "x")
        self.assertEqual(inbox.NOTICE_KINDS,
                         {"all-capped", "pinned-capped", "router-shadow", "guard-unreachable", "guard-judge-down", "inbox", "triage",
                          "panel"})

    def test_notice_dedupes_per_key(self):
        a = inbox.notice(self.state, KEY, "panel", "a", key="p1111111")
        self.assertIsNotNone(a)
        self.assertEqual(a["key"], "p1111111")
        self.assertIsNotNone(inbox.notice(self.state, KEY, "panel", "b", key="p2222222"))
        self.assertIsNone(inbox.notice(self.state, KEY, "panel", "c", key="p1111111"))
        self.assertIsNotNone(inbox.notice(self.state, KEY, "panel", "d"))
        self.assertIsNone(inbox.notice(self.state, KEY, "panel", "e"))
        n = inbox.notice(self.state, KEY, "inbox", "d")
        self.assertIsNotNone(n)
        self.assertNotIn("key", n)
        self.assertIsNone(inbox.notice(self.state, KEY, "inbox", "e"))

    def test_read_at_is_public(self):
        (self.asks / "x.ask").write_bytes(b"hello")
        dfd = os.open(self.asks, os.O_RDONLY | os.O_DIRECTORY)
        try:
            self.assertEqual(inbox.read_at(dfd, "x.ask"), b"hello")
        finally:
            os.close(dfd)
        self.assertFalse(hasattr(inbox, "_read"))

    def test_view_holds_answers_and_ask_ids_never_ask_text(self):
        self.publish("a", "ASK-TEXT-secret question")
        self.publish("b", "unanswered one")
        (r, _r2), _ = self.ingest()
        inbox.answer(self.state, r["id"], "use \x1b[2J postgres")
        inbox.write_view(self.state, KEY)
        view = Path(inbox.view_path(self.state, KEY))
        self.assertEqual(view.parent, Path(self.state) / "inbox-view" / KEY)
        body = view.read_text()
        self.assertIn(f"@lead answer [id:{r['id']}]", body)
        self.assertIn("use \\x1b[2J postgres", body)
        self.assertNotIn("\x1b", body)
        self.assertNotIn("ASK-TEXT", body)
        self.assertNotIn("unanswered", body)
        self.assertEqual([p.name for p in view.parent.iterdir()], ["answers.md"])  # no temp left behind

    def test_a_stale_view_writer_cannot_drop_a_delivered_answer(self):
        import threading
        self.publish("a", "q?")
        (r,), _ = self.ingest()
        loaded, go = threading.Event(), threading.Event()
        real_load = inbox.load

        def load(state):
            res = real_load(state)
            if threading.current_thread().name == "stale":  # read before the answer, written after it
                loaded.set()
                go.wait(5)
            return res

        def fresh():
            inbox.answer(self.state, r["id"], "yes, ship it")
            inbox.write_view(self.state, KEY)

        with mock.patch.object(inbox, "load", load):
            stale = threading.Thread(target=inbox.write_view, args=(self.state, KEY), name="stale")
            stale.start()
            self.assertTrue(loaded.wait(5))
            t = threading.Thread(target=fresh, name="fresh")
            t.start()
            t.join(0.5)
            go.set()
            stale.join(5); t.join(5)
        self.assertIn("yes, ship it", Path(inbox.view_path(self.state, KEY)).read_text())

    def test_handoff_items_are_bounded(self):
        for i in range(200):
            inbox.ask(self.state, KEY, "/w", "la", "s1", f"q{i} " + "\x1b" * 1995 + "\nmore", f"{i:08x}")
        lines = inbox.handoff_items(self.state, KEY)
        self.assertEqual(len(lines), inbox.HANDOFF_ITEMS + 1)
        self.assertTrue(all(len(l) <= inbox.HANDOFF_ITEM_CHARS for l in lines))
        self.assertEqual(lines[-1], "190 more — run `bw inbox --project`")
        self.assertTrue(lines[0].startswith("[00000000] q0 "))
        self.assertNotIn("\x1b", "".join(lines))
        from lead.handoff import build_handoff, INBOX_LIMIT
        h = build_handoff(str(self.root), None, self.state, KEY, ["x" * 5000] * 10)
        self.assertLessEqual(len(h.split("open questions for the user:\n", 1)[1]), INBOX_LIMIT)

    def test_load_reports_an_answer_to_nothing(self):
        inbox._append(self.state, {"type": "answer", "id": "x", "ask_id": "gone", "from": "user", "text": "t"})
        self.assertTrue(any("gone" in w for w in inbox.load(self.state)["warnings"]))


@unittest.skipUnless(shutil.which("sandbox-exec"), "macOS sandbox-exec required")
class ViewUnwritableSeatbelt(unittest.TestCase):
    """A contained lead cannot write the answers view (Task 0a's escape harness)."""
    backend = "sandbox-exec"
    setUp, tearDown, sh = _harness.EscapesUnderSeatbelt.setUp, _harness.EscapesUnderSeatbelt.tearDown, \
        _harness.EscapesUnderSeatbelt.sh

    def test_contained_lead_cannot_append_to_the_view(self):
        key = resolve_project(str(self.wt), {"projects": {}, "default_profile": "d"}).worktree_key
        a = Path(inbox.asks_dir(str(self.state), key)); a.mkdir(parents=True)
        (a / "q.ask").write_text("q?")
        (r,), _ = inbox.ingest(str(self.state), key, str(self.wt), "la", "s")
        inbox.answer(str(self.state), r["id"], "ANSWER")
        inbox.write_view(str(self.state), key)
        view = Path(inbox.view_path(str(self.state), key))
        before = view.read_bytes()
        out = self.sh(self.wt, f'echo x >> "{view}"; cat "{view}"')
        self.assertIn("ANSWER", out.stdout)  # readable
        self.assertEqual(view.read_bytes(), before)


@unittest.skipUnless(shutil.which("nono"), "nono not installed")
class ViewUnwritableNono(ViewUnwritableSeatbelt):
    backend = "nono"


class CliBase(InboxCase):
    BW = str(ROOT / "bin" / "bw")

    def setUp(self):
        super().setUp()
        self.repo = self.root / "app"; self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.log = self.root / "metrics.jsonl"
        cfg = {"schema_version": 2, "plans": {"pa": {"billing": "plan", "quota": "none"}},
               "leads": {"la": {"runtime": "codex", "model": "a", "plan": "pa"}},
               "seats": {"s1": {"runtime": "codex", "model": "x", "roles": ["review"]}},
               "profiles": {"p": {"lead_order": ["la"]}}, "default_profile": "p",
               "state_dir": self.state, "metrics_log": str(self.log)}
        self.cfg = self.root / "config.json"; self.cfg.write_text(json.dumps(cfg))
        self.key = resolve_project(str(self.repo), {"projects": {}, "default_profile": "p"}).worktree_key
        self.asks = Path(inbox.asks_dir(self.state, self.key)); self.asks.mkdir(parents=True)

    def bw(self, *args):
        env = {**os.environ, "BALANCEWHEEL_CONFIG": str(self.cfg), "BW_STATE_DIR": self.state,
               "BW_ORCA_SUPPORT": str(self.root / "no-orca"), "BW_CCSWITCH_DIR": str(self.root / "no-cc")}
        return subprocess.run([sys.executable, self.BW, *args], cwd=str(self.repo), env=env,
                              capture_output=True, text=True)


class Cli(CliBase):
    def test_unreadable_inbox_is_one_line_and_exit_1(self):
        (Path(self.state) / "inbox.jsonl").mkdir(parents=True)  # reading it raises IsADirectoryError
        for args in (["inbox"], ["answer", "deadbeef", "x"]):
            r = self.bw(*args)
            self.assertEqual(r.returncode, 1, (args, r.stderr))
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual(r.stderr.strip().count("\n"), 0, r.stderr)
            self.assertIn("the inbox could not be read (IsADirectoryError)", r.stderr)

    def test_inbox_lists_escaped_and_answer_closes(self):
        self.publish("a", "wipe? \x1b[2J now")
        (r,), _ = inbox.ingest(self.state, self.key, str(self.repo), "la", "s1")
        inbox.notice(self.state, "elsewhere000", "all-capped", "all leads capped")
        out = self.bw("inbox").stdout
        self.assertIn(r["id"], out)
        self.assertIn("wipe? \\x1b[2J now", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("all-capped", out)
        self.assertNotIn("all-capped", self.bw("inbox", "--project").stdout)
        res = self.bw("answer", r["id"], "no, keep it")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("the lead sees it in its inbox file; tell it to look", res.stdout)
        self.assertIn("no, keep it", Path(inbox.view_path(self.state, self.key)).read_text())
        self.assertNotIn(r["id"], self.bw("inbox").stdout)
        self.assertIn(r["id"], self.bw("inbox", "--all").stdout)
        again = self.bw("answer", r["id"], "twice")
        self.assertEqual(again.returncode, 1)
        self.assertIn("already answered", again.stderr)
        events = [json.loads(l) for l in self.log.read_text().splitlines()]
        ans = [e for e in events if e["type"] == "answer"]
        self.assertEqual(len(ans), 1)
        self.assertEqual(ans[0]["ask_id"], r["id"])
        self.assertNotIn("text", ans[0])

    def test_answer_survives_a_failed_view_refresh(self):
        self.publish("a", "q?")
        (r,), _ = inbox.ingest(self.state, self.key, str(self.repo), "la", "s1")
        view_dir = Path(self.state) / "inbox-view"
        view_dir.write_text("not a dir")  # write_view cannot create its dir
        res = self.bw("answer", r["id"], "yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("recorded", res.stdout + res.stderr)
        self.assertIn("next session start", res.stdout + res.stderr)
        self.assertEqual(inbox.load(self.state)["items"][0]["status"], "answered")

    def test_answer_unknown_id_exits_1_naming_it(self):
        res = self.bw("answer", "deadbeef", "x")
        self.assertEqual(res.returncode, 1)
        self.assertIn("deadbeef", res.stderr)

    def test_status_lists_open_asks(self):
        self.publish("a", "which \x1b[2J branch?")
        (r,), _ = inbox.ingest(self.state, self.key, str(self.repo), "la", "s1")
        out = self.bw("status").stdout
        self.assertIn("inbox:", out)
        self.assertIn(r["id"], out)
        self.assertIn("which \\x1b[2J branch?", out)
        self.assertNotIn("\x1b", out)

    def test_inbox_expires_gone_worktrees_flags_old_asks_and_all_shows_reasons(self):
        gone = self.root / "gone"
        old = inbox.ask(self.state, self.key, str(self.repo), "la", "s1", "old one?", "bbbb0001",
                        now=time.time() - 30 * 3600)
        new = inbox.ask(self.state, self.key, str(self.repo), "la", "s1", "new one?", "bbbb0002")
        dead = inbox.ask(self.state, self.key, str(gone), "la", "s1", "dead one?", "bbbb0003")
        inbox.withdraw(self.state, new["id"], "lead", "learned it")
        out = self.bw("inbox").stdout
        self.assertIn("closed 1 ask whose worktree no longer exists", out)
        inbox.ask(self.state, "other0000000", str(gone), "la", "s1", "elsewhere?", "bbbb0004")
        self.assertNotIn("closed", self.bw("inbox", "--project").stdout)
        line = next(l for l in out.splitlines() if l.startswith(f"[{old['id']}]"))
        self.assertIn("30h ago · maybe stale", line)
        self.assertNotIn(dead["id"], out.replace("closed 1 ask", ""))
        self.assertNotIn(new["id"], out)
        full = self.bw("inbox", "--all").stdout
        self.assertIn("withdrawn by the lead: learned it", full)
        self.assertIn("expired by bw: its worktree", full)
        cfg = json.loads(self.cfg.read_text()); cfg.update(schema_version=3, inbox={"stale_hours": 48})
        self.cfg.write_text(json.dumps(cfg))
        r = self.bw("inbox")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("maybe stale", r.stdout)



class Triage(InboxCase):
    def asked(self, text="pick?\nRecommendation: a"):
        self.publish("a", text)
        return self.ingest()[0][0]

    def test_a_decision_closes_the_ask_and_is_not_the_users(self):
        r = self.asked()
        self.assertIsNotNone(inbox.triage_answer(self.state, r["id"], {"strong_case": 0.9}))
        (i,) = self.items()
        self.assertEqual((i["status"], i["answer"]["from"]), ("answered", "triage"))
        self.assertEqual(inbox.open_items(self.state), [])

    def test_the_view_labels_a_decision_and_never_as_an_answer(self):
        r = self.asked()
        inbox.triage_answer(self.state, r["id"], {})
        inbox.write_view(self.state, KEY)
        view = Path(inbox.view_path(self.state, KEY)).read_text()
        self.assertIn(f"@bw decision [id:{r['id']}]", view)
        self.assertNotIn("@lead answer", view)
        self.assertIn("not the user's answer", view)

    def test_a_user_answer_supersedes_a_decision_and_then_stands(self):
        r = self.asked()
        inbox.triage_answer(self.state, r["id"], {})
        inbox.answer(self.state, r["id"], "no, b")
        inbox.write_view(self.state, KEY)
        (i,) = self.items()
        self.assertEqual((i["answer"]["text"], i["answer"]["from"]), ("no, b", "user"))
        view = Path(inbox.view_path(self.state, KEY)).read_text()
        self.assertIn("@lead answer", view)
        self.assertNotIn("@bw decision", view)
        with self.assertRaises(ValueError):
            inbox.answer(self.state, r["id"], "again")

    def test_the_user_getting_there_first_drops_the_decision(self):
        r = self.asked()
        inbox.answer(self.state, r["id"], "mine")
        self.assertIsNone(inbox.triage_answer(self.state, r["id"], {}))
        self.assertEqual(self.items()[0]["answer"]["text"], "mine")

    def test_a_second_triage_answer_changes_nothing(self):
        r = self.asked()
        inbox.triage_answer(self.state, r["id"], {})
        self.assertIsNone(inbox.triage_answer(self.state, r["id"], {}))

    def test_decided_since_skips_shadow_reversed_and_old(self):
        r = self.asked()
        inbox.triage_answer(self.state, r["id"], {}, now=100)
        self.publish("b", "other")
        r2 = self.ingest()[0][0]
        inbox.triage_answer(self.state, r2["id"], {}, shadow=True, now=100)
        self.assertEqual(inbox.decided_since(self.state, 50), 1)
        self.assertEqual(inbox.decided_since(self.state, 100), 0)
        inbox.answer(self.state, r["id"], "no")
        self.assertEqual(inbox.decided_since(self.state, 50), 0)

    def test_a_read_limit_hit_is_marked_truncated(self):
        self.publish("a", "ok?\nRecommendation: yes" + " " * inbox.READ_LIMIT + "\ndeploy now")
        (r,) = self.ingest()[0]
        self.assertTrue(r["truncated"])

    def test_long_text_is_marked_truncated(self):
        self.publish("a", "x" * (inbox.TEXT_LIMIT + 1))
        self.assertTrue(self.ingest()[0][0]["truncated"])

    def test_old_answers_without_a_from_still_load(self):
        r = self.asked()
        from lead.inbox import store
        store.append(inbox.path(self.state), {"type": "answer", "id": "x", "ask_id": r["id"], "ts": 1, "text": "old"})
        self.assertEqual(self.items()[0]["answer"]["from"], "user")


class Receipts(InboxCase):
    SCORES = '{"strong_case": 0.9, "only_person_knows": 0.1, "outward_or_irreversible": 0.1, "high_stakes": 0.1}'
    BODY = '@session decided\n{"mode": "acting", "scores": ' + SCORES + '}\npick?\nRecommendation: a'

    def test_a_receipt_is_closed_and_absent_from_the_view(self):
        self.publish("r", self.BODY)
        (r,) = inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)[0]
        self.assertEqual(r["source"], "session")
        (i,) = self.items()
        self.assertEqual((i["status"], i["text"], i["answer"]["from"]), ("answered", "pick?\nRecommendation: a", "triage"))
        inbox.write_view(self.state, KEY)
        self.assertEqual(Path(inbox.view_path(self.state, KEY)).read_text(), "")

    def test_a_user_can_still_reverse_a_receipt(self):
        self.publish("r", self.BODY)
        (r,) = inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)[0]
        inbox.answer(self.state, r["id"], "actually b")
        inbox.write_view(self.state, KEY)
        self.assertIn("@lead answer", Path(inbox.view_path(self.state, KEY)).read_text())

    def test_a_shadow_receipt_is_recorded_as_shadow(self):
        self.publish("r", self.BODY.replace("acting", "shadow"))
        inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)
        (i,) = self.items()
        self.assertTrue(i["answer"]["shadow"])
        self.assertEqual(i["answer"]["text"], inbox.SHADOW_TEXT)
        self.assertEqual(inbox.decided_since(self.state, 0), 0)

    def test_without_receipts_the_header_cannot_hide_a_question(self):
        self.publish("r", self.BODY)
        self.ingest()
        (i,) = self.items()
        self.assertEqual(i["status"], "open")

    def test_a_malformed_or_risky_receipt_stays_an_open_question(self):
        bad = ("@session decided\n{}\nMay I do it?\nRecommendation: a",
               '@session decided\n{"mode": "shadow"}\nq?\nRecommendation: a',
               '@session decided\n{"mode": "x", "scores": ' + self.SCORES + '}\nq?\nRecommendation: a',
               '@session decided\n{"mode": "acting", "scores": {"strong_case": true}}\nq?\nRecommendation: a',
               self.BODY.replace("pick?", "deploy now?"), self.BODY.replace("Recommendation: a", "no line"),
               self.BODY + " " * inbox.READ_LIMIT)
        for n, body in enumerate(bad):
            self.publish(f"r{n}", body)
        inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)
        self.assertEqual([i["status"] for i in self.items()], ["open"] * len(bad))

    def test_without_receipts_the_text_is_kept_whole(self):
        self.publish("r", self.BODY)
        self.ingest()
        self.assertTrue(self.items()[0]["text"].startswith("@session decided"))

    def test_receipts_do_not_use_up_real_asks(self):
        for n in range(inbox.MAX_ASKS_PER_SESSION):
            self.publish(f"r{n}", self.BODY)
        inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)
        self.publish("real", "a real question")
        (r,) = inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)[0]
        self.assertEqual(r["text"], "a real question")

    def test_a_shadow_verdict_stays_with_the_open_ask(self):
        self.publish("a", "q?\nRecommendation: a")
        (r,) = self.ingest()[0]
        inbox.note_verdict(self.state, r["id"], "decide", {})
        (i,) = self.items()
        self.assertEqual((i["status"], i["triage"]["verdict"]), ("open", "decide"))

    def test_a_bad_meta_line_stays_an_open_question(self):
        self.publish("r", "@session decided\nnot json\nreal question")
        inbox.ingest(self.state, KEY, "/w", "la", "s1", receipts=True)
        (i,) = self.items()
        self.assertEqual(i["status"], "open")
        self.assertIn("real question", i["text"])


class Withdraw(InboxCase):
    def ask(self, name="a", text="which db?"):
        self.publish(name, text)
        (r,), _ = self.ingest()
        return r

    def status(self, item_id):
        return next(i for i in self.items() if i["id"] == item_id)

    def test_a_lead_withdraws_by_file_name_with_a_reason(self):
        r = self.ask("q1")
        self.publish("w1", "@withdraw q1\nfound it in the config\n")
        recs, note = self.ingest()
        self.assertEqual((recs, note), ([], None))
        self.assertEqual(list(self.asks.iterdir()), [])
        i = self.status(r["id"])
        self.assertEqual(i["status"], "withdrawn")
        self.assertEqual((i["withdrawn"]["from"], i["withdrawn"]["reason"]), ("lead", "found it in the config"))
        self.assertEqual(inbox.open_items(self.state), [])
        events = [json.loads(l) for l in Path(inbox.path(self.state)).read_text().splitlines()]
        self.assertEqual([e["type"] for e in events], ["ask", "withdraw"])  # kept in the record

    def test_withdraw_by_id_and_several_refs_and_no_reason(self):
        a, b = self.ask("q1"), self.ask("q2", "deploy?")
        self.publish("w1", f"@withdraw {a['id']} q2.ask")
        self.ingest()
        self.assertEqual({self.status(a["id"])["status"], self.status(b["id"])["status"]}, {"withdrawn"})
        self.assertEqual(self.status(a["id"])["withdrawn"]["reason"], inbox.NO_REASON)

    def test_an_ask_and_its_withdraw_in_one_drain(self):
        self.publish("zz", "q?")
        self.publish("aa", "@withdraw zz\ntask ended")
        self.assertEqual(self.ingest(), ([], None))
        (i,) = self.items()
        self.assertEqual((i["status"], i["withdrawn"]["reason"]), ("withdrawn", "task ended"))

    def test_a_lead_cannot_withdraw_another_worktrees_ask(self):
        other = inbox.ask(self.state, "other0000000", "/o", "lb", "s9", "theirs?", "feedf00d", file="q1")
        self.publish("w1", "@withdraw feedf00d q1")
        self.ingest()
        self.assertEqual(self.status(other["id"])["status"], "open")

    def test_an_answered_ask_stays_answered(self):
        r = self.ask("q1")
        inbox.answer(self.state, r["id"], "yes")
        self.publish("w1", "@withdraw q1\nmoot")
        self.ingest()
        self.assertEqual(self.status(r["id"])["status"], "answered")

    def test_the_user_can_still_answer_a_withdrawn_ask_and_triage_cannot(self):
        r = self.ask("q1")
        self.assertIsNotNone(inbox.withdraw(self.state, r["id"], "lead", "moot"))
        self.assertIsNone(inbox.triage_answer(self.state, r["id"], {}))
        self.assertIsNone(inbox.withdraw(self.state, r["id"], "lead", "again"))
        inbox.answer(self.state, r["id"], "do it anyway")
        i = self.status(r["id"])
        self.assertEqual((i["status"], i["answer"]["text"]), ("answered", "do it anyway"))

    def test_a_withdraw_works_at_the_session_limit_and_is_not_an_ask(self):
        r = self.ask("q1")
        with mock.patch.object(inbox, "MAX_ASKS_PER_SESSION", 1):
            self.publish("w1", "@withdraw q1\nmoot")
            recs, note = self.ingest()
            self.assertEqual((recs, note), ([], None))
            self.assertEqual(self.status(r["id"])["status"], "withdrawn")
            self.publish("w2", "@withdraw nothing")
            self.ingest()
            self.publish("x", "q?")  # withdraw files never use up the limit, and asks still hit it
            recs, note = self.ingest()
        self.assertEqual(recs, [])
        self.assertIn("over this session's limit", note)

    def test_withdraw_files_per_drain_are_capped_and_the_rest_wait(self):
        with mock.patch.object(inbox, "WITHDRAWS_PER_DRAIN", 2):
            for n in range(3):
                self.publish(f"w{n}", "@withdraw nothing")
            self.ingest()
            self.assertEqual(len(list(self.asks.iterdir())), 1)
            self.ingest()
        self.assertEqual(list(self.asks.iterdir()), [])

    def test_a_failed_write_keeps_the_withdraw_file(self):
        r = self.ask("q1")
        self.publish("w1", "@withdraw q1")
        with mock.patch.object(inbox, "_append", side_effect=OSError("full")):
            _, note = self.ingest()
        self.assertIn("w1.ask", note)
        self.assertTrue((self.asks / "w1.ask").exists())
        self.ingest()
        self.assertEqual(self.status(r["id"])["status"], "withdrawn")

    def test_a_question_starting_with_withdrawal_is_a_question(self):
        self.publish("a", "@withdrawal plan: should I roll back?")
        (r,), _ = self.ingest()
        self.assertEqual(r["text"], "@withdrawal plan: should I roll back?")

    def test_a_ref_closes_one_ask_id_first_then_the_newest_by_name(self):
        old = inbox.ask(self.state, KEY, "/w", "la", "s0", "old?", "cafe0001", file="q1")
        new = inbox.ask(self.state, KEY, "/w", "la", "s1", "new?", "cafe0002", file="q1")
        named_like_id = inbox.ask(self.state, KEY, "/w", "la", "s1", "x?", "cafe0003", file="cafe0001")
        self.publish("w1", "@withdraw q1 cafe0001")
        self.ingest()
        st = {i: self.status(i)["status"] for i in ("cafe0001", "cafe0002", "cafe0003")}
        self.assertEqual(st, {"cafe0001": "withdrawn", "cafe0002": "withdrawn", "cafe0003": "open"})
        del old, new, named_like_id

    def test_a_file_name_with_spaces_is_named_in_quotes(self):
        r = self.ask("release plan")
        other = self.ask("release", "other?")
        lead = self.ask(" lead", "spaced?")
        self.publish("w1", '@withdraw "release plan.ask"\nshipped')
        self.ingest()
        self.assertEqual([self.status(i["id"])["status"] for i in (r, other, lead)], ["withdrawn", "open", "open"])
        self.publish("w2", "@withdraw ' lead'")
        self.ingest()
        self.assertEqual(self.status(lead["id"])["status"], "withdrawn")
        self.assertEqual(self.status(other["id"])["status"], "open")

    def test_a_quoted_name_that_matches_nothing_never_splits(self):
        other = self.ask("release", "other?")
        self.publish("w1", '@withdraw "release plan"')
        self.publish("w2", '@withdraw "release')  # unbalanced quotes name nothing
        self.ingest()
        self.assertEqual(self.status(other["id"])["status"], "open")
        self.assertEqual(list(self.asks.iterdir()), [])

    def test_ids_and_names_in_one_line_each_count(self):
        a, b = self.ask("q1"), self.ask("q2", "b?")
        c = inbox.ask(self.state, KEY, "/w", "la", "s1", "c?", "cafe0009", file=f"{a['id']} {b['id']}")
        self.publish("w1", f"@withdraw {a['id']} {b['id']}")
        self.ingest()
        self.assertEqual([self.status(i["id"])["status"] for i in (a, b, c)], ["withdrawn", "withdrawn", "open"])

    def test_a_volume_root_worktree_is_marked_and_never_expires(self):
        self.assertTrue(inbox._is_mount_root(str(self.root / "missing")))  # fails safe
        self.assertFalse(inbox._is_mount_root(str(self.root), mounts=set()))
        self.assertTrue(inbox._is_mount_root(str(self.root), mounts={str(self.root)}))  # a bind mount
        with mock.patch.object(inbox, "_is_mount_root", return_value=True):
            self.publish("a", "q?")
            (r,), _ = inbox.ingest(self.state, KEY, str(self.root), "la", "s1")
        self.assertTrue(r["mount_root"])
        with mock.patch.object(inbox, "_gone", return_value=True):
            self.assertEqual(inbox.expire(self.state), [])

    def test_an_older_ask_is_marked_while_its_volume_is_mounted(self):
        here = self.root / "vol"; here.mkdir()
        r = inbox.ask(self.state, KEY, str(here), "la", "s1", "old?", "eeee0001")  # no mark: recorded before it
        with mock.patch.object(inbox, "_is_mount_root", return_value=True):
            self.assertEqual(inbox.expire(self.state), [])
            inbox.expire(self.state)  # marked once, not again
        events = [json.loads(l) for l in Path(inbox.path(self.state)).read_text().splitlines()]
        self.assertEqual([e["type"] for e in events], ["ask", "mount_root"])
        here.rmdir(); (self.root / "keep").mkdir()
        self.assertEqual(inbox.expire(self.state), [])
        self.assertEqual(self.status(r["id"])["status"], "open")

    def test_one_mount_check_per_drain_and_none_when_empty(self):
        with mock.patch.object(inbox, "_is_mount_root", return_value=False) as m:
            self.ingest()
            self.assertEqual(m.call_count, 0)
            self.publish("a", "q1?"); self.publish("b", "q2?")
            self.ingest()
            self.assertEqual(m.call_count, 1)

    def test_a_long_file_name_still_matches(self):
        name = "n" * 100
        r = self.ask(name)
        self.publish("w1", f"@withdraw {name}.ask")
        self.ingest()
        self.assertEqual(self.status(r["id"])["status"], "withdrawn")

    def test_replay_rules_on_stored_events(self):
        a = inbox.ask(self.state, KEY, "/w", "la", "s1", "a?", "dddd0001")
        b = inbox.ask(self.state, KEY, "/w", "la", "s1", "b?", "dddd0002")
        n = inbox.notice(self.state, KEY, "all-capped", "capped")
        inbox.answer(self.state, b["id"], "yes")
        for e in ({"type": "withdraw", "id": "e1", "ask_id": a["id"], "ts": 1, "from": "lead", "reason": "r"},
                  {"type": "answer", "id": "e2", "ask_id": a["id"], "ts": 2, "from": "triage", "text": "t"},
                  {"type": "withdraw", "id": "e3", "ask_id": b["id"], "ts": 3, "from": "lead", "reason": "r"},
                  {"type": "withdraw", "id": "e4", "ask_id": n["id"], "ts": 4, "from": "lead", "reason": "r"},
                  {"type": "withdraw", "id": "e5", "ask_id": ["x"], "ts": 5, "from": "lead", "reason": "r"}):
            inbox._append(self.state, e)
        st = {i["id"]: i["status"] for i in self.items()}
        self.assertEqual((st[a["id"]], st[b["id"]], st[n["id"]]), ("withdrawn", "answered", "open"))

    def test_handoff_lines_carry_the_id(self):
        r = self.ask("q1")
        self.assertEqual(inbox.handoff_items(self.state, KEY), [f"[{r['id']}] which db?"])


class UserClose(InboxCase):
    def ask(self, item_id, ts=None, key=KEY, session="s1"):
        return inbox.ask(self.state, key, "/w", "la", session, f"q {item_id}?", item_id, now=ts)

    def by_id(self):
        return {i["id"]: i for i in self.items()}

    def test_close_by_user_closes_an_open_ask_once(self):
        a = self.ask("aaaa0001")
        recs = inbox.close_by_user(self.state, [a["id"]], None)
        self.assertEqual([r["ask_id"] for r in recs], [a["id"]])
        self.assertEqual((recs[0]["from"], recs[0]["reason"]), ("user", "closed by you"))
        self.assertEqual(self.by_id()[a["id"]]["status"], "withdrawn")
        self.assertEqual(inbox.close_by_user(self.state, [a["id"]], None), [])

    def test_close_by_user_skips_answered_asks_and_notices(self):
        a = self.ask("aaaa0002")
        inbox.answer(self.state, a["id"], "yes")
        n = inbox.notice(self.state, KEY, "all-capped", "capped")
        self.assertEqual(inbox.close_by_user(self.state, [a["id"], n["id"], "nope0000"], "done"), [])

    def test_close_stale_closes_only_old_asks_and_honors_project(self):
        now = 1_000_000.0
        old = self.ask("aaaa0003", ts=now - 25 * 3600)
        new = self.ask("aaaa0004", ts=now - 3600)
        other = self.ask("aaaa0005", ts=now - 30 * 3600, key="fedcba987654")
        recs = inbox.close_stale(self.state, 24, project=KEY, now=now)
        self.assertEqual([r["ask_id"] for r in recs], [old["id"]])
        self.assertEqual(recs[0]["reason"], "closed as stale")
        by = self.by_id()
        self.assertEqual((by[new["id"]]["status"], by[other["id"]]["status"]), ("open", "open"))
        self.assertEqual([r["ask_id"] for r in inbox.close_stale(self.state, 24, now=now)], [other["id"]])

    def test_close_stale_with_zero_hours_closes_nothing(self):
        self.ask("aaaa0006", ts=1.0)
        self.assertEqual(inbox.close_stale(self.state, 0, now=10 ** 9), [])

    def test_close_run_closes_only_the_runs_open_asks_of_that_worktree(self):
        mine, other_session = self.ask("dddd0001", session="s1"), self.ask("dddd0002", session="s9")
        elsewhere = self.ask("dddd0003", key="fedcba987654", session="s1")
        n = inbox.notice(self.state, KEY, "all-capped", "capped")
        recs = inbox.close_run(self.state, KEY, ["s1", "s2", None, ""])
        self.assertEqual([r["ask_id"] for r in recs], [mine["id"]])
        self.assertEqual((recs[0]["from"], recs[0]["cause"], recs[0]["reason"]), ("bw", "lead-ended", "its lead ended"))
        by = self.by_id()
        for other in (other_session, elsewhere, n):
            self.assertEqual(by[other["id"]]["status"], "open")
        self.assertEqual(inbox.close_run(self.state, KEY, []), [])
        bad = inbox.ask(self.state, KEY, "/w", "la", ["s1"], "odd?", "dddd0004")  # a malformed record
        good = self.ask("dddd0005", session="s2")
        self.assertEqual([r["ask_id"] for r in inbox.close_run(self.state, KEY, ["s2"])], [good["id"]])
        self.assertEqual(self.by_id()[bad["id"]]["status"], "open")

    def test_withdraw_labels(self):
        self.assertEqual(inbox.withdraw_label({"from": "user"}), "closed by you")
        self.assertEqual(inbox.withdraw_label({"from": "bw", "cause": "lead-ended"}), "closed when its lead ended")
        self.assertEqual(inbox.withdraw_label({"from": "bw"}), "expired by bw")
        self.assertEqual(inbox.withdraw_label({"from": "lead"}), "withdrawn by the lead")

    def test_cause_is_recorded_and_folded(self):
        a = self.ask("aaaa0007")
        (rec,) = inbox.withdraw_many(self.state, [a["id"]], "bw", "its lead ended", cause="lead-ended")
        self.assertEqual(rec["cause"], "lead-ended")
        self.assertEqual(self.by_id()[a["id"]]["withdrawn"]["cause"], "lead-ended")
        b = self.ask("aaaa0008")
        (rec,) = inbox.withdraw_many(self.state, [b["id"]], "lead", "done")
        self.assertNotIn("cause", rec)
        self.assertIsNone(self.by_id()[b["id"]]["withdrawn"]["cause"])

    def test_close_then_answer_keeps_the_answer(self):
        a = self.ask("aaaa0009")
        inbox.close_by_user(self.state, [a["id"]], None)
        inbox.answer(self.state, a["id"], "keep it")
        item = self.by_id()[a["id"]]
        self.assertEqual(item["status"], "answered")
        self.assertIn("withdrawn", item)
        inbox.write_view(self.state, KEY)
        self.assertIn("keep it", Path(inbox.view_path(self.state, KEY)).read_text())

    def test_answer_then_close_changes_nothing(self):
        a = self.ask("aaaa0010")
        inbox.answer(self.state, a["id"], "go")
        self.assertEqual(inbox.close_by_user(self.state, [a["id"]], None), [])
        self.assertEqual(self.by_id()[a["id"]]["answer"]["text"], "go")


class UserCloseCli(CliBase):
    def asked(self, name, text):
        self.publish(name, text)
        (r,), _ = inbox.ingest(self.state, self.key, str(self.repo), "la", "s1")
        return r

    def test_close_by_id_and_unknown_ids(self):
        r = self.asked("a", "first?")
        out = self.bw("inbox", "close", r["id"], "nope0000")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"bw: closed {r['id']}", out.stdout)
        self.assertIn("bw: nope0000 is not an open ask", out.stdout + out.stderr)
        again = self.bw("inbox", "close", r["id"])
        self.assertEqual(again.returncode, 1)

    def test_ids_then_reason(self):
        a, b = self.asked("a", "one?"), self.asked("b", "two?")
        out = self.bw("inbox", "close", a["id"], b["id"], "--reason", "done elsewhere")
        self.assertEqual(out.returncode, 0, out.stderr)
        listed = self.bw("inbox", "--all").stdout
        self.assertEqual(listed.count("closed by you: done elsewhere"), 2, listed)

    def test_reason_before_the_ids_and_the_default_reason_shown_once(self):
        a, b = self.asked("a", "one?"), self.asked("b", "two?")
        out = self.bw("inbox", "close", "--reason", "moved on", a["id"], b["id"])
        self.assertEqual(out.returncode, 0, out.stderr)
        c = self.asked("c", "three?")
        self.bw("inbox", "close", c["id"])
        listed = self.bw("inbox", "--all").stdout
        self.assertEqual(listed.count("closed by you: moved on"), 2, listed)
        self.assertIn("  closed by you\n", listed)
        self.assertNotIn("closed by you: closed by you", listed)

    def test_an_unreadable_inbox_on_close_is_one_line_and_exit_1(self):
        (Path(self.state) / "inbox.jsonl").mkdir(parents=True)
        out = self.bw("inbox", "close", "abcd0123")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertNotIn("Traceback", out.stderr)
        self.assertIn("some asks may be closed", out.stderr)

    def test_close_stale_cli(self):
        old = inbox.ask(self.state, self.key, str(self.repo), "la", "s1", "old one?", "bbbb0001",
                        now=time.time() - 48 * 3600)
        out = self.bw("inbox", "close", "--stale", "--project")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"bw: closed {old['id']}: old one?", out.stdout)

    def test_close_stale_with_zero_hours_says_so(self):
        cfg = json.loads(self.cfg.read_text()); cfg.update(schema_version=3, inbox={"stale_hours": 0})
        self.cfg.write_text(json.dumps(cfg))
        out = self.bw("inbox", "close", "--stale")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("bw: stale_hours is 0: no ask counts as stale", out.stdout)

    def test_bad_combinations_exit_2(self):
        r = self.asked("a", "q?")
        for args in (["inbox", "--stale"], ["inbox", "--reason", "x"], ["inbox", "close", "--all", r["id"]],
                     ["inbox", "close", r["id"], "--stale"], ["inbox", "close"], ["inbox", "shut"]):
            out = self.bw(*args)
            self.assertEqual(out.returncode, 2, (args, out.stdout, out.stderr))
        self.assertEqual(inbox.load(self.state)["items"][0]["status"], "open")

    def test_close_does_not_expire_first(self):
        gone = inbox.ask(self.state, self.key, str(self.root / "gone"), "la", "s1", "gone?", "cccc0001")
        out = self.bw("inbox", "close", gone["id"])
        self.assertEqual(out.returncode, 0, out.stderr)
        w = {i["id"]: i for i in inbox.load(self.state)["items"]}[gone["id"]]["withdrawn"]
        self.assertEqual(w["from"], "user")

    def test_answer_to_a_closed_ask_prints_the_hint(self):
        r = self.asked("a", "which?")
        self.bw("inbox", "close", r["id"])
        out = self.bw("answer", r["id"], "the second")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("bw: this ask was closed; the next lead in that worktree sees your answer without the"
                      " question — put the context in your answer", out.stdout)
        plain = self.asked("b", "other?")
        self.assertNotIn("this ask was closed", self.bw("answer", plain["id"], "x").stdout)


class Expire(InboxCase):
    def test_an_ask_whose_worktree_is_gone_expires_and_others_stay(self):
        gone, here = self.root / "gone", self.root / "here"
        here.mkdir()
        a = inbox.ask(self.state, KEY, str(gone), "la", "s1", "q1?", "aaaa0001")
        b = inbox.ask(self.state, KEY, str(here), "la", "s1", "q2?", "aaaa0002")
        (self.root / "sibling").mkdir()
        c = inbox.ask(self.state, KEY, "/no-such-volume-bw/x/repo", "la", "s1", "q3?", "aaaa0003")
        n = inbox.notice(self.state, KEY, "all-capped", "capped")
        recs = inbox.expire(self.state)
        self.assertEqual([r["ask_id"] for r in recs], [a["id"]])
        by = {i["id"]: i for i in self.items()}
        self.assertEqual(by[a["id"]]["status"], "withdrawn")
        self.assertEqual(by[a["id"]]["withdrawn"]["from"], "bw")
        self.assertIn("no longer exists", by[a["id"]]["withdrawn"]["reason"])
        for other in (b, c, n):  # an unmounted volume (parent gone) never counts
            self.assertEqual(by[other["id"]]["status"], "open")
        self.assertEqual(inbox.expire(self.state), [])

    def test_gone_needs_a_missing_folder_and_a_non_empty_folder_above(self):
        (self.root / "mnt" / "drive").mkdir(parents=True)  # an unmounted volume's empty mount point
        (self.root / "code").mkdir(); (self.root / "code" / "other").mkdir()
        (self.root / "code" / "afile").write_text("x")
        self.assertFalse(inbox._gone(str(self.root / "mnt" / "drive" / "repo")))
        self.assertTrue(inbox._gone(str(self.root / "code" / "repo")))
        self.assertTrue(inbox._gone(str(self.root / "code" / "other.bw" / "ID1")))  # <main>.bw went too
        self.assertFalse(inbox._gone(str(self.root / "code" / "nomain.bw" / "ID1")))
        self.assertFalse(inbox._gone(str(self.root / "gone-volume" / "repo")))
        self.assertTrue(inbox._gone(str(self.root / "code" / "afile")))  # a file, not a folder
        self.assertFalse(inbox._gone(str(self.root / "code" / "other")))
        self.assertFalse(inbox._gone("./missing"))
        self.assertFalse(inbox._gone("missing"))
        locked = self.root / "code" / "locked"; locked.mkdir(); (locked / "repo").mkdir()
        locked.chmod(0o600)  # no search permission: a lookup fails with a permission error, not "not found"
        try:
            if os.geteuid() != 0:
                self.assertFalse(inbox._gone(str(locked / "repo")))
        finally:
            locked.chmod(0o700)

    def test_stale_marks_only_old_open_asks(self):
        now = 1_000_000.0
        old = {"type": "ask", "status": "open", "ts": now - 25 * 3600}
        self.assertTrue(inbox.stale(old, now, 24))
        self.assertFalse(inbox.stale(old, now, 0))
        self.assertFalse(inbox.stale(old, now, 48))
        self.assertFalse(inbox.stale(dict(old, ts=now - 3600), now, 24))
        self.assertFalse(inbox.stale(dict(old, status="answered"), now, 24))
        self.assertFalse(inbox.stale(dict(old, type="notice"), now, 24))
        self.assertFalse(inbox.stale(dict(old, ts=True), now, 24))

if __name__ == "__main__":
    unittest.main()
