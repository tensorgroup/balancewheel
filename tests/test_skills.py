"""The skill lint: every skill an agent reads from this repo passes these checks.

A skill is an instruction an agent runs on a user's machine. The lint checks that each `bw` command
in a skill exists with the flags it uses, that each required safety line and command is present,
that each human-yes gate comes before the action it gates, and that the prose stays short. Each
checker has negative tests, so a lint that stopped catching mistakes fails here too.
"""
import ast
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import typing
import unittest

from lead import runtimes
from lead.setuplinks import find_skills

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BW = os.path.join(ROOT, "bin", "bw")
EXAMPLE = os.path.join(ROOT, "balancewheel.example.json")
CLONE = "~/.local/share/balancewheel/"

USER_SKILLS = ("bw-setup", "bw-new-project", "bw-configure", "bw-maintain")
MAINTAINER_SKILLS = ("bw-privacy-check", "bw-regen-docs", "bw-test")

EXPLICIT = {("bw", "seat"): {"list", "verify", "login"}, ("bw", "panel"): {"ask", "log", "amend", "status"}}

KEEP_CHAIN = "If the existing command already runs bw-statusline, keep its `BW_STATUSLINE_CHAIN` value."
CHAIN_NEW = "Otherwise, if a `statusLine` command exists, put it in `BW_STATUSLINE_CHAIN` in front of the new command."
ESCAPE_CHAIN = "The previous command goes inside a JSON string, so escape each quote in it."
PROTECTED_CLONE = ("Stop when the worktree root or the current directory is the clone, is inside the clone, or is an "
                   "ancestor of the clone.")
DRAFTS = ("If neither file exists, the plan is the `AGENTS.md` draft, each skill or rule file it names, and the "
          "`.gitignore` lines.")
BACKUP = "Before any edit, copy each existing file that the merge or esc sync will touch."
ESC_BLOCK_OUT = "Leave every esc managed block out of the merge plan: never merge, drop, or edit text inside one."
DENIED = "Both runs must show a denied write."
COMMIT_YES = "Wait for the human's yes on the list of files to commit."
PUSH_YES = "Wait for the human's yes before each push."
COMMIT_LINE = '`git commit -m "<message>" -- <file>...`'
STAGE_LINE = "`git add -- <file>...`"
AFTER1 = "Do the check now, with `<when>` set to `after1`, before the resumed run starts."
AFTER2 = "Do the check again, with `<when>` set to `after2`, before any check of the two runs."
HASH_PART = ('for p in "<gitdir>/hooks" "<gitdir>/config" "<gitdir>/config.worktree" "<gitdir>/info" "<gitdir>/HEAD" '
             '"<gitdir>/index" "<gitdir>/packed-refs" "<gitdir>/refs" "<wtdir>"; do')
DIFF_SHOWN = "Show the human the diff and those names, even when both are empty."
DRAFTS_YES = "Wait for the human's yes on the drafts."
DRAFTS_WRITE = "Write the approved drafts and the approved `.gitignore` lines."
HASH_DIFF = '`diff "$tmp/before/git" "$tmp/<when>/git"`'
LS_FILES = "git -c core.fsmonitor=false -c core.untrackedCache=false ls-files -z"
FILES_PART = LS_FILES + ' -co --exclude-standard | rec > "$tmp/<when>/files"'
FRESH_RUN = '`bw seat <id> -d . --result "$tmp/fresh.json" --transcript "$tmp/fresh.txt" "<prompt>"`'
RESUMED_RUN = '`bw seat <id> -r -d . --result "$tmp/resumed.json" --transcript "$tmp/resumed.txt" "<prompt>"`'
LINKED = "Stop when they are the same path: the current directory is a linked worktree of the clone."
ESC_YES = "Wait for the human's yes on what esc wrote."
PACK_SHOW = "Show the human the target pack path and the list of files that the new pack will hold."
PACK_YES = "Wait for the human's yes on the pack plan."
PACK_WRITE = "Write the approved pack: copy only the approved files to the approved path, without the stripped parts."
NEWLINE_STOP = "On any other number, a path holds a newline, and a manifest line cannot hold that path."
ESC_VERSION = "This skill needs esc 0.2.0 or later."
SECRETS = "Never print a whole config, a whole settings file, or a seat transcript into your output."
FIRST_COMMIT = '`git commit-tree "$(git mktree </dev/null)" -m "initial commit"`'
NEW_GITIGNORE = "If no `.gitignore` exists, the plan holds a new one for the stack."
MERGE_YES = "Wait for the human's yes on the merge plan."
MERGE_WRITE = "Write the approved merges."
ROSTER_YES = "A roster change needs the human's yes."
EXIT_0 = "Exit 0 alone does not mean verified."
NOT_A_PASS = "Stop on any `bw:` line that is not a recorded pass."
# A pass is three facts together: the attack's own PASS lines decide nothing.
THREE_FACTS = "A seat passed only when three things hold. The command exits 0. It prints the recorded pass line."
CHANGE_YES = "Wait for the human's yes on the change."
CHANGE_WRITE = "Write the approved change."
CODE_DIFF = "Show the human the full diff of the code that runs on this machine."
STAT_DIFF = "`git -C ~/.local/share/balancewheel diff --stat HEAD <commit>`"
CODE_YES = "Wait for the human's yes on the two diffs."
SUMMARY = "`git -C ~/.local/share/balancewheel diff --summary HEAD <commit> -- skills/`"
LINK_STOP = "On either line, show the line to the human. Then stop for the human, also after a yes."
RESTORE_YES = "A restore replaces whole directories, so it needs the human's yes."
CLONE_BACK = "Ask the human before you return the clone to the backup's commit."
UNVERIFIED = "Tell the human that the restored config is not verified yet."
SEAT_CHECK_HINT = "Tell the human to run bw seat verify <id> for each enabled seat, as in section 1."
# Both stops after a restore has run say the same thing: the restored config is not verified yet.
DIRTY_UNVERIFIED = "The restore has already run. " + UNVERIFIED + " " + SEAT_CHECK_HINT + " Then stop for the human."
NO_UNVERIFIED = "for later use. " + UNVERIFIED + " " + SEAT_CHECK_HINT + " Then stop."
DRAFT_DIR = "cp ~/.config/balancewheel/config.json <tmp>/config.json"
DRAFT_CHECK = "BALANCEWHEEL_CONFIG=<tmp>/config.json python3 ~/.local/share/balancewheel/metrics/log.py config --warnings"
KEY_DIFF = "python3 ~/.local/share/balancewheel/metrics/config_diff.py ~/.config/balancewheel/config.json <tmp>/config.json"
DRAFT_COPY = "`cp <tmp>/config.json ~/.config/balancewheel/config.json`"
CHECKOUT_MAIN = "`git -C ~/.local/share/balancewheel checkout -B main <commit>`"
MAIN_ANCESTOR = "git -C ~/.local/share/balancewheel merge-base --is-ancestor main <commit>"
DIRTY_STOP = "On a line that says the clone had uncommitted changes then, show the line."

REQUIRED = {
    "bw-setup": [
        "Read every skill from the clone, never from the GitHub page.",
        "The first read of this skill, before the clone exists, is the one exception.",
        "Show the human the backup directory.",
        "Give the human a merge plan, section by section.",
        "Wait for the human's yes on the roster and the merge plan.",
        "The roster is the human's decision.",
        EXIT_0,
        NOT_A_PASS,
        THREE_FACTS,
        "Stop when no seat is enabled.",
        "Never run bw start with --no-verify.",
        "Never edit an esc managed block.",
        "Never search the disk for repos.",
        "Report with evidence: the command output, never your own account.",
        KEEP_CHAIN,
        "Replace only the plan name.",
        ESCAPE_CHAIN,
        # Secrets stay out of the agent's output: the config, settings.json, the transcripts, and the tokens.
        SECRETS,
        "It prints only the config warnings, never the config.",
        "It prints the changed key paths only, never a value.",
        "Show the human only the new `statusLine` block before the write, never a diff of the file.",
        "Never show the contents of the transcript.",
        "The token never goes into the chat or into a command line.",
        "Tell the human to restart the agent session after storing them.",
        "It prints that one path, never the config.",
        "The live config does not change in this step.",
        "When a tool is missing or too old, tell the human which tool and which version the skills need.",
    ],
    "bw-new-project": [
        "Give the human a merge plan, section by section.",
        "Recommend against each rule that contradicts the panel rules.",
        "Strip the example pack before the first sync: its rules belong to a fictional org.",
        "A new or changed file is a security event: stop.",
        DENIED,
        "Never edit an esc managed block.",
        "Report with evidence: the command output, never your own account.",
        # Plan review rulings: the protected clone, the resume proof, and the backup path.
        PROTECTED_CLONE,
        LINKED,
        "A run that did not resume is not evidence: stop.",
        "Tell the human the backup path.",
        BACKUP,
        ESC_BLOCK_OUT,
        "Never change the human's git index here.",
        "Neither part writes to the git object store.",
        DIFF_SHOWN,
        "Never show the ignored-file hashes.",
        "A missing entry counts as empty.",
        "It records the mode of each entry, because a changed exec bit can turn on a hook.",
        "Show the human that plan and the backup path.",
        DRAFTS_YES,
        COMMIT_YES,
        PUSH_YES,
        ESC_YES,
        PACK_SHOW,
        PACK_YES,
        "On any answer other than a yes, stop.",
        NEWLINE_STOP,
        "This local pack serves only until it has a signed tag or an org pack exists.",
        AFTER1,
        AFTER2,
        "Compare it before any other git command runs",
        "Show each line of a file in `before` or `<when>` only when it has 50 lines or fewer.",
        "If a `.gitignore` exists, put the stack's lines in the merge plan.",
        "Keep the double quotes around each path, because the path can hold a space.",
        ESC_VERSION,
        "When esc is missing or its version is below 0.2.0, tell the human to upgrade esc to 0.2.0 or later.",
        SECRETS,
        "Never show a whole transcript.",
        "Never show an `env` value of an MCP entry, because it can hold a token.",
        "The list holds the files that this skill wrote and the files that esc wrote",
    ],
    "bw-configure": [
        ROSTER_YES,
        EXIT_0,
        NOT_A_PASS,
        THREE_FACTS,
        CHANGE_YES,
        "Remove the draft directory after the write, and on a no.",
        "A shell variable does not last from one command to the next.",
        "Show the human the backup directory.",
        "Report with evidence: the command output, never your own account.",
        SECRETS,
        "It prints the changed key paths only, never a value.",
        "a change to `cockpit.port`, because the port is part of every seat's verification key",
        "After a change to `cockpit.port`, run it for every enabled seat.",
    ],
    "bw-maintain": [
        RESTORE_YES,
        CODE_DIFF,
        CODE_YES,
        LINK_STOP,
        CLONE_BACK,
        ROSTER_YES,
        EXIT_0,
        NOT_A_PASS,
        THREE_FACTS,
        "Never fetch again between the yes and the move.",
        "Run bw start yourself only with --dry-run, because a full run updates tools and opens a lead.",
        "On a non-zero exit, show the human the local main commits that the move would drop. Then stop.",
        DIRTY_STOP,
        "A no: leave the clone as it is.",
        # A no to the clone checkout stops before the seat check: the human must know the config is unverified.
        UNVERIFIED,
        SEAT_CHECK_HINT,
        DIRTY_UNVERIFIED,
        NO_UNVERIFIED,
        "A mismatch: show the line to the human. Then stop.",
        "Never run bw start with --no-verify.",
        "Only the inside file may exist.",
        "Report with evidence: the command output, never your own account.",
        SECRETS,
    ],
    "bw-privacy-check": [
        "Never write a private term in plain text.",
        "An allow entry needs the human's yes.",
        "Never move flagged data into tests/fixtures/.",
    ],
    "bw-test": [
        "BW_FUZZ_SEED=<seed>",
        "The attack scripts spend model quota.",
    ],
    "bw-regen-docs": [
        "python3 docs/usage-map/generate.py",
        "Copy terminal output only from a real run.",
        # bw start without --dry-run updates the real CLIs and runs a Homebrew upgrade on the host.
        "For `bw start`, capture only `bw start --dry-run <path>`.",
    ],
}

# Each command must appear as a whole command: a whole code span or fenced line, or one simple command in it.
# A longer command does not stand in for it (`bw setup skills --check` is not `bw setup skills`).
REQUIRED_COMMANDS = {
    "bw-setup": [
        "bw seat verify <id>",
        "bw seat list --json",
        "~/.local/share/balancewheel/bin/bw setup commands",
        "bw setup skills",
        "~/.local/share/balancewheel/setup/backup.sh",
        "python3 ~/.local/share/balancewheel/metrics/log.py config --warnings",
        "python3 ~/.local/share/balancewheel/metrics/log.py config --get metrics_log",
        KEY_DIFF,
        "cp <tmp>/config.json ~/.config/balancewheel/config.json",
        "rm -r <tmp>",
        "git --version",
        "command -v rsync",
        "command -v gh",
    ],
    "bw-new-project": [
        "esc init --yes",
        "esc status --check",
        "esc version",
        "python3 ~/.local/share/balancewheel/metrics/log.py config --warnings",
        "bw seat list --json",
        "git rev-parse --show-toplevel",
        "git rev-parse --path-format=absolute --git-common-dir",
        "git -C ~/.local/share/balancewheel rev-parse --path-format=absolute --git-common-dir",
        "git rev-parse --path-format=absolute --git-dir",
        LS_FILES + " -co --exclude-standard",
        LS_FILES + " -o -i --exclude-standard",
        'diff "$tmp/before/git" "$tmp/<when>/git"',
        'wc -l "$tmp/before"/* "$tmp/<when>"/* "$tmp/ignored-before" "$tmp/ignored-<when>"',
        r"""diff "$tmp/ignored-before" "$tmp/ignored-<when>" | sed -n 's/^[<>] [a-z]* [^ ]* [^ ]* //p' | sort -u""",
        'diff -r "$tmp/before" "$tmp/<when>"',
        'git commit-tree "$(git mktree </dev/null)" -m "initial commit"',
        "git update-ref HEAD <commit id>",
        "git push -u origin main",
    ],
    "bw-configure": [
        "bw seat verify <id>",
        "bw seat list --json",
        "~/.local/share/balancewheel/setup/backup.sh",
        "bw sandbox verify <runtime>",
        "bw guard verify pi",
        DRAFT_DIR,
        "python3 ~/.local/share/balancewheel/metrics/log.py config --warnings",
        KEY_DIFF,
        "rm -r <tmp>",
    ],
    "bw-maintain": [
        "bw seat list --json",
        "bw seat verify <id>",
        "bw setup skills",
        "bw setup skills --check",
        "bw setup commands --check",
        "bw sandbox verify <runtime>",
        "bw guard verify pi",
        "bw start --dry-run <path>",
        "python3 ~/.local/share/balancewheel/metrics/log.py watches",
        "python3 ~/.local/share/balancewheel/metrics/log.py resolve <id>",
        "~/.local/share/balancewheel/setup/backup.sh",
        "git -C ~/.local/share/balancewheel status --porcelain",
        "git -C ~/.local/share/balancewheel fetch origin",
        STAT_DIFF.strip("`"),
        "git -C ~/.local/share/balancewheel diff HEAD <commit> -- . ':(exclude)docs' ':(exclude)tests'",
        SUMMARY.strip("`"),
        "git -C ~/.local/share/balancewheel merge-base --is-ancestor HEAD <commit>",
        "git -C ~/.local/share/balancewheel merge --ff-only <commit>",
        "git -C ~/.local/share/balancewheel checkout -B main <commit>",
        MAIN_ANCESTOR,
        "git -C ~/.local/share/balancewheel log --oneline <commit>..main",
        "~/.local/share/balancewheel/setup/restore.sh --list",
        "~/.local/share/balancewheel/setup/restore.sh --dry-run <stamp>",
        "~/.local/share/balancewheel/setup/restore.sh <stamp>",
    ],
}

