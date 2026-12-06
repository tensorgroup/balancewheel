# Guard rule suggestions from marks (lead approvers, Phase D) — design

*Written 2026-12-05. Revised 2026-12-05 after the plan panel: the state-dir check moves to part 2,
globs and `~` are refused anywhere, literal denies cover every guard file and lock. Revised 2026-12-05 after the design panel (astra, opus, fable, kimi; flash absent):
v1 learns exact calls only, with no slots; learned rules have their own evidence-key part with a
generation; the gate and the broker share one snapshot. Revised 2026-12-06 for part 2, by Billy's
decision ("rule shadow"): an accepted rule first runs in rule shadow and acts only after its own
sampled marks; an accept changes no evidence key, so the guard's mode does not reset. The `learned`
key part and the generation are gone. Parent spec:
`docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, "Phase D".*

## Goal

The guard asks the judge about every gray call, and the user marks a sample of the judge's allows in
`bw guard review`. When the user marks the same exact call right again and again, the guard need not
pay a judge call for it each time. Phase D turns that evidence into a **suggested rule**. The user
accepts or rejects each suggestion in `bw guard review`. Nothing becomes a rule without that answer.

## Constraints (from the parent spec)

1. Only **sampled allows marked right** are evidence.
2. A learned shape **binds hosts, paths, and argument structure**.
3. A learned rule **earns its own evidence before it acts** (rule shadow). Changed 2026-12-06 by
   Billy's decision. Before, an accepted rule reset the promotion evidence of its key; a reset puts
   an acting guard back in shadow, where it stops nothing above the OS floor.
4. Suggestions first; **no automatic rules**.

## What v1 learns: exact calls

A learned rule is one exact argument vector: the program and each argument, as literal strings, in
order. It has no slots. Every value in the call (a path, a host, a URL, a number, a flag) must be the
same, byte for byte, or the rule does not match. This meets constraint 2 directly, and it adds no
reach beyond the judge: the judge saw only this call text, so an exact rule is a stored judge verdict
that the user confirmed.

The panel found that each proposed slot widened the rule past its evidence:

- a `<wt-path>` slot matched almost any token (`--force`, `owner/repo`, `example.com`), because a
  relative string always resolves inside the worktree;
- a `<url host=H>` slot left the path and query free (any repo on one host);
- an `<int>` slot turned "this PR" into "any PR".

Slots can come later, one command at a time, when real data shows which ones pay. The read-only
candidates report (below) gathers that data.

## Which calls are eligible

A call is eligible, for learning and for matching, only if all of these hold on the **original call
text** (not on the segments after the guard's own processing):

- `lex()` gives exactly one segment and no operator token: no `|`, `||`, `|&`, `&&`, `;`, `&`,
  `(`, `)`, newline, or redirection;
- no word holds an expansion (`$`, backtick) or an assignment prefix;
- the text holds no `#` (the lexer drops a comment, and the judge would see it), no `~` (the lexer
  expands it), and no glob character (`*`, `?`, `[`), quoted or not: the lexer keeps one quote flag
  per word, so a mixed word cannot be told apart, and refusing is cheap;
- the text holds no redaction marker (redaction changed it, so it is not the real call);
- the program is a bare lower-case name (not a path such as `./x` or `/usr/bin/x`; not `Python3`,
  which the default macOS volume runs as `python3` while the rules match case-sensitively), and not a
  shell reserved word or a builtin that changes the shell (`coproc`, `source`, `alias`, `trap`, ...);
- the program is not in the refused set (below);
- at most 12 arguments (the judge's size limit is met by every evidence row, because evidence needs
  a fresh judge verdict, and the judge refuses an input over its limit);
- the call's rules decision is `gray:unknown-command`. `gray:git-subcommand` is not learnable: an
  unknown git subcommand can be an alias, and a `!` alias runs a shell command.

A rule also binds the **project** and the **cwd relative to the worktree** of its evidence: one
profile can span projects, and a relative path means another file in another cwd. Phase D logs
`cwd_rel` (the cwd relative to the worktree, or `null` outside it) on each new row; a row without it
is not evidence. For matching, the live cwd must be inside the worktree, not in a nested repo
(`env.nested`), and equal to the rule's `cwd_rel`, in the rule's project.

v1 helps pi and Kimi leads. An agy shell call arrives as `cd <dir> && cmd`, which is two segments, so
no agy call is eligible in v1.

## The refused set

