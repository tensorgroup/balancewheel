"""setup/backup.sh and setup/restore.sh, run against a throwaway HOME.

The scripts only ever touch paths under $HOME (via "~/" in the path list) and the backup
root, so pointing both at a temporary directory exercises the real code end to end.
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from lead import setuplinks

REPO = Path(__file__).resolve().parent.parent
BACKUP = REPO / "setup" / "backup.sh"
RESTORE = REPO / "setup" / "restore.sh"
META = ".bw-backup"  # the reserved directory that holds a backup's own files

PATHS = """\
# test list
~/.claude/CLAUDE.md
~/.claude/scripts
~/.codex/config.toml
~/.config/git/ignore
~/.pi/agent/models.json
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bw-setup-"))
        self.home = self.tmp / "home"
        self.root = self.home / ".balancewheel" / "backups"
        (self.home / ".claude" / "scripts").mkdir(parents=True)
        (self.home / ".claude" / "CLAUDE.md").write_text("original rules\n")
        (self.home / ".claude" / "scripts" / "seat.sh").write_text("#!/bin/sh\necho seat\n")
        (self.home / ".codex").mkdir()
        (self.home / ".codex" / "config.toml").write_text('model = "old"\n')
        # ~/.config/git/ignore and ~/.pi/agent/models.json deliberately absent
        self.paths = self.tmp / "paths.txt"
        self.paths.write_text(PATHS)
        self.env = dict(os.environ, HOME=str(self.home), BALANCEWHEEL_BACKUP_ROOT=str(self.root))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, script, *args, expect=0):
        r = subprocess.run(["bash", str(script), *args], env=self.env, capture_output=True, text=True, cwd=self.tmp)
        self.assertEqual(r.returncode, expect, f"{script.name} {args}: rc={r.returncode}\n{r.stdout}\n{r.stderr}")
        return r

    def backup(self, *extra):
        r = self.run_script(BACKUP, "--paths", str(self.paths), *extra)
        return Path(r.stdout.strip()) if r.stdout.strip() else None, r