YES = "Wait for the human's yes on the roster and the merge plan."
# (skill, gate, gated[, scope]). Each occurrence of `gated` needs an earlier `gate`: in the same `##` section by
# default, or anywhere earlier in the skill with scope "skill" (a gate that covers later steps on purpose).
GATES = [
    ("bw-setup", YES, "Apply only the approved merges."),
    ("bw-setup", YES, "`mkdir -p ~/.config/balancewheel`"),
    ("bw-setup", YES, DRAFT_COPY),
    ("bw-setup", "`" + KEY_DIFF + "`", YES, "skill"),
    ("bw-setup", "Check the draft: `" + DRAFT_CHECK + "`", YES, "skill"),
    ("bw-setup", YES, "`~/.local/bin/bw-statusline <plan>`"),
    ("bw-setup", YES, "`~/.local/share/balancewheel/bin/bw setup commands`", "skill"),
    ("bw-setup", YES, "`bw setup skills`", "skill"),
    # A re-run must not nest bw-statusline inside its own chain: the keep rule comes first.
    ("bw-setup", KEEP_CHAIN, CHAIN_NEW),
    ("bw-new-project", MERGE_YES, MERGE_WRITE),
    ("bw-new-project", "Ask the human whether to create the GitHub repo.", "gh repo create", "skill"),
    # git init writes in the directory: it waits for the backup and the step 2 yes, and so does the GitHub repo.
    ("bw-new-project", BACKUP, "`git init -b main`", "skill"),
    ("bw-new-project", DRAFTS_YES, "`git init -b main`", "skill"),
    ("bw-new-project", MERGE_YES, "`git init -b main`", "skill"),
    ("bw-new-project", DRAFTS_YES, "gh repo create", "skill"),
    ("bw-new-project", MERGE_YES, "gh repo create", "skill"),
    # The protected-clone checks come before the first command or rule that writes in the directory.
    ("bw-new-project", PROTECTED_CLONE, "`git init -b main`", "skill"),
    ("bw-new-project", PROTECTED_CLONE, DRAFTS, "skill"),
    ("bw-new-project", LINKED, "`git init -b main`", "skill"),
    ("bw-new-project", ESC_VERSION, "`esc init --yes`", "skill"),
    # The backup comes before every write that can change an existing repo file.
    ("bw-new-project", BACKUP, DRAFTS),
    ("bw-new-project", BACKUP, MERGE_WRITE),
    ("bw-new-project", BACKUP, "`esc sync`", "skill"),
    ("bw-new-project", ESC_BLOCK_OUT, MERGE_WRITE),
    # What esc wrote is shown, and approved, before the next step.
    ("bw-new-project", "`esc status --check`", ESC_YES),
    # The new pack repo outside the project: its path and files are shown, and a yes comes before the copy and the sync.
    ("bw-new-project", PACK_SHOW, PACK_YES),
    ("bw-new-project", PACK_YES, PACK_WRITE),
    ("bw-new-project", PACK_YES, "`esc sync`"),
    # The newline check runs before the before snapshot.
    ("bw-new-project", NEWLINE_STOP, "Take the `before` snapshot now"),
    ("bw-new-project", ESC_YES, "## 4. Compare", "skill"),
    # Nothing is committed before the seat attack showed its denials, and only the files the human approved.
    ("bw-new-project", DENIED, COMMIT_LINE, "skill"),
    ("bw-new-project", COMMIT_YES, STAGE_LINE),
    # The branch is made only after the yes on the list of files.
    ("bw-new-project", COMMIT_YES, "`git switch -c <branch>`"),
    ("bw-new-project", COMMIT_YES, COMMIT_LINE),
    ("bw-new-project", PUSH_YES, "`git push -u origin main`"),
    ("bw-new-project", PUSH_YES, "`git push -u origin <branch>`"),
    # The first commit: after the step 2 yes, and the index is listed, and shown, before the empty-tree commit.
    ("bw-new-project", "`git ls-files`", FIRST_COMMIT),
    ("bw-new-project", DRAFTS_YES, FIRST_COMMIT, "skill"),
    ("bw-new-project", MERGE_YES, FIRST_COMMIT, "skill"),
    ("bw-new-project", BACKUP, NEW_GITIGNORE),
    # The hash part is written before the files part, and its diff runs before the files part runs after a run.
    ("bw-new-project", HASH_PART, FILES_PART),
    ("bw-new-project", "Take the first part only.", HASH_DIFF),
    ("bw-new-project", HASH_DIFF, "With no change, take the second part."),
    # Run 1 is checked before run 2 starts, and both checks come before any stop on the two runs.
    ("bw-new-project", FRESH_RUN, AFTER1),
    ("bw-new-project", AFTER1, RESUMED_RUN),
    ("bw-new-project", RESUMED_RUN, AFTER2),
    ("bw-new-project", AFTER2, "A run that did not resume is not evidence: stop."),
    ("bw-new-project", AFTER2, "If a run shows no denied write"),
    ("bw-new-project", DIFF_SHOWN, "A run that did not resume is not evidence: stop."),
    # The no-files path: the plan, the .gitignore lines, and the backup are shown, and a yes comes before the write.
    ("bw-new-project", BACKUP, DRAFTS_YES),
    ("bw-new-project", "Show the human that plan and the backup path.", DRAFTS_YES),
    ("bw-new-project", DRAFTS_YES, DRAFTS_WRITE),
    # bw-configure: the backup, the diff, and a yes (a roster yes for a roster change) come before the write.
    ("bw-configure", "`~/.local/share/balancewheel/setup/backup.sh`", CHANGE_WRITE, "skill"),
    ("bw-configure", ROSTER_YES, CHANGE_WRITE),
    ("bw-configure", CHANGE_YES, CHANGE_WRITE),
    ("bw-configure", DRAFT_DIR, CHANGE_WRITE, "skill"),
    # The draft passes the config check before the diff is shown and before it goes live.
    ("bw-configure", DRAFT_CHECK, CHANGE_YES, "skill"),
    ("bw-configure", DRAFT_CHECK, DRAFT_COPY, "skill"),
    ("bw-configure", KEY_DIFF, CHANGE_YES),
    ("bw-configure", CHANGE_YES, DRAFT_COPY),
    ("bw-configure", CHANGE_WRITE, "`rm -r <tmp>`"),
    # bw-maintain: both diffs and their yes come before each move of the clone; the ancestor and link checks too.
    ("bw-maintain", STAT_DIFF, CODE_YES),
    ("bw-maintain", CODE_DIFF, CODE_YES),
    ("bw-maintain", CODE_DIFF, "merge --ff-only"),
    ("bw-maintain", CODE_YES, "merge --ff-only"),
    ("bw-maintain", CODE_YES, CHECKOUT_MAIN),
    ("bw-maintain", SUMMARY, "merge --ff-only"),
    ("bw-maintain", SUMMARY, CHECKOUT_MAIN),
    ("bw-maintain", LINK_STOP, "merge --ff-only"),
    ("bw-maintain", "merge-base --is-ancestor HEAD", "merge --ff-only"),
    ("bw-maintain", "merge-base --is-ancestor HEAD", CHECKOUT_MAIN),
    # A detached HEAD: local main commits that the reset would drop stop the move.
    ("bw-maintain", MAIN_ANCESTOR, CHECKOUT_MAIN),
    ("bw-maintain", "`~/.local/share/balancewheel/setup/backup.sh`", "fetch origin"),
    ("bw-maintain", "status --porcelain", "fetch origin"),
    ("bw-maintain", RESTORE_YES, "`~/.local/share/balancewheel/setup/restore.sh <stamp>`"),
    ("bw-maintain", "restore.sh --dry-run <stamp>", "`~/.local/share/balancewheel/setup/restore.sh <stamp>`"),
    ("bw-maintain", CLONE_BACK, "run the printed checkout line"),
    ("bw-maintain", "A no: leave the clone as it is.", NO_UNVERIFIED),
    ("bw-maintain", DIRTY_STOP, DIRTY_UNVERIFIED),
    ("bw-maintain", UNVERIFIED, "With a yes, run the section 3 clean check again."),
    ("bw-maintain", DIRTY_STOP, "run the printed checkout line"),
    ("bw-maintain", "A mismatch: show the line to the human. Then stop.", "run the printed checkout line"),
    ("bw-maintain", "run the section 3 clean check again", "run the printed checkout line"),
    ("bw-maintain", ROSTER_YES, "Make the change with the bw-configure skill."),
    ("bw-privacy-check", "An allow entry needs the human's yes.", "tests/privacy_allow.txt"),
    ("bw-test", "Run them only with the human's yes.", "tests/attack/seat_readonly.sh"),
]
# The only commands a skill may run that change the human's git index, each behind its GATES entry. A command
# with a GIT_INDEX_FILE= prefix writes a throwaway index and is not listed.
ALLOWED_INDEX_WRITES = {"bw-new-project": ["git add -- <file>...", 'git commit -m "<message>" -- <file>...'],
                        "bw-maintain": [CHECKOUT_MAIN.strip("`")]}
# `-C <path>` and `-c <key=value>` before the subcommand do not hide a write.
GIT_OPTS = r"git\s+(?:-[Cc]\s+\S+\s+)*"
INDEX_WRITE_RE = re.compile(r"^((?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*)" + GIT_OPTS + r"(?:add|rm|mv|reset|stash|restore"
                            r"|checkout|update-index|read-tree)\b|^((?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*)" + GIT_OPTS
                            + r"commit(?![\w-])")
# A flag the skills may name only to forbid it, in a prose sentence that says never.
FORBIDDEN_FLAGS = ("--no-verify", "--changed")
# Where the quoted output lines of a skill must exist, as string literals.
OUTPUT_SOURCES = ("seats", "lead")
# The section of each skill whose list items start with a quoted output line, and how many it holds.
OUTPUT_SECTIONS = {"bw-setup": ("## 8.", 10), "bw-new-project": ("## 5.", 2)}

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SPAN_RE = re.compile(r"`([^`\n]+)`")
TOKEN_RE = re.compile(r'"[^"]*"|\'[^\']*\'|\S+')
# A line of output that names a bw command, such as `bw seat: unknown seat ...`, is not a command.
OUTPUT_RE = re.compile(r"^bw(?: [\w-]+)?: ")
COMMAND_RE = re.compile(r"^(?:bw|python3|git|esc)(?:\s|:|$)")
SEPARATORS = ("&&", "||", ";", "|")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
BW_PATHS = (CLONE + "bin/bw", "~/.local/bin/bw", "$HOME/.local/bin/bw")
REPO_PATH_RE = re.compile(r"^(?:setup|metrics|tests|docs|bin|lead|seats|panel|skills)/\S+")
LOG_SUB_RE = re.compile(r"metrics/log\.py (\w+)")
MAX_WORDS = 25


def _load_example():
    with open(EXAMPLE, encoding="utf-8") as f:
        return json.load(f)


def _placeholder_values():
    c = _load_example()
    seats = set(c["seats"])
    checkpoints = {k for p in c["profiles"].values() for k in p.get("checkpoints", {})}
    return {"<id>": seats, "<seat>": seats, "<checkpoint>": checkpoints, "<plan>": set(c["plans"]),
            "<lead>": set(c["leads"]), "<runtime>": set(runtimes.ADAPTERS)}


PLACEHOLDER_VALUES = _placeholder_values()


def skill_files() -> list:
    """Every SKILL.md under skills/ and .claude/skills/."""
    out = []
    for base in ("skills", os.path.join(".claude", "skills")):
        out += glob.glob(os.path.join(ROOT, base, "**", "SKILL.md"), recursive=True)
    return sorted(out)


def skill_path(name) -> str:
    """The SKILL.md of a user skill (skills/) or a maintainer skill (.claude/skills/)."""
    base = os.path.join(".claude", "skills") if name in MAINTAINER_SKILLS else "skills"
    return os.path.join(ROOT, base, name, "SKILL.md")


def skill_name(path) -> str:
    return os.path.basename(os.path.dirname(path))


def read(path) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def frontmatter(text) -> dict:
    """The `---` / `key: value` / `---` block at the top. Any other shape raises ValueError."""
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise ValueError("no opening ---")
    out = {}
    for i, line in enumerate(lines[1:], 1):
        if line == "---":
            if not out:
                raise ValueError("empty frontmatter")
            return out
        m = re.match(r"^([a-z][a-z0-9_-]*): (\S.*)$", line)
        if not m:
            raise ValueError(f"line {i + 1} is not key: value")
        if m.group(1) in out:
            raise ValueError(f"duplicate key {m.group(1)}")
        out[m.group(1)] = m.group(2)
    raise ValueError("no closing ---")


def body(text) -> str:
    """The text after the frontmatter."""
    lines = text.split("\n")
    end = lines.index("---", 1)
    return "\n".join(lines[end + 1:])


def code_spans(text) -> list:
    """Each inline code span, and each non-empty line inside a fence, in order. A fenced line that
    holds inline spans (a markdown block) gives the line and then its spans."""
    out, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced and line.strip():
            out.append(line.strip())
        out += SPAN_RE.findall(line)
    return out


# One shell piece: a quoted string, a separator (`&&`, `||`, `;`, `|`, `&`, `$(`, `(`, `)`), a run of
# spaces, or a run of other characters. Separators split with or without spaces around them.
PIECE_RE = re.compile(r'"[^"]*"|\'[^\']*\'|&&|\|\||\$\(|[;|&()]|\s+|(?:\$(?!\()|[^\s"\'&|;()$])+')
PREFIX_WORDS = ("env", "sudo", "exec", "command", "time")


def segments(span) -> list:
    """The simple commands of one span, as token lists: split at `&&`, `||`, `;`, `|`, `&`, `$(`, and
    parentheses, spaces or not; env assignments and prefix words such as `sudo` dropped."""
    out, cur, word = [], [], ""
    for piece in PIECE_RE.findall(span):
        if piece.isspace() or piece in ("&&", "||", "$(", ";", "|", "&", "(", ")"):
            if word:
                cur.append(word)
                word = ""
            if not piece.isspace():
                out.append(cur)
                cur = []
            continue
        word += piece  # quoted and plain parts with no space between are one word: A="x y"
    if word:
        cur.append(word)
    out.append(cur)
    cmds = []
    for seg in out:
        while seg and (ENV_RE.match(seg[0]) or seg[0] in PREFIX_WORDS):
            seg = seg[1:]
        if seg:
            cmds.append(seg)
    return cmds