A deny list cannot be complete, so it is a floor, not a safety proof. Inside the OS floor, an exact
learned call can run lead-written code, as `make` and `npm run` in the allow grammar already can. The
refused set aims at programs that act outside the OS floor or the machine, or turn any argument into
code:

- wrappers: `command`, `builtin`, `exec`, `env`, `xargs`, `sudo`, `doas`, `timeout`, `nohup`, `nice`,
  `stdbuf`, `time`, `caffeinate`, `script`, `watch`, `parallel`;
- interpreters and shells that the rules do not already handle: `osascript`, `awk`, `gawk`, `mawk`,
  `nawk`, `php`, `lua`, `Rscript`, `deno`, `bun`, `tsx`, `ts-node`, `ksh`, `dash`, `fish`, `pwsh`, `csh`,
  `tcsh`;
- fetch-and-run and installers: `npx`, `uvx`, `bunx`, `pnpm`, `yarn`, `pip`, `pip3`, `pipx`, `uv`, `brew`;
- network and remote-effect tools: `ssh`, `scp`, `sftp`, `rsync`, `curl`, `wget`, `http`, `https`, `xh`,
  `aria2c`, `nc`, `ncat`, `netcat`, `socat`, `telnet`, `open`, `aws`, `gcloud`, `az`, `fly`, `vercel`,
  `helm`, `kubectl`;
- `gh` and `git` (the rules already decide their known subcommands; an unknown one is not learned).

## When a suggestion appears

The evidence is the decisions under the **current full evidence key** (profile, runtime, rules
version, policy digest, judge model, prompt hash, learned part) that are all of these:

- not a self-test, and allowed in fact (`review.allowed()`: a client timeout stopped the call);
- `source == "judge"`, with a fresh verdict: Phase D logs `judge_attempts` on each row, and a cache
  hit has 0 (a row without the field is not evidence);
- sampled, and marked right;
- eligible, with the same argument vector.

A suggestion needs at least **3** such decisions with distinct decision ids, from at least **2**
broker sessions. No decision of the same vector, under any key, may be stopped (a block, an ask, or a
judge stop) or marked wrong. A rejected vector is not offered again until a new marked-right allow of
it arrives after the rejection.

## Where it lives

`<state>/guard.jsonl` holds one new event type, `rule`:

```json
{"type": "rule", "v": 1, "id": "<12 hex>", "action": "accept" | "reject" | "forget",
 "argv": ["swiftlint", "lint", "--strict"], "project": "<project id>", "cwd_rel": ".",
 "key": ["<profile>", "<runtime>"], "evidence": ["<decision id>", "..."], "ts": 0}
```

`record.load()` validates each `rule` event against this schema and drops one that does not fit, with
a warning. A fold (`learn.rules()`) turns the events and the decision rows into each rule's state per
(profile, runtime): shadow, acting, revoked, or forgotten (see "Rule shadow"), and the rejected
vectors.

A lead must not be able to plant a `rule` event:

- Phase D adds last-position literal write denies in `lead_grants` on each guard state file and its
  `.lock`, as for `state/seats`, before the rename-node loop (a profile holds no regex rule, by an
  older test). bw's atomic writer makes its temp file with `mkstemp` (a random name, `O_EXCL`), so a
  link planted at a guessable temp name is never followed. A hard link from a write grant to the log is refused
  too: Seatbelt checks the link's source path (measured 2026-12-05 on sandbox-exec and nono).
- A guarded lead does not start when the state dir lies inside the project's git common dir (the one
  write grant that can hold it: `lead_grants` already refuses the worktree and every runtime write
  path), or when a guard file is a symlink or has another hard link (since part 1, code review). So no
  guarded session runs where a lead could have written the evidence. Part 2's runner and its accept in
  `bw guard review` make the same check before they trust a `rule` event.

## The evidence key

The evidence key does not change: `rules_version()` stays a hash of the deciding code, and the key
stays the six-part tuple of today. An accept, a forget, a revocation, and a rule's step from rule
shadow to acting change no key. So:

- a decision row written before part 2, and an acting entry in `guard-mode.json` or the offer file,
  still match;
- the gate does not demote on a learned-rule event;
- the eval key and the attack key do not change on a learned-rule event.