class SetupScriptsTest(Fixture):
    def test_backup_copies_present_paths_and_records_absent_ones(self):
        dest, r = self.backup()
        self.assertTrue(dest.is_dir() and dest.parent == self.root)
        self.assertEqual((dest / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
        self.assertEqual((dest / ".claude" / "scripts" / "seat.sh").read_text(), "#!/bin/sh\necho seat\n")
        self.assertEqual((dest / ".codex" / "config.toml").read_text(), 'model = "old"\n')
        self.assertFalse((dest / ".config").exists())
        manifest = (dest / META / "manifest.txt").read_text().splitlines()
        self.assertIn("present ~/.claude/CLAUDE.md", manifest)
        self.assertIn("present ~/.claude/scripts", manifest)
        self.assertIn("absent ~/.config/git/ignore", manifest)
        self.assertIn("absent ~/.pi/agent/models.json", manifest)
        self.assertEqual((dest / META / "paths.txt").read_text(), PATHS)
        self.assertIn("backed up 3 path(s)", r.stderr)
        # originals untouched
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")

    def test_backup_dry_run_writes_nothing(self):
        dest, r = self.backup("--dry-run")
        self.assertIsNone(dest)
        self.assertFalse(self.root.exists())
        self.assertIn("would copy", r.stderr)
        self.assertIn("3 path(s) would be backed up", r.stderr)

    def test_backup_never_touches_credentials(self):
        (self.home / ".codex" / "auth.json").write_text('{"token": "secret"}')
        (self.home / ".pi" / "agent").mkdir(parents=True)
        (self.home / ".pi" / "agent" / "auth.json").write_text('{"token": "secret"}')
        real_list = REPO / "setup" / "paths.txt"
        r = self.run_script(BACKUP, "--paths", str(real_list))
        dest = Path(r.stdout.strip())
        found = [p for p in dest.rglob("auth.json")]
        self.assertEqual(found, [], "a credential file was backed up")
        listed = [l.strip() for l in real_list.read_text().splitlines() if l.strip() and not l.startswith("#")]
        self.assertFalse(any("auth" in l or "secret" in l for l in listed), "paths.txt must not list credentials")

    def test_paths_list_bw_pins_and_handoffs_but_no_live_state(self):
        listed = [l.strip() for l in (REPO / "setup" / "paths.txt").read_text().splitlines()
                  if l.strip() and not l.lstrip().startswith("#")]
        self.assertIn("~/.local/state/balancewheel/leads.json", listed)
        self.assertIn("~/.local/state/balancewheel/handoffs", listed)
        self.assertIn("~/.pi/agent/extensions", listed)  # Orca writes its pi extensions there
        self.assertIn("~/.local/state/balancewheel/inbox.jsonl", listed)  # the user's asks and answers
        for live in ("locks", "quota", "caps", "models", "containment.json", "guard.jsonl", "guard-verify.json", "guard",
                     "inbox-view",  # the view is regenerated from inbox.jsonl
                     "registry.json", "start.json", "probes", "sealed", "start"):  # derived or live
            # whole path component, so "start" cannot match "start.json" or a name that merely ends in it
            self.assertFalse(any(l.rstrip("/").rsplit("/", 1)[-1] == live for l in listed), live)

    def test_restore_puts_originals_back_and_takes_a_safety_backup(self):
        dest, _ = self.backup()
        stamp = dest.name
        # "setup" edits things
        (self.home / ".claude" / "CLAUDE.md").write_text("edited rules\n")
        (self.home / ".claude" / "scripts" / "seat.sh").write_text("changed\n")
        (self.home / ".claude" / "scripts" / "new-wrapper.sh").write_text("added\n")
        (self.home / ".codex" / "config.toml").unlink()
        (self.home / ".config" / "git").mkdir(parents=True)
        (self.home / ".config" / "git" / "ignore").write_text("created by setup\n")
        time.sleep(1.1)  # distinct timestamp for the safety backup
        r = self.run_script(RESTORE, stamp)
        self.assertIn("safety backup of the current state:", r.stderr)
        self.assertIn("restored 3 path(s) from " + stamp, r.stderr)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
        self.assertEqual((self.home / ".claude" / "scripts" / "seat.sh").read_text(), "#!/bin/sh\necho seat\n")
        self.assertFalse((self.home / ".claude" / "scripts" / "new-wrapper.sh").exists(), "directory restore must replace wholesale")
        self.assertEqual((self.home / ".codex" / "config.toml").read_text(), 'model = "old"\n')
        # absent-at-backup-time paths are reported, not deleted
        self.assertTrue((self.home / ".config" / "git" / "ignore").exists())
        self.assertIn("did not exist when this backup was taken", r.stderr)
        # the safety backup holds the edited state
        backups = sorted(p for p in self.root.iterdir() if p.is_dir())
        self.assertEqual(len(backups), 2)
        safety = [b for b in backups if b.name != stamp][0]
        self.assertEqual((safety / ".claude" / "CLAUDE.md").read_text(), "edited rules\n")
        self.assertEqual((safety / ".claude" / "scripts" / "new-wrapper.sh").read_text(), "added\n")

    def test_restore_defaults_to_latest_and_dry_run_changes_nothing(self):
        first, _ = self.backup()
        (self.home / ".claude" / "CLAUDE.md").write_text("second state\n")
        time.sleep(1.1)
        second, _ = self.backup()
        (self.home / ".claude" / "CLAUDE.md").write_text("third state\n")
        r = self.run_script(RESTORE, "--dry-run")
        self.assertIn("would restore", r.stderr)
        self.assertIn(second.name, r.stderr)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "third state\n")
        self.assertEqual(len([p for p in self.root.iterdir()]), 2, "dry run must not take a safety backup")
        time.sleep(1.1)
        self.run_script(RESTORE)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "second state\n")

    def test_restore_list_and_bad_timestamp(self):
        r = self.run_script(RESTORE, "--list")
        self.assertIn("no backups under", r.stdout)
        dest, _ = self.backup()
        r = self.run_script(RESTORE, "--list")
        self.assertIn(dest.name + "  3 path(s)", r.stdout)
        self.assertIn("    ~/.claude/CLAUDE.md", r.stdout)
        r = self.run_script(RESTORE, "19990101T000000Z", expect=1)
        self.assertIn("no backup named", r.stderr)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
        self.assertEqual(len([p for p in self.root.iterdir()]), 1, "a failed restore must not take a safety backup")

    def test_real_paths_list_has_only_ccswitch_settings(self):
        lines = [l.strip() for l in (REPO / "setup" / "paths.txt").read_text().splitlines()]
        cc = [l for l in lines if l and not l.startswith("#") and l.startswith("~/.cc-switch")]
        self.assertEqual(cc, ["~/.cc-switch/settings.json"])

    def test_restore_never_writes_through_a_link_at_the_target(self):
        # A link at the target (such as ~/.local/bin/bw into the clone) is replaced, never written through.
        outside = self.tmp / "clone-file"
        outside.write_text("clone content\n")
        dest, _ = self.backup()
        md = self.home / ".claude" / "CLAUDE.md"
        md.unlink()
        md.symlink_to(outside)
        scripts = self.home / ".claude" / "scripts"
        shutil.rmtree(scripts)
        (self.tmp / "clone-dir").mkdir()
        scripts.symlink_to(self.tmp / "clone-dir")
        time.sleep(1.1)
        self.run_script(RESTORE, dest.name)
        self.assertEqual(outside.read_text(), "clone content\n")
        self.assertFalse(md.is_symlink())
        self.assertEqual(md.read_text(), "original rules\n")
        self.assertFalse(scripts.is_symlink())
        self.assertEqual(list((self.tmp / "clone-dir").iterdir()), [])
        self.assertEqual((scripts / "seat.sh").read_text(), "#!/bin/sh\necho seat\n")

    def test_a_dangling_link_is_backed_up_and_restored(self):
        link = self.home / ".config" / "git" / "ignore"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.tmp / "gone")
        dest, _ = self.backup()
        self.assertIn("present ~/.config/git/ignore", (dest / META / "manifest.txt").read_text().splitlines())
        self.assertTrue((dest / ".config" / "git" / "ignore").is_symlink())
        link.unlink()
        time.sleep(1.1)
        r = self.run_script(RESTORE, dest.name)
        self.assertIn("restored 4 path(s)", r.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), str(self.tmp / "gone"))

    def test_an_entry_that_maps_into_the_reserved_directory_is_refused(self):
        for entry in ("~/" + META, "~/" + META + "/manifest.txt", "/" + META + "/x"):
            with self.subTest(entry=entry):
                self.paths.write_text(PATHS + entry + "\n")
                r = self.run_script(BACKUP, "--paths", str(self.paths), expect=2)
                self.assertIn("refusing " + entry, r.stderr)
                self.assertFalse(self.root.exists(), "a refused list copies nothing")
        # A name like the old top-level files is an ordinary path now.
        (self.home / "clone.txt").write_text("mine\n")
        self.paths.write_text(PATHS + "~/clone.txt\n")
        dest, _ = self.backup()
        self.assertEqual((dest / "clone.txt").read_text(), "mine\n")
        self.assertIn("present ~/clone.txt", (dest / META / "manifest.txt").read_text().splitlines())

    def test_an_entry_with_a_dot_component_is_refused(self):
        # `~/./.bw-backup` and `~/x/../.bw-backup` map into the reserved directory after the shell resolves them.
        good, _ = self.backup()
        before = sorted(str(p.relative_to(good)) for p in good.rglob("*"))
        for entry in ("~/./" + META, "~/x/../" + META, "~/.claude/./CLAUDE.md", "~/.claude/..", "./x", "~/a/.."):
            with self.subTest(entry=entry):
                self.paths.write_text(PATHS + entry + "\n")
                r = self.run_script(BACKUP, "--paths", str(self.paths), expect=2)
                self.assertIn("refusing " + entry + ": a path with a . or .. component", r.stderr)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), [good.name], "nothing new was copied")
                self.assertEqual(sorted(str(p.relative_to(good)) for p in good.rglob("*")), before)
        self.paths.write_text(PATHS + "~/.claude/..hidden\n")  # a name that only starts with dots is fine
        self.run_script(BACKUP, "--paths", str(self.paths))

    def test_a_trailing_slash_never_deletes_through_a_link(self):   # B1: the restore used to rm -rf "<link>/"
        (self.home / "mydir").mkdir()
        (self.home / "mydir" / "mine.txt").write_text("mine\n")
        self.paths.write_text(PATHS + "~/mydir/\n")
        dest, _ = self.backup()
        manifest = (dest / META / "manifest.txt").read_text().splitlines()
        self.assertIn("present ~/mydir", manifest, "the manifest holds the normalized path")
        self.assertEqual((dest / "mydir" / "mine.txt").read_text(), "mine\n")
        for label in ("new manifest", "old manifest with the slash"):
            with self.subTest(label):
                if label != "new manifest":   # a backup taken before the fix keeps the slash in its manifest
                    (dest / META / "manifest.txt").write_text(
                        "\n".join(l + "/" if l == "present ~/mydir" else l for l in manifest) + "\n")
                outside = self.tmp / ("outside-" + label.replace(" ", "-"))
                outside.mkdir()
                (outside / "precious.txt").write_text("precious\n")
                shutil.rmtree(self.home / "mydir")
                (self.home / "mydir").symlink_to(outside)
                time.sleep(1.1)
                self.run_script(RESTORE, dest.name)
                self.assertEqual((outside / "precious.txt").read_text(), "precious\n", "the link target is intact")
                self.assertEqual(sorted(p.name for p in outside.iterdir()), ["precious.txt"])
                self.assertFalse((self.home / "mydir").is_symlink(), "only the link was replaced")
                self.assertEqual((self.home / "mydir" / "mine.txt").read_text(), "mine\n")

    def test_listed_paths_are_normalized_before_any_check(self):   # B1 and B2
        good, _ = self.backup()
        before = sorted(str(p.relative_to(good)) for p in good.rglob("*"))
        for entry in ("~//" + META + "/safety", "~//" + META, "~/" + META + "/", "//" + META + "/x"):
            with self.subTest(entry=entry):
                self.paths.write_text(PATHS + entry + "\n")
                r = self.run_script(BACKUP, "--paths", str(self.paths), expect=2)
                self.assertIn("refusing " + entry + ": it maps to " + META + "/", r.stderr)
        for entry in ("~", "~/", "~//", "/", "//", str(self.home), str(self.home) + "/"):
            with self.subTest(entry=entry):
                self.paths.write_text(PATHS + entry + "\n")
                r = self.run_script(BACKUP, "--dry-run", "--paths", str(self.paths), expect=2)
                self.assertIn("refusing " + entry + ": names the home directory or a folder that contains it", r.stderr)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [good.name], "nothing new was copied")
        self.assertEqual(sorted(str(p.relative_to(good)) for p in good.rglob("*")), before)
        self.assertFalse((good / META / "safety").exists(), "no listed path forged the safety mark")
        # N1: a folder that contains HOME, and HOME itself however the HOME variable is spelled. Every run here is a
        # --dry-run with HOME two levels below the temp dir, so even a regression copies and deletes nothing.
        deep = self.tmp / "a" / "b" / "home"
        stamp = "20260101T000000Z"
        (deep / "bk" / stamp / META).mkdir(parents=True)
        listed = self.tmp / "n1-paths.txt"
        for home_var in (str(deep), str(deep) + "/", str(deep) + "//", str(self.tmp / "a" / "b") + "//home/"):
            env = dict(self.env, HOME=home_var, BALANCEWHEEL_BACKUP_ROOT=str(deep / "bk"),
                       BALANCEWHEEL_LOCAL_PATHS=str(self.tmp / "no-local-list"))
            for entry in (str(deep.parent), str(deep.parent) + "/", str(self.tmp / "a"), str(self.tmp), "/", "//",
                          str(deep), str(deep) + "/", str(deep.parent) + "//home"):
                with self.subTest(home=home_var, entry=entry):
                    listed.write_text(entry + "\n")
                    (deep / "bk" / stamp / META / "manifest.txt").write_text("present " + entry + "\n")
                    for script, args in ((BACKUP, ["--dry-run", "--paths", str(listed)]), (RESTORE, ["--dry-run", stamp])):
                        r = subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True,
                                           cwd=self.tmp)
                        self.assertEqual(r.returncode, 2, f"{script.name}: {r.stderr}")
                        self.assertIn("refusing " + entry + ": names the home directory or a folder that contains it",
                                      r.stderr)
        self.assertEqual(sorted(p.name for p in (deep / "bk").iterdir()), [stamp])
        # Repeated and trailing slashes collapse to the one path, which is copied once.
        self.paths.write_text(PATHS + "~/.claude//CLAUDE.md\n~/.claude/scripts/\n~/.claude/scripts//\n")
        dest, _ = self.backup()
        manifest = (dest / META / "manifest.txt").read_text().splitlines()
        self.assertEqual(manifest.count("present ~/.claude/CLAUDE.md"), 1, manifest)
        self.assertEqual(manifest.count("present ~/.claude/scripts"), 1, manifest)
        self.assertEqual(sorted(p.name for p in (dest / ".claude" / "scripts").iterdir()), ["seat.sh"])

    def _deep_run(self, deep, listed, *args):
        """Run backup.sh with HOME two levels below the temp dir, as the N1 test does."""
        env = {k: v for k, v in self.env.items() if k not in ("BW_STATE_DIR", "BALANCEWHEEL_CONFIG")}
        env.update(HOME=str(deep), BALANCEWHEEL_BACKUP_ROOT=str(deep / "bk"),
                   BALANCEWHEEL_LOCAL_PATHS=str(self.tmp / "no-local-list"))
        paths = self.tmp / "dedup-paths.txt"
        paths.write_text(listed)
        return subprocess.run(["bash", str(BACKUP), *args, "--paths", str(paths)], env=env, capture_output=True,
                              text=True, cwd=self.tmp)

    def test_two_spellings_of_one_path_are_copied_once(self):   # P2
        deep = self.tmp / "a" / "b" / "home"
        (deep / "foo").mkdir(parents=True)
        (deep / "foo" / "f").write_text("data\n")
        listed = "~/foo\n" + str(deep) + "/foo\n"
        r = self._deep_run(deep, listed, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        copies = [line for line in r.stderr.splitlines() if line.startswith("would copy")]
        self.assertEqual(len(copies), 1, r.stderr)
        self.assertTrue(copies[0].endswith("/foo"), copies[0])
        r = self._deep_run(deep, listed)
        self.assertEqual(r.returncode, 0, r.stderr)
        dest = Path(r.stdout.strip())
        self.assertTrue((dest / "foo" / "f").exists())
        self.assertFalse((dest / "foo" / "foo").exists(), "the second spelling nested the directory")
        manifest = (dest / META / "manifest.txt").read_text().splitlines()
        self.assertEqual([m for m in manifest if m.endswith("foo")], ["present ~/foo"])

    def test_two_paths_that_share_a_backup_path_are_refused(self):   # P2
        deep = self.tmp / "a" / "b" / "home"
        deep.mkdir(parents=True)
        for first, second in (("/bw-collide-foo", "~/bw-collide-foo"), ("~/bw-collide-foo", "/bw-collide-foo")):
            with self.subTest(first=first):
                r = self._deep_run(deep, first + "\n" + second + "\n", "--dry-run")
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"refusing {second}: it and {first} map to the same backup path bw-collide-foo", r.stderr)
                self.assertFalse((deep / "bk").exists(), "nothing was written before the refusal")

    def test_restore_refuses_a_bad_manifest_path_before_any_write(self):   # B1: the restore normalizes too
        dest, _ = self.backup()
        (self.home / ".claude" / "CLAUDE.md").write_text("edited\n")
        for entry in ("~/", "~", "/", "~/a/../.claude"):
            with self.subTest(entry=entry):
                (dest / META / "manifest.txt").write_text("present ~/.claude/CLAUDE.md\npresent " + entry + "\n")
                r = self.run_script(RESTORE, "--dry-run", dest.name, expect=2)   # dry run: a regression deletes nothing
                self.assertIn("refusing " + entry + ": ", r.stderr)
        # Obs 4: the reserved name, as in backup.sh, also after normalization.
        (self.home / META).mkdir()
        (self.home / META / "keep.txt").write_text("mine\n")
        for entry in ("~/" + META + "/manifest.txt", "~//" + META, "~/" + META + "/"):
            with self.subTest(entry=entry):
                (dest / META / "manifest.txt").write_text("present ~/.claude/CLAUDE.md\npresent " + entry + "\n")
                r = self.run_script(RESTORE, dest.name, expect=2)
                self.assertIn("refusing " + entry + ": it maps to " + META + "/", r.stderr)
                self.assertEqual(sorted(p.name for p in (self.home / META).iterdir()), ["keep.txt"])
                self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "edited\n")
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), [dest.name], "no safety backup either")

    def test_a_backup_and_restore_round_trip_uses_the_new_layout(self):
        # A user path named like an old top-level file (~/manifest.txt) is data in the new layout, never the manifest.
        (self.home / "manifest.txt").write_text("my notes\n")
        self.paths.write_text(PATHS + "~/manifest.txt\n")
        dest, _ = self.backup()
        self.assertEqual(sorted(p.name for p in (dest / META).iterdir()), ["clone.txt", "manifest.txt", "paths.txt"]
                         if (dest / META / "clone.txt").exists() else ["manifest.txt", "paths.txt"])
        self.assertFalse((dest / "paths.txt").exists())
        self.assertEqual((dest / "manifest.txt").read_text(), "my notes\n")
        (self.home / ".claude" / "CLAUDE.md").write_text("damaged\n")
        (self.home / "manifest.txt").write_text("damaged\n")
        time.sleep(1.1)
        r = self.run_script(RESTORE, dest.name)
        self.assertIn("restored 4 path(s) from " + dest.name, r.stderr)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
        self.assertEqual((self.home / "manifest.txt").read_text(), "my notes\n")
        safety = [b for b in self.root.iterdir() if b.name != dest.name]
        self.assertEqual(len(safety), 1)
        self.assertTrue((safety[0] / META / "safety").exists())
        self.assertTrue((safety[0] / META / "manifest.txt").exists())
        self.assertEqual((safety[0] / ".claude" / "CLAUDE.md").read_text(), "damaged\n")
        r = self.run_script(RESTORE, "--list")
        self.assertIn(dest.name + "  4 path(s)", r.stdout)
        r = self.run_script(RESTORE, "--dry-run")
        self.assertIn(dest.name, r.stderr, "the safety copy is never the default")

    def test_a_backup_in_the_old_layout_still_restores(self):
        dest, _ = self.backup()
        for f in ("manifest.txt", "paths.txt", "clone.txt"):
            if (dest / META / f).exists():
                (dest / META / f).rename(dest / f)
        (dest / META).rmdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("edited\n")
        r = self.run_script(RESTORE, "--list")
        self.assertIn(dest.name + "  3 path(s)", r.stdout)
        time.sleep(1.1)
        self.run_script(RESTORE, dest.name)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
        safety = [b for b in self.root.iterdir() if b.name != dest.name]
        self.assertEqual(len(safety), 1)
        self.assertTrue((safety[0] / META / "safety").exists())
        r = self.run_script(RESTORE, "--dry-run")
        self.assertIn(dest.name, r.stderr, "a safety copy is not the default")

    def test_help_flags(self):
        for s in (BACKUP, RESTORE):
            r = self.run_script(s, "--help")
            self.assertIn("Usage:", r.stdout)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
}