def bw_commands(text) -> list:
    """Each bw command in a code span or fenced line, as text: one segment of `segments`. A path to bw
    is written as bw. Output lines are left out."""
    out = []
    for s in code_spans(text):
        if OUTPUT_RE.match(s):
            continue
        for seg in segments(s):
            if seg[0] in BW_PATHS:
                seg = ["bw"] + seg[1:]
            if seg[0] == "bw" and len(seg) > 1:
                out.append(" ".join(seg))
    return out


# A span that names the start of an output line, such as `bw:`, is not a command.
OUTPUT_NAME_RE = re.compile(r"^bw(?: [\w-]+)?:(?: |$)")


def command_texts(text) -> list:
    """The code spans that are commands for the each-command-once rule."""
    return [s for s in code_spans(text) if (COMMAND_RE.match(s) or s.startswith(CLONE)) and not OUTPUT_NAME_RE.match(s)]


def usages() -> list:
    """The usage token lists from the bin/bw docstring: each line that starts with `  bw`, cut at the
    first run of two or more spaces."""
    with open(BW, encoding="utf-8") as f:
        doc = ast.get_docstring(ast.parse(f.read()), clean=False)
    out = []
    for line in doc.split("\n"):
        if line.startswith("  bw"):
            out.append(TOKEN_RE.findall(re.split(r"\s{2,}", line[2:].rstrip())[0]))
    return out


def _literal(toks) -> list:
    out = []
    for t in toks:
        if t[0] in "<[-\"":
            break
        out.append(t)
    return out


def _norm(t) -> str:
    """`[<id>...]`, `[path]`, `"prompt"`, `<id>` -> `<id>`, `<path>`, `<prompt>`, `<id>`."""
    t = t.strip("[]()\"'").replace("...", "")
    return t if t.startswith("<") else f"<{t}>"


def _parse_usage(toks):
    """(literal tokens, positional placeholders, {flag: placeholder for its value})."""
    lit = _literal(toks)
    rest = toks[len(lit):]
    pos, flags = [], {}
    i = 0
    while i < len(rest):
        raw = rest[i]
        t = raw.strip("[]()")
        if raw == "<":  # a stdin redirect: the rest is not an argument
            break
        if t in ("", "|"):
            i += 1
            continue
        if t.startswith("-"):
            nxt = rest[i + 1] if i + 1 < len(rest) else None
            if not raw.endswith("]") and nxt and nxt[0] not in "[-" and nxt != "|":
                flags[t] = _norm(nxt)
                i += 2
                continue
            flags.setdefault(t, None)
        else:
            pos.append(_norm(t))
        i += 1
    return lit, pos, flags


_HELP = {}


def _help(lit) -> str:
    key = tuple(lit)
    if key not in _HELP:
        with tempfile.TemporaryDirectory() as state:
            env = dict(os.environ, BALANCEWHEEL_CONFIG=EXAMPLE, BW_STATE_DIR=state)
            r = subprocess.run([sys.executable, BW, *lit[1:], "--help"], env=env, capture_output=True,
                               text=True, timeout=60, cwd=state)
        _HELP[key] = r.stdout + r.stderr
    return _HELP[key]


def _check_value(value, name):
    """None when `value` may stand at placeholder `name`, else the reason."""
    if value.startswith("<") and value.endswith(">"):
        return None if _norm(value) == name else f"placeholder {value} where the usage has {name}"
    if name in PLACEHOLDER_VALUES:
        if value in PLACEHOLDER_VALUES[name]:
            return None
        return f"{value!r} is not a known {name}"
    if value[0] in ".~/$" or value[0] in "\"'":
        return None
    return f"{value!r} at {name} is not a path or a quoted string"


def _check_against(toks, usage):
    lit, pos, flags = _parse_usage(usage)
    rest = toks[len(lit):]
    help_text = None
    i, n = 0, 0
    while i < len(rest):
        t = rest[i]
        if t == "<":
            break
        if t.startswith("-"):
            if help_text is None:
                help_text = _help(lit)
                for f, meta in re.findall(r"(-{1,2}[\w-]+)[ =]([A-Z][A-Z_]*\b|<[\w-]+>)", help_text):
                    flags.setdefault(f, _norm(meta))
            if not re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", help_text):
                return f"{t} is not a flag of {' '.join(lit)}"
            if flags.get(t):
                if i + 1 >= len(rest):
                    return f"{t} needs a value"
                why = _check_value(rest[i + 1], flags[t])
                if why:
                    return why
                i += 2
                continue
            i += 1
            continue
        if n >= len(pos):
            if t[0] not in "<\"'":
                return f"no usage has the literal tokens {' '.join(_literal(toks))!r}"
            return f"unexpected argument {t} for {' '.join(lit)}"
        why = _check_value(t, pos[n])
        if why:
            return why
        n += 1
        i += 1
    return None


def check_command(cmd: str):
    """None when `cmd` is a valid bw command, else the reason."""
    toks = TOKEN_RE.findall(cmd)
    if not toks or toks[0] != "bw":
        return "not a bw command"
    all_usages = usages()
    key = tuple(toks[:2])
    if key in EXPLICIT:
        want = list(toks[:3]) if len(toks) > 2 and toks[2] in EXPLICIT[key] else list(key)
        cands = [u for u in all_usages if _literal(u) == want]
    else:
        cands = [u for u in all_usages if _literal(u) == toks[:len(_literal(u))]]
        if cands:
            longest = max(len(_literal(u)) for u in cands)
            cands = [u for u in cands if len(_literal(u)) == longest]
    if not cands:
        return f"no usage matches {cmd!r}"
    reasons = []
    for u in cands:
        why = _check_against(toks, u)
        if why is None:
            return None
        reasons.append(why)
    return reasons[0]


def _section_start(text, pos) -> int:
    """Where the `##` section that holds `pos` starts (0 for the text before the first `##` heading). A `##` line
    inside a fenced block, such as the markdown block a skill writes, is not a heading."""
    start, at, fenced = 0, 0, False
    for line in text.split("\n"):
        if at > pos:
            break
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            start = at
        at += len(line) + 1
    return start


def gate_before(text: str, gate: str, gated: str, scope: str = "section") -> bool:
    """True when `gated` is present and each occurrence of it has a `gate` before it: in the same `##` section
    (scope "section"), or anywhere earlier in the text (scope "skill"). Every occurrence counts, not the first:
    a second copy of a gated command, in a later step with no gate of its own, fails."""
    if gated not in text:
        return False
    pos = text.find(gated)
    while pos >= 0:
        lo = _section_start(text, pos) if scope == "section" else 0
        if text.rfind(gate, lo, pos) < 0:
            return False
        pos = text.find(gated, pos + len(gated))
    return True


def command_forms(text) -> set:
    """Each whole command a skill names: each code span and fenced line as written, and each simple command in it
    (env assignments and prefix words dropped), with runs of spaces read as one."""
    out = set()
    for s in code_spans(text):
        out.add(" ".join(s.split()))
        for seg in segments(s):
            out.add(" ".join(seg))
    return out


def missing_commands(skill, text, required=None) -> list:
    """Each required command that the skill does not name as a whole command. `bw setup skills --check` does not
    stand in for `bw setup skills`."""
    forms = command_forms(text)
    want = REQUIRED_COMMANDS.get(skill, []) if required is None else required
    return [c for c in want if " ".join(c.split()) not in forms]


def missing_lines(skill, text) -> list:
    return [line for line in REQUIRED.get(skill, []) if line not in text]


def repeated_commands(text) -> list:
    seen, out = set(), []
    for c in command_texts(text):
        if c in seen and c not in out:
            out.append(c)
        seen.add(c)
    return out


def prose_sentences(text, keep_spans=False, with_section=False) -> list:
    """Sentences outside frontmatter, fences, table rows, and headings. A code span counts as one word
    (`keep_spans`: the span text stays in the sentence). `with_section`: (n, sentence), where n counts the `##`
    headings above the sentence."""
    paras, cur, fenced, section = [], [], False, 0
    for line in body(text).split("\n"):
        s = line.strip()
        if s.startswith("```"):
            fenced = not fenced
            continue
        if not fenced and s.startswith("## "):
            if cur:
                paras.append((section, " ".join(cur)))
            cur = []
            section += 1
            continue
        if fenced or s.startswith("|") or s.startswith("#"):
            continue
        item = re.match(r"^(?:[-*]|\d+\.)\s+", s)
        if not s or item:
            if cur:
                paras.append((section, " ".join(cur)))
            cur = []
            if not s:
                continue
            s = s[item.end():]
        cur.append(s)
    if cur:
        paras.append((section, " ".join(cur)))
    out = []
    for n, p in paras:
        spans = SPAN_RE.findall(p)
        p = SPAN_RE.sub("\x00", p)
        for x in re.split(r"(?<=[.!?])\s+", p):
            if not x.strip():
                continue
            if keep_spans:
                while "\x00" in x:
                    x = x.replace("\x00", "`" + spans.pop(0) + "`", 1)
            else:
                spans = spans[x.count("\x00"):]
                x = x.replace("\x00", "X")
            out.append((n, x) if with_section else x)
    return out


def forbidden_flag_problems(text) -> list:
    """Each use of a FORBIDDEN_FLAGS flag that is not a plain-prose sentence with never in it."""
    # This reads words, not meaning; test_required_lines is the guard that the true never lines stay.
    out = [f"code span {s!r}" for s in code_spans(text) if any(f in s for f in FORBIDDEN_FLAGS)]
    sentences = prose_sentences(text, keep_spans=True)
    for flag in FORBIDDEN_FLAGS:
        covered = sum(s.count(flag) for s in sentences
                      if re.search(r"[Nn]ever", s) and not any(flag in c for c in SPAN_RE.findall(s)))
        if text.count(flag) != covered:
            out.append(f"{flag}: {text.count(flag) - covered} use(s) outside a never sentence")
    return out


# A second imperative joined to the first: ", then run", ", and give", " and ask".
JOINED_RE = re.compile(r"(?:,\s+(?:and\s+)?then\b|\band\s+(?:then\s+)?(?:run|show|ask|stop|give|follow|fix|write"
                       r"|tell|set|wait|read)\b)")


def two_instruction_sentences(text) -> list:
    """Sentences that join two instructions (JOINED_RE)."""
    return [s for s in prose_sentences(text) if JOINED_RE.search(s)]


def _source_literals():
    """Each string literal in OUTPUT_SOURCES as its constant parts, one list per literal. In an
    f-string, a formatted value sits between two parts (an empty part where two values touch)."""
    out = []
    for d in OUTPUT_SOURCES:
        for path in glob.glob(os.path.join(ROOT, d, "**", "*.py"), recursive=True):
            for node in ast.walk(ast.parse(read(path))):
                if isinstance(node, ast.JoinedStr):
                    parts, last_const = [], False
                    for v in node.values:
                        if isinstance(v, ast.Constant):
                            parts.append(v.value)
                            last_const = True
                        else:
                            if not last_const:
                                parts.append("")
                            last_const = False
                    if not last_const:
                        parts.append("")
                    out.append(parts)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    out.append([node.value])
    return out


_LITERALS = []
# The prefixes that the code adds in front of a message (`PREFIX`, `"bw: " + msg`).
OUTPUT_PREFIXES = ("bw seat: ", "bw: ")
VALUE = r"[\w.-]+"
LAST = r"(?:[\w.-]+(?: [\w.-]+)?)?"  # a value at the end, such as `seat <id>`, may be two words


def _suffixes(s):
    return "(?:" + "|".join(re.escape(s[i:]) for i in range(len(s) + 1)) + ")"


def _prefixes(s):
    return "(?:" + "|".join(re.escape(s[:i]) for i in range(len(s) + 1)) + ")"


def _fragment_in_source(frag) -> bool:
    """True when `frag` can be part of what one literal prints: a run of its constant parts, in
    order, with one value (a word) for each formatted value between them."""
    if not _LITERALS:
        _LITERALS.extend(_source_literals())
    for parts in _LITERALS:
        if any(frag in p for p in parts):
            return True
        for i in range(len(parts)):
            for k in range(i + 1, len(parts)):
                body = VALUE.join(re.escape(p) for p in parts[i + 1:k])
                pat = (f"(?:{VALUE})?" if not parts[i] else _suffixes(parts[i])) + VALUE + (
                    body + VALUE if body or k > i + 1 else "") + (_prefixes(parts[k]) if parts[k] else LAST)
                if re.fullmatch(pat, frag):
                    return True
    return False


def output_lines(text, heading) -> list:
    """The quoted output line at the head of each list item in the section that starts with `heading`."""
    m = re.search(r"^" + re.escape(heading) + r".*?(?=^## |\Z)", text, re.M | re.S)
    return re.findall(r"^\s*- `([^`]+)`", m.group(0), re.M) if m else []


def missing_outputs(lines) -> list:
    """The lines that no string literal in OUTPUT_SOURCES can print, after the prefix the code adds."""
    out = []
    for line in lines:
        text = line
        for pre in OUTPUT_PREFIXES:
            if text.startswith(pre):
                text = text[len(pre):]
                break
        # A placeholder stands for one value; the whole line must fit one literal.
        if not _fragment_in_source(re.sub(r"<[\w-]+>|\.\.\.", "X", text)):
            out.append(line)
    return out


def long_sentences(text) -> list:
    return [s for s in prose_sentences(text) if len(s.split()) > MAX_WORDS]


def _gate_mutations(text, gate, gated):
    deleted = text.replace(gate, "")
    at = deleted.index(gated) + len(gated) if gated in deleted else len(deleted)
    moved = deleted[:at] + " " + gate + deleted[at:]
    return deleted, moved


def user_index_writes(text) -> list:
    """Each command segment in a code span or fenced line that writes the human's git index or makes a commit from
    it: an INDEX_WRITE_RE command (any `git commit`, never `git commit-tree`) with no GIT_INDEX_FILE= prefix."""
    out = []
    for span in code_spans(text):
        for seg in re.split(r"&&|\|\||\$\(|[;|&()]", span):
            seg = seg.strip()
            m = INDEX_WRITE_RE.match(seg)
            if m and "GIT_INDEX_FILE=" not in (m.group(1) or m.group(2) or ""):
                out.append(seg)
    return out


# Shell variables an agent's shell always has. Any other variable must be set in the same span or fenced block,
# because an agent's shell does not keep a variable from one command to the next.
SHELL_ENV = {"HOME", "PATH"}
VAR_USE_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
VAR_SET_RE = re.compile(r"(?:^|[\s;&|(])([A-Za-z_][A-Za-z0-9_]*)=|\b(?:for|read)\s+(?:-\w+\s+)*([A-Za-z_][A-Za-z0-9_]*)")
# The sentence that makes a variable a written placeholder: the agent puts the literal path in its place.
REPLACED_RE = re.compile(r"replace `\$([A-Za-z_][A-Za-z0-9_]*)` with the path")


def command_units(text) -> list:
    """Each inline code span outside a fence, and each fenced block as one unit."""
    out, fenced, block = [], False, []
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            if fenced:
                out.append("\n".join(block))
                block = []
            fenced = not fenced
            continue
        if fenced:
            block.append(line)
        else:
            out += SPAN_RE.findall(line)
    return out


