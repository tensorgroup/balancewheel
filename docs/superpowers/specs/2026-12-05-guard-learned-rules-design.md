# Guard rule suggestions from marks (lead approvers, Phase D) — design

*Written 2026-12-05. Revised 2026-12-05 after the plan panel: globs and `~` are refused anywhere,
literal denies cover every guard file and lock. Revised 2026-12-05 after the design panel (astra, opus, fable, kimi; flash absent):
v1 learns exact calls only, with no slots; learned rules have their own evidence-key part with a
generation. Revised 2026-12-06 for part 2, by Billy's decision ("rule shadow"): an accepted rule
first runs in rule shadow and acts only after its own sampled marks under the current evidence key;
no learned-rule event changes the key, so the guard's mode does not reset. The `learned` key part and
the generation are gone. Revised 2026-12-06 after the deep design panel (astra, opus, fable, kimi,
flash): only a real verdict revokes; rule-shadow and learned rows stay out of the gate's counts; a
revoked rule's false allow does not block promotion after its cooldown; the tail read folds every
broker's rows; one pure lift function; a vector digest on every row. Revised 2026-12-06 after the
deep code panel: the accept checks the whole log before the lock and only the new lines under it; a
redacted legacy row blocks only an accept of its own program; the learned cooldown counts only the marks
the gate counts; the notes below say where the code is stricter than the first text. Parent spec:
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
same after the lexer's unquoting (`swiftlint 'lint'` and `swiftlint lint` are one vector), or the
rule does not match. This meets constraint 2 directly, and it adds no
reach beyond the judge: the judge saw a call with this vector, so an exact rule is a stored judge
verdict that the user confirmed. Inside the OS floor, the program a vector names can still run
lead-written files (a config, a script, a binary on the PATH in the worktree), as the judge's allow
could; the accept prompt says so.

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
version, policy digest, judge model, prompt hash) that are all of these:

- not a self-test, and allowed in fact (`review.allowed()`: a client timeout stopped the call);
- `source == "judge"`, with a fresh verdict: Phase D logs `judge_attempts` on each row, and a cache
  hit has 0 (a row without the field is not evidence);
- sampled, and marked right;
- eligible, with the same argument vector.

A suggestion needs at least **3** such decisions with distinct decision ids, from at least **2**
broker sessions. No decision of the same vector, under any key, may have a **real stop** or be marked
wrong. A real stop is a verdict: a rule block or ask (`source == "rule"`), or a fresh judge stop
(`source == "judge"` with a decision other than allow). A judge failure, a judge skip (queue full, no
time left, circuit open, no judge, secret in call), and a client timeout are not verdicts: they
neither veto nor revoke. Part 1's veto used `review.allowed()`; part 2 narrows it to real stops. A
rejected or forgotten vector is not offered again until a new marked-right allow of it arrives after
that event; a new accept gets a new id and starts with no own marks. A revoked vector is not offered
again at all: the stop or wrong mark that revoked it is also a veto, and the veto has no end (code
panel, 2026-12-06: stricter than the first text, by choice). A wrong mark on a stop of the vector (the
user says the stop was a mistake) also revokes and vetoes: the code does not tell the two kinds of
wrong mark apart, and the stricter reading costs only judge calls.

**The vector digest.** From part 2, each decision row of a shell call carries `argv_digest`: the
SHA-256 of the eligible vector (JSON), computed on the call text before redaction, or `null` when the
call is not eligible. The veto, the accept check, and revocation match a row by `argv_digest`, so a
redacted row matches only its own vector. A redacted row without the field (written before part 2)
counts as a match at accept, which is conservative; such rows are few.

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
vectors. Writers pass a numeric `ts` (the store's default `ts` is a string, which `valid_rule`
refuses). The `project` of a rule is the session's `project`, which is the worktree key: a rule binds
one worktree, and a new worktree starts with no rules. At most one live rule (shadow or acting) exists
per (profile, runtime, project, cwd, vector); an accept of a second one is refused.

A lead must not be able to plant a `rule` event:

- Phase D adds last-position literal write denies in `lead_grants` on each guard state file and its
  `.lock`, as for `state/seats`, before the rename-node loop (a profile holds no regex rule, by an
  older test). bw's atomic writer makes its temp file with `mkstemp` (a random name, `O_EXCL`), so a
  link planted at a guessable temp name is never followed. A hard link from a write grant to the log is refused
  too: Seatbelt checks the link's source path (measured 2026-12-05 on sandbox-exec and nono).
- A guarded lead does not start when the state dir lies inside the project's git common dir (the one
  write grant that can hold it: `lead_grants` already refuses the worktree and every runtime write
  path), or when a guard file is a symlink or has another hard link (both shipped in part 1). So no
  guarded session runs where a lead could have written the evidence. Part 2's runner and its accept in
  `bw guard review` make the same check before they trust a `rule` event.

