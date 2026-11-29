"""Load test against a real esc binary. It runs only when BW_TEST_ESC names an esc 0.2.0+ binary.

CI does not build esc. A maintainer sets BW_TEST_ESC to check that a pack.json written by
`bw pack export` loads in esc.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from test_pack_export import Base, FX, FX_DIR, T, pack_repo, panel  # noqa: E402
from packs import export  # noqa: E402

ESC = os.environ.get("BW_TEST_ESC", "")
OLD_ESC = ("BW_TEST_ESC does not load a pack.json; it needs esc 0.2.0 or later "
           "(a 0.1.x esc reads only pack.yaml)")


@unittest.skipUnless(ESC, "set BW_TEST_ESC to an esc 0.2.0+ binary to run")
class EscLoadsTheExport(Base):
    def setUp(self):
        super().setUp()
        if not (os.path.isfile(ESC) and os.access(ESC, os.X_OK)):
            self.fail(f"BW_TEST_ESC={ESC} is not an executable file")
        out = self.render(FX_DIR)
        if out.returncode != 0:
            self.fail(f"{OLD_ESC}\n{out.stderr}")

    def render(self, pack_dir):
        """Run `esc render --stdout` in a new governed repo that uses pack_dir."""
        self.n += 1
        repo = Path(self.tmp) / f"governed{self.n}"
        (repo / ".escapement").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        conf = {"schema": 2, "packs": [{"source": str(Path(pack_dir).resolve()), "trust": "unsigned"}]}
        (repo / ".escapement" / "config.json").write_text(json.dumps(conf), encoding="utf-8")
        cache = tempfile.mkdtemp(dir=self.tmp)
        env = dict(os.environ, ESC_CACHE_DIR=cache)
        return subprocess.run([ESC, "render", "--stdout"], cwd=str(repo), env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_esc_renders_an_exported_pack(self):
        repo = pack_repo(Path(self.tmp) / "esc-pack")
        cfg = self.make_config(top={"state_dir": self.state, "metrics_log": os.path.join(self.tmp, "m.jsonl")},
                               alpha={"policy": 'Alpha "policy" with a line sep \u2028, a tab\t, and \U0001F600.'})
        data = self.load([panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)})])
        self.assertTrue(export.export(cfg, data, repo, self.state, today="2026-11-28")["changed"])
        out = self.render(repo)
        self.assertEqual(out.returncode, 0, out.stderr)
        for e in json.loads(Path(repo, "pack.json").read_text(encoding="utf-8"))["catalog"]:
            self.assertIn(e["name"], out.stdout)

    def test_esc_refuses_a_case_variant_owner(self):   # the marker decision, pinned against esc
        repo = pack_repo(Path(self.tmp) / "esc-variant", T.replace('"owner": "bw"', '"Owner": "bw"'))
        out = self.render(repo)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('is a case variant of "owner"', out.stderr)


if __name__ == "__main__":
    unittest.main()