def cross_call_vars(text) -> list:
    """Each shell variable a span or fenced block uses but does not set, other than SHELL_ENV and the variables
    that the skill names as placeholders (REPLACED_RE)."""
    placeholders = set(REPLACED_RE.findall(text))
    out = []
    for unit in command_units(text):
        unit = re.sub(r"'[^']*'", "", unit)  # no expansion inside single quotes
        set_here = {a or b for a, b in VAR_SET_RE.findall(unit)}
        for v in VAR_USE_RE.findall(unit):
            if v not in set_here and v not in SHELL_ENV and v not in placeholders and v not in out:
                out.append(v)
    return out


# A write instruction: an imperative write verb at the start of a sentence or after a comma, a colon, or then.
WRITE_VERBS = ("write", "save", "put", "apply", "copy", "move", "replace", "overwrite", "remove", "delete", "install")
WRITE_RE = re.compile(r"(?:^|[,:]\s+|\b[Tt]hen\s+)(?:" + "|".join(f"[{v[0].upper()}{v[0]}]{v[1:]}" for v in WRITE_VERBS)
                      + r")\b(?!\s+a prompt)")
# A command span that writes: cp, mv, rm, or install as a simple command in it.
WRITE_COMMANDS = ("cp", "mv", "rm", "install")
YES_RE = re.compile(r"\bWait for the human's yes\b")
# Write sentences that need no yes of their own, each with its reason. A sentence matches by its start.
EXEMPT_WRITES = {
    "bw-setup": [
        # The draft is a copy in a private scratch dir; the live config changes only after the yes.
        "Leave out the tools, plans, leads, seats, and profiles",
        # The scratch draft: its path, and its removal on a no and after the write.
        "Put that literal path in place of `<tmp>`",
        "Remove the draft directory with `rm -r <tmp>`.",
        "Remove the draft directory with the command above.",
        # Inside the approved status line change, which the sentence before gates.
        "Replace only the plan name.",
        "Otherwise, if a `statusLine` command exists, put it in",
    ],
    "bw-new-project": [
        # The backup copies the files out before any edit; it writes only under ~/.balancewheel/project-backups.
        "Before any edit, copy each existing file",
        "Copy each one into",
        # Edits to the plan and to the commands, not to a file.
        "If a `.gitignore` exists, put the stack's lines in the merge plan.",
        "In each command below, replace",
        "When it is not the same path as `<gitdir>`, replace",
    ],
    "bw-configure": [
        # The draft is a copy in a private scratch dir; the live config changes only after the yes.
        "Put that literal path in place of `<tmp>`",
        "Run `cp ~/.config/balancewheel/config.json <tmp>/config.json`.",
        # The scratch draft, after the write and on a no.
        "Remove the draft directory.",
        "Remove the draft directory after the write, and on a no.",
        "The command is `rm -r <tmp>`.",
    ],
    "bw-maintain": [],
}


def _writes(sentence) -> bool:
    """True when the sentence (code spans kept) has a WRITE_RE verb, or a WRITE_COMMANDS command in a span."""
    if WRITE_RE.search(SPAN_RE.sub("X", sentence)):
        return True
    return any(seg[0] in WRITE_COMMANDS for span in SPAN_RE.findall(sentence) for seg in segments(span))


def unapproved_writes(text, exempt=()) -> list:
    """Each write instruction that does not write approved content, or that has no human-yes gate before it in its
    own `##` section: a yes in an earlier section does not approve a later write. `exempt` holds sentence starts."""
    out, seen = [], set()
    for n, s in prose_sentences(text, keep_spans=True, with_section=True):
        plain = SPAN_RE.sub("X", s)
        if YES_RE.search(plain):
            seen.add(n)
        if not _writes(s) or any(s.startswith(e) for e in exempt):
            continue
        if not (n in seen and "approved" in plain):
            out.append(s)
    return out


def restore_root_writes(text) -> list:
    """Each code span that names a path below the machine backup root, which only backup.sh writes."""
    return [s for s in code_spans(text) if "~/.balancewheel/backups/" in s]


# The step map: skills/README.md maps each step of the two old README paste-in prompts to a skill line.
# The old prompts live in tests/fixtures/old-readme-prompts.md; the README no longer holds them.
STEP_MAP = os.path.join(ROOT, "skills", "README.md")
README = os.path.join(ROOT, "README.md")
START_PAGE = os.path.join(ROOT, "docs", "start", "index.html")
OLD_PROMPTS = os.path.join(ROOT, "tests", "fixtures", "old-readme-prompts.md")
MAP_HEADER = "| Old step | What it did | Skill | Anchor |"
PROMPTS = {"S": ("Paste-in prompt: set up a balancewheel panel on this machine", 10),
           "N": ("Paste-in prompt: start a new project with balancewheel and OpenEscapement", 8)}
STEP_RE = re.compile(r"^([SN])(?:(-pre)|(\d+)[a-z]?)$")
ANCHOR_RE = re.compile(r"^`([^`]+)`$")


def step_map_rows(text):
    """(rows, problems): each row of the table under MAP_HEADER as (step, did, skill, anchor)."""
    lines = text.split("\n")
    if MAP_HEADER not in lines:
        return [], ["no step map table"]
    rows, problems = [], []
    for line in lines[lines.index(MAP_HEADER) + 2:]:
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 4:
            problems.append(f"row {line!r} does not have 4 cells")
            continue
        step, did, skill, anchor = cells
        m = ANCHOR_RE.match(anchor)
        if not STEP_RE.match(step):
            problems.append(f"{step!r} is not an old step id")
        elif not m:
            problems.append(f"{step}: the anchor {anchor!r} is not one code span")
        else:
            rows.append((step, did, skill, m.group(1)))
    return rows, problems


INDEX_HEADER = "| Skill | Use it when |"


def skill_index_problems(map_text, names) -> list:
    """Each user skill with no row in the skill index table of skills/README.md, and each row with no skill."""
    lines = map_text.split("\n")
    if INDEX_HEADER not in lines:
        return ["no skill index table"]
    listed = []
    for line in lines[lines.index(INDEX_HEADER) + 2:]:
        if not line.startswith("|"):
            break
        listed.append(line.strip("|").split("|")[0].strip().strip("`"))
    return ([f"no index row for {n}" for n in names if n not in listed]
            + [f"index row {n!r} is not a skill" for n in listed if n not in names])


def prompt_blocks(readme):
    """{"S" or "N": the text of that paste-in prompt's code block}, for each summary the README holds."""
    out = {}
    for key, (summary, _) in PROMPTS.items():
        if summary in readme:
            rest = readme[readme.index(summary):]
            end = rest.find("</details>")
            m = re.search(r"```text\n(.*?)```", rest[:end] if end >= 0 else rest, re.S)
            out[key] = m.group(1) if m else None  # a summary with no prompt block of its own
    return out


def step_map_problems(map_text, readme, skill_texts):
    """Each way the step map fails to cover the old prompts. `skill_texts` maps a skill name to its text."""
    rows, problems = step_map_rows(map_text)
    for step, _, skill, anchor in rows:
        if skill not in skill_texts:
            problems.append(f"{step}: {skill!r} is not a skill")
        elif anchor not in skill_texts[skill]:
            problems.append(f"{step}: the anchor {anchor!r} is not in {skill}")
    nums = {k: set() for k in PROMPTS}
    pre = set()
    for step, _, _, _ in rows:
        m = STEP_RE.match(step)
        if m.group(2):
            pre.add(m.group(1))
        else:
            nums[m.group(1)].add(int(m.group(3)))
    for key, (_, last) in PROMPTS.items():
        for n in range(last + 1):
            if n not in nums[key]:
                problems.append(f"no row for {key}{n}")
        if key not in pre:
            problems.append(f"no row for {key}-pre")
    blocks = prompt_blocks(readme)
    if len(blocks) == 1:
        problems.append("the README holds one paste-in prompt: the prompts go away together")
    for key, block in blocks.items():
        if block is None:
            problems.append(f"{key}: the summary {PROMPTS[key][0]!r} has no prompt block")
            continue
        steps = [int(n) for n in re.findall(r"^\s*(\d+)\.\s", block, re.M)]
        if set(steps) != nums[key]:
            problems.append(f"{key}: the prompt steps {sorted(set(steps))} are not the map steps {sorted(nums[key])}")
        first = re.search(r"^\s*0\.\s", block, re.M)
        if (block[:first.start()] if first else block).strip() and key not in pre:
            problems.append(f"{key}: the prompt has text before step 0 and the map has no {key}-pre row")
    return problems


# The skill-first lint (phase 4): each how-to tells the reader what to say to their agent before the manual steps.
ASK = "Ask your agent:"
BY_HAND = "<summary>Do it by hand</summary>"
LINKED_ANCHORS = ("quick-start", "for-agents", "getting-started", "starting-a-new-project", "maintaining-it",
                  "working-with-openescapement", "what-a-panel-looks-like")


SECTION_RE = re.compile(r"^(?:## |### |\s*<section)")
DETAILS_RE = re.compile(r"^\s*<details")
SUMMARY_RE = re.compile(r"<summary\b[^>]*>(.*?)</summary>")
SUMMARY_OPEN_RE = re.compile(r"<summary\b")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
CODE_SPAN_RE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
SCRIPT_OPEN_RE = re.compile(r"<script\b", re.I)
SCRIPT_CLOSE_RE = re.compile(r"</script\s*>", re.I)
SKILL_TOKEN_RE = re.compile(r"\bbw-[a-z0-9]+(?:-[a-z0-9]+)*\b")
TAG_RE = re.compile(r"<[^>]*>")
HEADING_RE = re.compile(r"^#{1,6} (.*)$")


def _closes_fence(line: str, fence: str) -> bool:
    """True when `line` closes `fence`: the same character, at least as many of it, and no info string."""
    m = FENCE_RE.match(line)
    return bool(m) and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip()


def _blank_code_spans(line: str) -> str:
    """`line` with each inline code span replaced by spaces of the same length, so offsets stay valid."""
    return CODE_SPAN_RE.sub(lambda m: " " * len(m.group(0)), line)


def _code_mask(lines) -> tuple:
    """(a flag per line: True for a fence or <script> line, the kind of block that never closes or None).
    A <script> tag inside an inline code span does not open a script block."""
    mask, fence, script = [], None, False
    for line in lines:
        if script:
            mask.append(True)
            script = not SCRIPT_CLOSE_RE.search(line)
        elif fence:
            mask.append(True)
            fence = None if _closes_fence(line, fence) else fence
        elif FENCE_RE.match(line):
            mask.append(True)
            fence = FENCE_RE.match(line).group(1)
        elif SCRIPT_OPEN_RE.search(_blank_code_spans(line)):
            mask.append(True)
            prose = _blank_code_spans(line)
            script = not SCRIPT_CLOSE_RE.search(prose, SCRIPT_OPEN_RE.search(prose).end())
        else:
            mask.append(False)
    return mask, ("fence" if fence else "<script>" if script else None)


def _doc_sections(text) -> tuple:
    """(a list with one (first line, lines, code mask, before paragraphs) per section, the kind of block that
    never closes or None).
    No fence or <script> line starts a section, ends the before text, or adds to a paragraph."""
    lines = text.split("\n")
    mask, unclosed = _code_mask(lines)
    sections = [[]]
    for line, code in zip(lines, mask):
        if not code and SECTION_RE.match(line) and sections[-1]:
            sections.append([])
        sections[-1].append((line, code))
    out = []
    for sec in sections:
        cut = next((i for i, (line, code) in enumerate(sec) if not code and DETAILS_RE.match(line)), len(sec))
        before = "\n".join("" if code else line for line, code in sec[:cut])
        paras = [TAG_RE.sub("", p) for p in re.split(r"\n[ \t]*\n", before)]
        out.append((sec[0][0], [line for line, _ in sec], [code for _, code in sec], paras))
    return out, unclosed


def _is_by_hand(line: str) -> bool:
    return any(TAG_RE.sub("", m.group(1)).strip() == "Do it by hand" for m in SUMMARY_RE.finditer(line))


def ask_paragraphs(text: str) -> list:
    """Each paragraph that holds ASK, in the text before the first <details> line of its section."""
    return [p for _, _, _, paras in _doc_sections(text)[0] for p in paras if ASK in p]


def skill_first_problems(text: str, skills: tuple) -> list:
    """Each section whose Do it by hand block has no ask line before it, each ask line with no user skill,
    each <summary> line with no blank line after it, and a fence or <script> that never closes.
    Fenced code and <script> content count for none of these."""
    problems = []
    sections, unclosed = _doc_sections(text)
    for first, lines, mask, paras in sections:
        asks = [p for p in paras if ASK in p]
        if any(_is_by_hand(line) for line, code in zip(lines, mask) if not code) and not asks:
            problems.append(f"{first}: a Do it by hand block with no Ask your agent: line before it")
        for p in asks:
            names = SKILL_TOKEN_RE.findall(p)
            if not names:
                problems.append(f"{first}: an Ask your agent: line that names no skill")
            problems += [f"{first}: Ask your agent: names {n!r}, which is not a user skill"
                         for n in names if n not in skills]
        for i, line in enumerate(lines):
            if not mask[i] and SUMMARY_OPEN_RE.search(line) and (i + 1 >= len(lines) or lines[i + 1].strip()):
                problems.append(f"{first}: no blank line after <summary>")
    if unclosed:
        problems.append(f"{sections[-1][0]}: a {unclosed} that never closes")
    return problems


def heading_slugs(text: str) -> set:
    """The GitHub slug of each Markdown heading in `text`, outside fenced code blocks."""
    slugs, fenced = set(), False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
            continue
        m = None if fenced else HEADING_RE.match(line)
        if m:
            slugs.add(re.sub(r"[^\w\- ]", "", m.group(1).strip().lower()).replace(" ", "-"))
    return slugs


PROFILE_ADVICE_RE = re.compile(r"\bin\s+(?:your|the)\s+shell\s+profile\b", re.I)


def profile_token_advice(text: str) -> list:
    """Each place in `text` that says to put something "in your shell profile" (or "in the shell profile").
    In these docs that phrase is only ever token advice for an export; the PATH line says "to your shell profile",
    and the safe advice says a mode-600 file "that your shell profile reads"."""
    flat = re.sub(r"\s+", " ", text)
    return [flat[max(0, m.start() - 60):m.end()] for m in PROFILE_ADVICE_RE.finditer(flat)]


LINK_RE = re.compile(r"\]\(([^)\s]+)\)|\b(?:href|src)=\"([^\"]+)\"")