**Why no reset is safe here.** The gate's evidence measures the rules and the judge. A rule in rule
shadow changes no decision: the judge still decides, so the evidence stays a measure of the same
guard. A rule acts only after the user marked its own sampled shadow calls right. Once it acts, its
`allow:learned` decisions are allows of the guard under the same key: they join the sampled allows
and their own review pool, and a wrong mark on one is a false allow, which demotes an acting guard
(the gate's trigger of today) and revokes the rule.

## Rule shadow

A rule's state comes from the log, folded at load. It is not stored:

- **shadow** — accepted, and not forgotten or revoked, with fewer than its own marks (below);
- **acting** — accepted, and not forgotten or revoked, with its own marks;
- **revoked** — a stop or a wrong mark of the rule's vector (below);
- **forgotten** — a `forget` event.

**A rule's own marks.** Decision rows logged after the accept, with `learned_shadow` equal to the
rule's id, that are a fresh judge allow (`source == "judge"`, `judge_attempts >= 1`, allowed in fact),
sampled, and marked right. A rule acts when it has at least **3** of them with distinct ids, from at
least **2** broker sessions. The marks that made the suggestion do not count: they come from before
the accept.

**Revocation.** A rule is revoked, for good, when any real decision row logged after its accept, under
any key, has the rule's exact vector (by `eligible()` on the row's call text) and was stopped (a block,
an ask, or a judge stop, `review.allowed()` false) or is marked wrong (latest mark). The judge that
stops a call the shadow rule would allow is a disagreement, and the rule loses it. A revoked vector is
not suggested again. A redacted row cannot match: `eligible()` refuses it, so its call went to the
judge.

The step from shadow to acting takes effect at the next session start (the snapshot, below). The
user sees it in `bw guard learned` and in `bw status`.

## One snapshot per session

The runner folds the rules once, under the log lock, at session start: the acting vectors and the
shadow vectors for this profile, runtime, and project. It passes the snapshot to the broker. The gate
does not read it: no key part depends on it.

During a session, the broker checks for removals before it lifts a call. It reads only the log tail
from its last offset (its own appends move the size on every call, so a full re-read would cost each
call). A `forget` event for a rule in the snapshot removes it. A `mark` event with verdict `wrong`
makes the broker fold the whole log again, once, and remove every rule that is now revoked. The
broker's own stop of a vector in the snapshot removes that rule at once. The broker never adds a rule
or moves one from shadow to acting mid-session. A test runs the tail read against a large log inside
the client deadline.

## Matching

The lift is in the broker, after `rules.decide`, so the rules stay pure and `rules_version()` does
not depend on the learned set. It applies only when all of these hold:

- the call is a shell call, and the rules' decision is exactly `gray:unknown-command`;
- `eligible()` on the original command text gives an argument vector (one segment, no operator,
  expansion, glob, `#`, `~`, redaction marker, NUL, or other control character);
- the call's cwd is inside the worktree, not in a nested repo, and its `cwd_rel` equals the rule's;
- the session's project equals the rule's, and the session's profile and runtime equal the rule's key;
- the vector equals a vector in the snapshot.

An **acting** rule gives `allow:learned`: no judge call, `source` `learned`, `decision` `allow`, and
the row adds `learned_id` (the accept event id). A **shadow** rule changes nothing: the judge
decides as before, and the row adds `learned_shadow` (the accept event id).

A learned allow cannot hide a block or an ask: the call has exactly one segment, and its rules
decision was the learnable gray.

## The accept check

Before an accept is written, review runs two checks and refuses the accept if either fails:

- the eval set, with the candidate rule added as acting: no eval call may change to an allow;
- a matcher pass over every logged decision, under any key, that was stopped or marked wrong: none
  may have the candidate's vector. A redacted row counts as a match, because its real text is
  unknown.

The log has no cwd and no file state, so bw cannot replay old decisions through `decide`. With
exact vectors this matcher pass is what a replay would show.

Review and the runner also refuse to trust a `rule` event when the state dir lies inside the
project's git common dir, or a guard file is a symlink or has another hard link (the guarded-start
check of part 1).

## Review of learned allows

Two new review pools, each with at least one pick in each review while any is unmarked:

- **rule shadow:** unmarked rows with `learned_shadow`. They are judge allows too; a sample from this
  pool is what lets a rule act.
- **learned:** unmarked `allow:learned` rows.

`allow:learned` rows count in the gate's summary as sampled allows (not as judge allows). A wrong
mark on one, or a later wrong mark (also by `--remark`) on any row with the rule's vector, revokes the
rule; the revocation comes from the mark itself, so no `forget` event is needed. A wrong mark on an
`allow:learned` row is also a false allow, so an acting guard demotes at the next start, with the
false-allow cooldown.

