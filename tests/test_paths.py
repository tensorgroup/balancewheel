import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from lead import paths


class WriteJsonAtomic(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.path = os.path.join(self.d, "guard-mode.json")

    def test_writes_and_leaves_no_temp(self):
        paths.write_json_atomic(self.path, {"a": 1})
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"a": 1})
        self.assertEqual(os.listdir(self.d), ["guard-mode.json"])

    def test_a_link_at_the_old_guessable_temp_name_is_not_followed(self):
        target = os.path.join(self.d, "outside")
        os.symlink(target, f"{self.path}.{os.getpid()}.tmp")
        paths.write_json_atomic(self.path, {"a": 1})
        self.assertFalse(os.path.exists(target))
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"a": 1})

    def test_the_file_mode_follows_the_umask(self):
        old = os.umask(0o022)
        try:
            paths.write_json_atomic(self.path, {"a": 1})
        finally:
            os.umask(old)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o644)

    def test_a_failed_write_removes_its_temp(self):
        with mock.patch("lead.paths.json.dump", side_effect=ValueError("boom")):
            with self.assertRaises(ValueError):
                paths.write_json_atomic(self.path, {"a": 1})
        self.assertEqual(os.listdir(self.d), [])


if __name__ == "__main__":
    unittest.main()