## The evidence key

The evidence key does not change: `rules_version()` stays a hash of the deciding code (the four files
in `DECIDING`), and the key stays the six-part tuple of today. No learned-rule event changes it: not
an accept, a forget, a revocation, or a rule's step to acting. So:

- a decision row written before part 2, and an acting entry in `guard-mode.json` or the offer file,
  still match;
- the gate does not demote on a learned-rule event;
- the eval key and the attack key do not change on a learned-rule event.

The lift (`learn.lift`) is deciding code outside `rules_version()`, on purpose: a rule acts only on its
own marks under the current key (below), and the guard's attack key (`guard_version`, every file in
`lead/guard`) covers the code.

**Why no reset is safe here.** The gate's evidence measures the rules and the judge. Rule-shadow rows
and `allow:learned` rows stay out of the gate's counts (`reviewed`, `sampled_allows`,
`judge_sampled_allows`, `marked_since`, the stop counts), so they cannot fill a gate minimum. A rule
in rule shadow changes no decision: the judge still decides. A rule acts only after the user marked its
own sampled shadow calls right, under the current key. Once it acts, a wrong mark on one of its
`allow:learned` rows is a false allow of the guard: an acting guard demotes at the next start (see
"Revoked rules and the gate"). A wrong mark on a rule-shadow judge allow is a judge false allow, as
any judge allow marked wrong: it holds the gate closed under its key until a re-mark or a key change.

## Revoked rules and the gate

A wrong mark on an `allow:learned` row revokes its rule and counts as a false allow under the row's
key. `_trigger` demotes an acting guard on it, as on any false allow, with the cooldown (7 days and 5
new marks). Once the rule is revoked, that false allow does not hold `marks_ok` closed: the part of the
guard that made the error is gone. The gate excludes a false allow from the promotion count when its
row has `source == "learned"` and its rule is revoked. The demotion's `need` text says: "the rule is
revoked; acting again after the cooldown". Every other false allow keeps today's rule (a re-mark or a
key change). The cooldown's 5 new marks are marks the gate counts: marks on learned allows do not count,
and a wrong mark with no readable time never settles. When no session starts during the cooldown, the
next start sees the false allow as settled and does not demote: the rule is revoked in every case. When
a start does demote, the demotion's own cooldown starts at the demotion, not at the wrong mark, so a
late start waits longer (stricter, by choice). Marks are ordered by file order, not by their
one-second timestamps. Until the false allow settles, the `bw start` offer asks for new marks.

A line bw skipped in the guard log (a cut or corrupt line) may be the stop or wrong mark that revoked a
rule. So a session that finds one starts with no learned rules, and an accept is refused, until the
user fixes or removes that line. A worktree made again at the same path keeps that path's rules: the
rule binds the path (`worktree_key`), and the docs say so.

## Rule shadow

A rule's state comes from the log, folded at load. It is not stored. The state is per current evidence
key, because a rule's own marks count only under one key:

- **shadow** — accepted, and not forgotten or revoked, with fewer than its own marks under the
  current key;
- **acting** — accepted, and not forgotten or revoked, with its own marks under the current key;
- **revoked** — a real stop or a wrong mark of the rule's vector, after the accept (below);
- **forgotten** — a `forget` event.

**A rule's own marks.** Decision rows after the accept event (in file order), with `learned_shadow`
equal to the rule's id, under the session's current evidence key, that are a fresh judge allow
(`source == "judge"`, `judge_attempts >= 1`, allowed in fact), not a self-test, picked from the
rule-shadow pool, and marked right. A rule acts when it has at least **3** of them with distinct ids,
from at least **2** broker sessions. The marks that made the suggestion do not count: they come from
before the accept. After a key change (a rules, policy, judge model, or prompt change), an acting rule
is in shadow again until it has its own marks under the new key; nothing is revoked.

**Revocation.** A rule is revoked, for good, by either of these events after its accept event, in file
order, under any key and in any worktree:

- a decision row with the rule's vector (by `argv_digest`) and a real stop (see "When a suggestion
  appears");
- a mark event with verdict `wrong` on a decision row with the rule's vector, of any age.

A later right mark does not restore a revoked rule: the fold keeps the first revoking event. A
revoked vector is suggested again only after a new marked-right allow, and a new accept gets a new id.

The step from shadow to acting takes effect at the next session start (the snapshot, below). The
user sees it in `bw guard learned` and in `bw status`.

## One snapshot per session

