# Balancewheel phase 3: `bw pack export` writes pack.json. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bw pack export` reads and edits esc's `pack.json`. It owns the catalog entries that carry `"owner": "bw"`, in place of the YAML comment markers. It changes only the `version` value and the bytes of its own entries.

**Architecture:** `packs/export.py` keeps its entry builder (`entries()`), its bump rule, its bullet, and its file safety (git gate, symlink refusal, atomic write, re-read before write). Only the text layer changes. The YAML regex layer goes. A small JSON layer replaces it. `json.loads` validates the file. A small offset scan finds two kinds of span: the `version` string token and each catalog item. The write splices new text into those spans and keeps every other byte as written.

**Tech Stack:** Python 3.9+ standard library (`json`, `re`), `unittest`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-11-27-skill-first-setup-design.md`, section "4. The esc JSON change", plus "Order of work" (phase 3) and "Changes after the phase 2 review (2026-11-28)" (the esc 0.2.0 release order). Also read `docs/superpowers/plans/2026-11-22-plan-9-pack-export.md` (the plan that built the exporter) and `packs/export.py` in full before Task 1.

**Branch:** Start `feat/pack-export-json` off `feat/ci-randomized-tests` (phase 3 stacks on that branch; controller ruling). One branch, one pull request.

**Revision:** Revised 2026-11-28 after a plan panel (seats astra and opus). Its binding rulings P1 to P10 are applied. The section "Panel rulings and where each lands" at the end maps them.

## Decisions (from the esc code, branch `feat/supply-chain-checks`)

These decisions are binding. The evidence is in the esc worktree. Each was checked against a built `esc` binary on 2026-11-28.

1. **The marker is `"owner": "bw"` on each owned catalog entry.** esc accepts it.
   - esc decodes `pack.json` strictly and refuses unknown keys: `internal/pack/manifest.go:24-29` calls `strictjson.Decode` with `Options{}`, and `internal/strictjson/strictjson.go:237-238` refuses an unknown key when `AllowUnknown` is false. So a field esc does not declare breaks `esc sync`.
   - esc declares the field: `internal/pack/pack.go:52-61`, `CatalogEntry.Owner string \`json:"owner,omitempty"\``. The comment says esc keeps it on every write and never renders it.
   - esc validates it: `internal/pack/pack.go:262-263`, the owner must match `ValidName` (`pack.go:114`). `bw` matches.
   - Check run: a pack with `"owner": "bw"` loads and renders (`esc render --stdout`, exit 0). `"Owner": "bw"` fails with "is a case variant of \"owner\"" (`strictjson.go:232-235`). `"owner": "b w"` fails the `ValidName` check.
2. **bw keeps the bytes it does not own (ruling P2).** bw does not re-encode the file. It splices the new `version` token and the owned run into their spans. Key order, spacing, line endings, a missing final newline, number spelling (`1.5`, `1e3`, `-0`), and fields esc would drop as empty all stay as written. A new run uses esc's layout: two spaces per level at the run's depth, and keys in esc's struct order `name`, `category`, `status`, `notes`, `owner` (`pack.go:55-61`). String values use `json.dumps(s, ensure_ascii=False)` with U+2028 and U+2029 escaped as `\u2028` and `\u2029`, because Go's encoder escapes those two and Python's does not. A check run on 2026-11-28 showed that esc loads a pack whose `mcp.servers` entry holds `1.5`, `1e3`, and `-0`.
3. **esc refuses a byte order mark.** A `pack.json` that starts with U+FEFF fails in esc with "invalid character '\ufeff'". bw refuses it too. This replaces today's rule, which keeps the BOM.
4. **A pack directory with `pack.yaml` is refused.** esc 0.2.0 stops on it: `internal/pack/pack.go:132` calls `esc.CheckOldFile` (`internal/esc/oldfile.go:19-31`) before it reads `pack.json`. That check refuses the directory whether `pack.json` is beside it or not. So bw keeps no YAML writer. The spec requires esc 0.2.0 to ship before this Balancewheel release. `ESC_MIN_VERSION = "0.2.0"` is message text only. bw never runs esc and does not check its version (ruling P8).
5. **The target pack is the user's copy of esc's `model-seats` pack.** `PACK_NAME = "model-seats"` stays. esc's `examples/packs/model-seats/pack.json` is the template. It has no `owner` fields, so the first export appends bw's run at the end of the catalog (ruling P1).
6. **esc uses Go 1.27.4** (`go.mod:3`). Go 1.22 and later writes `\b` and `\f` as short escapes, as Python does.

## Global Constraints

- Python 3.9+ standard library only. No new dependency. CI runs the suite on 3.9.
- Privacy firewall: no personal path, no real email, no real log line, no private term in any tracked file. Write home paths as `~/...`. `python3 tests/privacy_check.py` must pass before each commit.
- Docs and messages use ASD-STE100 style: short sentences, active voice, one fact per sentence, no em dash or en dash.
- Every refusal is a `PackError` with one line the user sees. Nothing is written after a refusal, and a refusal comes before the dry-run diff is printed.
- Exit codes do not change: `bw pack export` exits 1 on a refusal, 0 on success or no change.
- Commit prefixes: `feat:`, `fix:`, `test:`, `docs:` only. Each commit leaves the suite green.
- No person's own setup (paths, wrapper names, data) in the repo. Test fixtures are synthetic.

## Review Focus

