# Skills

These skills are the instructions an agent follows to set up and run balancewheel: one directory per skill, each with a `SKILL.md`. `bw setup skills` links them into the user-level skills directories of the agents that read them.

## Skill index

| Skill | Use it when |
|---|---|
| `bw-setup` | the human sets up a balancewheel review panel on this machine |
| `bw-new-project` | the human starts a new repo, or adds balancewheel and esc to a repo |
| `bw-configure` | the human changes seats, plans, leads, profiles, or a model in the config |
| `bw-maintain` | a harness or CLI was upgraded, a watch prints, or the human asks to update the clone or restore a backup |

`tests/test_skills.py` (`test_skill_index`) fails when a user skill has no row here.

## Step map

The table maps each step of the two old README paste-in prompts, and the text before step 0 of each, to the skill line that does it now. `S` is the prompt "set up a balancewheel panel on this machine". `N` is the prompt "start a new project with balancewheel and OpenEscapement". Each anchor is verbatim text in that skill. `tests/test_skills.py` (`test_step_map`) fails on a missing row or a missing anchor. The prompts left the README on 2026-11-28, and `tests/fixtures/old-readme-prompts.md` holds their text for `test_step_map`.

| Old step | What it did | Skill | Anchor |
|---|---|---|---|
| S-pre | read the docs once; the inputs (a primary agent, another vendor CLI, a repo) | bw-setup | `Ask the human which vendor CLIs are installed and logged in` |
| S0 | back up, show the directory | bw-setup | `Show the human the backup directory.` |
| S1a | merge plan before any write | bw-setup | `Give the human a merge plan, section by section.` |
| S1b | call out contradictions | bw-setup | `Call out each part that contradicts the panel rules` |
| S1c | wait for the answer | bw-setup | `Wait for the human's yes on the roster and the merge plan.` |
| S1d | one delimited block, never a rewrite | bw-setup | `Never rewrite text outside the markers.` |
| S1e | profiles stay; the read-only review profile goes beside them | bw-setup | `keeps the read-only profile of each seat in its own seat home, beside them` |
| S2 | superpowers plugin | bw-setup | `superpowers@claude-plugins-official` |
| S3 | read four docs in full; the two rules | bw-setup | `docs/roadmap.md` |
| S4a | ask which CLIs, plans, models | bw-setup | `Ask which plan each CLI uses.` |
| S4b | warn on per-token billing | bw-setup | `bills per token behind a subscription login` |
| S5a | seat wrappers (replaced by `bw seat`) | bw-setup | `Do not write seat wrappers` |
| S5b | one config line per model | bw-setup | `Pin each model in one config line.` |
| S6 | copy the example, check the config | bw-setup | `metrics/log.py config` |
| S7a | attack every seat, fresh and resumed | bw-setup | `Exit 0 alone does not mean verified.` |
| S7b | evidence, not self-report | bw-setup | `Report with evidence: the command output, never your own account.` |
| S8a | moderator file (replaced: `bw lead` gives the protocol); one panel on planted bugs | bw-setup | `two planted bugs` |
| S8b | show the appended record and the dashboard | bw-setup | `the appended panel record` |
| S9 | esc overlap; never edit the block | bw-setup | `Never edit an esc managed block.` |
| S10 | list of gaps | bw-setup | `Keep a list of what the docs did not tell you` |
| N-pre | inputs: the balancewheel and esc paths, the pack repo, the project paragraph | bw-new-project | `Ask the human for the esc checkout path` |
| N0 | confirm the machine setup first | bw-new-project | `Tell the human to run the bw-setup skill first.` |
| N0b | refuse the protected clone as the project | bw-new-project | `Stop when the worktree root or the current directory is the clone, is inside the clone, or is an ancestor of the clone.` |
| N1a | git init, main, an empty first commit from no index; the `.gitignore` moves to step 2, backed up and in the merge plan | bw-new-project | `git init -b main` |
| N1b | ask about the GitHub repo | bw-new-project | `Ask the human whether to create the GitHub repo.` |
| N2a | AGENTS.md, which Claude Code reads natively (an existing CLAUDE.md imports it) | bw-new-project | `@AGENTS.md` |
| N2b | panel rules stay user-level | bw-new-project | `Keep the panel and seat rules out of the project files` |
| N2c | merge plan: keep, merge, drop, reasons, recommend against contradictions | bw-new-project | `Recommend against each rule that contradicts the panel rules.` |
| N2d | back up each file before any edit; leave the esc block out of the merge | bw-new-project | `Before any edit, copy each existing file that the merge or esc sync will touch.` |
| N2e | no instruction files: show the drafts, the `.gitignore` lines, and the backup; a yes before the write | bw-new-project | `Wait for the human's yes on the drafts.` |
| N3a | esc init and targets | bw-new-project | `esc init --yes` |
| N3b | strip the example pack; it serves until a signed tag or an org pack | bw-new-project | `Strip the example pack before the first sync` |
| N3c | sync and check | bw-new-project | `esc status --check` |
| N3d | Action only for a git source | bw-new-project | `Add the esc GitHub Action only when the pack is a git source.` |
| N4 | compare; the pack wins | bw-new-project | `The pack wins in this repo.` |
| N5a | seat attack here, fresh and resumed, evidence | bw-new-project | `Both runs must show a denied write.` |
| N5b | the resumed run really resumed | bw-new-project | `A run that did not resume is not evidence: stop.` |
| N5c | the unchanged directory, hooks, and config | bw-new-project | `A new or changed file is a security event: stop.` |
| N6 | one panel at the design checkpoint; the record; esc still clean | bw-new-project | `at the design checkpoint` |
| N7a | branch and commit, only the files the human approved | bw-new-project | `Commit the scaffold on a branch.` |
| N7b | push main on a new repo, then the pull request | bw-new-project | `Wait for the human's yes before each push.` |
| N8 | list of gaps | bw-new-project | `Keep a list of what the docs did not tell you` |

The spec's added steps (clone first, link the commands, link the skills, verify each seat) are not old steps. The `REQUIRED` and `REQUIRED_COMMANDS` lists in `tests/test_skills.py` hold them.