class CloneRecordTest(Fixture):
    """clone.txt: the commit of the balancewheel clone the scripts ran from."""

    def git(self, repo, *args):
        r = subprocess.run(["git", "-C", str(repo), *args], env=dict(os.environ, **GIT_ENV),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def make_clone(self, name="balancewheel", origin="https://example.com/x/balancewheel.git"):
        return self.make_clone_at(self.tmp, name, origin)

    def make_clone_at(self, parent, name, origin="https://example.com/x/balancewheel.git"):
        repo = parent / name
        repo.mkdir(parents=True)
        shutil.copytree(REPO / "setup", repo / "setup")
        shutil.copytree(REPO / "metrics", repo / "metrics", ignore=shutil.ignore_patterns("__pycache__"))
        (repo / ".gitignore").write_text("__pycache__/\n")
        self.git(repo, "init", "-q")
        if origin:
            self.git(repo, "remote", "add", "origin", origin)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "one")
        return repo

    def commit_more(self, repo):
        (repo / "more.txt").write_text("more\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "two")

    def backup_from(self, repo, env=None):
        script = repo / "setup" / "backup.sh"
        r = subprocess.run(["bash", str(script), "--paths", str(self.paths)], env=env or self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return Path(r.stdout.strip())

    def restore_from(self, repo, *args):
        r = subprocess.run(["bash", str(repo / "setup" / "restore.sh"), *args], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def record(self, dest):
        out = {}
        for line in (dest / META / "clone.txt").read_text().splitlines():
            k, _, v = line.partition(" ")
            out[k] = v
        return out

    def test_backup_records_the_clone_commit(self):
        repo = self.make_clone()
        dest = self.backup_from(repo)
        rec = self.record(dest)
        self.assertEqual(os.path.realpath(rec["root"]), os.path.realpath(repo))
        self.assertEqual(rec["commit"], self.git(repo, "rev-parse", "HEAD"))
        self.assertEqual(rec["dirty"], "no")
        self.assertEqual(len((dest / META / "clone.txt").read_text().splitlines()), 3)

    def test_backup_records_dirty_clone(self):
        repo = self.make_clone()
        (repo / "scratch.txt").write_text("x\n")
        self.assertEqual(self.record(self.backup_from(repo))["dirty"], "yes")

    def test_no_clone_record_for_other_remote(self):
        repo = self.make_clone(origin="https://example.com/x/other.git")
        self.assertFalse((self.backup_from(repo) / META / "clone.txt").exists())

    def test_no_clone_record_without_origin(self):
        repo = self.make_clone(origin=None)
        self.assertFalse((self.backup_from(repo) / META / "clone.txt").exists())

    def test_no_clone_record_when_setup_is_nested(self):
        outer = self.tmp / "outer"
        outer.mkdir()
        inner = outer / "sub" / "balancewheel"
        inner.mkdir(parents=True)
        shutil.copytree(REPO / "setup", inner / "setup")
        self.git(outer, "init", "-q")
        self.git(outer, "remote", "add", "origin", "https://example.com/x/balancewheel.git")
        self.git(outer, "add", "-A")
        self.git(outer, "commit", "-q", "-m", "one")
        self.assertFalse((self.backup_from(inner) / META / "clone.txt").exists())

    def test_backup_without_git_writes_no_clone_record(self):
        plain = self.tmp / "plain"
        shutil.copytree(REPO / "setup", plain / "setup")
        shutil.copytree(REPO / "metrics", plain / "metrics", ignore=shutil.ignore_patterns("__pycache__"))
        dest = self.backup_from(plain)
        self.assertTrue((dest / META / "manifest.txt").exists())
        self.assertFalse((dest / META / "clone.txt").exists())
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for tool in "bash cp mkdir date sed cat mktemp rm dirname find".split():
            found = shutil.which(tool)
            self.assertTrue(found, tool)
            (bindir / tool).symlink_to(found)
        repo = self.make_clone()
        for target in (plain, repo):
            r = subprocess.run([str(bindir / "bash"), str(target / "setup" / "backup.sh"), "--paths", str(self.paths)],
                               env=dict(self.env, PATH=str(bindir)), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            dest = Path(r.stdout.strip())
            self.assertTrue((dest / META / "manifest.txt").exists())
            self.assertFalse((dest / META / "clone.txt").exists())

    def test_restore_prints_checkout_when_commit_differs(self):
        for i, name in enumerate(("balancewheel", "bw dir/balancewheel")):
            with self.subTest(name=name):
                shutil.rmtree(self.root, ignore_errors=True)
                parent = self.tmp / f"case{i}"
                repo = self.make_clone_at(parent, name)
                dest = self.backup_from(repo)
                old = self.git(repo, "rev-parse", "HEAD")
                self.commit_more(repo)
                head = self.git(repo, "rev-parse", "HEAD")
                status = self.git(repo, "status", "--porcelain")
                time.sleep(1.1)
                r = self.restore_from(repo, dest.name)
                self.assertIn(f"skills: the clone was at {old}", r.stderr)
                root = self.record(dest)["root"]
                printf_q = subprocess.run(["bash", "-c", 'printf "%q" "$1"', "x", root],
                                          capture_output=True, text=True).stdout
                self.assertIn(f"git -C {printf_q} checkout {old}", r.stderr)
                self.assertEqual(self.git(repo, "rev-parse", "HEAD"), head, "the restore never changes the checkout")
                self.assertEqual(self.git(repo, "status", "--porcelain"), status)

    def test_restore_notes_dirty_record(self):
        repo = self.make_clone()
        (repo / "scratch.txt").write_text("x\n")
        dest = self.backup_from(repo)
        r = self.restore_from(repo, dest.name)
        self.assertIn("skills: the clone had uncommitted changes then; they are not in the backup.", r.stderr)

    def test_restore_is_silent_when_commit_matches(self):
        repo = self.make_clone()
        dest = self.backup_from(repo)
        time.sleep(1.1)
        r = self.restore_from(repo, dest.name)
        self.assertNotIn("skills:", r.stderr)

    def test_restore_survives_a_broken_clone_note(self):
        repo = self.make_clone()
        good = "a" * 40
        for body in (f"root {self.tmp}/missing-root\ncommit {good}\ndirty no\n",
                     f"root {repo}\ncommit not-a-sha\ndirty no\n",
                     "garbage\n"):
            with self.subTest(body=body):
                dest = self.backup_from(repo)
                (dest / META / "clone.txt").write_text(body)
                (self.home / ".claude" / "CLAUDE.md").write_text("edited\n")
                time.sleep(1.1)
                r = self.restore_from(repo, dest.name)
                self.assertIn("skills: clone.txt cannot be read; ignored", r.stderr)
                self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "original rules\n")
                self.assertNotIn("checkout", r.stderr)

    def test_restore_dry_run_note(self):
        repo = self.make_clone()
        dest = self.backup_from(repo)
        old = self.git(repo, "rev-parse", "HEAD")
        self.commit_more(repo)
        head = self.git(repo, "rev-parse", "HEAD")
        (self.home / ".claude" / "CLAUDE.md").write_text("edited\n")
        r = self.restore_from(repo, "--dry-run", dest.name)
        self.assertIn(f"skills: dry run: the clone was at {old}", r.stderr)
        self.assertIn(f"checkout {old}", r.stderr)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(), "edited\n")
        self.assertEqual(self.git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_help_shows_the_whole_header(self):
        r = self.run_script(BACKUP, "--help")
        self.assertIn("clone.txt", r.stdout)
        self.assertIn("non-zero on a copy failure.", r.stdout)
        self.assertNotIn("set -euo", r.stdout)
        r = self.run_script(RESTORE, "--help")
        self.assertIn("Restoring a directory replaces the current directory wholesale.", r.stdout)
        self.assertNotIn("set -euo", r.stdout)


class LinksAfterRestoreTest(Fixture):
    """A restore puts the link directories back; bw setup skills copes with what it finds."""

    def setUp(self):
        super().setUp()
        self.clone = self.tmp / "clone"
        for n in ("alpha", "beta"):
            (self.clone / "skills" / n).mkdir(parents=True)
            (self.clone / "skills" / n / "SKILL.md").write_text(f"---\nname: {n}\n---\n")
        self.state = self.tmp / "state"
        self.paths.write_text("~/.claude/skills\n~/.agents/skills\n")

    def links(self, check=False):
        return setuplinks.link_skills(root=str(self.clone), home=str(self.home), state=str(self.state), check=check)

    def wipe_links(self):
        for d in (".claude/skills", ".agents/skills"):
            shutil.rmtree(self.home / d, ignore_errors=True)

    def test_links_after_restore(self):
        self.assertEqual(self.links()[0], 0)
        dest, _ = self.backup()
        self.wipe_links()
        self.run_script(RESTORE, dest.name)
        code, lines = self.links(check=True)
        self.assertEqual(code, 0, lines)

    def test_links_made_after_the_backup_are_found_again(self):
        for d in (".claude/skills", ".agents/skills"):  # the user's own skill, so the directory exists
            (self.home / d / "mine").mkdir(parents=True)
            (self.home / d / "mine" / "SKILL.md").write_text("mine\n")
        dest, _ = self.backup()
        self.assertEqual(self.links()[0], 0)
        self.run_script(RESTORE, dest.name)
        code, lines = self.links(check=True)
        self.assertEqual(code, 1)
        self.assertIn("would link", "\n".join(lines))
        code, lines = self.links()
        self.assertEqual(code, 0, lines)
        self.assertEqual(self.links(check=True)[0], 0)

    def test_restored_link_to_another_clone_is_refused(self):
        other = self.tmp / "other" / "skills" / "alpha"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("---\nname: alpha\n---\n")
        (self.home / ".claude" / "skills").mkdir(parents=True)
        (self.home / ".claude" / "skills" / "alpha").symlink_to(other)
        dest, _ = self.backup()
        self.wipe_links()
        self.run_script(RESTORE, dest.name)
        code, lines = self.links()
        self.assertEqual(code, 1, lines)
        self.assertIn("refusing", "\n".join(lines))
        self.assertEqual(os.path.realpath(self.home / ".claude" / "skills" / "alpha"), os.path.realpath(other))



SAFE_UNSET = ("BW_STATE_DIR", "BALANCEWHEEL_BACKUP_ROOT", "BALANCEWHEEL_LOCAL_PATHS", "BALANCEWHEEL_METRICS_LOG")


class DeepDryRun(unittest.TestCase):
    """The final-fix tests (S1 to S3). Each run is a --dry-run with HOME two levels below the temp dir, the four
    variables above unset, BALANCEWHEEL_CONFIG in the temp dir, and the cwd inside the temp tree, so even a
    regression copies and deletes nothing outside it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bw-deep-"))
        self.home = self.tmp / "a" / "b" / "home"
        self.home.mkdir(parents=True)
        self.cwd = self.tmp / "cwd"
        self.cwd.mkdir()
        self.env = {k: v for k, v in os.environ.items() if k not in SAFE_UNSET}
        self.env.update(HOME=str(self.home), BALANCEWHEEL_CONFIG=str(self.tmp / "config.json"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_dry(self, script, *args):
        self.assertIn("--dry-run", args)
        return subprocess.run(["bash", str(script), *args], env=self.env, capture_output=True, text=True,
                              cwd=self.cwd)

    def listed(self, text):
        p = self.tmp / "paths.txt"
        p.write_text(text)
        return str(p)

    def tree(self):
        return sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*"))

    def fake_backup(self, manifest, paths="~/x\n"):
        """A backup dir under the default root with this manifest, for a restore --dry-run."""
        stamp = "20260101T000000Z"
        meta = self.home / ".balancewheel" / "backups" / stamp / META
        meta.mkdir(parents=True)
        (meta / "manifest.txt").write_text(manifest)
        (meta / "paths.txt").write_text(paths)
        return stamp

    RELATIVE = ("relfile", "sub/dir", "~name/x", "x~/y")

    def test_backup_refuses_a_relative_path(self):   # S1
        (self.cwd / "relfile").write_text("cwd data\n")
        for entry in self.RELATIVE:
            with self.subTest(entry=entry):
                listed = self.listed("~/x\n" + entry + "\n")
                before = self.tree()
                r = self.run_dry(BACKUP, "--dry-run", "--paths", listed)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"backup.sh: refusing {entry}: a relative path; list it from ~/ or /", r.stderr)
                self.assertNotIn("would copy", r.stderr)
                self.assertEqual(self.tree(), before)


    def test_restore_refuses_a_relative_manifest_path(self):   # S1
        (self.cwd / "relfile").write_text("cwd data\n")
        for kind in ("present", "absent"):
            for entry in self.RELATIVE:
                with self.subTest(kind=kind, entry=entry):
                    shutil.rmtree(self.home / ".balancewheel", ignore_errors=True)
                    stamp = self.fake_backup(f"absent ~/x\n{kind} {entry}\n")
                    before = self.tree()
                    r = self.run_dry(RESTORE, "--dry-run", stamp)
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn(f"restore.sh: refusing {entry}: a relative path; nothing restored", r.stderr)
                    self.assertNotIn("would restore", r.stderr)
                    self.assertEqual(self.tree(), before)


    def test_backup_refuses_nested_paths(self):   # S2
        (self.home / "foo" / "bar").mkdir(parents=True)
        deep = str(self.home)
        pairs = (("~/foo", "~/foo/bar"), ("~/foo/bar", "~/foo"), ("~/foo", deep + "/foo/bar"),
                 (deep + "/foo", "~/foo/bar"), ("/bw-nest-foo", "~/bw-nest-foo/bar"))
        for first, second in pairs:
            with self.subTest(first=first, second=second):
                listed = self.listed(first + "\n" + second + "\n")
                before = self.tree()
                r = self.run_dry(BACKUP, "--dry-run", "--paths", listed)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"backup.sh: refusing {second}: it and {first} nest (one is inside the other)", r.stderr)
                self.assertNotIn("would copy", r.stderr)
                self.assertEqual(self.tree(), before)

    def test_backup_allows_paths_that_only_share_a_prefix(self):   # S2: by component, not by text
        (self.home / "foo").mkdir()
        (self.home / "foobar").mkdir()
        for text in ("~/foo\n~/foobar\n", "~/foo\n" + str(self.home) + "/foo\n"):
            with self.subTest(text=text):
                r = self.run_dry(BACKUP, "--dry-run", "--paths", self.listed(text))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_shipped_list_has_no_nesting(self):   # S2: setup/paths.txt plus the default metrics log
        shutil.copy(REPO / "balancewheel.example.json", self.tmp / "config.json")
        r = self.run_dry(BACKUP, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("nest", r.stderr)


    def test_restore_stops_when_the_safety_backup_fails(self):   # S3
        # The dry run takes the same safety-backup step as a real run (as backup.sh --dry-run), so a failure there
        # shows before a real restore. The manifest holds only absent lines: a regression has nothing to restore.
        stamp = self.fake_backup("absent ~/x\n", paths="~/x\nrelfile\n")
        before = self.tree()
        r = self.run_dry(RESTORE, "--dry-run", stamp)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("restore.sh: dry run: the safety backup of the current state would fail, so a restore would "
                      "stop here and change nothing:", r.stderr)
        self.assertIn("backup.sh: refusing relfile: a relative path", r.stderr)
        self.assertNotIn("would restore", r.stderr)
        self.assertEqual(self.tree(), before)

    def test_restore_dry_run_passes_when_the_safety_backup_would_work(self):   # S3
        (self.home / "x").write_text("now\n")
        stamp = self.fake_backup("present ~/x\n")
        (self.home / ".balancewheel" / "backups" / stamp / "x").write_text("then\n")
        before = self.tree()
        r = self.run_dry(RESTORE, "--dry-run", stamp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would restore", r.stderr)
        self.assertNotIn("would copy", r.stderr, "the safety step's own dry-run lines stay hidden")
        self.assertEqual(self.tree(), before)


if __name__ == "__main__":
    unittest.main()
