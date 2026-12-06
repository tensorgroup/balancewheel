# Guard rule suggestions from marks (lead approvers, Phase D) — design

*Written 2026-12-05. Status: draft for the design panel. Parent spec:
`docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, "Phase D".*

## Goal

The guard asks the judge about every gray call, and the user marks a sample of the judge's allows in
`bw guard review`. When the same kind of call is allowed and marked right again and again, the user
should not have to pay a judge call for it each time. Phase D turns that evidence into a **suggested
rule**. The user accepts or rejects each suggestion in `bw guard review`. Nothing becomes a rule
without that answer.

## Constraints (from the parent spec)

1. Only **sampled allows marked right** are evidence. A stop marked right is a correct stop, not
   evidence for an allow. An allow the user picked by hand (not sampled) is not evidence: the sample
   is what makes the rate honest.
2. A learned shape **binds hosts, paths, and argument structure**. It never widens to "any args".
3. A learned rule **changes the rules version**, which resets the promotion evidence for that key.
4. Suggestions first; **no automatic rules**.

## Scope of v1

- **Shell calls only, and only a whole call that is one segment** with no redirection, pipe,
  `&&`, `;`, or `&`. The match scope equals the evidence scope: a learned shape never matches one
  segment inside a longer call. A learned rule can lift such a call whose rules decision is
  `gray:unknown-command` or `gray:git-subcommand` to `allow:learned`. It never changes a
  block or an ask, and it never lifts any other gray (`gray:unexpanded`, `gray:interpreter`,
  `gray:eval`, `gray:subshell`, `gray:outside-write`, `gray:redirect`, and the rest stay gray). In
  `_segment`, block and ask run first, so a learned allow cannot hide them.
- Not in v1: read and write tools (their allow already covers the worktree; outside it stays gray),
  MCP tools, and Codex or Claude leads (they have native judges).

## The shape

A shape is the program name plus one slot per argument, in order. It is built from the decision's
logged `call` text with the guard's own lexer (`lead/guard/lexer.py`).

| Token | Slot | Matches at decide time |
|---|---|---|
| a relative path: no leading `/` or `~`, no `..` part, has `/` or a `.ext` | `<wt-path>` | a path whose real path is inside the worktree and not in a git dir or a secret path |
| an `http(s)://` URL | `<url host=H>` | a URL with exactly host `H` (no userinfo, no port change) |
| anything else | the exact literal | the same literal |

Refused shapes (never suggested):

- more than one segment, or any redirection, pipe, `&&`, `;`, or background `&`;
- any unexpanded word, assignment, glob, or a program given by path (`./x`, `/usr/bin/x`);
- a program in a deny set: interpreters and shells (`python*`, `node`, `perl`, `ruby`, `sh`, `bash`,
  `zsh`), `env`, `xargs`, `sudo`, `ssh`, `scp`, `rsync`, `curl`, `wget`, `nc`, `open`, and every
  program a block or ask rule names (`git push`, `gh release`, deploy commands);
- a call text that redaction changed (it holds a redaction marker);
- more than 12 arguments.

**Open question for the panel: an `<int>` slot.** It would let `gh pr view 12` evidence cover
`gh pr view 13`. It also widens `gh pr merge 12` to every PR and `kill 123` to every process, so the
default is off: integers are literals in v1.

Flags are literals, so `gh pr view <int> --json title` does not match `gh pr view <int> --json body`
and does not match `gh pr view <int> --web`. The argument count is exact.

## When a suggestion appears

For one key (profile, runtime), over decisions with `mark.verdict == "right"`, `mark.sampled == true`,
`decision == "allow"`, `source == "judge"`, `kind == "shell"`, and a learnable gray rule:

- at least **3** such decisions with the same shape,
- from at least **2** sessions,
- and **no** decision of the same shape, in any key, was marked wrong or was stopped by the judge.

A shape the user rejected is not offered again until a new marked-right allow of it arrives after the
rejection (so the count restarts).

## Where it lives

The guard log, `<state>/guard.jsonl`, is already bw-owned and unreadable to every lead. Phase D adds
one event type to it, `rule`:

```json
{"type": "rule", "id": "<12 hex>", "action": "accept" | "reject" | "forget",
 "shape": {"program": "gh", "args": ["pr", "view", {"slot": "int"}, "--json", "title"]},
 "key": ["<profile>", "<runtime>"], "evidence": ["<decision id>", ...], "ts": 0}
```

`record.load()` folds these into `learned` (the accepted shapes still in force) and `rejected`. One
store, append-only, so `lead/improve.py` and the dashboard can read what was learned and when.

A learned rule applies to its key only (the same profile and runtime), because the evidence came from
that key's judge and marks.