1. **A converted pack where the user forgot to mark an entry that sat between the old markers.** With the same name, bw refuses and names it. With a different name (the model or the month changed), bw warns on stderr (Task 1, `test_a_hand_entry_with_a_bw_name_is_refused`, `test_a_stale_bw_looking_entry_warns`).
2. **A hand-formatted file** (CRLF, four-space indent, one line, no final newline, key order unlike esc's). Expected: every byte outside the two spans stays (Task 1, `test_splice_keeps_every_other_byte`, and the seeded scan test).
3. **Hostile text in the file or the config:** lone surrogates, deep nesting, very long integers. Expected: one-line refusal, disk unchanged, no traceback (Task 1, `test_bad_text_is_a_one_line_refusal`).
4. **A key esc would refuse** at the top level or in any catalog entry (unknown, or a case variant). Expected: refusal before any write. Keys inside `mcp.servers` are free (Task 1, `test_key_sets_are_esc_s`).
5. **Notes with U+2028, U+2029, control characters, or astral characters.** Expected: esc loads the result (Task 1 `test_json_str_escapes_like_go`, Task 2 the esc load test).

---

### Task 1: The JSON layer and the pack.json file path

Ruling P9 merges the earlier Tasks 1 and 2, so no commit leaves the suite red.

**Files:**
- Modify: `packs/export.py:1-5` (module docstring: bw owns "the catalog entries marked `"owner": "bw"`"), `packs/export.py:177-357` (replace the YAML text layer; keep `next_version` and `bullet`; change `bump_kind` per P5), `packs/export.py:377-472` (`_check_git`, `export`)
- Modify: `bin/bw:38` (usage line), `bin/bw:435-460` (`cmd_pack`: the fallback path at line 442, warnings, the esc check line)
- Create: `tests/fixtures/packs/model-seats/pack.json`, `tests/fixtures/packs/model-seats/rules/synthetic.md`
- Delete: `tests/fixtures/packs/model-seats/pack.yaml`
- Test: `tests/test_pack_export.py` (`FX` at line 230, `PackTextTests` from line 234, `pack_repo` at lines 391-397, `ExportRun`, `Cli`); create `tests/test_fuzz_pack_scan.py`

**Interfaces:**
- Consumes: `entries(config, data, state) -> list[dict]` (unchanged; each dict is `{name, status, notes}`), `next_version`, `bullet` (unchanged).
- Produces (Task 2 and the CLI rely on these names):
  - Constants: `OWNER = "bw"`, `CATEGORY = "model-seat"`, `PACK_FILE = "pack.json"`, `OLD_PACK_FILE = "pack.yaml"`, `ESC_MIN_VERSION = "0.2.0"`, `PACK_NAME = "model-seats"` (unchanged), `TOP_KEYS`, `ENTRY_KEYS`.
  - `load_pack(text: str) -> dict`: validation only. The result is never written back.
  - `class Spans(NamedTuple)`: `version: Tuple[int, int]` (the top-level `version` string token, quotes included), `catalog: Optional[Tuple[int, int]]` (from `[` to one past `]` of the top-level `catalog` array; `None` when absent), `items: List[Tuple[int, int]]` (each catalog item, from its first character to one past its last).
  - `scan(text: str) -> Spans`: offsets are `str` indices.
  - `pack_name(doc: dict) -> Optional[str]`
  - `find_version(doc: dict) -> Tuple[int, int, int]`
  - `find_owned(doc: dict) -> Optional[Tuple[int, int]]`: the slice `start:end` of `doc["catalog"]`, or `None` when no item is owned.
  - `owned_entries(doc: dict, run: Optional[Tuple[int, int]]) -> List[dict]`: each `{name, category, status, notes}`.
  - `stale_names(doc: dict) -> List[str]`: ruling P7.
  - `render_run(entries: list, indent: str, newline: str) -> str`
  - `entry_object(e: dict) -> dict`: the dict `render_run` writes for one entry, in key order `name`, `category`, `status`, `notes`, `owner`.
  - `_json_str(s: str) -> str`: one JSON string token, escaped as Go escapes it.
  - `rewrite(text: str, entries: list) -> (new_text, old_version, new_version, old_entries)`: the same return as today. When nothing changed, `new_version` is `None` and `new_text is text`.
  - `bump_kind(old, new)`: as today, and a changed `category` (a missing one reads as `CATEGORY`) is also `"minor"`.
  - `export(...)`: the same signature and result keys as today, plus `result["warnings"]: List[str]`. `result["path"]` is `<pack_dir>/pack.json`.
  - Removed: `MARK_BEGIN`, `MARK_END`, `MARKER_HELP`, `find_block`, `parse_block`, `render`, `_quoted`, `_value`, `_bad_line`, `_newline`, and the regexes at lines 185-193 and 264-265. Keep `_PLACEHOLDER` (line 132; it belongs to `entries()`).

**Rules (exact copy for the messages):**

- `load_pack`:
  - `json.loads(text, object_pairs_hook=..., parse_constant=..., parse_int=...)`. Catch `json.JSONDecodeError`, `RecursionError`, and `ValueError`; each becomes a `PackError`.
  - Bad JSON: `f"pack.json is not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}"`. Nesting: `"pack.json is nested too deep"`. Other `ValueError`: `f"pack.json could not be read: {e}"`.
  - Duplicate key at any depth: `f"pack.json has the key {key!r} twice in one object; esc refuses duplicate keys"`.
  - `NaN`, `Infinity`, `-Infinity`: `f"pack.json holds {literal}, which is not JSON; esc refuses it"`.
  - An integer literal with more than 4300 digits: `"pack.json holds an integer with more than 4300 digits; bw cannot read it"`. This gives the same result on 3.9 and on 3.11+, where `int()` has that limit.
  - Lone surrogates: walk every key and string with an explicit stack (no recursion). A character in U+D800 to U+DFFF raises `"pack.json holds a lone surrogate escape (\\ud800 to \\udfff); esc reads it as U+FFFD, so fix the text"`.
  - Top level must be an object: `"pack.json must hold one JSON object"`.
  - Key sets (ruling P4). `TOP_KEYS = ("schema", "name", "version", "description", "notes", "rules", "skills", "mcp", "catalog", "constraints", "update_check", "reporting", "custom_targets")` (`pack.go:20-35`). `ENTRY_KEYS = ("name", "category", "status", "notes", "owner")`, checked on every catalog item, hand entries included. A key whose `casefold()` equals a known key's but which is not that key: `f"pack.json has the key {key!r} {where}, a case variant of {known!r}; esc refuses it"`. Any other unknown key: `f"pack.json has the key {key!r} {where}, which esc does not know; esc would refuse the pack"`. `where` is `"at the top level"` or `f"in catalog entry {i + 1}"`. Deeper objects (`mcp`, `constraints`, `skills`, and the rest) are esc's job. `casefold()` is close to Go's `EqualFold` but not equal; the panel accepted that residual.
- `scan(text)`:
  - Precondition: `load_pack(text)` succeeded, so the text is valid JSON with no duplicate keys.
  - Walk the text once with an explicit stack (no recursion). Track the depth and the key path. Skip strings with their escapes (`\"`, `\\`, `\uXXXX`), numbers, `true`, `false`, `null`, and whitespace.
  - Record the span of the value of the top-level key `version`, the span of the value of the top-level key `catalog`, and the span of each direct item of that array.
  - If the scan does not find the same top-level keys `json.loads` found, raise `"internal error: the pack.json scan disagrees with the JSON parser; nothing written"`.
  - The implementer writes the body. The tests below fix the behavior.
- `pack_name(doc)`: `doc.get("name")` when it is a `str`, else `None`.
- `find_version(doc)`: `"version"` must be in `doc` (`"The pack needs exactly one top-level `version` key."`). It must be a `str` with `re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v)` (ruling P6): `"The pack `version` is not in the form X.Y.Z."`. "Exactly one" holds by the duplicate and case-variant refusals. "Outside the owned section" holds by structure: the version is a top-level key, and `ENTRY_KEYS` refuses a `version` key in any catalog entry.
- `find_owned(doc)`:
  - `doc["catalog"]` absent: `'The pack has no top-level "catalog" array. Add "catalog": [] and run bw pack export again.'`. Not a list: `"The pack `catalog` is not a list."`. An item that is not an object: `f"catalog entry {i + 1} is not an object"`.
  - An item is owned when `item.get("owner") == OWNER`, exactly. No owned item returns `None`.
  - Owned items that are not one contiguous run: `'The catalog entries with "owner": "bw" are not next to each other. Keep them in one run.'`.
- `owned_entries(doc, run)`: each owned value present must be a `str`, else `f"catalog entry {i + 1} has \"owner\": \"bw\" and a {key!r} that is not a string"`. Missing `status` or `notes` read as `""`. A missing `category` reads as `CATEGORY`. `run is None` returns `[]`.
- `stale_names(doc)` (ruling P7): the names of catalog items with no `owner` key, a `category` of `"model-seat"` or `"lead"`, and `"(reference roster, "` in the name. `export` turns each into a warning: `f'catalog entry "{name}" has no "owner": "bw" but looks like a bw entry from before pack.json; mark it "owner": "bw" or delete it'`. It is a warning, not a refusal. Controller ruling: `export` warns only when the pack has no owned run yet (the first export after the move from YAML); once a bw run exists, hand-written roster entries are the user's and get no warning. Add a test: a pack that already has an owned run plus a hand roster entry exports with no warning.
- `render_run(entries, indent, newline)`: the items joined by `"," + newline + indent`. Each item is `{`, then one line per key at `indent + "  "` in the order `name`, `category` (`CATEGORY`), `status`, `notes`, `owner` (`OWNER`), then `indent + "}"`. String values go through `_json_str(s)`: `json.dumps(s, ensure_ascii=False)`, then U+2028 becomes `\u2028` and U+2029 becomes `\u2029`.
- `rewrite(text, entries)`, in this order:
  1. `entries == []` raises `"no seats or leads to export; nothing written"` (ruling P1). This keeps the owned run, which is the only marker.
  2. Each entry's `name` and `notes` must encode as UTF-8, else `f"the config text for catalog entry {ascii(name)} holds a lone surrogate; fix the seat or lead text in the config"` (ruling P3).
  3. `doc = load_pack(text)`, then `find_version`, `find_owned`, `owned_entries`.
  4. Name clash with an item outside the run. With no `owner` key: `f'a catalog entry without "owner": "bw" is also named {name}; mark it "owner": "bw" or rename it'`. With another owner value (ruling P5): `f'a catalog entry owned by {owner!r} is also named {name}; give the bw seat a title (seats.<id>.title) or rename that entry'`.
  5. `kind = bump_kind(old, entries)`. `None` returns `(text, old_version, None, old)`.
  6. `spans = scan(text)`. Newline is `"\r\n"` when the text before the catalog span contains `"\r\n"`, else `"\n"`. Splice from the end of the text backwards, so the earlier offsets stay valid:
     - Owned run `start:end`: replace `text[items[start][0]:items[end - 1][1]]` with `render_run(entries, indent, newline)`. `indent` is the whitespace between the line start and `items[start][0]`. If other text comes before the item on its line, `indent` is `""`.
     - No run, catalog not empty: insert `"," + newline + indent + render_run(...)` at `items[-1][1]`, with `indent` taken from `items[0]` as above.
     - No run, catalog empty: replace the text between `[` and `]` with `newline + k + "  " + render_run(entries, k + "  ", newline) + newline + k`. `k` is the indent of the line that holds the `"catalog"` key.
     - Version: replace `text[spans.version[0]:spans.version[1]]` with `json.dumps(next_version(version, kind))`.
  7. The result must encode as UTF-8 (the same lone-surrogate message as step 2). Return `(new_text, old_version, new_version, old)`.
- `export(...)`:
  - First, before any read of `pack.json`, `os.lstat(<pack_dir>/pack.yaml)`. If it exists (file, link, or anything): `f"{old_path} is the old esc manifest. bw writes pack.json, which esc {ESC_MIN_VERSION} and later read. Convert the pack with esc's guide (docs/reference.md, \"Converting from YAML\"), delete pack.yaml, and run bw pack export again."`. Any `OSError` other than "not found": `f"could not check for {old_path}: {e.strerror}"`.
  - The existing checks for `pack.json` stay, in the same order: missing, symlink, not a regular file, unreadable, not UTF-8.
  - A text that starts with U+FEFF: `f"{path} starts with a byte order mark, which esc does not read; remove it"`. Remove the BOM keep logic at `export.py:428-429` and the `bom +` at line 458.
  - `name = pack_name(load_pack(text))`; the name message stays.
  - `_check_git`: replace `"pack.yaml"` at `export.py:386, 394, 395, 396, 402, 404` with `PACK_FILE`.
  - Diff headers `"a/pack.json"`, `"b/pack.json"`. The two "changed during the export" messages at lines 455 and 457 name `pack.json`. The write is `new_text.encode("utf-8")`. `result["warnings"] = [... for n in stale_names(doc)]`, set on every path, the no-change path included.
- `bin/bw`:
  - Line 38: `bw pack export --to <dir> [--dry-run]           regenerate bw's catalog entries ("owner": "bw") in esc's model-seats pack.json`.
  - Line 442: the fallback path is `os.path.join(a.to, 'pack.json')`.
  - `cmd_pack` prints each `r["warnings"]` item to stderr as `bw: warning: <text>`, on every path.
  - After a real write, before the existing "next:" line, it prints `bw: next: check that esc loads the pack: run esc render --stdout in a repo that uses it` (ruling P4).

- [ ] **Step 1: Replace the fixture.** Delete `tests/fixtures/packs/model-seats/pack.yaml`. Create `pack.json`, written by hand in esc's layout, with:
  - top-level keys in this order: `schema` 2, `name` `model-seats`, `version` `0.1.0`, `description` `A synthetic pack for tests.`, `rules` `["rules/synthetic.md"]`;
  - `mcp` `{"servers": {"synthetic": {"command": "true", "args": [], "timeout": 1.5, "retries": 1e3, "offset": -0}}}` (ruling P2's number case; esc loads it);
  - a `catalog` of three entries: `Moderator seat (synthetic)` (preferred, notes `A synthetic hand entry.`), the owned placeholder `{"name": "Placeholder (synthetic)", "category": "model-seat", "status": "review-required", "notes": "A synthetic bw entry.", "owner": "bw"}`, and `A synthetic banned pattern` (banned, notes `A synthetic hand entry.`).

  Create `rules/synthetic.md` with one line, `Synthetic rule.`. Set `FX` (line 230) to the `pack.json` path, and add `FX_DIR = FX.parent`. Change `pack_repo(path, text=None, add=True)` to `shutil.copytree(FX_DIR, path)`, then write `text` to `pack.json` with `encoding="utf-8"` when it is given.

- [ ] **Step 2: Rewrite `PackTextTests` as failing tests.**
  - Delete the YAML-only tests: `test_rewrite_keeps_hand_entries_byte_for_byte` (it is replaced below), `test_render_values_are_single_line_json`, `test_del_and_c1_controls_are_escaped`, `test_block_values_single_quoted_or_with_a_trailing_comment`, `test_markers_outside_the_catalog_value_are_refused`, `test_trailing_comments_on_version_and_name_lines`, `test_crlf_and_no_final_newline_preserved`, `test_bad_markers_refused`, `test_missing_markers_message_is_the_instruction`, `test_version_inside_block_refused`, `test_multiline_value_inside_block_refused`, `test_one_line_hand_entry_inside_block_is_replaced_and_named`.
  - Keep `test_bump_rule`, `test_bullet_names_changes`, `test_bullet_says_reordered_when_only_order_changed`, `test_no_change_keeps_text_and_version`. In `test_bump_rule`, add `self.assertEqual(export.bump_kind([dict(E1, category="lead")], [E1]), "minor")`.
  - Add these tests (names and assertions):

```python
T = FX.read_text(encoding="utf-8")

def test_splice_keeps_every_other_byte(self):
    for label, text in {"as written": T, "crlf": T.replace("\n", "\r\n"), "no final newline": T.rstrip("\n"),
                        "four spaces": json.dumps(json.loads(T), indent=4),
                        "one line": json.dumps(json.loads(T), separators=(",", ":"))}.items():
        with self.subTest(label):
            s = export.scan(text)
            new, _, new_v, _ = export.rewrite(text, [E1])
            n = export.scan(new)
            a, b = s.items[1], s.catalog          # the owned run is item 1; outside it and the version, bytes match
            self.assertEqual(text[:s.version[0]], new[:n.version[0]])
            self.assertEqual(text[s.version[1]:s.items[1][0]], new[n.version[1]:n.items[1][0]])
            self.assertEqual(text[s.items[1][1]:], new[n.items[1][1]:])
            self.assertEqual(json.loads(new[n.items[1][0]:n.items[1][1]]), export.entry_object(E1))
    self.assertIn('"timeout": 1.5', T)
    self.assertIn('"retries": 1e3', export.rewrite(T, [E1])[0])
    self.assertIn('"offset": -0', export.rewrite(T, [E1])[0])

def test_second_rewrite_is_byte_identical(self):
    once, *_ = export.rewrite(T, [E1])
    again, _, new_v, _ = export.rewrite(once, [E1])
    self.assertIsNone(new_v)
    self.assertIs(again, once)

def test_scan_spans(self):
    doc = json.loads(T)
    s = export.scan(T)
    self.assertEqual(T[s.version[0]:s.version[1]], '"0.1.0"')
    self.assertEqual(json.loads(T[s.catalog[0]:s.catalog[1]]), doc["catalog"])
    self.assertEqual([json.loads(T[a:b]) for a, b in s.items], doc["catalog"])

def test_scan_is_not_fooled(self):
    tricky = ('{"catalog": [{"name": "a ] } \\" \\\\", "category": "c", "status": "banned", "notes": "\\"version\\": \\"9.9.9\\""}],'
              ' "mcp": {"servers": {"x": {"version": "8.8.8"}}}, "name": "model-seats", "version": "0.1.0", "schema": 2}')
    s = export.scan(tricky)
    self.assertEqual(tricky[s.version[0]:s.version[1]], '"0.1.0"')
    self.assertEqual(len(s.items), 1)

def test_first_export_appends_the_run(self):   # P1: migration from the empty YAML markers
    doc = json.loads(T)
    doc["catalog"] = [c for c in doc["catalog"] if "owner" not in c]
    hand = json.dumps(doc, indent=2) + "\n"
    new, _, new_v, old = export.rewrite(hand, [E1])
    self.assertEqual((new_v, old), ("0.2.0", []))
    self.assertEqual(json.loads(new)["catalog"][-1], export.entry_object(E1))
    self.assertTrue(new.startswith(hand[:export.scan(hand).items[-1][1]].replace('"0.1.0"', '"0.2.0"')))
    empty = json.dumps(dict(doc, catalog=[]), indent=2) + "\n"
    self.assertEqual(json.loads(export.rewrite(empty, [E1])[0])["catalog"], [export.entry_object(E1)])

def test_no_catalog_key_is_refused(self):
    doc = {k: v for k, v in json.loads(T).items() if k != "catalog"}
    with self.assertRaises(export.PackError) as e:
        export.rewrite(json.dumps(doc), [E1])
    self.assertIn('"catalog": []', str(e.exception))

def test_an_empty_export_is_refused(self):   # P1
    with self.assertRaises(export.PackError) as e:
        export.rewrite(T, [])
    self.assertEqual(str(e.exception), "no seats or leads to export; nothing written")

def test_json_str_escapes_like_go(self):
    hostile = 'q " b \\ nl\n tab\t ls\u2028 ps\u2029 del\x7f c1\x85 bell\x07 bs\x08 ff\x0c café \U0001F600 <&>'
    self.assertEqual(export._json_str(hostile),
                     '"q \\" b \\\\ nl\\n tab\\t ls\\u2028 ps\\u2029 del\x7f c1\x85 bell\\u0007 bs\\b ff\\f café \U0001F600 <&>"')

def test_duplicate_keys_refused_at_every_depth(self):
    for label, text in {"top": T.replace('"version": "0.1.0",', '"version": "0.1.0",\n  "version": "0.1.0",'),
                        "deep": T.replace('"timeout": 1.5', '"timeout": 1.5, "timeout": 2')}.items():
        with self.subTest(label), self.assertRaises(export.PackError) as e:
            export.load_pack(text)
        self.assertIn("twice", str(e.exception))

def test_key_sets_are_esc_s(self):   # P4
    cases = {"Version": T.replace('"version": "0.1.0",', '"version": "0.1.0",\n  "Version": "9.9.9",'),
             "Schema": T.replace('"schema": 2', '"Schema": 2'),
             "Owner": T.replace('"owner": "bw"', '"Owner": "bw"'),
             "hand source": T.replace('"notes": "A synthetic hand entry."', '"notes": "x", "source": "y"', 1),
             "top unknown": T.replace('"schema": 2', '"schema": 2, "extra": 1'),
             "version in an entry": T.replace('"owner": "bw"', '"owner": "bw", "version": "1.0.0"')}
    for label, bad in cases.items():
        with self.subTest(label), self.assertRaises(export.PackError):
            export.rewrite(bad, [E1])
    free = T.replace('"command": "true"', '"command": "true", "AnyKey": 1, "anykey": 2')
    self.assertEqual(export.rewrite(free, [E1])[2], "0.2.0")   # keys inside mcp.servers are free

def test_bad_text_is_a_one_line_refusal(self):   # P3
    cases = {"surrogate in file": T.replace("A synthetic bw entry.", "\\ud800"),
             "deep": T.replace('"args": []', '"args": ' + "[" * 100000 + "]" * 100000),
             "long int": T.replace('"retries": 1e3', '"retries": ' + "9" * 5000),
             "nan": T.replace('"timeout": 1.5', '"timeout": NaN')}
    for label, bad in cases.items():
        with self.subTest(label), self.assertRaises(export.PackError) as e:
            export.rewrite(bad, [E1])
        self.assertNotIn("\n", str(e.exception))
    with self.assertRaises(export.PackError):
        export.rewrite(T, [dict(E1, notes="bad \ud800")])

def test_bad_version_refused(self):   # P6
    doc = json.loads(T)
    for label, v in {"not semver": "0.1", "a number": 1, "prerelease": "0.1.0-rc1",
                     "full-width": "１.２.３", "trailing newline": "0.1.0\n"}.items():
        with self.subTest(label), self.assertRaises(export.PackError):
            export.find_version(dict(doc, version=v))
    with self.assertRaises(export.PackError):
        export.find_version({k: v for k, v in doc.items() if k != "version"})

def test_owned_run_refusals(self):
    doc = json.loads(T)
    hand, owned, hand2 = doc["catalog"]
    for label, catalog in {"split": [owned, hand, dict(owned, name="B")], "not a list": {},
                           "item not object": [owned, "x"], "owned value not a string": [dict(owned, notes=1)]}.items():
        with self.subTest(label), self.assertRaises(export.PackError):
            d = dict(doc, catalog=catalog)
            export.owned_entries(d, export.find_owned(d))

def test_an_owned_entry_bw_drops_is_removed_and_named(self):
    new, _, _, old = export.rewrite(T, [E1])
    self.assertNotIn("Placeholder (synthetic)", new)
    self.assertIn('removed "Placeholder (synthetic)"', export.bullet("0.1.0", "0.2.0", old, [E1], "2026-11-28"))

def test_a_changed_owned_category_is_not_current(self):   # P5
    once, *_ = export.rewrite(T, [E1])
    edited = once.replace('"category": "model-seat",\n      "status": "preferred"', '"category": "lead",\n      "status": "preferred"')
    self.assertEqual(export.rewrite(edited, [E1])[2], "0.3.0")

def test_a_hand_entry_with_a_bw_name_is_refused(self):   # P5: two messages
    clash = dict(E1, name="Moderator seat (synthetic)")
    with self.assertRaises(export.PackError) as e:
        export.rewrite(T, [clash])
    self.assertIn('mark it "owner": "bw"', str(e.exception))
    other = T.replace('"notes": "A synthetic hand entry."', '"notes": "x", "owner": "other-tool"', 1)
    with self.assertRaises(export.PackError) as e:
        export.rewrite(other, [clash])
    self.assertIn("owned by 'other-tool'", str(e.exception))
    self.assertNotIn("mark it", str(e.exception))

def test_a_stale_bw_looking_entry_warns(self):   # P7
    doc = json.loads(T)
    doc["catalog"].append({"name": "Peer seat (reference roster, 2026-09, old-model via pi)",
                           "category": "model-seat", "status": "preferred", "notes": "x"})
    self.assertEqual(export.stale_names(doc), ["Peer seat (reference roster, 2026-09, old-model via pi)"])
    self.assertEqual(export.stale_names(json.loads(T)), [])

def test_astral_characters_are_raw_utf8_and_round_trip(self):
    e = dict(E1, notes="emoji \U0001F600 and café")
    new, *_ = export.rewrite(T, [e])
    self.assertIn("\U0001F600", new)
    self.assertEqual(json.loads(new)["catalog"][1]["notes"], e["notes"])
```

  Notes on these tests:
  - `T` is a module-level constant next to `FX`.
  - In `test_splice_keeps_every_other_byte`, the "four spaces" and "one line" cases change the version and item offsets, so the test compares slices from each text's own scan.
  - In the "deep" case, a nesting depth of 100000 raises `RecursionError` in `json.loads` on every supported Python.

- [ ] **Step 3: Add the seeded scan test.** Create `tests/test_fuzz_pack_scan.py` with a `fuzzing.FuzzCase` subclass, in the style of `tests/test_fuzz_store.py`. The generator builds a document: the fixture's top-level keys in a random order, `mcp.servers` filled with `fuzzing.json_like(rng, 4)`, and 0 to 5 catalog items with `fuzzing.junk_text` values. It dumps the document with a random `indent` (None, 0, 1, 2, 4, or `"\t"`), random `separators`, random `ensure_ascii`, and CRLF half the time. The check asserts the `test_scan_spans` properties: the version span parses to the version, and each item span parses to its item. When the catalog has an owned item, the check also asserts the splice property from `test_splice_keeps_every_other_byte`.

- [ ] **Step 4: Update `ExportRun` and `Cli`.** Ruling P9 names each existing test that breaks:
  - `ExportRun.pack()` (line 409): `"pack.json"`.
  - `test_export_writes_block_version_bullet_and_event` (411) and `test_event_failure_does_not_undo_the_write` (521): `json.loads(...)["version"] == "0.2.0"` in place of the YAML line.
  - `test_wrong_name_refused` (440): build the text with `json.loads(T)`, `name = "other-pack"`, `json.dumps(..., indent=2)`.
  - `test_dirty_file_refused` (444): make a valid JSON edit, `T.replace("A synthetic hand entry.", "Edited.", 1)`, with no commit.
  - `test_ignored_untracked_file_refused` (452): `.gitignore` holds `pack.json`.
  - `test_not_a_git_checkout_refused` (463): `shutil.copytree(FX_DIR, d)`.
  - `test_missing_file_refused` (469): expects `"pack.json"`.
  - `test_symlink_refused` (474): `real.json` with a `pack.json` link to it.
  - `test_bullet_write_failure_leaves_pack_unchanged` (481): the listing is `[".git", "pack.json", "rules"]`.
  - `test_changed_during_export_refused` (489) and `test_a_refusal_after_the_bullet_deletes_it` (495): write `pack.json`.
  - `test_a_stale_temp_file_never_blocks_an_export` (511): `.pack.json.<pid>.tmp`.
  - `Cli`: every `"pack.yaml"` becomes `"pack.json"`. `test_cli_refusal` (575) uses the same valid JSON edit as `test_dirty_file_refused`, and asserts `"uncommitted changes"` in stderr. `test_cli_reads_every_log` (596): parse the JSON, find the catalog entry whose name holds `model-a`, and assert its `status` is `"review-required"`. The `"2 panels"`, `"3 panels"`, and `"2026-10"` assertions stay.
  - Replace `test_a_bom_before_name_is_read_and_kept` (502), and add these:

```python
def test_a_bom_is_refused(self):
    self.refused(pack_repo(Path(self.tmp) / "bom", "\ufeff" + T), "byte order mark")

def test_an_old_pack_yaml_is_refused_and_names_esc_0_2_0(self):
    for label, keep_json in {"alone": False, "beside pack.json": True}.items():
        with self.subTest(label):
            repo = pack_repo(Path(self.tmp) / f"old-{keep_json}", add=False)
            if not keep_json:
                os.unlink(Path(repo, "pack.json"))
            Path(repo, "pack.yaml").write_text("name: model-seats\n")
            commit_all(repo)
            msg = self.refused(repo, "pack.yaml is the old esc manifest")
            self.assertIn("esc 0.2.0", msg)
            self.assertIn("Converting from YAML", msg)

def test_a_pack_yaml_symlink_is_refused_too(self):
    repo = pack_repo(Path(self.tmp) / "oldlink", add=False)
    os.symlink("pack.json", Path(repo, "pack.yaml"))
    commit_all(repo)
    self.refused(repo, "old esc manifest")

def test_export_then_export_is_byte_identical_on_disk(self):
    export.export(self.cfg, self.data, self.repo, self.state, today="2026-11-28")
    commit_all(self.repo)
    before = self.pack().read_bytes()
    self.assertFalse(export.export(self.cfg, self.data, self.repo, self.state, today="2026-11-28")["changed"])
    self.assertEqual(self.pack().read_bytes(), before)

def test_remove_all_then_restore(self):   # P1
    export.export(self.cfg, self.data, self.repo, self.state)
    commit_all(self.repo)
    before = self.pack().read_bytes()
    with mock.patch.object(export, "entries", return_value=[]):
        self.refused(self.repo, "no seats or leads to export")
    self.assertEqual(self.pack().read_bytes(), before)
    self.assertFalse(Path(self.state, "packs", "model-seats-0.3.0.md").exists())
    r = export.export(self.cfg, self.data, self.repo, self.state)   # the run is still there
    self.assertFalse(r["changed"])

def test_a_bad_file_is_refused_before_any_write(self):   # P3: disk state
    repo = pack_repo(Path(self.tmp) / "sur", T.replace("A synthetic bw entry.", "\\ud800"))
    before = Path(repo, "pack.json").read_bytes()
    self.refused(repo, "lone surrogate", dry_run=True)
    self.assertEqual(Path(repo, "pack.json").read_bytes(), before)
    self.assertFalse(Path(self.state, "packs").exists())
```

  Make `self.refused(repo, part, **kw)` return the message string. Add these to `Cli`:
  - `test_cli_bad_text_is_one_stderr_line`: a lone surrogate escape in a committed `pack.json`. Exit 1. Stderr is one line that starts with `bw: pack export:` and holds no `Traceback`. Stdout is empty (no diff printed).
  - `test_cli_warns_on_a_stale_entry`: append the P7 entry and commit. Stderr holds `bw: warning: catalog entry "Peer seat (reference roster, `.
  - `test_cli_success_says_check_with_esc`: after a write, stdout holds `run esc render --stdout`.

- [ ] **Step 5: Run the tests to see them fail.**
Run: `python3 -m unittest tests.test_pack_export tests.test_fuzz_pack_scan -v`
Expected: FAIL or ERROR with `AttributeError: module 'packs.export' has no attribute 'scan'` (and the like).

- [ ] **Step 6: Implement** the rules above in `packs/export.py` and `bin/bw`. Delete the removed names. Update the section comment at line 177 to `# ---- the pack manifest: owned entries, version bump, bullet ----`.

- [ ] **Step 7: Run the tests to see them pass.**
Run: `python3 -m unittest tests.test_pack_export tests.test_fuzz_pack_scan -v`
Expected: PASS.

- [ ] **Step 8: Run the whole suite on 3.9.**
Run: `uv run --python 3.9 --no-project python -m unittest discover -s tests`
Expected: `OK` (skips allowed).

- [ ] **Step 9: Commit.**
```bash
git add packs/export.py bin/bw tests/test_pack_export.py tests/test_fuzz_pack_scan.py tests/fixtures/packs/model-seats
git commit -m "feat: bw pack export edits the owner bw entries of pack.json and keeps every other byte"
```

### Task 2: A load test against esc itself, gated on BW_TEST_ESC

CI does not build esc (controller ruling). The test runs when a maintainer sets `BW_TEST_ESC`.

**Files:**
- Create: `tests/test_pack_export_esc.py`

**Interfaces:**
- Consumes: `export.export(...)` (Task 1), and `pack_repo`, `commit_all`, `panel`, `Base`, `FX`, `FX_DIR`, `T` from `tests/test_pack_export.py` (import them, `FX` included; do not copy them).
- Produces: nothing other tasks use.

**Rules (ruling P8):**
- Skip the class only when `BW_TEST_ESC` is unset or empty, with `"set BW_TEST_ESC to an esc 0.2.0+ binary to run"`.
- When it is set to a path that is missing or not executable, the test fails: `f"BW_TEST_ESC={path} is not an executable file"`.
- Before each test, render the unchanged fixture (`FX_DIR`). If esc exits non-zero, fail with `"BW_TEST_ESC does not load a pack.json; it needs esc 0.2.0 or later (a 0.1.x esc reads only pack.yaml)"` and esc's stderr. Do not parse `esc version`: an unstamped source build prints `0.1.0-dev` and still reads JSON.
- The governed repo is a temp directory with `git init -q` and `.escapement/config.json` = `{"schema": 2, "packs": [{"source": <absolute pack dir>, "trust": "unsigned"}]}`.
- Run `[BW_TEST_ESC, "render", "--stdout"]` with `cwd` = the governed repo, `ESC_CACHE_DIR` = a new temp directory for each run, and `timeout=60`.

- [ ] **Step 1: Write the test.**

```python
class EscLoadsTheExport(Base):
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
```

`self.render(pack_dir)` builds the governed repo and runs esc per the rules. `setUp` runs the gate and the known-good fixture check.

- [ ] **Step 2: Run it without the variable.**
Run: `python3 -m unittest tests.test_pack_export_esc -v`
Expected: `OK (skipped=2)`.

- [ ] **Step 3: Run it with a wrong path.**
Run: `BW_TEST_ESC=/nonexistent python3 -m unittest tests.test_pack_export_esc -v`
Expected: FAIL with `is not an executable file`.

- [ ] **Step 4: Build esc and run it with the binary.**
Run:
```bash
go -C <esc checkout on feat/supply-chain-checks or a 0.2.0 tag> build -o "$TMPDIR/esc" ./cmd/esc
BW_TEST_ESC="$TMPDIR/esc" python3 -m unittest tests.test_pack_export_esc -v
```
Expected: both tests PASS. If the first test fails, the defect is in Task 1's `render_run` or `_json_str`. Fix it there, not in this test.

- [ ] **Step 5: Commit.**
```bash
git add tests/test_pack_export_esc.py
git commit -m "test: esc loads an exported pack.json and refuses a case-variant owner"
```

### Task 3: Docs, the usage map, and the changelog

**Files:**
- Modify: `CLAUDE.md:59-63`, `docs/leads.md:26`, `README.md:407-408`, `README.md:668`, `README.md:672`, `README.md:686`, `README.md:709-714`, `docs/usage-map/infra.js:209`, `CHANGELOG.md` (the `[Unreleased]` section at line 14)
- Regenerate: `docs/usage-map/data.generated.js`
- Do not edit: `docs/superpowers/plans/2026-11-22-plan-9-pack-export.md`, `docs/handoffs/*`, the specs. They are dated records.

**Interfaces:**
- Consumes: the `bin/bw:38` usage line from Task 1 (the usage map reads it).
- Produces: nothing.

**Wording rules:**
- Replace "the marked catalog block and the `version:` line of esc's `model-seats` `pack.yaml`" with "the catalog entries marked `"owner": "bw"` and the `version` of esc's `model-seats` `pack.json`", in `CLAUDE.md`, `README.md:668`, `README.md:672`, and `infra.js:209` (adapt the grammar to each sentence).
- `README.md:686` (the mermaid node): `pack["model-seats pack.json<br/>bw's catalog entries"]`.
- `README.md:407-408`: `packs/` is "`bw pack export`, the export of the catalog entries marked `"owner": "bw"` in esc's `model-seats` pack."
- `README.md:709-714`: "regenerates its catalog block" becomes "regenerates its bw entries and keeps every other byte". "Commit `pack.yaml` and `CHANGELOG.md` together." becomes "Commit `pack.json` and `CHANGELOG.md` together." Add: "The pack needs esc 0.2.0 or later. `bw pack export` refuses a pack that still has `pack.yaml`. After an export, run `esc render --stdout` in a repo that uses the pack, to check that esc loads it."
- `docs/leads.md:26`: match the new `bin/bw:38` text. Update the dated preamble of `docs/leads.md` and the README if they carry one (spec section 5, last line).
- `CHANGELOG.md`, under `[Unreleased]`, a new `### Changed (pack export)` heading with one bullet. It says:
  - `bw pack export` now edits `pack.json`. It owns the catalog entries with `"owner": "bw"`; esc 0.2.0 keeps the field and never renders it.
  - It changes only the `version` value and its own entries, and keeps every other byte.
  - A first export appends bw's entries at the end of the catalog. An export with no seats or leads is refused, so the entries stay.
  - It refuses a pack directory with `pack.yaml`, a BOM, duplicate keys, keys esc does not know at the top level or in a catalog entry, a lone surrogate, owned entries that are not in one run, and a catalog entry that shares a bw entry's name. It warns about an unmarked entry that looks like an old bw entry.
  - Upgrade steps: convert the pack with esc's guide, delete `pack.yaml`, and add `"owner": "bw"` to each entry that sat between the old markers.
  - Release order: esc 0.2.0 ships first. bw does not check the esc version.

- [ ] **Step 1: Make the edits above.**

- [ ] **Step 2: Regenerate the usage map** (ruling P10: before the grep, so the generated file no longer names `pack.yaml`).
Run: `python3 docs/usage-map/generate.py`
Expected: `docs/usage-map/data.generated.js` changes. The `bw pack export` description changes, and so do the `packs/` module data, the line counts, and the test counts (`git diff --stat docs/usage-map/`).

- [ ] **Step 3: Check that no live file still names the old form.**
Run: `git grep -n -e "pack\.yaml" -e "bw:catalog" -- . ':!docs/superpowers' ':!docs/handoffs' ':!CHANGELOG.md' ':!tests'`
Expected: only `packs/export.py` (the `OLD_PACK_FILE` constant and the refusal message), the README sentence that names the refusal, and nothing in `docs/usage-map/`.

- [ ] **Step 4: Run the privacy check and the suite.**
Run: `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`
Expected: the privacy check exits 0; the suite prints `OK`.

- [ ] **Step 5: Commit.**
```bash
git add CLAUDE.md README.md docs/leads.md docs/usage-map CHANGELOG.md
git commit -m "docs: bw pack export edits pack.json entries marked owner bw, and needs esc 0.2.0"
```

- [ ] **Step 6: Check that the usage map is repeatable at one HEAD** (ruling P10).
Run: `python3 docs/usage-map/generate.py && python3 docs/usage-map/generate.py && git diff --stat docs/usage-map/`
Expected: the two runs give the same file. If the file holds the HEAD commit, the diff shows only that line, because HEAD moved with the commit. In that case, amend the docs commit with the regenerated file once, then run the check again at the new HEAD. Expected: no diff.

## Verification (before review)

- `python3 -m unittest discover -s tests` prints `OK`.
- `uv run --python 3.9 --no-project python -m unittest discover -s tests` prints `OK`.
- `BW_TEST_ESC=<esc 0.2.0+ binary> python3 -m unittest tests.test_pack_export_esc -v` passes both tests.
- `python3 tests/privacy_check.py` exits 0.
- A manual dry run on a copy of esc's `examples/packs/model-seats` in a temp git repo: `bw pack export --to <copy> --dry-run` prints a diff with an appended run at the end of the catalog and a changed `version` line, and nothing else. It also prints stale-entry warnings for that pack's hand entries with `(reference roster, ` names.

## Risks

- **bw checks only the objects it reads and writes.** A bad key deeper in the file (for example in `constraints`) passes bw and fails in esc. That is why bw prints the `esc render --stdout` line after a write (ruling P4).
- **The scan is new parsing code.** `json.loads` runs first, the scan checks that it found the same top-level keys, and the seeded test compares every span with `json.loads`. A scan defect fails closed with the "internal error" refusal.
- **The stale-entry warning can be noisy.** esc's example pack has hand entries with `(reference roster, ` names. A user who copies it sees a warning until each entry is marked or deleted. It is a warning, so the export still runs.

## Panel rulings and where each lands

| Ruling | Where |
|---|---|
| P1 empty export refused; first export appends | `rewrite` steps 1 and 6; `test_an_empty_export_is_refused`, `test_first_export_appends_the_run`, `test_remove_all_then_restore` |
| P2 splice, keep every other byte | Decision 2; `scan`, `render_run`, `rewrite` step 6; `test_splice_keeps_every_other_byte`, `test_scan_*`, `tests/test_fuzz_pack_scan.py` |
| P3 surrogates, recursion, huge integers | `load_pack`, `rewrite` steps 2 and 7; `test_bad_text_is_a_one_line_refusal`, `test_a_bad_file_is_refused_before_any_write`, `test_cli_bad_text_is_one_stderr_line` |
| P4 full key sets; esc check line | `TOP_KEYS`, `ENTRY_KEYS`, `bin/bw` next line; `test_key_sets_are_esc_s`, `test_cli_success_says_check_with_esc` |
| P5 category compared; other-owner message | `bump_kind`, `rewrite` step 4; `test_a_changed_owned_category_is_not_current`, `test_a_hand_entry_with_a_bw_name_is_refused` |
| P6 ASCII version digits | `find_version`; `test_bad_version_refused` |
| P7 stale-entry warning | `stale_names`, `export`, `cmd_pack`; `test_a_stale_bw_looking_entry_warns`, `test_cli_warns_on_a_stale_entry` |
| P8 test gate; Go 1.27.4; `ESC_MIN_VERSION` is text | Task 2 rules; Decisions 4 and 6 |
| P9 one green commit; named tests; line refs; prefixes; `FX` import | Task 1 (merged), Task 1 Step 4, Task 2 Interfaces, every commit step |
| P10 usage map order and repeatability | Task 3 Steps 2, 3, and 6 |

## Open questions

None. The controller ruled on the three earlier ones: CI does not build esc, phase 3 stacks on `feat/ci-randomized-tests`, and `ESC_MIN_VERSION` stays `0.2.0` as one constant.