## The user's steps

`bw guard review`, after the marks:

```
Suggested rule 1 of 2 for product/pi (project app, cwd .)
  swiftlint lint --strict
  from 4 sampled judge allows marked right, 3 sessions, none stopped or marked wrong:
    a1b2c3d4e5f6  2026-12-04  swiftlint lint --strict
    ...
  Accept: the rule starts in rule shadow. The judge still decides this call, and bw notes that the
  rule would allow it. When 3 of those calls are sampled and marked right, from 2 sessions, the rule
  acts: this exact call then runs without a judge call. A stop or a wrong mark of this call revokes
  the rule. The guard's mode and evidence do not reset.
[a]ccept / [r]eject / [s]kip / [q]uit:
```

Each argument is shown with `shlex.quote`, then through `safe()`, which also escapes every character
in Unicode category `Cf` (bidi overrides, zero-width characters).

- `bw guard learned` lists the rules per key with their state (shadow with n/3 marks, acting,
  revoked, forgotten).
- `bw guard learned --candidates` is read-only: it lists the vectors that would be suggested, the
  groups of near-identical vectors that differ in one argument, and a count of the refused calls by
  reason. It works with no rules and no marks, and it is the data for any slot later.
- `bw guard forget <id>` removes a rule (a `forget` event).
- `bw status` shows a count of rules per state for each guarded profile.

## Reach today

On 2026-12-05 the author's own state holds no guard log: zero decisions, zero marks, so zero evidence.
Phase D learns nothing until guarded leads have run and been reviewed. That is why v1 is small, and why
the candidates report ships with it.

## Delivery

Two pull requests:

1. **Data first, no change to any decision:** the `judge_attempts` and `cwd_rel` row fields, write
   denies on the guard files and their locks, an atomic writer with a random temp name,
   `rule` event validation, and `bw guard learned --candidates`. The state-dir check moves to part 2,
   where the runner and review first use a learned rule; this slice acts on none. Rows without the new fields are not evidence, so this ships first
   and starts to gather data.
2. **Learned rules:** rule shadow, the lift, the snapshot, the accept flow and check, the two review
   pools, revocation, and the gate's count of `allow:learned`. The fuzz invariant is written first.

The write denies change `lead_grants`, which resets the containment passes for every lead; the guard
code change resets the guard passes. Each pull request is attacked after its last commit.

## Tests

- Eligibility: each refusal (operators, `(`, newline, NUL and other control characters, expansion,
  glob, `#`, redaction marker, path program, refused set, `gray:git-subcommand`, argument cap).
- Matching: an exact vector matches; one changed byte, one added or removed argument, another project
  or profile, or a cwd outside the worktree or in a nested repo does not; `allow:learned` reaches the
  log with `learned_id`; a shadow match reaches the judge and the log with `learned_shadow`.
- A fuzz invariant, written first, in two halves: with any set of shadow rules, no decision changes;
  with any set of acting rules, a decision changes only from `gray:unknown-command` to
  `allow:learned`, and only on an exact eligible match.
- Suggestions: 2 decisions no; 3 from 1 session no; a cache hit is not evidence; a stop or a wrong
  mark of the vector under any key vetoes it; a rejected vector returns only after a new allow.
- Rule shadow: 2 own marks stay shadow; 3 from 1 session stay shadow; 3 from 2 sessions act; marks
  from before the accept do not count; a cache hit does not count; a judge stop or a wrong mark of the
  vector after the accept revokes, under any key.
- Evidence key: an accept, a forget, a revocation, and the step to acting change no key; an acting
  `guard-mode.json` entry from before part 2 stays acting.
- Snapshot: a forget during a session stops the rule; a wrong mark during a session stops it; nothing
  is added or moved to acting mid-session; the tail read of a large log fits the client deadline.
- The accept check refuses a candidate that matches a stop, a wrong mark, or a redacted stop row.
- A wrong mark on `allow:learned` revokes the rule, and an acting guard demotes at the next start with
  the false-allow cooldown.
- The review pools pick a shadow row and a learned row while one is unmarked.
- Learned rules are refused when the state dir is inside a write grant.
- The review flow with scripted stdin: accept, reject, skip, quit; the display escapes `Cf` characters.

## Non-goals

- No automatic rules, no rule without the user's answer.
- No slots in v1.
- No learning from rule allows, unsampled marks, cache hits, or read, write, and MCP tools.