## The call text

The broker logs `call` as `redact(call_text(call))`: the full command, with no length cap and no
prefix (checked in `lead/guard/broker.py` and `lead/guard/judge.py`, 2026-12-05). A shape is built
only when the logged text lexes to exactly one segment and holds no redaction marker. The row holds
no cwd, so a `<wt-path>` slot is built from the text alone and checked against the worktree at decide
time.

## Accept-time replay

Before an accept is written, `bw guard review` replays the decisions of the key with the candidate
rule added: the eval set and every logged decision that was stopped (block, ask, or a judge stop) or
marked wrong. If any of them would change to an allow, the accept is refused, and review says which
call. A fuzz invariant backs this: with any learned set, a decision changes only from the two
learnable grays to `allow:learned`, and only when the whole call matches a shape.

## Rules version

`rules_version()` hashes the deciding code. Phase D adds the digest of the learned shapes for the key:
`rules_version(learned=shapes)`. Every caller must pass the same set, or the broker's key and the gate's
key part silently: today these are `broker.py` (at start), `gate.current_key`, and `evaluate.eval_key`.
`decide` stays pure: the shapes reach it through `RuleContext`. The broker computes it at start from the log, and the gate compares it
as before. So accepting or forgetting a rule resets the promotion evidence for that key, as the parent
spec says. `bw guard review` says this before the user answers: "Accepting resets the evidence for
<key>: the guard goes back to shadow until the gate passes again." The user can accept several at one
review, so the reset happens once.

## The user's steps

`bw guard review` (after the marks):

```
Suggested rule 1 of 2 for product/pi
  gh pr view <int> --json title
  from 4 sampled allows marked right, 3 sessions, none marked wrong
  Accept to allow this shape without a judge call; this resets the evidence for product/pi.
[a]ccept / [r]eject / [s]kip:
```

`bw guard learned` lists the rules in force per key. `bw guard forget <id>` removes one (a `forget`
event; also resets the evidence).

## Safety arguments

- A learned allow sits after block and ask in `_segment`, so it cannot turn a stop into an allow.
- It lifts only two gray rules, both "not in the allow grammar". Every gray that marks a parse or an
  expansion the guard cannot see stays gray.
- Slots are narrow: an integer, a worktree path checked with the same `env.writable`/secret tests the
  other rules use, and a URL bound to one host. Everything else is exact.
- The deny set is a floor, not a proof. It cannot be complete: `make`, `just`, `npm run`,
  `cargo run`, and `uv run` run files the lead writes, and new tools appear. So v1 adds these task
  runners to the deny set, and the real controls are: the user's answer for each rule, the key scope,
  the sampled review of `allow:learned` decisions, and the accept-time replay below. This is a known
  limit.
- The rules version changes, so a learned rule never inherits evidence gathered without it.
- A lead cannot write `guard.jsonl`, so it cannot plant `rule` events. Today this holds only when the
  state dir is outside every write grant: `lead_grants` denies reads of the guard files, and writes
  only by default. Phase D adds a last-position write deny on each guard state file, like the one on
  `state/seats`, so the claim holds for a custom state dir inside a write grant too.
- A wrong mark later on a learned shape is not possible (the judge no longer sees those calls), so
  the review also samples learned allows: `allow:learned` decisions join the sampled-allow pool, and
  a wrong mark on one forgets the rule (a `forget` event) and demotes the key as a false allow does.

## Reach today

On 2026-12-05 the author's own state holds no guard log: zero decisions, zero marks, so zero evidence.
Phase D learns nothing until guarded leads have run and been reviewed. The panel should weigh this
when it rules on scope.

## Tests

- Shape extraction: each slot, each refusal, the redaction marker, the 12-argument cap.
- Matching: flags exact, count exact, `<wt-path>` outside the worktree / in `.git` / a secret path
  does not match, `<url>` with another host or userinfo does not match.
- `_segment`: a learned shape never lifts a block, an ask, or a non-learnable gray, and never matches
  a segment inside a longer call.
- Accept-time replay refuses a rule that flips a logged stop or a wrong mark; the fuzz invariant.
- The guard state files are write-denied with a state dir inside a write grant.
- Suggestion thresholds: 2 allows no, 3 allows from 1 session no, a wrong mark anywhere no, a
  rejected shape comes back only after a new allow.
- Rules version: changes on accept and forget, and the gate resets.
- Review flow with scripted stdin: accept, reject, skip, quit.
- A wrong mark on an `allow:learned` decision forgets the rule.

## Non-goals

- No automatic rules, no rule without the user's answer.
- No learning from rule allows (they need no judge) or from unsampled marks.
- No shapes for read/write/MCP tools in v1.
