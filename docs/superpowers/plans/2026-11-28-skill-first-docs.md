# Balancewheel phase 4: skill-first docs. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each how-to section of the README and `docs/start/` first tells the reader what to say to their agent and names the skill. The current manual steps move into a collapsed "Do it by hand" block. The two README paste-in prompts go away. Two small code fixes from the plan panel land first.

**Architecture:** Docs, one small lint in `tests/test_skills.py`, and two small fixes (`setup/backup.sh` dedup, one-line names in `packs/export.py` errors). The old prompt text moves into a test fixture, so the step map test keeps its ground truth after the README loses the prompts. The lint checks four things. Each "Do it by hand" block has an "Ask your agent:" paragraph before it. Each skill that such a paragraph names exists. The README keeps the anchors that other text links to. A blank line follows each `<summary>`.

**Tech Stack:** Markdown, hand-written HTML (`docs/start/index.html`), bash (`setup/backup.sh`, macOS bash 3.2 compatible), Python 3.9+ standard library `unittest`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-11-27-skill-first-setup-design.md`, section "5. Docs", "Order of work" step 4, and every "Review changes" list. Also read `docs/superpowers/plans/2026-11-27-skills.md` Tasks 7 to 9 and its "Notes" table, `README.md`, `docs/start/index.html`, `skills/README.md`, and the four `skills/*/SKILL.md` files.

**Branch:** `feat/ci-randomized-tests` (phases 1 to 3 are on it; HEAD b98fa51 when this plan was written). Work in this worktree.

**Merge note (ruling P10).** This README text ships only after esc 0.2.0 is released. `bw-new-project` step 0 stops on any esc below 0.2.0, so the new-project ask line leads every reader to a stop until then. The spec's release order already says esc 0.2.0 ships first. Task 6 puts the same note in the CHANGELOG.

## What phase 2 already did, and what is left

Phase 2 Task 9 added one pointer line to three README sections: "Agents: follow skills/bw-setup/SKILL.md from the clone. The prompt below is the older path." (Getting started), the `bw-new-project` line (Starting a new project), and the `bw-maintain` plus `bw-configure` line (Maintaining it). Phase 2 Task 7 added the `## Maintainer skills` list to `AGENTS.md`. Phase 2 Task 8 added the Codex seat gap to `docs/roadmap.md`. The CHANGELOG `[Unreleased]` entry says "phase 4 removes the prompt".

Left for this phase:

- The README "For agents" section. It does not exist yet.
- "Ask your agent:" lines and "Do it by hand" blocks in Quick start, Getting started, Starting a new project, and Maintaining it. The three phase 2 pointer lines go; the new ask lines replace them.
- The removal of both paste-in prompts, and of the paragraph after the new-project prompt about a future `setup/new-project.sh`.
- `docs/start/`: the agent sentence first, the manual steps in an expandable panel.
- `docs/roadmap.md`: the deferred tag signing. It is not there yet. Criterion 4 still says "from README alone".
- `CHANGELOG.md`: the preamble still calls the setup prompt part of the contract. Record that the skills replace it.
- `CLAUDE.md` lines 72 to 74, 103 to 106, and 160 still describe the paste-in prompt and the "README alone" gate. `skills/README.md` still says the prompts are in the README.
- The VOLTA_HOME note (pi under a changed HOME). It is only in the phase 2 plan's Notes today.
- `docs/usage-map/infra.js`: the `toesc` journey still says "Re-sign the pack with esc" (ruling P3).
- `AGENTS.md` needs no change. Its "Maintainer skills" list is complete.

## Global Constraints

- Doc prose follows ASD-STE100 style: one instruction or one fact per sentence, 20 words or fewer for an instruction, 25 for a description, active voice, one term per concept. Use no em dash (U+2014) and no en dash (U+2013) in new or changed prose. Leave out AI-writing tells (no "seamless", "robust", "leverage", no triads for rhythm, no closing summaries). Verbatim command output keeps its own characters, for example `quota unknown — quota: none`.
- Every command and every output in a doc comes from a real run in a temporary HOME. Never run a command against the real home directory. Run `setup/backup.sh` and `setup/restore.sh` only with `--dry-run` or `--list` against a doc recapture. Nest the temporary HOME at least two levels deep. Write home paths in a doc as `~/...` only.
- **Every recapture shell call runs under one prefix (ruling P1):** `env -u BW_STATE_DIR -u BALANCEWHEEL_BACKUP_ROOT -u BALANCEWHEEL_LOCAL_PATHS BALANCEWHEEL_CONFIG="$H/.config/balancewheel/config.json" HOME="$H" ...`. Reason: `BALANCEWHEEL_CONFIG` and `BW_STATE_DIR` win over `HOME` (`metrics/config.py:86`, `lead/paths.py:16`, `lead/setuplinks.py:31`), and `lead/start.py:46` passes both into every lead shell. Without the prefix, a recapture can write the real `links.json` and copy the real roster into a public doc.
- **Every captured output is checked before it goes into a doc (ruling P1):** run `python3 tests/privacy_check.py --files <capture files>`, and grep the captures for the real home path. Both must find nothing.
- Never put one person's paths, names, accounts, or setup in a tracked file. `python3 tests/privacy_check.py` must exit 0 before each commit.
- esc 0.1.x has no users. Write no text about esc 0.1.x, `config.yaml`, or an upgrade from it. Where a step needs esc, write "esc 0.2.0 or later".
- Keep each heading that another file or the README itself links to. Its GitHub slug must not change. Task 4 lists them, and its anchor test enforces them.
- Update the dated preamble of each changed doc that has one: `docs/start/index.html` (the HTML comment), `docs/usage-map/infra.js` (the comment header), `docs/reference-implementation.md`. Add no new preamble to a doc that has none (README, CHANGELOG, CLAUDE.md, `skills/README.md`, `docs/roadmap.md`; the roadmap dates each entry inline instead). The README gets no dated preamble (controller ruling on Q2).
- The manual steps keep their current commands and outputs. Change an output only when a real run in Task 4 Step 1 prints something different. The one prose change in a manual step is Quick start step 4, where tokens are kept (ruling P8).
- **A changed output goes into the README and `docs/start/index.html` in the same commit (ruling P6).** Task 4 makes both edits. Never split them across tasks.
- Commit summaries: lowercase, with a `docs:`, `test:`, or `fix:` prefix. No AI co-author trailer. Never `--no-verify`.
- Skill files do not change in this phase. If a doc change seems to need a skill change, stop and ask.

## Decisions this plan makes

1. **The old prompts become a test fixture.** `tests/fixtures/old-readme-prompts.md` holds README lines 492 to 554 and 564 to 625 at b98fa51, byte for byte: each prompt's intro and its `<details>` block (ruling P11). `test_step_map` reads that fixture, not the README. Reason: the step map's job is to prove that each old step has a skill line. That proof needs the old text after the README loses it. A copy in `skills/README.md` was rejected, because an agent that reads the skills could follow an old prompt.
2. **Getting started becomes the skills hub.** It holds the ask line for `bw-setup` and a table of what to say for each of the four skills. Its "Do it by hand" block shows how to check the skill links (`bw setup skills`, `bw setup skills --check`).
3. **Starting a new project shows no esc commands by hand** (controller ruling on Q1). The by-hand block says that `skills/bw-new-project/SKILL.md` is the manual checklist, step by step. Reason: esc 0.2.0 is not released yet, so no esc output can come from a released esc, and a copy of 177 lines of skill would drift.
4. **The lint is worth adding.** It costs about 80 lines with its mutation test. It stops four real regressions: a new manual section with no skill line, a skill rename that leaves a doc naming a skill that does not exist, a heading edit that breaks a linked anchor, and a `<summary>` line with no blank line after it, which makes GitHub show the block's Markdown as raw text.
5. **The usage map is regenerated once, in Task 6.** No command, module, or `setup/paths.txt` changes. But the new tests change the test count, and `infra.js` changes two journeys.
6. **The code fixes come first (Tasks 2 and 3).** They are independent of the docs, and the CHANGELOG entries they add are read by Task 6.

## Review Focus

1. A recapture run inherits `BALANCEWHEEL_CONFIG` or `BW_STATE_DIR` from a bw lead shell. Expect the run to read and write only the temporary HOME, and the captures to hold no real path. Check: Task 4 Step 1 prefix and capture checks (ruling P1).
2. A link to `#quick-start`, `#for-agents`, `#getting-started`, `#starting-a-new-project`, `#maintaining-it`, `#working-with-openescapement`, or `#what-a-panel-looks-like` after the edit. Expect each to land on its section. A `# ` comment line inside a fenced code block is not a heading. Test: Task 4 `test_readme_keeps_linked_anchors` (ruling P5).
3. A `<details>` block with attributes, a `<section>` with leading spaces, or a `<summary>` line anywhere in a section with no blank line after it. Expect the lint to split and check each one. Tests: Task 4 `test_skill_first_checker_catches_mutations`, Task 5 `test_start_page_is_skill_first` (ruling P5).
4. `setup/paths.txt` lists `~/foo` and `paths.local.txt` lists the same file as an absolute path under HOME, or `/foo` and `~/foo` are both listed. Expect one copy for the first case, and exit 2 before any write for the second. Tests: Task 2 (ruling P2).
5. `bw-setup` step 8 tells the agent to read "the two login steps from the README Quick start step 4". Expect the by-hand block to keep step 4 with its number, its two login bullets, and the same token advice as the skill (keychain or a mode-600 file). Test: Task 4 `test_quick_start_step_4_stays` (ruling P8).

## File structure

| File | Change | Task |
|---|---|---|
| `tests/fixtures/old-readme-prompts.md` | create: the two old prompts with their intros, verbatim | 1 |
| `setup/backup.sh`, `tests/test_setup_scripts.py` | dedup on the backup path; refuse a shared backup path | 2 |
| `packs/export.py`, `tests/test_pack_export.py` | `!r` on two names in errors | 3 |
| `tests/test_skills.py` | the step map reads the fixture; the skill-first lint; the anchor and step 4 tests | 1, 4, 5 |
| `README.md` | For agents; ask lines; Do it by hand blocks; prompts removed; step 4 token advice; Status gate text | 4 |
| `docs/start/index.html` | changed outputs and step 4 token advice (Task 4); ask line first and a details panel (Task 5) | 4, 5 |
| `docs/reference-implementation.md` | VOLTA_HOME note in the pi section; preamble | 6 |
| `docs/roadmap.md` | deferred tag signing entry; criterion 4 text | 6 |
| `CHANGELOG.md` | preamble contract sentence; `[Unreleased]` entries | 2, 3, 6 |
| `CLAUDE.md` | the README bullet, the CHANGELOG bullet, the gate text | 6 |
| `skills/README.md` | the step map paragraph names the fixture | 6 |
| `docs/usage-map/infra.js`, `docs/usage-map/data.generated.js` | install journey first step; `toesc` step 4; regenerate | 6 |

---

### Task 1: keep the old prompts as a fixture, and point the step map test at it

**Files:**
- Create: `tests/fixtures/old-readme-prompts.md`
- Modify: `tests/test_skills.py` (around lines 1068 to 1176 and 1745 to 1822)

**Interfaces:**
- Produces: `OLD_PROMPTS = os.path.join(ROOT, "tests", "fixtures", "old-readme-prompts.md")`. `step_map_problems(map_text, readme, skill_texts)` keeps its signature. Its `readme` argument now gets the fixture text.

- [ ] **Step 1: Make the fixture.** Copy README lines 492 to 554 (the Getting started intro from "The [Quick start]..." and the `<details>` block with summary `Paste-in prompt: set up a balancewheel panel on this machine`) and lines 564 to 625 (the new-project intro from "The setup above is once per machine..." and the block with summary `Paste-in prompt: start a new project with balancewheel and OpenEscapement`) into the fixture, byte for byte (ruling P11). Put one first line above them: `The two README paste-in prompts and their intros as of 2026-11-27. The skills replaced them; tests/test_skills.py (test_step_map) reads this file.` Check: `prompt_blocks(read(OLD_PROMPTS))` has keys `S` and `N`.
- [ ] **Step 2: Point the tests at it.** Add `OLD_PROMPTS`. In `_step_map_inputs`, return `read(OLD_PROMPTS)` in place of `read(README)`. Rename `test_step_map_reads_both_prompts` to `test_old_prompts_fixture_holds_both_prompts` and drop its `if blocks:` guard, so it always asserts both keys and the last step numbers (10 and 8). `test_step_map_checker_catches_mutations` needs no other change: its `readme` now is the fixture text. Change the comment above `STEP_MAP` to say the old prompts live in the fixture.
- [ ] **Step 3: Run.** `python3 -m unittest tests.test_skills -v`. Expected: OK.
- [ ] **Step 4: Privacy and commit.** `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`, then `git commit -m "test: keep the old readme prompts as a fixture for the step map"`.

---

### Task 2: `setup/backup.sh` dedups on the backup path (ruling P2)

Today the copy pass dedups on `$CANON` (`setup/backup.sh:149-152`). `~/foo` and `<HOME>/foo` have different `$CANON` values but one `$rel`, so a directory is copied twice and the second `cp -Rp` nests it (`foo/foo`). `/foo` and `~/foo` are different files with one `$rel`, so the second copy lands on the first.

**Files:**
- Modify: `setup/backup.sh` (the check pass at lines 127 to 139, the copy pass at lines 141 to 163)
- Test: `tests/test_setup_scripts.py` (class `SetupScriptsTest`)
- Modify: `CHANGELOG.md` (`[Unreleased]`, "Fixed (setup scripts and loaders)")

**Interfaces:**
- Produces: a new refusal line on stderr, exit 2, before any write: `backup.sh: refusing <line>: it and <earlier line> map to the same backup path <rel>`.

Both tests use a HOME two levels below the temp dir, as `test_listed_paths_are_normalized_before_any_check` does: `deep = self.tmp / "a" / "b" / "home"`, `env = dict(self.env, HOME=str(deep), BALANCEWHEEL_BACKUP_ROOT=str(deep / "bk"), BALANCEWHEEL_LOCAL_PATHS=str(self.tmp / "no-local-list"))`. Call `bash setup/backup.sh` with `subprocess.run`, as that test does.

- [ ] **Step 1: Write the failing tests.**
  - `test_two_spellings_of_one_path_are_copied_once`: make `deep/foo/f`. List `~/foo` and `str(deep) + "/foo"`. Run with `--dry-run --paths <list>` first: exit 0, and exactly one stderr line starts with `would copy` and ends with `/foo`. Only after that assertion, run without `--dry-run`: `dest/foo/f` exists, `dest/foo/foo` does not, and the manifest holds one `present` line for `foo`.
  - `test_two_paths_that_share_a_backup_path_are_refused`: list `/bw-collide-foo` and `~/bw-collide-foo` (neither need exist). With `--dry-run`: exit 2, stderr holds `refusing ~/bw-collide-foo: it and /bw-collide-foo map to the same backup path bw-collide-foo`, and `deep / "bk"` does not exist. Repeat with the order swapped, and the message names the swapped pair.
- [ ] **Step 2: Run them and see them fail.** `python3 -m unittest tests.test_setup_scripts -v`. Expected: both fail on their `--dry-run` assertions: two `would copy` lines; exit 0 in place of exit 2. The red step runs only `--dry-run`, because each test's real run comes after a dry-run assertion that fails first.
- [ ] **Step 3: Implement.** In the check pass, record each `$rel` with its expanded path and its listed line, in a newline-delimited string (macOS bash 3.2 has no associative arrays). A second line with the same `$rel` and the same expanded path is fine. A second line with the same `$rel` and a different expanded path prints the refusal and exits 2. In the copy pass, key `seen` on `$rel` in place of `$CANON`. Keep the comment on line 150 true: it now says that the key is the backup path.
- [ ] **Step 4: Run.** `python3 -m unittest tests.test_setup_scripts -v`. Expected: OK, with every older test still passing.
- [ ] **Step 5: CHANGELOG.** One bullet under "Fixed (setup scripts and loaders)": `setup/backup.sh` copies a path once when two list lines name it (for example `~/foo` and the same path written in full), and refuses two different paths that map to one backup path (exit 2, before any write).
- [ ] **Step 6: Commit.** `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`, then `git commit -m "fix: backup.sh copies a path once and refuses two paths with one backup path"`.

---

### Task 3: pack names in two export errors stay on one line (ruling P4)

**Files:**
- Modify: `packs/export.py:175` and `packs/export.py:662`
- Test: `tests/test_pack_export.py`
- Modify: `CHANGELOG.md` (`[Unreleased]`, "Changed (pack export)")

- [ ] **Step 1: Write the failing tests.**
  - `test_wrong_name_message_stays_one_line`: the shape of `test_wrong_name_refused`, with `doc["name"] = "other\nforged line"`. The `PackError` text has one line and holds `repr("other\nforged line")`.
  - `test_collision_message_stays_one_line`: the shape of `test_collision_that_remains_is_refused`, with both colliding seats on model `"model-a\nforged line"`. The `PackError` text has one line and holds the colliding name in `repr` form. If `make_config` or the config loader refuses the newline before `entries()` runs, call `entries()` on a config dict built by hand, as the other `Base` tests do.
- [ ] **Step 2: Run them and see them fail.** `python3 -m unittest tests.test_pack_export -v`. Expected: both fail on the line count.
- [ ] **Step 3: Implement.** Line 662: `f"{path}: name is {name!r}, not {PACK_NAME}"`. Line 175: `f"two catalog entries would be named {e['name']!r}; {hint}"`. Update the existing tests that assert the old text, for example `"not model-seats"` still matches.
- [ ] **Step 4: Run.** `python3 -m unittest tests.test_pack_export -v`. Expected: OK.
- [ ] **Step 5: CHANGELOG and commit.** One bullet: the wrong-name and name-collision errors of `bw pack export` quote the name, so a name with a line break stays on one line. Then `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`, and `git commit -m "fix: pack export quotes the name in two more errors"`.

---

### Task 4: the README leads with the skill

**Files:**
- Modify: `README.md`, `tests/test_skills.py`
- Modify: `docs/start/index.html`, only the `qs` array: each output that Step 1 found changed, and the step 4 token sentence (rulings P6 and P8)

**Interfaces:**
- Consumes: `USER_SKILLS`, `prompt_blocks`, `README` from `tests/test_skills.py`.
- Produces: `skill_first_problems(text: str, skills: tuple) -> list` (Task 5 uses it on the HTML page); `heading_slugs(text: str) -> set`; constants `ASK = "Ask your agent:"`, `BY_HAND = "<summary>Do it by hand</summary>"`, `LINKED_ANCHORS = ("quick-start", "for-agents", "getting-started", "starting-a-new-project", "maintaining-it", "working-with-openescapement", "what-a-panel-looks-like")`.

`skill_first_problems` rules (ruling P5):
- Sections start at each line that matches `^## ` or `^### `, and at each line that matches `^\s*<section`.
- In each section, the "before" text ends at the first line that matches `^\s*<details` (any attributes). Split the before text into paragraphs at blank lines. Strip HTML tags from each paragraph.
- Problems, as strings that start with the section's first line:
  - the section holds `BY_HAND` and no before paragraph contains `ASK`: `"...: a Do it by hand block with no Ask your agent: line before it"`;
  - an ask paragraph names no `bw-<name>` token (regex `\bbw-[a-z0-9]+(?:-[a-z0-9]+)*\b`): `"...: an Ask your agent: line that names no skill"`;
  - an ask paragraph names a token that is not in `skills`: `"...: Ask your agent: names 'bw-x', which is not a user skill"`;
  - anywhere in the whole section, a line that holds `<summary>` is not followed by an empty line: `"...: no blank line after <summary>"`.

`heading_slugs` skips every line inside a fenced code block (between two lines that start with three backticks). The slug is the GitHub one: lowercase, drop each character that is not a word character, a space, or a hyphen, then each space becomes a hyphen.

- [ ] **Step 1: Recapture the manual outputs.** Each shell call starts a new shell. Make the temporary HOME in the first call and print it:

```sh
base=$(mktemp -d); H="$base/a/home"; mkdir -p "$H/code/my-project" "$base/cap"; echo "$H"
```

In each later call, set `H=<the printed path>` and `base` to its parent of `a/home`. Then run the calls below, one per command. Prefix each one with `P="env -u BW_STATE_DIR -u BALANCEWHEEL_BACKUP_ROOT -u BALANCEWHEEL_LOCAL_PATHS BALANCEWHEEL_CONFIG=$H/.config/balancewheel/config.json HOME=$H"` as `$P`, or write the prefix out in full (ruling P1). Save each output to `"$base/cap/<name>.txt"`.

```sh
git -C "$H/code/my-project" init -q
git clone --branch feat/ci-randomized-tests "$PWD" "$H/.local/share/balancewheel"
git -C "$H/.local/share/balancewheel" rev-parse --abbrev-ref HEAD    # must print feat/ci-randomized-tests
cd "$H/.local/share/balancewheel" && $P bin/bw setup commands
$P PATH="$H/.local/bin:$PATH" bw --help
mkdir -p "$H/.config/balancewheel" && cp balancewheel.example.json "$H/.config/balancewheel/config.json"
$P python3 metrics/log.py config | head -7
$P PATH="$H/.local/bin:$PATH" bw status
$P PATH="$H/.local/bin:$PATH" bw seat list
$P PATH="$H/.local/bin:$PATH" bw start --dry-run "$H/code/my-project"
$P PATH="$H/.local/bin:$PATH" bw inbox
$P PATH="$H/.local/bin:$PATH" bw improve
$P PATH="$H/.local/bin:$PATH" bw setup skills
$P PATH="$H/.local/bin:$PATH" bw setup skills --check
$P setup/backup.sh --dry-run
```

The clone names the branch (ruling P7), because `bw setup commands` exists only on this branch. Stop if the branch check prints anything else. Do not run `bw seat verify`, `bw start` without `--dry-run`, or a backup or restore without `--dry-run`. They spend quota, update real CLIs, or write. Keep their current README output.

Mask each capture before you compare it (ruling P7). Replace both forms of the temporary HOME with `~`: the `$H` form and its `realpath` form (on macOS, `realpath` adds a `/private` prefix to the temp dir). Then check the masked captures (ruling P1): `python3 tests/privacy_check.py --files "$base"/cap/*.txt` exits 0, and `grep -rn -F "$HOME" "$base/cap"`, run in a shell with the real HOME, prints nothing. Fix the mask on any hit. The `.command` file name in the `bw start` line hashes the project path, so ignore a different hash. Compare each output with the README Quick start and the `qs` array in `docs/start/index.html`. Note each line that differs. Change only those lines in Step 4, in both files.

- [ ] **Step 2: Write the failing tests.** Add to `SkillLint`:
  - `test_skill_first_docs`: `skill_first_problems(read(README), USER_SKILLS) == []`; and each name in `USER_SKILLS` appears in at least one README ask paragraph.
  - `test_skill_first_checker_catches_mutations`: on the edited README text, each mutation reports its problem: the Quick start ask paragraph deleted; `bw-setup` renamed `bw-stup` in an ask paragraph; an ask paragraph moved below its `<details>`; the blank line after a `<summary>Do it by hand</summary>` removed; the same with `<details>` written `<details class="x">`; the blank line after a `<summary>` that sits below other text in its section removed. An ask paragraph that names `bw-statusline` reports "not a user skill".
  - `test_readme_holds_no_old_prompt`: `prompt_blocks(read(README)) == {}`, and `"paste-in"` is not in `read(README).lower()` (ruling P15).
  - `test_readme_keeps_linked_anchors`: every name in `LINKED_ANCHORS` is in `heading_slugs(readme)`, and so is every `#name` in a README `](#name)` link or `href="#name"`. Mutation: a fenced block that holds `# Quick start` adds no `quick-start` slug when the heading is gone.
  - `test_quick_start_step_4_stays`: take the README text after `## Quick start` up to the next line that matches `^## ` (not `### `, ruling P5). It holds `**4. Prove that each seat is read-only.**`, `claude setup-token`, `OPENROUTER_API_KEY`, `OS keychain`, and `mode 600`, and it does not hold `Put these in your shell profile` (ruling P8). Reason: `bw-setup` step 8 points the agent at that step, and the step must match the skill's token advice.
- [ ] **Step 3: Run them and see them fail.** `python3 -m unittest tests.test_skills -v`. Expected: the README tests fail (no ask lines, the prompts present, no `for-agents` slug, the shell profile text). The mutation test passes only after Step 4.
- [ ] **Step 4: Edit the README, and the `qs` outputs.** Keep every heading text as it is, and add `## For agents`.
  - **For agents**, after the preview image line and before `## The idea in one picture`. Short sentences: an agent that sets up or runs balancewheel follows a skill. The skills are in `skills/`, and `skills/README.md` lists them. Read `skills/bw-setup/SKILL.md` first; its step 1 makes the clone. After that, read every skill from the clone at `~/.local/share/balancewheel`, never from the GitHub page. A skill stops for the human at each decision that is not the agent's. Add `<a href="#for-agents">For agents</a>` to the link row under the pitch.
  - **Quick start.** Keep the first paragraph (time, needs, macOS). Then the ask paragraph, exactly: `**Ask your agent:** "Set up balancewheel from github.com/tensorgroup/balancewheel." Your agent follows the `bw-setup` skill. It backs up your files first, shows you a merge plan, and waits for your yes before it writes. It reports done only when each seat passed an attack test.` Then `<details>`, `<summary>Do it by hand</summary>`, a blank line, steps 1 to 8 (unchanged apart from Step 1 output changes and step 4 below), and `</details>` after a blank line. Change the "Stuck?" line inside the block to: `**Stuck?** Each step has a full reference in [docs/leads.md](docs/leads.md).` The old "Stuck?" line named "the paste-in prompts in Getting started"; the new line replaces it.
  - **Quick start step 4 tokens (ruling P8).** Replace the sentence "Put these in your shell profile, not only in this terminal: the lead that `bw start` opens runs in a new terminal." with: `Keep each token in the OS keychain, or in a file with mode 600 that your shell profile reads. Do not write a token into the shell profile itself, because many programs read that file. The lead that `bw start` opens runs in a new terminal, so it reads the token from there.` Keep the two login bullets and the "Details" link. In the same commit, change the `qs` step "Prove the seats are read-only" in `docs/start/index.html`: replace "Put them in your shell profile." with "Keep each token in the OS keychain or in a mode-600 file that your shell profile reads."
  - **Getting started.** Delete the phase 2 pointer line, the paragraph that calls this "the other path", the setup prompt block, and its intro (the fixture keeps them). Keep the paragraph "Nothing in this repo assumes a particular vendor...". New content: the ask paragraph `**Ask your agent:** "Set up balancewheel from github.com/tensorgroup/balancewheel." Your agent follows the `bw-setup` skill. You need a primary coding agent, at least one other vendor's CLI agent that you are logged in to, and a repo to review. The table gives the sentence for each other skill.` Leave a blank line, then a table `| Say to your agent | Skill | What it does |` with one row per user skill. Sentences: bw-setup as above; bw-new-project `"Set up this directory as a new project with balancewheel and OpenEscapement."`; bw-configure `"Add a seat to balancewheel."` (or change a model, a plan, a lead, a profile); bw-maintain `"I upgraded <CLI>. Verify the balancewheel seats again."`. Then a `Do it by hand` block: `bw setup skills` links each skill into `~/.claude/skills` and `~/.agents/skills`, with its Step 1 output (shortened to three lines and `…`); `bw setup skills --check` prints one `ok` line per link and a `source` line, and exits 0 (ruling P15). One sentence links to the reference guide's pi section for a check of which skills a runtime loads (Task 6 writes it).
  - **Starting a new project.** Delete the pointer line, the prompt intro, the prompt block, and the `setup/new-project.sh` paragraph. Keep the first two sentences of the intro ("The setup above is once per machine. Each new repo then needs three things..."). New ask paragraph: `**Ask your agent:** "Set up this directory as a new project with balancewheel and OpenEscapement." Run it from the root of the new project. Your agent follows the `bw-new-project` skill. It needs esc 0.2.0 or later.` Then a `Do it by hand` block: `skills/bw-new-project/SKILL.md` in the clone is the manual checklist. Do each step in order. Each step names its command and what a pass looks like. Do not skip step 2 (the merge plan) or step 5 (the seat attack in the new directory).
  - **Maintaining it.** Delete the pointer line. The ask paragraph has two sentences that name skills (ruling P15). The first: `**Ask your agent:** "I upgraded <CLI>. Verify the balancewheel seats again." Your agent follows the `bw-maintain` skill.` The second: `To change a seat, a plan, a lead, or a model, say "Change the model of the <seat> seat." Your agent follows the `bw-configure` skill.` One more sentence: the `bw-maintain` skill also acts on the watches, updates balancewheel, and restores a backup; an update and a restore each wait for your yes. Then a `Do it by hand` block with the six current bullets, unchanged.
  - **Status (ruling P9).** Change "built the setup from this README alone" to "built the setup from this README and the skills alone".
- [ ] **Step 5: Run.** `python3 -m unittest tests.test_skills -v`. Expected: OK.
- [ ] **Step 6: Check the prose and the render.** No new dash: `git diff -U0 b98fa51 -- README.md docs/start/index.html | grep '^+' | grep -v '^+++' | grep -n '[—–]'` prints nothing, or only lines copied from Step 1 output (ruling P13). No old text: `grep -n -i 'paste-in\|older path' README.md` prints nothing. Render check: when `gh auth status` exits 0, run `gh api markdown -f mode=gfm -f text="$(cat README.md)" > "$base/readme.html"` and check that each `Do it by hand` block holds rendered `<pre>` blocks, not raw backticks. When `gh` is not authenticated, skip this check and say so (ruling P15).
- [ ] **Step 7: Privacy and commit.** `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`, then `git add README.md docs/start/index.html tests/test_skills.py` and `git commit -m "docs: the readme leads with the skill and keeps the manual steps in a do it by hand block"`. The `qs` changes go in this commit (ruling P6).

---

### Task 5: `docs/start/` leads with the agent sentence

**Files:**
- Modify: `docs/start/index.html` (the comment at lines 8 to 10, the CSS near lines 151 to 162, the Quick start section at lines 306 to 314), `tests/test_skills.py`

**Interfaces:**
- Consumes: `skill_first_problems` from Task 4.

- [ ] **Step 1: Write the failing test.** `test_start_page_is_skill_first`: `skill_first_problems(read(START_PAGE), USER_SKILLS) == []`, where `START_PAGE = os.path.join(ROOT, "docs", "start", "index.html")`; the page holds `Ask your agent:` before `<summary>Do it by hand</summary>`; and the `<section id="quickstart"` block holds `id="qslist"` and `id="qspane"` inside its `<details`. Mutation: with the ask paragraph moved below `<details class="byhand">`, `skill_first_problems` reports the missing ask line (ruling P5: the indented `<section` and the `<details` with a class both split). Run it; expected: FAIL (no ask line).
- [ ] **Step 2: Edit the Quick start section.** Keep `id="quickstart"`, the kicker, and the `h2 id="t-qs"` with its text "Quick start, with what you should see" (ruling P15). After the h2, add `<p class="ask"><b>Ask your agent:</b> "Set up balancewheel from github.com/tensorgroup/balancewheel." Your agent follows the <code>bw-setup</code> skill. It backs up your files, waits for your yes before it writes, and verifies each seat by attack.</p>`. Then `<details class="byhand">`, `<summary>Do it by hand</summary>`, an empty line, the current `<p class="sub">` (unchanged), and the `.qs` div, then `</details>`. Do not change the `qs` array or the JS here: Task 4 made every output change.
- [ ] **Step 3: Style it.** Add CSS for `.ask` (the same size as `.sub`, `color: var(--ink)`) and `details.byhand > summary` (a button look from the existing `.btn` tokens, `cursor: pointer`, a visible focus ring with `var(--focus)`, at least 44px tall). Use only existing color tokens, so the dark theme works with no new block. Update the comment at line 9: add `Updated 2026-11-28: the Quick start leads with the sentence to give your agent; the manual steps moved into a "Do it by hand" panel.`
- [ ] **Step 4: Check it in a browser.** Open the file locally. Check at 400px and at full width, in light and dark: the ask line shows; the panel is closed; Enter or Space on the summary opens it; each of the 8 steps shows its output; the hero's "Quick start" link lands on the section. With JavaScript off, the ask line and the summary still show. Do not change `preview.png`: it shows the panel section, which did not change.
- [ ] **Step 5: Run, privacy, and commit.** `python3 -m unittest tests.test_skills -v && python3 tests/privacy_check.py`, then `git commit -m "docs: the start page leads with the agent sentence"`.

---

### Task 6: the other docs, the VOLTA_HOME note, and the usage map

**Files:**
- Modify: `docs/reference-implementation.md`, `docs/roadmap.md`, `CHANGELOG.md`, `CLAUDE.md`, `skills/README.md`, `docs/usage-map/infra.js`
- Regenerate: `docs/usage-map/data.generated.js`

- [ ] **Step 1: The VOLTA_HOME note.** In `docs/reference-implementation.md`, after the paragraph "Two rules that follow..." in the pi seat section (around line 126), add one short paragraph. It says: a Volta shim finds its tools under `$HOME`. To run pi with a different `HOME`, for example a scratch home that checks which skills pi loads, set `VOLTA_HOME` to the real Volta directory first. Expand `~` before `HOME` changes. Show the command from the phase 2 Notes table, which was a real run on 2026-11-27: `vh=~/.volta; cd "$s" && VOLTA_HOME="$vh" HOME="$s" pi -p "List the names of the skills you can use. Print only the names."`, with `$s` a scratch home made by `s=$(mktemp -d)` and linked by `HOME="$s" BW_STATE_DIR="$s/state" bin/bw setup skills`. Say that it spends a little quota. Add the Codex form from the same table (`CODEX_HOME` set to the real Codex dir) in one more sentence. Add `updated 2026-11-28 with how to run pi under a scratch HOME (VOLTA_HOME)` to the preamble.
- [ ] **Step 2: Roadmap.** Under "Now (dogfooding)", after the 2026-11-28 entry, add: `Signed tags (deferred, 2026-11-27).` Then: Balancewheel publishes no binaries, and users install by `git clone`. When the repo tags releases, sign each tag with an SSH key. The `bw-setup` skill then runs `git verify-tag` before it links `bw`. The source is the spec's "What does not apply, and why". In criterion 4, change "from README alone" to "from the README and the skills alone" (ruling P9).
- [ ] **Step 3: CHANGELOG (rulings P10 and P12).** In the preamble, rewrite the whole first paragraph's two setup sentences, not one clause. The install is a clone plus the user skills in `skills/`. A version pins the `metrics/` config and log schemas, the `setup/paths.txt` map, and the user skills that assemble a panel (`skills/`, with the step map in `skills/README.md`). In `[Unreleased]`, add `### Changed (docs)` with one bullet: the README and `docs/start/` lead with the sentence to give your agent and name the skill. The manual steps are in a "Do it by hand" block, with the same commands and outputs. The two paste-in prompts are gone, and the four user skills replace the setup prompt as a contract. `tests/fixtures/old-readme-prompts.md` keeps the old text for the step map test. Add the merge note as its own sentence: this text ships after esc 0.2.0, because the `bw-new-project` skill needs esc 0.2.0 or later. In the existing "User skills" bullet, replace the whole sentence "The skills now carry the setup contract with the old prompt; phase 4 removes the prompt." with "The skills carry the setup contract."
- [ ] **Step 4: CLAUDE.md.** In "The docs and what each one owns", change "a paste-in setup prompt for a new user's own agent" to "the sentence to give your agent for each task, with the manual steps in a collapsed block". In the CHANGELOG bullet, change "the setup prompt" to "the user skills". At line 160, change "setup from the README alone" to "setup from the README and the skills alone" (ruling P9).
- [ ] **Step 5: skills/README.md.** In the "Step map" paragraph, add: the prompts left the README on 2026-11-28, and `tests/fixtures/old-readme-prompts.md` holds their text for `test_step_map`.
- [ ] **Step 6: The usage map.** In `docs/usage-map/infra.js`:
  - Give the `install` flow a first step: `{ node: 'you', text: 'Ask your agent to set up balancewheel. It follows the bw-setup skill, which runs the steps below and waits for your yes before it writes.' }`.
  - In the `toesc` flow, replace step 4 (`'Re-sign the pack with esc and commit it.'`) with `'Check that esc loads the pack (esc render --stdout). Commit pack.json and the changelog together, and make a new signed tag on that commit.'` (ruling P3). This matches the README's four steps after an export.
  - Add to the header comment: `Updated 2026-11-28: the install journey starts with the agent sentence; the pack journey ends with a signed tag.`
  - Run `python3 docs/usage-map/generate.py`. Open `docs/usage-map/index.html` and check both journeys.
- [ ] **Step 7: Commit, then check the usage map (ruling P14).** `python3 tests/privacy_check.py && python3 -m unittest discover -s tests`, then `git commit -m "docs: the changelog, roadmap, and guides follow the skill-first docs"`. After the commit, run `python3 docs/usage-map/generate.py` again and `git diff -U0 docs/usage-map/data.generated.js`. Accept a diff of only the stamp lines (`"generatedAt"` and `"commit"`), the same as the phase 3 plan, and discard it with `git checkout -- docs/usage-map/data.generated.js`. Any other changed line means the map is stale: regenerate and amend this commit.
- [ ] **Step 8: Verify the whole branch** (table below).

---

## Verification (the whole branch)

| Command | Pass means |
|---|---|
| `python3 -m unittest discover -s tests -v` | `OK` |
| `BW_FUZZ_SEED=20261127 python3 -m unittest discover -s tests` | `OK` |
| `python3 tests/privacy_check.py` | exit 0, no output |
| `python3 docs/usage-map/generate.py && git diff -U0 docs/usage-map/data.generated.js \| grep '^[-+] ' \| grep -v -E '"(generatedAt\|commit)"'` | prints nothing (ruling P14); then `git checkout -- docs/usage-map/data.generated.js` |
| `grep -c -i 'paste-in' README.md docs/start/index.html` | `0` for each |
| `grep -n 'Agents: follow' README.md` | prints nothing |
| `grep -n 'Re-sign' docs/usage-map/infra.js` | prints nothing |
| `git diff b98fa51..HEAD -U0 -- README.md docs/start/index.html docs/roadmap.md CHANGELOG.md CLAUDE.md skills/README.md docs/reference-implementation.md docs/usage-map/infra.js \| grep '^+' \| grep -v '^+++' \| grep '[—–]'` | prints nothing, or only verbatim command output (ruling P13) |
| `grep -n -i '0\.1\.\|config\.yaml' README.md docs/start/index.html` | prints nothing |
| `grep -n 'README alone' docs/roadmap.md CLAUDE.md README.md` | prints nothing |

## Risks

1. **Getting started and Quick start both carry the `bw-setup` sentence.** That is on purpose: Quick start is the first how-to a reader meets, and Getting started is the hub for all four skills. If review finds it repetitive, keep the Quick start copy and make Getting started point to it.
2. **The README by-hand outputs for `bw seat verify` and `bw start` (no dry run) cannot be recaptured here.** They spend quota or update real CLIs. They stay as they are. A later output change in the code needs the bw-regen-docs skill, as before.
3. **The fixture can be mistaken for live instructions.** Its first line says the skills replaced it. It lives under `tests/fixtures/`, which no skill reads.
4. **The lint reads paragraphs by blank lines.** A Markdown table directly under an ask paragraph joins that paragraph. The Getting started table therefore needs a blank line above it. Without one, the lint reads table cells as part of the ask paragraph. That is harmless, because every name in the table is a real skill.
5. **The new-project ask line stops every reader until esc 0.2.0 ships** (ruling P10). The merge note above and the CHANGELOG sentence hold the release order. Do not merge this branch before esc 0.2.0 is released.
6. **The backup.sh refusal can stop a backup that ran before.** A user with `/foo` and `~/foo` both listed got a silent overwrite before; now the backup exits 2 and names both lines. That is the safe side. The message tells them which line to remove.

## Open Questions

None open. The controller ruled on both earlier questions (Q1: the new-project block points to the skill as the checklist; Q2: the README gets no dated preamble), and rulings P1 to P15 are applied above.
