# Guard rule suggestions from marks (lead approvers, Phase D) — design

*Written 2026-12-05. Revised 2026-12-05 after the plan panel: the state-dir check moves to part 2,
globs and `~` are refused anywhere, literal denies cover every guard file and lock. Revised 2026-12-05 after the design panel (astra, opus, fable, kimi; flash absent):
v1 learns exact calls only, with no slots; learned rules have their own evidence-key part with a
generation; the gate and the broker share one snapshot. Parent spec:
`docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, "Phase D".*

## Goal

The guard asks the judge about every gray call, and the user marks a sample of the judge's allows in
`bw guard review`. When the user marks the same exact call right again and again, the guard need not
pay a judge call for it each time. Phase D turns that evidence into a **suggested rule**. The user
accepts or rejects each suggestion in `bw guard review`. Nothing becomes a rule without that answer.

## Constraints (from the parent spec)

1. Only **sampled allows marked right** are evidence.
2. A learned shape **binds hosts, paths, and argument structure**.
3. A learned rule **changes the rules version, which resets the promotion evidence** for that key.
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
a warning. It folds the events into the rules in force per (profile, runtime), the rejected vectors,
and a **generation** per key: the count of effective accept and forget events for that key, plus
revocations by a wrong mark (below). The generation only goes up.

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

`rules_version()` stays a hash of the deciding code. A new part, `learned`, joins the evidence key in
`record.evidence_key` and `gate.current_key`: `"<generation>:<digest of the rules in force>"`. While a
key has no `rule` events, the part is left out and the key stays the six-part tuple it is today. So the
upgrade changes no key: a decision row written before Phase D, and an acting entry in
`guard-mode.json` or the offer file, still match (a test pins an entry written by the old code).

- Accept and forget change the generation, so they reset the promotion evidence (constraint 3). The
  generation only goes up, so forgetting the only rule does not bring back the evidence from before
  the accept.
- The eval key does not change. The eval scores the base rules; the accept check (below) runs the
  eval set with the candidate rule.
- The attack key uses `guard_version`, not `rules_version`, so an accept does not reset attack passes.

**The cost of a reset.** A key change demotes an acting guard to shadow at the next start, and in
shadow the broker allows every call, also a rule block; only the OS floor stays. Re-promotion needs the
gate's full counts again. The accept prompt says this plainly. The panel proposed two other ways that
need a change to the parent spec, so they are open questions for Billy:

- a new rule starts in "rule shadow": it logs a would-be `allow:learned`, still sends the call to the
  judge, and acts only after its own sampled marks, so the key changes later;
- a scoped reset: the old evidence stays, minus the rows that the new rule matches.

## One snapshot per session

The runner loads the learned snapshot (the vectors in force and the generation) once, under the log
lock, and passes the same snapshot to `gate.decide` and to the broker's `RuleContext`. `decide` stays
pure. If the generation changed between the gate and the broker start, the session runs in shadow.

During a session, the broker checks for removals before it lifts a call: it reads only the log tail
from its last offset (its own appends move the size on every call, so a full re-read would cost each
call), and only removes rules. A forget or a revocation stops a learned rule at once. It never adds a
rule mid-session. A row keeps the session's `learned` part after a removal: fewer rules in force only
sends more calls to the judge, so the evidence under that key stays honest. A test runs the tail read
against a large log inside the client deadline.

## Matching

The lift happens in `_shell_judge`, after its post-processing (like `allow:panel-wait`), and only when
the whole call is one eligible segment, the only decision is `gray:unknown-command`, and the argument
vector equals a vector in force. The decision is `allow:learned`. The row keeps that rule string and
adds `learned_id` (the accept event id) and the generation.

A learned allow cannot hide a block or an ask: the call has exactly one segment, and its decision
was the learnable gray.

## The accept check

Before an accept is written, review runs two checks and refuses the accept if either fails:

- the eval set, with the candidate rule added: no eval call may change to an allow;
- a matcher pass over every logged decision, under any key, that was stopped or marked wrong: none
  may have the candidate's vector. A redacted row counts as a match, because its real text is
  unknown.

The log has no cwd and no file state, so bw cannot replay old decisions through `decide`. With
exact vectors this matcher pass is what a replay would show.

## Review of learned allows

`allow:learned` decisions get their own review pool, with at least one pick in each review while
any is unmarked. A wrong mark on an `allow:learned` decision, or a later wrong mark (also by
`--remark`) on any decision with a learned vector, revokes that rule. The revocation comes from the
mark itself, so it holds even when no `forget` event is written. The revocation raises the generation,
so the key changes; `_trigger` then checks the false allows under the **stored** key before it reports
"the evidence key changed", so the false-allow cooldown applies. This applies to every key change, not
only to Phase D. A test pins empty → accept → wrong mark on `allow:learned` → next start. A vector revoked by a wrong mark is not suggested again.

## The user's steps

`bw guard review`, after the marks:

```
Suggested rule 1 of 2 for product/pi (project app, cwd .)
  swiftlint lint --strict
  from 4 sampled judge allows marked right, 3 sessions, none stopped or marked wrong:
    a1b2c3d4e5f6  2026-12-04  swiftlint lint --strict
    ...
  Accept: this exact call runs without a judge call. The evidence for product/pi resets: the guard
  goes back to shadow, where it stops nothing above the OS sandbox, until the gate passes again.