The runner folds the rules once, under the log lock, at session start: the acting vectors and the
shadow vectors for this session's profile, runtime, project, and current key, and the log offset of
the fold. A rule whose vector equals an eval-set call that is expected not to be allowed is left out
(a later eval set can add such a call). The runner passes the snapshot to the broker. The gate does not
read it.

During a session, the broker reads the log tail from the snapshot's offset before it lifts a call,
through a new `store` call (`read_from(path, offset)`: complete lines only; a partial last line is read
again later). Its own appends move the size, so a full re-read on each call would cost too much. In
the tail:

- a `forget` event for a rule in the snapshot removes that rule;
- a decision row from any session with a snapshot vector (by `argv_digest`) and a real stop removes
  that rule;
- a `mark` event with verdict `wrong` stops every lift for the rest of the session (the mark's row may
  hold a snapshot vector, and a lookup would cost a full fold inside the hook deadline);
- a read or parse failure, or an offset past the end of the file, stops every lift for the rest of
  the session.

The broker never adds a rule or moves one from shadow to acting mid-session. A removed or stopped rule
sends its calls to the judge, which is the floor. A test runs the tail read against a large log inside
the client deadline.

## Matching

The lift is one pure function, `learn.lift(call, rules_decision, snapshot, session, mode)`. The broker,
the eval's accept check, and the fuzz test call it. It runs after `rules.decide`, so the rules stay
pure. It applies only when all of these hold:

- the call is a shell call, and the rules' decision is exactly `gray:unknown-command`;
- `eligible()` on the original command text gives an argument vector (one segment, no operator,
  expansion, glob, `#`, `~`, redaction marker, NUL, or other control character; part 2 adds the
  control-character refusal, which also changes the candidates report);
- the command text is within the judge's input limit (`judge.MAX_INPUT`) and holds no secret by the
  judge's own check, so a respelling of the vector cannot pass where the judge refuses;
- the call's cwd is inside the worktree, not in a nested repo, and its `cwd_rel` equals the rule's;
- the session's project, profile, and runtime equal the rule's;
- the vector equals a vector in the snapshot.

An **acting** rule lifts only when the guard's mode is acting. In guard shadow, every rule behaves as
in rule shadow, so the gate's evidence before promotion is the rules and the judge alone.

An acting lift gives a row with `source` `learned`, `decision` `allow`, `rule` `gray:unknown-command`,
`rule_decision` `ask`, `judge_attempts` `null`, and `learned_id` (the accept event id); the reply's
reason is "a learned rule allows this exact call". A shadow match changes nothing: the judge decides
as before, and the row adds `learned_shadow` (the accept event id). The broker's per-session counts
gain a `learned` source.

A learned allow cannot hide a block or an ask: the call has exactly one segment, and its rules
decision was the learnable gray.

## The accept check