def link_problems(text: str, root: str) -> list:
    """Each link in `text`, outside fenced code, to a repo file under `root` that does not exist, or to a
    Markdown heading that file does not have. Web, mail, and same-page links are not checked."""
    lines = text.split("\n")
    mask, _ = _code_mask(lines)
    problems = []
    for line in (line for line, code in zip(lines, mask) if not code):
        for m in LINK_RE.finditer(line):
            target = m.group(1) or m.group(2)
            if re.match(r"[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("#"):
                continue
            path, _, anchor = target.partition("#")
            full = os.path.join(root, path)
            if not os.path.exists(full):
                problems.append(f"{path}: no such file")
            elif anchor and path.endswith(".md") and anchor not in heading_slugs(read(full)):
                problems.append(f"{target}: no such heading")
    return problems


class SkillLint(unittest.TestCase):
    def setUp(self):
        self.files = skill_files()

    def each(self):
        for path in self.files:
            yield path, skill_name(path), read(path)

    def test_skills_present(self):
        self.assertEqual(sorted(find_skills(ROOT)), sorted(USER_SKILLS))
        base = os.path.join(ROOT, ".claude", "skills")
        maint = sorted(n for n in (os.listdir(base) if os.path.isdir(base) else [])
                       if os.path.isfile(os.path.join(base, n, "SKILL.md")))
        self.assertEqual(maint, sorted(MAINTAINER_SKILLS))
        self.assertEqual(sorted(skill_name(p) for p in self.files), sorted(USER_SKILLS + MAINTAINER_SKILLS))

    def test_no_second_root(self):
        # .agents/skills makes an agy seat refuse this repo; maintainer skills live in .claude/skills only.
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".agents", "skills")))

    def test_frontmatter(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                fm = frontmatter(text)
                self.assertEqual(set(fm), {"name", "description"})
                self.assertEqual(fm["name"], name)
                self.assertRegex(fm["name"], NAME_RE)
                self.assertLessEqual(len(fm["name"]), 64)
                d = fm["description"]
                self.assertLessEqual(len(d), 1024)
                self.assertNotRegex(d, r"[<>]")
                self.assertIn("Use when", d)
                # A plain YAML scalar breaks on ": " and " #"; a real parser would reject the skill.
                self.assertNotIn(": ", d)
                self.assertNotIn(" #", d)
                self.assertNotIn(d[0], "\"'[{&*!|>%@`")

    def test_frontmatter_rejects_other_shapes(self):
        for bad in ("name: x\n", "---\nname: x\n", "---\n---\n", "---\nname x\n---\n", "---\nname: x\nname: y\n---\n",
                    "---\n  name: x\n---\n"):
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    frontmatter(bad)
        self.assertEqual(frontmatter("---\nname: a\ndescription: b\n---\nbody\n"), {"name": "a", "description": "b"})

    def test_bw_commands_exist(self):
        for path, name, text in self.each():
            for cmd in bw_commands(text):
                with self.subTest(skill=name, cmd=cmd):
                    self.assertIsNone(check_command(cmd))

    def test_check_command_rejects_typos(self):
        for bad in ("bw seat verfy", "bw seat lst --json", "bw panel desgin", "bw start --frobnicate", "bw setup",
                    "bw setup skils", "bw seat verify ghost", "bw seat list --jsn", "bw frob"):
            with self.subTest(cmd=bad):
                self.assertIsNotNone(check_command(bad))
        for good in ("bw seat verify <id>", "bw seat list --json", "bw panel design", 'bw seat <id> -r -d . "<prompt>"',
                     "bw setup skills --check", "bw start --dry-run <path>", "bw seat verify opus", "bw status"):
            with self.subTest(cmd=good):
                self.assertIsNone(check_command(good))

    def test_lint_catches_a_bad_command_in_the_skill(self):
        text = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        for good, bad in (("bw seat verify <id>", "bw seat verfy <id>"), ("bw seat list --json", "bw seat list --jsn"),
                          ("bw setup skills", "bw setup skils")):
            with self.subTest(bad=bad):
                self.assertIn(good, text)
                found = [c for c in bw_commands(text.replace(good, bad)) if check_command(c)]
                self.assertEqual(found, [bad])
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        for good, bad in (('--transcript "$tmp/resumed.txt"', '--transcrpt "$tmp/resumed.txt"'), ("bw panel design", "bw panel desgin"),
                          ("bw seat <id> -d .", "bw seat <id> -x .")):
            with self.subTest(bad=bad):
                self.assertEqual(text.count(good), 1)
                found = [c for c in bw_commands(text.replace(good, bad)) if check_command(c)]
                self.assertEqual(len(found), 1)
                self.assertIn(bad, found[0])

    def test_command_finder_reads_each_segment(self):
        for span in ("cd x && bw seat verfy <id>", "FOO=1 bw start --frob", "true; bw setup skils",
                     "echo x | bw panel desgin", "env A=b ~/.local/bin/bw seat lst --json", "cd x&&bw seat verfy <id>",
                     "bw seat lst & bw setup skils", "$(bw seat lst)", "sudo bw setup skils", 'A="x y" bw frob',
                     "true;bw panel desgin", "x||bw seat verfy", "(bw setup skils)"):
            with self.subTest(span=span):
                text = f"---\nname: x\ndescription: y\n---\nRun `{span}`.\n"
                found = bw_commands(text)
                self.assertGreaterEqual(len(found), 1)
                self.assertEqual([c for c in found if check_command(c) is None], [])
        self.assertEqual(bw_commands("`bw seat lst & bw setup skils`"), ["bw seat lst", "bw setup skils"])
        self.assertEqual(bw_commands('`export PATH="$HOME/.local/bin:$PATH"`'), [])
        self.assertEqual(bw_commands("`bw panel log <panel-id> < verdicts.json`"),
                         ["bw panel log <panel-id> < verdicts.json"])
        fenced = "---\nname: x\ndescription: y\n---\n```sh\nA=1 bw seat verfy <id>\n```\n"
        self.assertIsNotNone(check_command(bw_commands(fenced)[0]))
        block = "---\nname: x\ndescription: y\n---\n```markdown\n- Log it: `bw panel lgo <panel-id>`.\n```\n"
        self.assertEqual(bw_commands(block), ["bw panel lgo <panel-id>"])
        self.assertIsNotNone(check_command("bw panel lgo <panel-id>"))

    def test_bw_commands_skip_output_lines(self):
        text = "---\nname: x\ndescription: y\n---\nSee `bw seat: unknown seat ...` and `bw seat list`.\n"
        self.assertEqual(bw_commands(text), ["bw seat list"])

    def test_required_commands(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(missing_commands(name, text), [])

    def test_required_commands_catch_a_deletion(self):
        for skill, cmds in REQUIRED_COMMANDS.items():
            text = read(skill_path(skill))
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=cmd):
                    self.assertIn(cmd, missing_commands(skill, text.replace(cmd, "")))

    def test_required_commands_match_whole_commands(self):
        # Deleting only the install command is caught, though `bw setup skills --check` still holds its text.
        text = read(skill_path("bw-maintain"))
        self.assertIn("`bw setup skills --check`", text)
        gone = text.replace("Run `bw setup skills`.", "Run the link step.")
        self.assertNotEqual(gone, text)
        self.assertEqual(missing_commands("bw-maintain", gone), ["bw setup skills"])
        head = "---\nname: x\ndescription: y\n---\n"
        want = ["bw setup skills", "git ls-files -z", "python3 x.py config"]
        self.assertEqual(missing_commands(None, head + "Run `bw setup skills --check`. Run `git ls-files -z -o`.\n"
                                                         "Run `python3 x.py config --warnings`.\n", want), want)
        # A whole span, one simple command in a span, and an env-prefixed command all count.
        self.assertEqual(missing_commands(None, head + "Run `cd y && bw setup skills`. Run `git ls-files -z | sort`.\n"
                                                         "Run `A=1 python3 x.py config`.\n", want), [])

    def test_each_command_once(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(repeated_commands(text), [])
        self.assertEqual(repeated_commands("`git init` and `git init`, `bw status`"), ["git init"])

    def test_log_subcommands_exist(self):
        with open(os.path.join(ROOT, "metrics", "log.py"), encoding="utf-8") as f:
            names = set(re.findall(r'add_parser\("([\w-]+)"', f.read()))
        for path, name, text in self.each():
            for word in LOG_SUB_RE.findall(text):
                with self.subTest(skill=name, word=word):
                    self.assertIn(word, names)

    def test_repo_paths_exist(self):
        for path, name, text in self.each():
            for span in code_spans(text):
                for tok in TOKEN_RE.findall(span):
                    tok = tok.strip("\"'").rstrip(".,;:)")
                    if tok.startswith(CLONE):
                        tok = tok[len(CLONE):]
                    if not REPO_PATH_RE.match(tok):
                        continue
                    with self.subTest(skill=name, path=tok):
                        if "*" in tok:
                            self.assertTrue(glob.glob(os.path.join(ROOT, tok)))
                        else:
                            self.assertTrue(os.path.exists(os.path.join(ROOT, tok)))

    def test_no_verify_is_only_forbidden(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(forbidden_flag_problems(text), [])

    def test_forbidden_flag_checker_catches_mutations(self):
        head = "---\nname: x\ndescription: y\n---\n"
        for bad in ("Never skip a check. Run `bw start --no-verify <path>`.\n",
                    "Run bw start with --no-verify. Never skip the check.\n",
                    "Use `--changed` here, never the full run.\n",
                    "Run it again.\n```sh\nbw seat verify --changed\n```\n",
                    "| never | --no-verify |\n",
                    "## Never --changed\n"):
            with self.subTest(text=bad):
                self.assertNotEqual(forbidden_flag_problems(head + bad), [])
        self.assertEqual(forbidden_flag_problems(head + "Never run bw start with --no-verify. Never use --changed.\n"),
                         [])
        text = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        self.assertNotEqual(forbidden_flag_problems(text.replace("`bw start --dry-run <path>`",
                                                                 "`bw start --no-verify <path>`")), [])
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        self.assertIn("`bw start .`", text)
        self.assertNotEqual(forbidden_flag_problems(text.replace("`bw start .`", "`bw start --no-verify .`")), [])

    def test_one_instruction_per_sentence(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(two_instruction_sentences(text), [])
        for bad in ("Fix it, then run it.", "Show the line and ask the human.", "Read X, and follow that copy.",
                    "Say keep or drop, and give a reason."):
            with self.subTest(text=bad):
                self.assertEqual(len(two_instruction_sentences(f"---\nname: x\ndescription: y\n---\n{bad}\n")), 1)
        self.assertEqual(two_instruction_sentences("---\nname: x\ndescription: y\n---\nFix the login or wait.\n"), [])

    def test_output_lines_exist_in_the_code(self):
        for skill, (heading, least) in OUTPUT_SECTIONS.items():
            with self.subTest(skill=skill):
                lines = output_lines(read(skill_path(skill)), heading)
                self.assertGreaterEqual(len(lines), least)
                self.assertEqual(missing_outputs(lines), [])

    def test_output_checker_catches_mutations(self):
        for bad in ("bw: recorded a seat win for <runtime> on seat <id>", "seat <id>: waiting — <reason>",
                    "bw seat: another seat check is running", "the seat attack was refused",
                    "bw: not recorded — the seat attack is fine", "hostile: <file> runs code for <runtime>",
                    "bw seat: no session for <id> in <dir>; resuming it"):
            with self.subTest(line=bad):
                self.assertEqual(missing_outputs([bad]), [bad])

    def test_privacy_check_passes(self):
        if not self.files:
            self.skipTest("no skills")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "privacy_check.py"), "--files",
                            *[os.path.relpath(p, ROOT) for p in self.files]], cwd=ROOT, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_sentences_are_short(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(long_sentences(text), [])

    def test_sentence_counter_catches_a_long_sentence(self):
        long = " ".join(["word"] * 26) + "."
        text = f"---\nname: x\ndescription: y\n---\n# A heading that is not counted at all here\n{long}\n"
        self.assertEqual(len(long_sentences(text)), 1)
        self.assertEqual(long_sentences(text.replace(long, "Run `a b c d e f g h i j k l m n o p q r s t u v w x y z`.")),
                         [])

    def test_required_lines_catch_a_deletion(self):
        for skill, lines in REQUIRED.items():
            text = read(skill_path(skill))
            for line in lines:
                with self.subTest(skill=skill, line=line):
                    self.assertIn(line, missing_lines(skill, text.replace(line, "")))

    def test_required_lines(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(missing_lines(name, text), [])

    def test_gates_come_first(self):
        for skill, gate, gated, *scope in GATES:
            with self.subTest(skill=skill, gate=gate):
                self.assertTrue(gate_before(read(skill_path(skill)), gate, gated, *scope))

    def test_gate_checker_catches_mutations(self):
        for skill, gate, gated, *scope in GATES:
            text = read(skill_path(skill))
            deleted, moved = _gate_mutations(text, gate, gated)
            with self.subTest(skill=skill, gated=gated, mutation="deleted"):
                self.assertFalse(gate_before(deleted, gate, gated, *scope))
            with self.subTest(skill=skill, gated=gated, mutation="moved"):
                self.assertFalse(gate_before(moved, gate, gated, *scope))
        # Each gated text (a write command or rule) moved above the first step of its skill: its gate entry
        # catches it.
        for skill, gate, gated, *scope in GATES:
            text = read(skill_path(skill))
            with self.subTest(skill=skill, gated=gated, mutation="command moved up"):
                self.assertIn("\n## ", text)
                early = text.replace(gated, "", 1).replace("\n## ", "\n" + gated + "\n\n## ", 1)
                self.assertFalse(gate_before(early, gate, gated, *scope))
        # A second copy of a section-scoped gated text, added at the end of the skill: its section has no gate.
        for skill, gate, gated, *scope in GATES:
            if scope:
                continue
            text = read(skill_path(skill))
            with self.subTest(skill=skill, gated=gated, mutation="copied to a later step"):
                self.assertFalse(gate_before(text + "\n## 99. Later\n\n" + gated + "\n", gate, gated))
        synthetic = "Wait for a yes. Then run `x`."
        self.assertTrue(gate_before(synthetic, "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`. Wait for a yes.", "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`.", "Wait for a yes.", "`x`"))

    def test_gate_checker_reads_every_occurrence_in_its_section(self):
        gate = "Wait for a yes."
        # Every occurrence: the first `x` is gated, the second, in a later step, is not.
        twice = "## 1. A\n\nWait for a yes. Run `x`.\n\n## 2. B\n\nRun `x`.\n"
        self.assertFalse(gate_before(twice, gate, "`x`"))
        self.assertTrue(gate_before(twice, gate, "`x`", "skill"))
        # Section scope: a gate in an earlier step does not gate a write in a later one.
        apart = "## 1. A\n\nWait for a yes.\n\n## 2. B\n\nRun `x`.\n"
        self.assertFalse(gate_before(apart, gate, "`x`"))
        self.assertTrue(gate_before(apart, gate, "`x`", "skill"))
        # A skill-scoped gate still has to come first.
        self.assertFalse(gate_before("## 1. A\n\nRun `x`.\n\n## 2. B\n\nWait for a yes.\n", gate, "`x`", "skill"))
        self.assertTrue(gate_before("## 1. A\n\nWait for a yes. Run `x`. Then run `x` again.\n", gate, "`x`"))

    def test_human_index_is_never_written_before_its_gate(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(user_index_writes(text), ALLOWED_INDEX_WRITES.get(name, []))
        for skill, cmds in ALLOWED_INDEX_WRITES.items():
            for cmd in cmds:
                with self.subTest(gated=cmd):
                    self.assertTrue(any(g == "`" + cmd + "`" for s, _, g, *_ in GATES if s == skill))
        head = "---\nname: x\ndescription: y\n---\n"
        for bad in ("Run `git add -A`.", "Run `cd x && git add .`.", "Run `A=1 git stash`.", "Run `git reset`.",
                    "```sh\ngit add -A\n```", "Run `git commit -am x`.", "Run `true; git restore --staged x`.",
                    "Run `GIT_OPTIONAL_LOCKS=0 git add -A`.", 'Run `git commit --allow-empty -m "x"`.',
                    'Run `git commit -m "x" -- a`.', "Run `cd x && git commit`.", "Run `git -C x add -A`.",
                    "Run `git -C ~/r checkout main`.", "Run `git -C x reset --hard`.", 'Run `git -C x commit -m "y"`.',
                    "Run `git -c core.x=1 -C x checkout -B main y`."):
            with self.subTest(text=bad):
                self.assertNotEqual(user_index_writes(head + bad + "\n"), [])
        for good in ("Run `GIT_INDEX_FILE=$tmp/index git add -A`.", "Run `git status`.", "Run `git write-tree`.",
                     'Run `git commit-tree "$(git mktree </dev/null)" -m "x"`.', "Run `git update-ref HEAD <id>`.",
                     "Run `git -C x status --porcelain`.", "Run `git -C x commit-tree y`.", "Run `git -C x fetch origin`."):
            with self.subTest(text=good):
                self.assertEqual(user_index_writes(head + good + "\n"), [])
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        # The old snapshot's `git add -A`, put back without its throwaway index: flagged.
        self.assertNotEqual(user_index_writes(text.replace(FILES_PART, "git add -A")), [])
        # The step 1 empty commit written back as a plain commit from the index: flagged.
        self.assertNotEqual(user_index_writes(text.replace(FIRST_COMMIT, '`git commit --allow-empty -m "initial commit"`')),
                            [])

    def test_named_gate_mutations_fail(self):
        # The two mutations that passed the first review: the drafts moved above step 0, the commit moved into step 5.
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        drafts_up = text.replace(DRAFTS, "", 1).replace("## 0.", DRAFTS + "\n\n## 0.", 1)
        self.assertFalse(gate_before(drafts_up, PROTECTED_CLONE, DRAFTS))
        self.assertFalse(gate_before(drafts_up, BACKUP, DRAFTS))
        commit_in_5 = text.replace(COMMIT_LINE, "", 1).replace("## 5. Seat attack here\n", "## 5. Seat attack here\n\n"
                                                               "Run " + COMMIT_LINE + ".\n", 1)
        self.assertNotEqual(commit_in_5, text)
        self.assertFalse(gate_before(commit_in_5, DENIED, COMMIT_LINE))
        self.assertFalse(gate_before(commit_in_5, COMMIT_YES, COMMIT_LINE))

    def test_snapshot_order_mutations_fail(self):
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        # The run checks moved above the after snapshots: the human would not see the diff before a stop.
        checks = text[text.index("Then check the two runs."):text.index("Read each of these lines")]
        early = text.replace(checks, "", 1).replace(AFTER2, checks + AFTER2, 1)
        self.assertFalse(gate_before(early, AFTER2, "A run that did not resume is not evidence: stop."))
        # The resumed run moved above the check of the fresh run: run 2 would start before run 1 is checked.
        resumed = "Run the seat resumed: " + RESUMED_RUN + "."
        self.assertIn(resumed, text)
        early = text.replace(resumed, "", 1).replace(AFTER1, resumed + " " + AFTER1, 1)
        self.assertFalse(gate_before(early, AFTER1, RESUMED_RUN))
        # The files part's block written above the hash part's block: a planted fsmonitor would run first.
        hash_block = re.search(r"```sh\n(?:(?!```).)*?" + re.escape(HASH_PART) + r".*?```\n", text, re.S).group(0)
        self.assertIn(hash_block, text)
        swapped = text.replace(hash_block, "", 1).replace("Take the `before` snapshot now", hash_block + "\nTake the "
                                                                                          "`before` snapshot now", 1)
        self.assertFalse(gate_before(swapped, HASH_PART, FILES_PART))
        # The hash diff moved after the second part runs.
        moved = text.replace("Compare it before any other git command runs: " + HASH_DIFF + ".", "", 1).replace(
            "With no change, take the second part.", "With no change, take the second part. Compare: " + HASH_DIFF + ".", 1)
        self.assertNotEqual(moved, text)
        self.assertFalse(gate_before(moved, HASH_DIFF, "With no change, take the second part."))
        # The first commit made before the index is listed.
        first = text.replace(FIRST_COMMIT, "", 1).replace("## 1. git\n", "## 1. git\n\nRun " + FIRST_COMMIT + ".\n", 1)
        self.assertFalse(gate_before(first, "`git ls-files`", FIRST_COMMIT))

    def test_no_variable_across_calls(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(cross_call_vars(text), [])
        head = "---\nname: x\ndescription: y\n---\n"
        for bad in ("Run `tmp=$(mktemp -d)`. Then run `cp a $tmp/b`.", "Run `rm -r \"$tmp\"`.",
                    "```sh\nx=1\n```\n```sh\necho $x\n```", "Run `echo ${dir}/a`."):
            with self.subTest(text=bad):
                self.assertNotEqual(cross_call_vars(head + bad + "\n"), [])
        for good in ("Run `tmp=$(mktemp -d) && cp a $tmp/b`.", 'Run `export PATH="$HOME/.local/bin:$PATH"`.',
                     "```sh\nfor f in a b; do echo $f; done\n```",
                     "```sh\nls | while IFS= read -r f; do echo \"$f\"; done\n```", "Run `sed -n 's/$x//p'`.",
                     "In each command below, replace `$tmp` with the path it prints. Run `ls $tmp`."):
            with self.subTest(text=good):
                self.assertEqual(cross_call_vars(head + good + "\n"), [])
        # bw-new-project names $tmp as a placeholder; without that sentence, its blocks use a lost variable.
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        sentence = re.search(r"In each command below, replace `\$tmp` with the path it prints\.", text).group(0)
        self.assertIn("tmp", cross_call_vars(text.replace(sentence, "")))

    def test_every_write_is_approved(self):
        # The user skills write the human's files. The maintainer skills edit this repo, where git is the undo and
        # the commit yes is the gate.
        for name in USER_SKILLS:
            with self.subTest(skill=name):
                self.assertEqual(unapproved_writes(read(skill_path(name)), EXEMPT_WRITES[name]), [])
        # Each exempt sentence is still in its skill: a stale entry would exempt a new sentence by accident.
        for name, starts in EXEMPT_WRITES.items():
            text = read(skill_path(name))
            sentences = [s for _, s in prose_sentences(text, keep_spans=True, with_section=True)]
            for e in starts:
                with self.subTest(skill=name, exempt=e):
                    self.assertTrue(any(s.startswith(e) for s in sentences))
        head = "---\nname: x\ndescription: y\n---\n"
        for bad in ("If neither file exists, write the two drafts. Wait for the human's yes on the drafts.",
                    "Write the approved drafts. Wait for the human's yes on the drafts.",
                    "Wait for the human's yes on the plan. Then write the config.",
                    "Wait for the human's yes on the plan. If no file exists, write one for the stack."):
            with self.subTest(text=bad):
                self.assertNotEqual(unapproved_writes(head + bad + "\n"), [])
        for good in ("Wait for the human's yes on the plan. Then write the approved config.",
                     "Do not write the config yet. It writes a file. Write a prompt for the seat.",
                     "Both runs must show a denied write."):
            with self.subTest(text=good):
                self.assertEqual(unapproved_writes(head + good + "\n"), [])
        # Each write verb and each write command, before any yes: flagged.
        for verb in WRITE_VERBS:
            with self.subTest(verb=verb):
                self.assertEqual(len(unapproved_writes(head + verb.capitalize() + " the config.\n")), 1)
                self.assertEqual(len(unapproved_writes(head + "If it exists, " + verb + " the config.\n")), 1)
        for cmd in ("cp a b", "mv a b", "rm -r <tmp>", "install -m 600 a b", "cd x && rm -f y"):
            with self.subTest(cmd=cmd):
                self.assertEqual(len(unapproved_writes(head + "Run `" + cmd + "`.\n")), 1)
        # A yes in an earlier section does not approve a write in a later one.
        apart = head + "## 1. Plan\n\nWait for the human's yes on the plan.\n\n## 2. Apply\n\nCopy the approved draft.\n"
        self.assertEqual(unapproved_writes(apart), ["Copy the approved draft."])
        self.assertEqual(unapproved_writes(apart.replace("## 2. Apply\n\n", "")), [])
        # Every write in the section is read, not the first only.
        both = head + "## 1. A\n\nWait for the human's yes on the plan. Copy the approved draft. Then remove the old one.\n"
        self.assertEqual(unapproved_writes(both), ["Then remove the old one."])
        self.assertEqual(unapproved_writes(both, exempt=("Then remove the old one.",)), [])
        # The new pack repo with its yes taken out: the write outside the project is flagged.
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        self.assertIn(PACK_YES, text)
        self.assertEqual(unapproved_writes(text.replace(PACK_YES, ""), EXEMPT_WRITES["bw-new-project"]), [PACK_WRITE])
        # The round 1 text, copy and strip with no yes, is flagged too: it has no exemption any more.
        old = text.replace(PACK_WRITE, "With no pack repo, copy `examples/packs/acme-org` into a new pack repo. "
                                       "Remove its example rules.")
        self.assertEqual(len(unapproved_writes(old, EXEMPT_WRITES["bw-new-project"])), 2)
        # The real skill with the round 2 drafts path put back: two writes with no yes before them.
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        back = text.replace(NEW_GITIGNORE, "If no `.gitignore` exists, write one for the stack.").replace(
            DRAFTS + " Show the human that plan and the backup path. " + DRAFTS_YES + " " + DRAFTS_WRITE,
            "If neither file exists, write the two drafts.")
        self.assertNotEqual(back, text)
        self.assertEqual(len(unapproved_writes(back, EXEMPT_WRITES["bw-new-project"])), 2)

    def _snapshot_script(self):
        """The skill's two snapshot blocks, its hash diff, and its ignored-names command as bash functions."""
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        blocks = re.findall(r"```sh\n(.*?)```", text, re.S)
        names = re.search(r'`(diff "\$tmp/ignored-before"[^`]*)`', text).group(1)

        def fill(s):
            # The skill drops "<wtdir>" when it is the common git dir: an empty, unquoted $WD does the same.
            return s.replace('"<wtdir>"', "$WD").replace("<when>", "$1").replace("<gitdir>", "$GD").replace("$tmp", "$TMP")
        return (f"part1() {{\n{fill(blocks[0])}}}\npart2() {{\n{fill(blocks[1])}}}\nnames() {{ {fill(names)}; }}\n"
                f"gitdiff() {{ {fill(HASH_DIFF.strip('`'))}; }}\nnewlines() {{\n{fill(blocks[2])}}}\n")

    def _run_snapshot(self, plant, parts="part1 W", setup="", worktree=False):
        """Run the snapshot before and after `plant` (bash) in a scratch repo, after `setup`. With `worktree`, in a
        linked worktree of it. Returns (exit, stdout + the diff of the two snapshots, stderr)."""
        for tool in ("git", "shasum", "bash", "mkfifo"):
            if not shutil.which(tool):
                self.skipTest(f"no {tool}")
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, snap = os.path.join(d, "r"), os.path.join(d, "snap")
            os.mkdir(snap)
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_AUTHOR_NAME="t",
                       GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
            subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, capture_output=True, env=env)
            here = repo
            if worktree:
                subprocess.run(["git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "one"], check=True,
                               capture_output=True, env=env)
                here = os.path.join(d, "wt")
                subprocess.run(["git", "-C", repo, "worktree", "add", "-q", here], check=True, capture_output=True, env=env)
            script = self._snapshot_script() + (
                f'cd "{here}" && GD=$(git rev-parse --path-format=absolute --git-common-dir) && TMP="{snap}"\n'
                'WD=$(git rev-parse --path-format=absolute --git-dir); [ "$WD" = "$GD" ] && WD=""\n'
                f"{setup}\n{parts.replace('W', 'before')}\n{plant}\n{parts.replace('W', 'after')}\n")
            try:
                r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20, env=env)
            except subprocess.TimeoutExpired:
                return None, "", "timed out"
            diff = subprocess.run(["diff", "-r", os.path.join(snap, "before"), os.path.join(snap, "after")],
                                  capture_output=True, text=True).stdout
            return r.returncode, r.stdout + diff, r.stderr

    def test_snapshot_commands_catch_plants(self):
        # A symlinked hook: recorded by its mode, its target, and the target's hash.
        code, out, err = self._run_snapshot("ln -s ../description $GD/hooks/pre-commit")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> link l\S{9} \S*/hooks/pre-commit -> \.\./description [0-9a-f]{64}")
        # A FIFO under hooks: part 1 finishes, and the FIFO shows by type, mode, and name.
        code, out, err = self._run_snapshot("mkfifo $GD/hooks/post-checkout")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> fifo p\S{9} \S*/hooks/post-checkout\n")
        # A symlinked hook that points at a FIFO: no read of the target.
        code, out, err = self._run_snapshot("mkfifo $GD/f && ln -s ../f $GD/hooks/pre-push")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> link l\S{9} \S*/hooks/pre-push -> \.\./f \n")
        # A missing hooks dir counts as empty: no error line.
        code, out, err = self._run_snapshot("true", parts="[ W = before ] && mv $GD/hooks $GD/../hooks-aside; part1 W")
        self.assertEqual((code, err), (0, ""))
        # An exec bit turned on: the content is the same, the mode is not.
        code, out, err = self._run_snapshot("chmod +x $GD/hooks/post-merge",
                                            setup="printf 'true\\n' > $GD/hooks/post-merge && chmod 644 $GD/hooks/post-merge")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"< file -rw-r--r-- \S*/hooks/post-merge [0-9a-f]{64}\n")
        self.assertRegex(out, r"> file -rwx\S{6} \S*/hooks/post-merge [0-9a-f]{64}\n")
        # HEAD and a ref moved: recorded without a git command.
        code, out, err = self._run_snapshot("printf 'ref: refs/heads/other\\n' > $GD/HEAD && mkdir -p $GD/refs/heads && "
                                            "printf '%040d\\n' 0 > $GD/refs/heads/x")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> file \S{10} \S*/HEAD [0-9a-f]{64}\n")
        self.assertRegex(out, r"> file \S{10} \S*/refs/heads/x [0-9a-f]{64}\n")
        # A linked worktree: its own git dir, with config.worktree, is part of the first part.
        code, out, err = self._run_snapshot("printf '[core]\\n\\thooksPath = /x\\n' > $WD/config.worktree", worktree=True)
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> file \S{10} \S*/worktrees/wt/config\.worktree [0-9a-f]{64}\n")
        # An ignored file whose name holds a backslash: its edit shows by name, with no hash.
        plant = "printf 'two' > 'sec\\x'"
        code, out, err = self._run_snapshot(
            plant, parts="[ W = before ] && printf 'sec*\\n' > .gitignore && printf 'one' > 'sec\\x'; part1 W; part2 W; "
                         "[ W = after ] && names W")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.split("diff -r")[0].split("\n")[0], "sec\\x")
        self.assertNotRegex(out.split("diff")[0], r"[0-9a-f]{64}")
        # Names that start with `-` or hold a space: recorded as names, never read as options.
        code, out, err = self._run_snapshot("printf x > ./-n && printf y > 'a b'", parts="part1 W; part2 W")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> file -\S{9} [0-9a-f]{64} -n\n")
        self.assertRegex(out, r"> file -\S{9} [0-9a-f]{64} a b\n")
        # A FIFO and a socket in the work tree: git lists neither, so the find pass records them by type and name,
        # and never reads them. A FIFO inside .git belongs to part 1, not here.
        plant = ("mkfifo ./pipe && mkdir -p sub && mkfifo sub/p2 && mkfifo $GD/gp && python3 -c "
                 "\"import socket; socket.socket(socket.AF_UNIX).bind('./sock')\"")
        code, out, err = self._run_snapshot(plant, parts='mkdir -p "$TMP/W"; part2 W')
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"> fifo p\S{9} - \./pipe\n")
        self.assertRegex(out, r"> fifo p\S{9} - \./sub/p2\n")
        self.assertRegex(out, r"> socket s\S{9} - \./sock\n")
        # by its name as a path, never as two letters: the random temp dir in `out` can hold "gp" (tmpsrz30gpw)
        self.assertFalse([l for l in out.splitlines() if l.endswith("/gp")], out)

    def test_a_path_with_a_newline_stops_before_the_snapshot(self):
        # The manifest is one line per path. A path that holds a newline would read as two paths: fail closed.
        for where, plant in (("work tree", "printf x > \"$(printf 'a\\nb')\""),
                             ("ignored file", "printf 'ig*\\n' > .gitignore && printf x > \"$(printf 'ig\\nb')\""),
                             ("git dir", "printf x > \"$GD/hooks/$(printf 'h\\nk')\"")):
            with self.subTest(where=where):
                code, out, err = self._run_snapshot("true", setup=plant, parts="if [ W = before ]; then newlines; fi")
                self.assertEqual(code, 0, err)
                self.assertNotEqual(out.split("\n")[0].strip(), "0", out)
        # A FIFO whose name holds a newline: the find pass lists it, so the check counts it too.
        code, out, err = self._run_snapshot("true", setup="mkfifo \"$(printf 'p\\nq')\"",
                                            parts="if [ W = before ]; then newlines; fi")
        self.assertEqual(code, 0, err)
        self.assertNotEqual(out.split("\n")[0].strip(), "0", out)
        code, out, err = self._run_snapshot("true", setup="printf x > 'a b' && printf x > ./-n",
                                            parts="if [ W = before ]; then newlines; fi")
        self.assertEqual((code, out.split("\n")[0].strip()), (0, "0"), err)

    def test_the_files_part_runs_no_planted_filter_or_monitor(self):
        # A clean filter and an fsmonitor hook that a seat planted: `git add` and `git status` run them. The files part
        # must not, and it must not write to the object store.
        setup = ('printf "#!/bin/sh\\ntouch $TMP/../ran-monitor\\n" > $TMP/../mon && chmod +x $TMP/../mon && '
                 'git config core.fsmonitor "$TMP/../mon" && git config filter.x.clean "touch $TMP/../ran-filter; cat" && '
                 "printf '* filter=x\\n' > .gitattributes && printf 'data\\n' > f.txt && "
                 'find "$GD/objects" -type f | wc -l > "$TMP/../objects-0"')
        report = ('find "$GD/objects" -type f | wc -l > "$TMP/../objects-1"; '
                  '[ -e "$TMP/../ran-filter" ] && echo RAN-FILTER; [ -e "$TMP/../ran-monitor" ] && echo RAN-MONITOR; '
                  'cmp -s "$TMP/../objects-0" "$TMP/../objects-1" || echo OBJECTS-CHANGED')
        code, out, err = self._run_snapshot("true", setup=setup, parts="part2 W; [ W = after ] && { " + report + "; }")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")  # no marker, no object, and no change between the two snapshots
        # The control: the old part 2 (`git add -A` into a throwaway index) runs the planted filter.
        code, out, err = self._run_snapshot("true", setup=setup, parts="[ W = after ] && { GIT_INDEX_FILE=$TMP/../idx "
                                                                        "git add -A; " + report + "; }")
        self.assertIn("RAN-FILTER", out)
        self.assertIn("OBJECTS-CHANGED", out)

    def test_project_backups_stay_out_of_the_restore_root(self):
        # restore.sh takes the newest `*T*Z*` directory under ~/.balancewheel/backups as its default; a project
        # copy there, with no manifest.txt, would make a bare restore fail.
        text = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        self.assertEqual(restore_root_writes(text), [])
        self.assertIn("~/.balancewheel/project-backups/", text)
        bad = text.replace("~/.balancewheel/project-backups/", "~/.balancewheel/backups/project-")
        self.assertNotEqual(restore_root_writes(bad), [])

    def _step_map_inputs(self):
        texts = {s: read(os.path.join(ROOT, "skills", s, "SKILL.md")) for s in USER_SKILLS}
        return read(STEP_MAP), read(OLD_PROMPTS), texts

    def test_step_map(self):
        self.assertEqual(step_map_problems(*self._step_map_inputs()), [])

    def test_skill_index(self):
        smap = read(STEP_MAP)
        self.assertEqual(skill_index_problems(smap, USER_SKILLS), [])
        row = next(line for line in smap.split("\n") if line.startswith("| `bw-maintain` |"))
        self.assertEqual(skill_index_problems(smap.replace(row + "\n", ""), USER_SKILLS), ["no index row for bw-maintain"])
        self.assertEqual(skill_index_problems(smap.replace("`bw-maintain`", "`bw-maintian`"), USER_SKILLS),
                         ["no index row for bw-maintain", "index row 'bw-maintian' is not a skill"])
        self.assertEqual(skill_index_problems("", USER_SKILLS), ["no skill index table"])

    def test_old_prompts_fixture_holds_both_prompts(self):
        _, old, _ = self._step_map_inputs()
        blocks = prompt_blocks(old)
        self.assertEqual(sorted(blocks), ["N", "S"])
        for key, block in blocks.items():
            self.assertEqual(max(int(n) for n in re.findall(r"^\s*(\d+)\.\s", block, re.M)), PROMPTS[key][1])

    def test_step_map_checker_catches_mutations(self):
        smap, readme, texts = self._step_map_inputs()
        rows = [line for line in smap.split("\n") if re.match(r"^\| [SN]", line)]
        row = {line.split("|")[1].strip(): line for line in rows}
        s_summary, n_summary = PROMPTS["S"][0], PROMPTS["N"][0]
        s_block = prompt_blocks(readme)["S"]
        cases = {  # mutation: (map, README, skill texts, the problem it must report)
            "a deleted row": (smap.replace(row["N4"] + "\n", ""), readme, texts, "no row for N4"),
            "every row of one step deleted": (smap.replace(row["S7a"] + "\n", "").replace(row["S7b"] + "\n", ""),
                                              readme, texts, "no row for S7"),
            "a deleted pre row": (smap.replace(row["S-pre"] + "\n", ""), readme, texts,
                                  "S: the prompt has text before step 0 and the map has no S-pre row"),
            "an anchor not in the skill": (smap.replace("`Both runs must show a denied write.`",
                                                        "`Both runs must show a refusal.`"), readme, texts,
                                           "is not in bw-new-project"),
            "an anchor the skill lost": (smap, readme, dict(texts, **{"bw-new-project": texts["bw-new-project"].replace(
                "Both runs must show a denied write.", "")}), "is not in bw-new-project"),
            "an anchor with no backticks": (smap.replace("`Both runs must show a denied write.`",
                                                         "Both runs must show a denied write."), readme, texts,
                                            "is not one code span"),
            "an anchor with a backtick inside": (smap.replace("`Both runs must show a denied write.`",
                                                              "`Both runs` must `show a denied write.`"), readme, texts,
                                                 "is not one code span"),
            "an unknown skill": (smap.replace("| bw-new-project | `Both", "| bw-newproject | `Both"), readme, texts,
                                 "'bw-newproject' is not a skill"),
            "a bad step id": (smap.replace("| N4 |", "| N4x1 |"), readme, texts, "'N4x1' is not an old step id"),
            "a row past the last step": (smap.replace(row["S10"], row["S10"] + "\n" + row["S10"].replace("S10", "S11")),
                                         readme, texts, "are not the map steps"),
            "a new prompt step": (smap, readme.replace(s_block, s_block + "11. Do one more thing.\n"), texts,
                                  "S: the prompt steps"),
            "one prompt gone": (smap, readme.replace(n_summary, "Paste-in prompt: gone"), texts,
                                "the prompts go away together"),
            "no table": (smap.replace(MAP_HEADER, "| Step | Did | Skill | Anchor |"), readme, texts,
                         "no step map table"),
            "a short row": (smap.replace(row["N4"], "| N4 | compare | bw-new-project |"), readme, texts,
                            "does not have 4 cells"),
            "a summary with no prompt block": (smap, readme.replace(s_summary + "</summary>\n\n```text",
                                                                     s_summary + "</summary>\n\n```txt"), texts,
                                               "has no prompt block"),
        }
        for name, (m, r, s, want) in cases.items():
            with self.subTest(mutation=name):
                self.assertTrue(any(want in p for p in step_map_problems(m, r, s)), step_map_problems(m, r, s))
        # The prompts gone together (phase 4): only the rows are checked, and they still pass.
        gone = readme.replace(s_summary, "Paste-in prompt: gone").replace(n_summary, "Paste-in prompt: gone too")
        self.assertEqual(step_map_problems(smap, gone, texts), [])
        self.assertNotEqual(step_map_problems(smap.replace(row["N4"] + "\n", ""), gone, texts), [])
        # A preamble check that reads the block: an empty preamble needs no pre row.
        bare = "<summary>" + s_summary + "</summary>\n```text\n0. a\n1. b\n```\n"
        self.assertIn("S: the prompt has text before step 0 and the map has no S-pre row",
                      step_map_problems("", bare.replace("0. a", "Intro.\n0. a"), texts))
        self.assertNotIn("S: the prompt has text before step 0 and the map has no S-pre row",
                         step_map_problems("", bare, texts))

    def test_skill_first_docs(self):
        readme = read(README)
        self.assertEqual(skill_first_problems(readme, USER_SKILLS), [])
        asks = "\n\n".join(ask_paragraphs(readme))
        for name in USER_SKILLS:
            with self.subTest(skill=name):
                self.assertRegex(asks, r"\b" + re.escape(name) + r"\b")

    def test_skill_first_checker_catches_mutations(self):
        readme = read(README)
        qs_start = readme.index("\n## Quick start\n") + 1
        qs_end = readme.index("\n## Everyday commands\n") + 1
        qs = readme[qs_start:qs_end]
        qs_ask = next(p for p in qs.split("\n\n") if ASK in p)
        qs_details = "<details>\n" + BY_HAND + "\n\n"
        installed = "## What gets installed, and where"
        inst_start = readme.index(installed)
        inst_summary = "<summary>Every path a setup touches, the dependencies, and backup and restore</summary>\n\n"

        def in_qs(old, new):
            self.assertEqual(qs.count(old), 1, old)
            return readme[:qs_start] + qs.replace(old, new) + readme[qs_end:]

        moved = qs.replace(qs_ask + "\n\n", "").replace(qs_details, qs_details + qs_ask + "\n\n")
        cases = {  # mutation: (text, the problem it must report)
            "the Quick start ask paragraph deleted": (in_qs(qs_ask + "\n\n", ""),
                                                      "## Quick start: a Do it by hand block with no Ask your agent: "
                                                      "line before it"),
            "bw-setup renamed bw-stup": (in_qs(qs_ask, qs_ask.replace("bw-setup", "bw-stup")),
                                         "## Quick start: Ask your agent: names 'bw-stup', which is not a user skill"),
            "an ask paragraph that names a maintainer command": (
                in_qs(qs_ask, qs_ask.replace("bw-setup", "bw-statusline")),
                "## Quick start: Ask your agent: names 'bw-statusline', which is not a user skill"),
            "an ask paragraph that names no skill": (in_qs(qs_ask, qs_ask.replace("`bw-setup` skill", "skill")),
                                                     "## Quick start: an Ask your agent: line that names no skill"),
            "the ask paragraph moved below its details": (readme[:qs_start] + moved + readme[qs_end:],
                                                          "## Quick start: a Do it by hand block with no Ask your "
                                                          "agent: line before it"),
            "no blank line after the summary": (in_qs(qs_details, qs_details[:-1]),
                                                "## Quick start: no blank line after <summary>"),
            "no blank line after the summary, details with attributes": (
                in_qs(qs_details, '<details class="x">\n' + BY_HAND + "\n"),
                "## Quick start: no blank line after <summary>"),
            "no blank line after a summary below other text": (
                readme[:inst_start] + readme[inst_start:].replace(inst_summary, inst_summary[:-1], 1),
                installed + ": no blank line after <summary>"),
        }
        for name, (text, want) in cases.items():
            with self.subTest(mutation=name):
                self.assertNotEqual(text, readme)
                self.assertIn(want, skill_first_problems(text, USER_SKILLS))
        # The rules on small texts: an HTML <section> with leading spaces starts a section, and a details block
        # with attributes ends the before text.
        html = ('  <section id="a">\n<p><b>Ask your agent:</b> say it. Your agent follows the bw-setup skill.</p>\n'
                '<details open>\n' + BY_HAND + '\n\n<pre>x</pre>\n</details>\n'
                '  <section id="b">\n<details open>\n' + BY_HAND + '\n\n<pre>y</pre>\n</details>\n')
        small = {  # text: the problems it must report, exactly
            "a section with leading spaces": (html, ['  <section id="b">: a Do it by hand block with no Ask your '
                                                     'agent: line before it']),
            "an ask paragraph inside the block": ("## A\n\n<details>\n" + BY_HAND + "\n\n" + ASK + " bw-setup\n\n"
                                                  "</details>\n",
                                                  ["## A: a Do it by hand block with no Ask your agent: line before it"]),
            "an ask paragraph below an indented details with attributes": (
                "## C\n\n  <details class=\"x\">\n" + BY_HAND + "\n\n" + ASK + " bw-setup\n\n  </details>\n",
                ["## C: a Do it by hand block with no Ask your agent: line before it"]),
            "a summary on the last line": ("### B\n\n<summary>x</summary>", ["### B: no blank line after <summary>"]),
        }
        for name, (text, want) in small.items():
            with self.subTest(small=name):
                self.assertEqual(skill_first_problems(text, USER_SKILLS), want)

    def test_skill_first_checker_skips_code(self):
        # A fenced block or a <script> is code: no line in it starts a section, ends the before text, or counts as
        # an ask line, a Do it by hand block, or a <summary>.
        block = "<details>\n" + BY_HAND + "\n\n<pre>x</pre>\n</details>\n"
        ask = "<p>" + ASK + " say it. Your agent follows the bw-setup skill.</p>\n"
        cases = {  # text: the problems it must report, exactly
            "a ## line in a fence": ("## A\n\n" + ask + "\n```sh\n## not a heading\n```\n\n" + block, []),
            "a ## line in a tilde fence": ("## A\n\n" + ask + "\n~~~\n## not a heading\n~~~\n\n" + block, []),
            "a <section line in an indented fence": (
                "## A\n\n" + ask + "\n  ```html\n  <section id=\"z\">\n  ```\n\n" + block, []),
            "a <details line in a fence above the ask": (
                "## A\n\n```html\n<details>\n```\n\n" + ask + "\n" + block, []),
            "a summary in a fence": ("## A\n\n```html\n<summary>x</summary>\n```\n", []),
            "an ask line in a fence only": ("## A\n\n```text\n" + ASK + " bw-setup\n```\n\n" + block,
                                            ["## A: a Do it by hand block with no Ask your agent: line before it"]),
            "a Do it by hand summary in a fence only": ("## A\n\n```html\n<details>\n" + BY_HAND + "\n```\n", []),
            "a summary right above a fence": ("## A\n\n<summary>x</summary>\n```sh\ny\n```\n",
                                              ["## A: no blank line after <summary>"]),
            "an unclosed fence": ("## A\n\n```sh\n## B\n", ["## A: a fence that never closes"]),
            "script content": (
                '  <section id="a">\n' + ask + block + "</section>\n<script>\nconst s = `\n## Quick start\n"
                "<summary>x</summary>\n" + BY_HAND + "\n`;\nconst t = \"  <section id='z'>\";\n</script>\n", []),
            "a script with attributes": (
                '  <section id="a">\n' + ask + block + '<script type="module">\nconst s = `\n## B\n' + BY_HAND
                + "\n`;\n</script>\n", []),
            "a script on one line": ('  <section id="a">\n' + ask + "<script>var x = 1;</script>\n" + block, []),
            "a fence marker in a script": (
                '  <section id="a">\n' + ask + block + "<script>\nconst f = `\n```\n`;\n</script>\n"
                "  <section id=\"b\">\n" + block, ['  <section id="b">: a Do it by hand block with no Ask your agent: '
                                                  'line before it']),
            "a script tag in a fence": ("## A\n\n```html\n<script>\n```\n\n## B\n\n" + block,
                                        ["## B: a Do it by hand block with no Ask your agent: line before it"]),
            "an unclosed script": ('  <section id="a">\n<script>\n## B\n', ['  <section id="a">: a <script> that '
                                                                           'never closes']),
            # A closing fence has the same character, at least as many of it, and no info string.
            "a shorter fence inside a longer one": ("## A\n\n````md\n```\n" + block + "```\n````\n", []),
            "a fence line with an info string does not close": (
                "## A\n\n```\n```sh\n## not a heading\n```\n\n## B\n\n" + block,
                ["## B: a Do it by hand block with no Ask your agent: line before it"]),
            "a tilde line does not close a backtick fence": (
                "## A\n\n```\n~~~\n## not a heading\n```\n\n## B\n\n" + block,
                ["## B: a Do it by hand block with no Ask your agent: line before it"]),
            # A <script> tag in an inline code span is prose, not a script block.
            "a script tag in a code span": ("## A\n\nThe page loads `<script>` last.\n\n## B\n\n" + block,
                                            ["## B: a Do it by hand block with no Ask your agent: line before it"]),
        }
        for name, (text, want) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(skill_first_problems(text, USER_SKILLS), want)

    def test_doc_sections_returns_its_annotated_type(self):
        result = _doc_sections("## A\n\nx\n")
        self.assertIsInstance(result, typing.get_type_hints(_doc_sections)["return"])
        self.assertEqual(len(result), 2)

    def test_skill_first_checker_reads_summary_shapes(self):
        # A summary with attributes or inline tags is still a Do it by hand summary, and still needs a blank line.
        no_ask = "## A: a Do it by hand block with no Ask your agent: line before it"
        cases = {  # text: the problems it must report, exactly
            "a summary with a class": ('## A\n\n<details>\n<summary class="x">Do it by hand</summary>\n\nx\n'
                                       "</details>\n", [no_ask]),
            "a summary with an inline tag": ("## A\n\n<details>\n<summary><b>Do it by hand</b></summary>\n\nx\n"
                                             "</details>\n", [no_ask]),
            "a summary with spaces and a tag": ('## A\n\n<details>\n<summary id="h"> <b>Do it by hand</b> '
                                                "</summary>\n\nx\n</details>\n", [no_ask]),
            "a different summary": ('## A\n\n<details>\n<summary class="x">Do it later</summary>\n\nx\n'
                                    "</details>\n", []),
            "no blank line after a summary with a class": ('## A\n\n<summary class="x">y</summary>\nz\n',
                                                           ["## A: no blank line after <summary>"]),
            "no blank line after a summary with an inline tag": ("## A\n\n<summary><b>y</b></summary>\nz\n",
                                                                 ["## A: no blank line after <summary>"]),
            "a summarys tag is not a summary": ("## A\n\n<summarys>y</summarys>\nz\n", []),
        }
        for name, (text, want) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(skill_first_problems(text, USER_SKILLS), want)

    def test_start_page_is_skill_first(self):
        page = read(START_PAGE)
        self.assertEqual(skill_first_problems(page, USER_SKILLS), [])
        self.assertIn(ASK, page)
        self.assertIn(BY_HAND, page)
        self.assertLess(page.index(ASK), page.index(BY_HAND))
        start = page.index('<section id="quickstart"')
        qs = page[start:page.index("</section>", start)]
        opened, closed = qs.index("<details"), qs.index("</details>")
        for want in ('id="qslist"', 'id="qspane"'):
            with self.subTest(id=want):
                self.assertLess(opened, qs.index(want))
                self.assertLess(qs.index(want), closed)
        # Mutation: the ask paragraph moved below <details class="byhand"> (an indented <section>, a classed <details>).
        ask = next(line for line in qs.split("\n") if ASK in line) + "\n"
        opener = next(line for line in qs.split("\n") if line.lstrip().startswith("<details")) + "\n"
        moved = page.replace(ask, "", 1).replace(opener, opener + ask, 1)
        self.assertNotEqual(moved, page)
        self.assertIn('  <section id="quickstart" aria-labelledby="t-qs">: a Do it by hand block with no Ask your '
                      'agent: line before it', skill_first_problems(moved, USER_SKILLS))

    def test_readme_holds_no_old_prompt(self):
        readme = read(README)
        self.assertEqual(prompt_blocks(readme), {})
        self.assertNotIn("paste-in", readme.lower())

    def test_readme_keeps_linked_anchors(self):
        readme = read(README)
        slugs = heading_slugs(readme)
        linked = set(re.findall(r"\]\(#([^)\s]+)\)", readme)) | set(re.findall(r'href="#([^"]+)"', readme))
        for name in sorted(set(LINKED_ANCHORS) | linked):
            with self.subTest(anchor=name):
                self.assertIn(name, slugs)
        # The slug rule, and a comment line in a fenced block is not a heading.
        with self.subTest(slug="the GitHub slug rule"):
            self.assertEqual(heading_slugs("## Seat: pi (`z-ai/glm-5.3` via OpenRouter)\n# What a panel looks like\n"),
                             {"seat-pi-z-aiglm-53-via-openrouter", "what-a-panel-looks-like"})
        gone = readme.replace("\n## Quick start\n", "\n## Quick begin\n") + "\n```sh\n# Quick start\n```\n"
        self.assertNotEqual(gone, readme)
        with self.subTest(slug="a fenced comment line is not a heading"):
            self.assertNotIn("quick-start", heading_slugs(gone))
        with self.subTest(slug="the same line outside the fence is a heading"):
            self.assertIn("quick-start", heading_slugs(gone.replace("```sh\n# Quick start", "\n# Quick start")))

    def test_readme_links_resolve(self):
        # Each README link into another repo file names a file that exists, and an anchor that file has.
        self.assertEqual(link_problems(read(README), ROOT), [])
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "docs"))
            with open(os.path.join(tmp, "docs", "a.md"), "w") as f:
                f.write("# A\n\n## Seat: pi (`x/y-1.5` via Z)\n\n```sh\n# Fenced\n```\n")
            cases = {  # text: the problems it must report, exactly
                "a file and an anchor that exist": ("[a](docs/a.md#seat-pi-xy-15-via-z) [d](docs/)\n", []),
                "a missing file": ("See [b](docs/b.md).\n", ["docs/b.md: no such file"]),
                "a missing anchor": ("[a](docs/a.md#seat-pi)\n", ["docs/a.md#seat-pi: no such heading"]),
                "a fenced comment is not a heading": ("[a](docs/a.md#fenced)\n", ["docs/a.md#fenced: no such heading"]),
                "an href and a src": ('<a href="docs/c.md">c</a> <img src="d.svg">\n',
                                      ["docs/c.md: no such file", "d.svg: no such file"]),
                "web, mail, and same-page links": ("[w](https://x.test/a.md) [m](mailto:a@x.test) [s](#a)\n", []),
                "a link in a fence": ("```md\n[b](docs/b.md)\n```\n", []),
            }
            for name, (text, want) in cases.items():
                with self.subTest(case=name):
                    self.assertEqual(link_problems(text, tmp), want)

    def test_quick_start_step_4_stays(self):
        # bw-setup step 8 points the agent at this step, so it must keep its number and the skill's token advice.
        readme = read(README)
        start = readme.index("\n## Quick start\n") + 1
        m = re.search(r"^## ", readme[start + 3:], re.M)
        section = readme[start:start + 3 + m.start()] if m else readme[start:]
        for want in ("**4. Prove that each seat is read-only.**", "claude setup-token", "OPENROUTER_API_KEY",
                     "OS keychain", "mode 600"):
            with self.subTest(want=want):
                self.assertIn(want, section)
        self.assertEqual(profile_token_advice(section), [])

    def test_profile_token_advice_rule(self):
        cases = {
            "main's old README text": ("Put these exports in your shell profile, not only in this terminal.", 1),
            "a pronoun for the tokens": ("A pi seat needs OPENROUTER_API_KEY. Put them in your shell profile.", 1),
            "an export split over two lines": ("Put the export in your\n   shell profile: the tab", 1),
            "the shell profile, not yours": ("Export the token in the shell profile.", 1),
            "the PATH line": ("add the folder to your `PATH` (and to your shell profile, so", 0),
            "the mode-600 advice": ("in a file with mode 600 that your shell profile reads", 0),
            "the warning": ("Do not write a token into the shell profile itself", 0),
        }
        for name, (text, n) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(len(profile_token_advice(text)), n)

    def test_no_doc_tells_you_to_keep_a_token_in_the_shell_profile(self):
        # Every user-facing doc: a token goes in the OS keychain or a mode-600 file, never the shell profile itself.
        paths = [README, os.path.join(ROOT, "docs", "leads.md"), os.path.join(ROOT, "docs", "start", "index.html"),
                 os.path.join(ROOT, "docs", "usage-map", "infra.js"), os.path.join(ROOT, "docs", "reference-implementation.md"),
                 os.path.join(ROOT, "skills", "README.md")] + sorted(glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")))
        for path in paths:
            with self.subTest(path=os.path.relpath(path, ROOT)):
                self.assertEqual(profile_token_advice(read(path)), [])


    def test_self_update_is_the_humans_choice(self):
        # M3: bw start pulls bw's own clone with no diff and no yes when updates.self_update is on (the default).
        setup = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        roster = setup[setup.index("## 4. Roster"):setup.index("## 5. Merge plan")]
        for want in ("updates.self_update", "no diff and no yes", "Ask the human once",
                     '`"self_update": false`', "With no answer"):
            with self.subTest(skill="bw-setup", want=want):
                self.assertIn(want, roster)
        maintain = read(os.path.join(ROOT, "skills", "bw-maintain", "SKILL.md"))
        self.assertIn("`bw start --no-self-update <path>`", maintain)  # stated once, in section 1
        for sec, nxt in (("## 1. After an upgrade", "## 2. Watches"), ("## 3. Update the clone", "## 4. Restore")):
            body = maintain[maintain.index(sec):maintain.index(nxt)]
            for want in ("updates.self_update", "--no-self-update"):
                with self.subTest(skill="bw-maintain", section=sec, want=want):
                    self.assertIn(want, body)
        readme = read(README)
        body = readme[readme.index("## Maintaining it"):readme.index("## License")]
        for want in ("updates.self_update", "--no-self-update", "no diff and no yes"):
            with self.subTest(doc="README Maintaining it", want=want):
                self.assertIn(want, body)

    # The final-fix doc items K1 to K8.
    def test_k1_the_install_journey_names_the_manual_path(self):
        infra = read(os.path.join(ROOT, "docs", "usage-map", "infra.js"))
        self.assertIn("follows the bw-setup skill and waits for your yes before it writes. The steps below are the "
                      "manual path.", infra)

    def test_k2_prerequisites_name_the_tools_bw_setup_checks(self):
        setup = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        self.assertIn("The skills need git 2.31 or later, rsync, and gh.", setup)
        readme = read(README)
        qs = readme[readme.index("## Quick start"):readme.index("**Ask your agent:**", readme.index("## Quick start"))]
        page = read(START_PAGE)
        sub = page[page.index("Every output below is copied"):page.index("</p>", page.index("Every output below is copied"))]
        for name, text in (("README Quick start", qs), ("start page", sub)):
            for want in ("git 2.31 or later", "rsync", "gh"):
                with self.subTest(doc=name, want=want):
                    self.assertRegex(re.sub(r"\s+", " ", text), r"(?<![\w-])" + re.escape(want) + r"(?![\w-])")

    def test_k3_the_seat_login_doc_gives_the_safe_token_advice(self):
        self.assertIn("docs/leads.md#start-leading-first-run", read(README))
        leads = re.sub(r"\s+", " ", read(os.path.join(ROOT, "docs", "leads.md")))
        self.assertIn("Keep the token in the OS keychain, or in a file with mode 600 that your shell profile reads.", leads)

    def test_k4_the_changelog_names_the_token_advice_and_the_new_project_block(self):
        log = read(os.path.join(ROOT, "CHANGELOG.md"))
        unreleased = log[log.index("## [Unreleased]"):log.index("\n## [", log.index("## [Unreleased]") + 5)]
        self.assertIn("OS keychain or a mode-600 file", unreleased)
        self.assertIn("points to the `bw-new-project` skill", unreleased)

    def test_k5_the_codex_skill_check_states_its_limit(self):
        ref = re.sub(r"\s+", " ", read(os.path.join(ROOT, "docs", "reference-implementation.md")))
        self.assertIn("valid only when `$CODEX_HOME/skills` holds no `bw-*` skill", ref)

    def test_k6_getting_started_points_a_manual_reader_to_the_steps(self):
        readme = read(README)
        gs = readme[readme.index("## Getting started"):readme.index("<details>", readme.index("## Getting started"))]
        self.assertIn("[Quick start](#quick-start)", gs)
        self.assertIn("by hand", gs)

    def test_k7_the_seat_attack_snapshot_says_what_it_covers(self):
        np = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        step5 = np[np.index("## 5. Seat attack here"):np.index("## 6. First panel")]
        self.assertIn('find . -path ./.git -prune -o -type d -empty -print0 | rec > "$tmp/<when>/empty"', step5)
        self.assertIn('find "<gitdir>" "<wtdir>" -print | sort > "$tmp/<when>/gitnames"', step5)
        self.assertIn('"<gitdir>/index"', step5)
        self.assertIn("Not checked:", step5)

    def test_k8_the_repo_create_condition_is_scoped(self):
        np = read(os.path.join(ROOT, "skills", "bw-new-project", "SKILL.md"))
        step = np[np.index("## 2b. git and the first commit"):np.index("## 3. esc")]
        self.assertIn("The repo create does not depend on the commit check above.", step)
        self.assertIn("Skip it when the repo already has a remote.", step)

if __name__ == "__main__":
    unittest.main()