[a]ccept / [r]eject / [s]kip / [q]uit:
```

Each argument is shown with `shlex.quote`, then through `safe()`, which also escapes every character
in Unicode category `Cf` (bidi overrides, zero-width characters).

- `bw guard learned` lists the rules in force per key, with their generation.
- `bw guard learned --candidates` is read-only: it lists the vectors that would be suggested, the
  groups of near-identical vectors that differ in one argument, and a count of the refused calls by
  reason (so real data shows what the refused set and the eligibility rules leave out). It works with no rules and no marks,
  and it is the data for any slot later.
- `bw guard forget <id>` removes a rule (a `forget` event; the generation goes up).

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
2. **Learned rules:** the lift, the `learned` key part, the snapshot, the accept flow and check, the
   review pool, revocation, and the gate change. The fuzz invariant is written first.

The write denies change `lead_grants`, which resets the containment passes for every lead; the guard
code change resets the guard passes. Each pull request is attacked after its last commit.

## Tests

- Eligibility: each refusal (operators, `(`, newline, expansion, glob, `#`, redaction marker, path
  program, refused set, `gray:git-subcommand`, argument cap).
- Matching: an exact vector matches; one changed byte, one added or removed argument, or a cwd outside
  the worktree or in a nested repo does not; `allow:learned` survives `_shell_judge` and reaches the
  log with `learned_id`.
- A fuzz invariant: with any learned set, a decision changes only from `gray:unknown-command` to
  `allow:learned`, and only on an exact eligible match.
- Suggestions: 2 decisions no; 3 from 1 session no; a cache hit is not evidence; a stop or a wrong
  mark of the vector under any key vetoes it; a rejected vector returns only after a new allow.
- Evidence key: accept and forget change it; empty → accept → forget does not restore the first
  key; a row with no `learned` field keeps its key.
- Snapshot: the gate and the broker get the same snapshot; a forget during a session stops the rule;
  nothing is added mid-session.
- The accept check refuses a candidate that matches a stop, a wrong mark, or a redacted stop row.
- A wrong mark on `allow:learned` revokes the rule and the gate applies the false-allow cooldown.
- The state files and the lock are write-denied with a state dir inside a write grant; learned rules
  are refused when the state dir is inside a write grant.
- The review flow with scripted stdin: accept, reject, skip, quit; the display escapes `Cf` characters.

## Non-goals

- No automatic rules, no rule without the user's answer.
- No slots in v1.
- No learning from rule allows, unsampled marks, cache hits, or read, write, and MCP tools.