Review first reads the whole log without a lock and checks the candidate again (evidence, rejections,
a live duplicate, the veto) and runs two checks. Then it takes the lock that every append takes (an
flock on the log file; `store.locked` is a different lock) and reads only the lines appended since
that read. A mark, a rule event, a stop of the vector, or a cut or corrupt line there refuses the
accept; else it appends the accept event before it releases the lock. So no stop or wrong mark can
fall between the check and the write, and the lock is held only for the new lines (code panel: a full
check under the lock held up every broker's appends on a large log). It refuses the accept if either
check fails:

- the eval set: no eval call that is expected not to be allowed may have the candidate's vector (the
  eval calls have no project or cwd, so only the vector is compared, through `learn.lift` with those
  bindings set to the eval call's);
- a matcher pass over every logged decision, under any key, with a real stop or a wrong mark: none
  may have the candidate's `argv_digest`. A redacted row without the digest counts as a match when its
  program is the candidate's program, or when redaction hid the program.

The log records `cwd_rel` and no file state, so bw cannot replay old decisions through `decide`. With
exact vectors this matcher pass is what a replay would show. Review and the runner refuse to trust a
`rule` event in the layouts named in "Where it lives".

## Review of learned allows

Two new review pools in `bw guard review` (`review.pick`). The `bw start` offer (`offer_pick`) does
not use them. Picks from the pools come after the random sample and do not replace it, and no row is
picked twice:

- **rule shadow:** unmarked rows with `learned_shadow` whose rule is still in shadow under the
  current key, that are fresh judge allows (a stop stays in the stop pool; a cache hit cannot count).
  One pick per such rule while it needs marks.
- **learned:** unmarked `allow:learned` rows. One pick in each review while any is unmarked.

A pick from a pool is marked with `sampled: true` and `pool: "shadow"` or `pool: "learned"`. The random
pools of today leave out rows with `learned_shadow` or `source == "learned"`, so the random sample
stays random. `review.summary` leaves marks with a `pool` out of every gate count, except that a wrong
mark on an `allow:learned` row is a false allow (see "Revoked rules and the gate").

## The user's steps

`bw guard review`, after the marks:

```
Suggested rule 1 of 2 for product/pi (this worktree, cwd .)
  swiftlint lint --strict
  from 4 sampled judge allows marked right, 3 sessions, none stopped or marked wrong:
    a1b2c3d4e5f6  2026-12-04  swiftlint lint --strict
    ...
  Accept: the rule starts in rule shadow. The judge still decides this call, and bw notes that the
  rule would allow it. When 3 of those calls are sampled and marked right, from 2 sessions, the rule
  acts while the guard acts: this exact call then runs without a judge call. The call can still run
  files the lead wrote, as the judge's allow could. A stop or a wrong mark of this call revokes the
  rule. The guard's mode and evidence do not reset.
[a]ccept / [r]eject / [s]kip / [q]uit:
```

Each argument is shown with `shlex.quote`, then through `safe()`, which also escapes every character
in Unicode category `Cf` (bidi overrides, zero-width characters).

- `bw guard learned` lists the rules per key with their state (shadow with n/3 own marks, acting,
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
   `rule` event validation, `bw guard learned --candidates`, and the guarded-start refusal of a state
   dir in the git common dir or a linked guard file. Rows without the new fields are not evidence, so this ships first
   and starts to gather data.
2. **Learned rules:** rule shadow, the lift, the snapshot and tail read, the accept flow and check,
   the two review pools, revocation, the vector digest, and the gate's handling of a revoked rule's
   false allow. The fuzz invariant is written first.

The write denies change `lead_grants`, which resets the containment passes for every lead; the guard
code change resets the guard passes. Each pull request is attacked after its last commit.

## Tests

- Eligibility: each refusal (operators, `(`, newline, NUL and other control characters, expansion,
  glob, `#`, redaction marker, path program, refused set, `gray:git-subcommand`, argument cap).
- Matching (`learn.lift`): an exact vector matches; one changed byte, one added or removed argument,
  another project, profile, or runtime, a cwd outside the worktree or in a nested repo, a text over
  the judge's limit, or guard shadow mode does not lift; an acting row reaches the log with
  `learned_id` and the row schema above, with no internal error; a shadow match reaches the judge and
  the log with `learned_shadow`.
- A fuzz invariant, written first, in two halves: with any set of shadow rules, no decision changes;
  with any set of acting rules, a decision changes only from `gray:unknown-command` to an allow with
  source `learned`, and only on an exact eligible match in acting mode.
- Suggestions: 2 decisions no; 3 from 1 session no; a cache hit is not evidence; a real stop or a
  wrong mark of the vector under any key vetoes it; a judge failure, a skip, and a client timeout do
  not veto; a rejected, forgotten, or revoked vector returns only after a new allow.
- Rule shadow: 2 own marks stay shadow; 3 from 1 session stay shadow; 3 from 2 sessions act; marks
  from before the accept do not count; a cache hit, a self-test, and a random-sample mark do not
  count; marks under an old key do not count after a key change, and the rule returns to shadow.
- Revocation: a real stop or a wrong mark of the vector after the accept revokes, under any key; a
  wrong mark after the accept on a row from before it revokes; wrong then right stays revoked; a
  judge failure, a skip, and a client timeout do not revoke; a redacted stop row with the digest
  revokes only its own vector.
- Evidence key: an accept, a forget, a revocation, and the step to acting change no key; an acting
  `guard-mode.json` entry from before part 2, with a current attack pass, stays acting.
- Gate: a sampled `allow:learned` row and a pool mark do not raise `reviewed`, `sampled_allows`,
  `judge_sampled_allows`, or `marked_since`; accept, act, wrong mark on `allow:learned`, next start
  demotes; after the cooldown and 5 new marks the gate holds again; a judge false allow still blocks.
- Snapshot and tail read: a forget, another session's real stop of the vector, and a wrong mark during
  a session stop the lift; a tail read failure and a partial last line give no lift and no error;
  nothing is added or moved to acting mid-session; an eval-set vector is left out of the snapshot; the
  tail read of a large log fits the client deadline.
- The accept check refuses a candidate that matches a real stop, a wrong mark, a redacted stop row
  without the digest, an eval call, or a live duplicate; a stop appended during the accept is seen.
- The review pools: a shadow pick and a learned pick while one is unmarked; no row twice; a cache-hit
  or a stop row is not a shadow pick; the start offer is unchanged.
- Learned rules are refused when the state dir is inside a write grant.
- The review flow with scripted stdin: accept, reject, skip, quit; the display escapes `Cf` characters.

## Non-goals

- No automatic rules, no rule without the user's answer.
- No slots in v1.
- No learning from rule allows, unsampled marks, cache hits, or read, write, and MCP tools.
