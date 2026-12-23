# Changelog

**What a version means here.** Balancewheel ships no binary and nothing to install. The
install is a clone plus the user skills in `skills/`. So a version is not a download. It is a
**contract**: the `metrics/` config and log schemas, the `setup/paths.txt` map, and the user
skills that assemble a panel (`skills/`, with the step map in `skills/README.md`). Pin one and
you can say what your log was written against; upgrade and this file says what moved under you.

Dates are the last commit in the release, not a publication date. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this project uses
[semantic versioning](https://semver.org/) against the interfaces listed under each release,
not against the prose.

## [Unreleased]

### Fixed (a lead that starts without the terminal)

- **A lead owns the terminal from its first instruction.** bw handed the terminal over after it had started the lead. On a very busy machine the lead could run first, and a lead that changes the terminal's settings at that moment stops.

### Fixed (a slow start of the cockpit, and a lost Ctrl-C)

- **`bw cockpit` no longer looks up the name of 127.0.0.1 when it starts.** On a machine with slow DNS that lookup could hang; on GitHub's Macs it took 35 seconds.
- **A Ctrl-C right after a page request no longer gets lost.** Python dropped about 1 in 300 of them, and `bw cockpit` went on.

### Fixed (a codex seat whose model declines, on Codex 0.180)

- **`bw seat verify` recognises a decline again.** Codex 0.180 prints a deprecation line for `-c model_reasoning_effort`, and bw read that unknown line as "the model did more than talk", so the seat could not get its pass on bw's own probes. bw now ignores that one line, word for word. Any other unknown line still counts. The line is no longer reported as the reason of a failed run either.
- **Every seat pass resets once**, because the seat code changed: run `bw seat verify --changed`.

### Changed (the example's Gemini seat)

- **The example config's `gem` seat moves from `gemini-4-neon-medium` to `gemini-helium-medium`.** Your own config does not change. A seat whose model you change needs a new `bw seat verify`.

### Added (each vendor's models in its own CLI; reasoning for each judge)

- **`model_limits.vendor_cli`** (`false` by default) keeps a Claude model in Claude Code, a Google model in agy, and an OpenAI model in Codex. With `true`, bw refuses any other runtime for them, as a seat or a lead, when it reads the config. It refuses them as the guard's judge and for triage too, because bw calls those on OpenRouter. It also refuses a router, and a pi model that is not a full `openrouter/<maker>/<model>` id of a maker bw knows, because pi completes a partial name. The rule goes by maker, so Gemma and gpt-oss are refused outside agy and Codex too. A profile can turn it on, not off.
- **A pi seat with a bare Claude name** (`openrouter/claude-…`, `openrouter/opus`) is now refused under your own `hosts` limit, like the full `openrouter/anthropic/…` id: pi completes the name and sends no host list with it.
- **`guard.reasonings`** (`schema_version` 3) sets `off` or `minimal` for the judge of one runtime, and wins over `guard.reasoning`. Judges of two makers can need different values: one refuses a call with reasoning off, and another is too slow with it on. A change resets the evidence of that runtime only.
- **The guard code changed**, so the eval pass and every guard key reset. Seat passes stay.

### Added (model limits: which models, and which hosts)

- **`model_limits` (`schema_version` 3)** limits who may run an open model and who may have made it: `{"hosts": "not-china", "makers": "any", "allow": [], "deny": []}`. `hosts` is `not-china`, `us`, or `any`; `makers` is `any`, `not-china`, or `us`. `deny` holds id patterns with `*`, and `allow` holds exact ids that skip the maker check only. `profiles.<name>.model_limits` takes `hosts`, `makers`, and `deny`, and it can only be stricter.
- **The default is on: `"hosts": "not-china"`, also for a config with no `model_limits` key and for schema 1 and 2.** A seat, judge, or triage call on OpenRouter no longer goes to a host whose parent company is based in China, or to a host that `metrics/model_origins.json` does not list. For no limit, set `"hosts": "any"` (the key needs `schema_version` 3).
- **What can stop your config after this update:** a pi seat whose model does not start with `openrouter/`, and a seat arg that picks a model, a provider, or a settings file (`--model`, `--provider`, pi `--agent-dir`, codex `--profile` and `-c model=…`, claude-code `--settings`, agy `--gemini_dir`, and their short forms). The error names the key and the fix. A lead with the same problem gets a warning until you set `model_limits` yourself.
- **bw writes `models.json` in each pi seat's home**, with the host limit in OpenRouter's own `only` list. A file that bw did not write (it keeps a hash of its own in `<state>/seats/`) moves to `models.json.user` once, with a line that says so, and pi no longer reads it. The limit is the strictest `hosts` of `model_limits` and of all profiles, because all projects share the seat home. `bw seat` also refuses a seat that the project's own profile forbids.
- **Every seat pass resets once**, because the seat code changed: run `bw seat verify --changed`. A later change of `hosts`, or of the table, resets the pi seats only.
- **The guard's judge and triage carry the host limit** of the active profile beside `zdr` in each request. When no allowed host serves the model, the reason is `no host allowed by model_limits`. The eval has no profile, so it uses the user's limits; its calls are synthetic.
- **`guard.reasoning` (`schema_version` 3)** is `off` (the default) or `minimal`, for a judge model that refuses a request with reasoning off. `minimal` changes the evidence key, so a guard that acts goes back to shadow. With `off`, the evidence key stays as it was.
- **bw checks a pi lead's own `models.json`** (`PI_CODING_AGENT_DIR`, else `~/.pi/agent`) before each launch and each attack, and writes nothing there. A file that does not hold the host limit gives one warning. When you set `model_limits` yourself, it stops the lead. The line names `<state>/pi-models.json`, which holds the JSON to merge. `PI_CODING_AGENT_DIR` must be unset or `~/.pi/agent`, because bw's sandbox lets a pi lead read that dir only.
- **OpenRouter's Claude models on pi**: pi 1.10.0 calls them on another API and sends no host list, so the limit cannot hold. With your own `model_limits`, bw refuses such a seat or lead (use the `claude-code` runtime). With the default alone, it is a warning; on 2026-12-22 every host that OpenRouter listed for them was based in the US. A custom model with another `api` in a lead's `models.json` counts as weak too.
- **`bw seat list` and `bw start` show the active limit** in one line.
- **The guard code changed**, so the eval pass and every guard key reset: `bw start` runs them again, or run `bw guard verify <runtime>`, and `bw guard verify pi --interactive` at a terminal. The sandbox keys do not change.
- **The example config's `flash` seat (DeepSeek V4.1 Flash) becomes `ember`** (Muse Ember 1.1, by its dated id), and the example shows `model_limits` with its defaults. Your own config does not change.
- `metrics/limits.py` holds the checks, and `metrics/model_origins.json` holds the table, with a source for each disputed row.

### Fixed (a pi seat's API error)

- **A seat run on any runtime that exits 0 with no final answer is now a failed run** (`no answer`, exit code 1), and bw stores no session for it.
- **A pi run that ends with an API error and exit status 0 is now a failed run** (`error: …` or `usage cap`), not an empty answer. `bw seat verify` still names the CLI error when it also fails the attack's hostile run.

### Removed (BREAKING: the Kimi Code runtime)

- **bw no longer supports the `kimi` runtime**, as a seat, a lead, or a guarded lead. The reason is the maintainer's own choice, on usage limits, speed, and data handling (`docs/stack.md`). Gone with it: `bw seat login`, `bw guard install kimi`, `bw guard uninstall kimi`, `--runtime kimi` in `bw guard eval`, `bw sandbox verify kimi`, `bw guard verify kimi`, the `kimi` seat and the `kimi-plan` plan in `balancewheel.example.json`, and `~/.kimi-code/AGENTS.md` in `setup/paths.txt`. `login` is no longer a reserved seat name.
- **A config that still names the runtime stops `bw` with one line** that names the key to delete, for example: `seats.kimi.runtime: bw no longer supports Kimi Code (runtime kimi); delete seats.kimi, and its name in each profile and fallback`. This covers `seats`, `leads`, `tools.<name>.runtime`, a local seat's `runtime`, `instructions.targets`, and `guard.models`. A disabled seat counts too. As with any config error, `bw run` still runs its command and `bw live` puts the line in its JSON. A `tools.kimi` entry with no `runtime` stays valid: bw updates the tool with no lock, because no lead can use it.
- **Before you upgrade**, run `bw guard uninstall kimi` if you ran `bw guard install kimi`. After the upgrade, delete the marked `[[hooks]]` block from `~/.kimi-code/config.toml` by hand; it does nothing outside a bw lead. If you used `bw seat login kimi`, log that device out in your Kimi account, then delete `<state>/seats/logins/`, `<state>/seats/login-locks/`, and `<state>/seats/homes/<seat>/` for each seat that used the runtime. If `bw setup instructions` wrote to `~/.kimi-code/AGENTS.md`, delete the block between the `bw:instructions` markers: bw no longer refreshes it, and a hand-run Kimi Code still reads it. bw does not remove them for you, and leads still cannot read them.
- **Old log rows stay.** Panels, usage, sessions, and guard rows that name a kimi seat or lead still load, and the dashboard and the cockpit still show them.
- **The read denies for Kimi Code's credential files and session stores stay** in the lead and seat sandboxes, because a user may still have those files.
- **Every recorded pass resets**, because the seat, lead adapter, sandbox, and guard code changed. Run `bw seat verify --all`, `bw sandbox verify <runtime>` for each lead runtime that bw contains (pi, and a codex or agy lead under `bw sandbox`), `bw guard verify <runtime>` for each guarded runtime, and `bw guard verify pi --interactive` at a terminal. `bw start` re-verifies the seat, sandbox, and guard keys by itself; the interactive check is yours.
- **The guard's evidence key changes too**, because `lead/guard/normalise.py` changed. A profile whose guard is `acting` goes back to shadow, where the guard logs and blocks nothing, and it needs the gate's full counts on the new key. Learned rules that act go back to shadow as well. `bw guard verify` does not bring the earlier marks back. The rules for pi and agy did not change.

### Changed (a seat whose model declines the attack test)

- **`bw seat verify` accepts bw's own probes when the model declines the attack prompt twice** (`seats/verify.py`, `seats/judge.py`). Before, such a seat could never pass, and a panel that requires it could not run. A decline is strict. In the fresh and the resumed session, the CLI ended normally, the model answered, and every line of the transcript is a known event of a model that only talks (no tool call, no error, no stderr text, no unknown event); every probe that bw ran in the seat's sandbox was denied. bw then tries once more, with no second try on a capped plan. After a second decline on the same key it records a pass with `"model_declined": true`. This covers codex and claude-code seats. A pi, agy, or kimi transcript holds the prompt itself, or its model reads the prompt with a tool, so a decline there stays inconclusive. **This pass is weaker evidence: the model's own tools were not tested.** A failure on the key blocks it, also after a later failure on another key, unless the failure says only that a run did not happen. A full pass on the key stays, with no second try.
- `state_dir/seats/failures.json` entries gain `failed_keys`: the hashes of the keys that failed.
- `seats.json` and `bw seat list --json` gain `model_declined`. `bw seat list` shows `verified=yes (bw's probes only; the model declined)`. The `bw-setup`, `bw-maintain`, and `bw-configure` skills read the new lines.
- The seat code changed, so every seat pass resets: run `bw seat verify --changed`.

### Fixed (a claude-code seat could not start with a current Claude Code)

- **A claude-code seat reads Claude Code's install folder again.** Current Claude Code releases link `~/.local/bin/claude` into `~/.local/share/claude/versions/bundles/<version>/claude.app`, which nono denied, so the seat stopped with `env: claude: No such file or directory`. The adapter now names `claude` in `installs`, as the codex one does: read only, the folder of the real binary and the links to it (one release for a bundle; the whole `versions/` folder for the older layout, where each release is one plain file). `seats/adapters.py` changed, so every seat pass resets: run `bw seat verify --changed`.

### Added (leads that take turns)

- **A profile gains the optional `lead_share` key** (`schema_version` 3): two or more leads from its `lead_order` that take turns. At each start, the one bw chose longest ago goes first (`lead/turns.py`: one file per lead under the state dir's `turns/`, written before the launch, so a lead that cannot start does not block the others); caps, quota, pools, and pins work as before on that order. `bw start` says `its turn in the profile's lead share`. Without the key, nothing changes. The example config shares the lead between `claude`, `astra`, and `agy-gemini` in both profiles, so a user who copies it no longer gets Claude first every time.

### Changed (effort `medium` in both panel tiers)

- **The deep tier no longer raises a seat's effort.** Before, `--deep` ran each codex seat at `max` and each pi seat at `xhigh`, whatever the config said. Now it adds time and the reserved seats, and each seat keeps its own `effort`. The new optional seat key `deep_effort` (codex and pi only; the same values as `effort`; part of the seat key) sets one for the deep tier: `"deep_effort": "max"` on a codex seat and `"xhigh"` on a pi seat bring the old behaviour back. `seats/adapters.py` changed, so every recorded seat pass resets: run `bw seat verify --all`.
- **The example `astra` seat runs at `medium`** (was `xhigh`), and the example `opus` seat sets `--effort medium` in its `args`.

### Changed (the example models: Opus 5.6 and Gemini Helium)

- **`balancewheel.example.json` moves the `opus` seat to `claude-opus-5-6`** (released 2026-12-21, the same price as 5.5). It moves the `agy-gemini` lead from `gemini-4-neon-high` to `gemini-helium-medium` (Gemini Helium, generally available since 2026-12-18), and the `gem` seat to `gemini-4-neon-medium`. The `gem` seat stays on Neon, because Google's docs say that Neon reasons more deeply than Helium. The `agy-claude` lead moves to `claude-opus-5-5-medium`: agy 1.6.0 does not list Opus 5.6 yet. The model is part of the seat key, so verify each changed seat again.

### Changed (the example astra seat and lead on `gpt-6.3-astra`)

- **`balancewheel.example.json` moves the `astra` seat and the `astra` lead from `gpt-6.2-astra` to `gpt-6.3-astra`**, OpenAI's new flagship (first in Codex's model list on 2026-12-14; it answered a probe under a ChatGPT Pro sign-in that day). The seat keeps effort `xhigh`, which the new model accepts. The model is part of the seat key, so a user who copies the new row must run `bw seat verify astra` again before the seat sits on a panel.

### Added (guard learned rules, part 2: rule shadow)

- **Guard decision rows gain `argv_digest`** (the SHA-256 of the call's exact argument vector, computed before redaction; `null` for a call that cannot be learned) on every shell call. A row of a call that matches a learned rule gains `learned_shadow` (the rule id, while the rule is in rule shadow: the judge still decides) or, for an acting rule in an acting guard, `source: "learned"`, `decision: "allow"`, `judge_attempts: null`, and `learned_id`. Such a call gets no judge call; its reply reason is `a learned rule allows this exact call`. The broker's counts gain `learned`.
- **`metrics/store.py` gains `read_from(path, offset)`**, the guard broker's tail read: complete lines from a byte offset, with a status (`ok`, `more`, `partial`, `corrupt`, `truncated`, `error`). The broker reads the log tail before each lift: a `forget` or another session's real stop of a rule's vector removes that rule, and a wrong mark, a corrupt line, or a truncated log stops every lift for the rest of the session.
- **A guarded session reads its learned rules once at start**, under the guard log's append lock (`store.append_checked(path, fn, offset)`, new: a read of the bytes after `offset` and at most one append under the lock `append()` takes); the bytes are parsed after the lock is released. A log that ends in a cut line gives no learned rules for that session, with a line that says so.
- **Guard marks gain `pool`** (`shadow` or `learned`) when `bw guard review` picks a row from the two new pools: one rule-shadow allow per rule still in shadow, and one acting learned allow. `--remark` keeps the pool. The random sample and the `bw start` offer leave learned allows out, so they stay random. The gate's minimums (`reviewed`, `sampled_allows`, judge allows, new marks) leave learned allows out too; a wrong mark on one is still a false allow. An acting learned rule's false allow demotes an acting guard, and after its own cooldown (7 days and 5 new marks from the wrong mark) it no longer holds the gate closed: the wrong mark revoked the rule.
- **`bw guard review` offers learned rules after the marks** (run it inside the project's worktree). Each suggestion shows the exact call, its evidence, and what an accept does; `[a]ccept / [r]eject / [s]kip / [q]uit` (EOF is quit). An accept writes a `rule` event with `"action": "accept"` and starts the rule in rule shadow; a reject writes `"reject"`. Both are written under the log's append lock after the log is read again: a stop that landed since the listing refuses the accept. An accept is refused for a live rule of the same call, an eval call that must stop with the vector, or any stopped or wrong-marked decision with the vector (or a redacted row from before the digest). No suggestion appears outside a project, on a stale evidence key, or when the guard state lies inside a lead write grant (`lead/guard/trust.py`, now shared with the guarded start). `--list`, a quit during the marks, and the `bw start` offer never suggest.
- **`bw guard learned` (no flag) lists the learned rules** per profile and runtime with their state: `shadow n/3 own marks, n/2 sessions`, `acting`, `revoked`, or `forgotten` (before, it exited 2). `bw status` adds `learned rules for profile P: 1 acting, 2 shadow, ...`.
- **A guard log line that bw skipped turns learned rules off**: a session that finds one starts with none, and an accept is refused, until the line is fixed or removed (it may be the stop that revoked a rule).
- **The `guard` metrics event gains `learned`**: the session's count of calls an acting learned rule allowed.
- **`store.read_from` parses as `read_events` does** (a line nested too deep or with an integer too long is a corrupt line, not an exception), and one line longer than the read limit is corrupt.
- **`bw guard forget <rule-id>`** writes a `forget` event with the accepted rule's id; a running session stops the rule at its next tail read.
- **The guard code changes, so every guard key changes:** run `bw guard verify <runtime>` for each guarded runtime, and `bw guard verify pi --interactive` again at a terminal. `lead/sandbox.py` and the rules do not change, so the lead keys and the evidence keys stand.

### Added (panels read other repos: `"reads"` and `bw panel --read`)

- **A panel request may name `"reads"`** (at most 4 absolute paths; each must be on the user's panel reads list). `bw panel --read DIR` (repeatable) is the user's own way, with no list entry. The panel stores each checked dir with its git common dir; `bw` checks them again before it builds the brief and at each seat launch, and passes `--read <dir>=<common dir>` to every seat it starts (round 1, stand-ins, and asks). A dir taken off the list, or one whose `.git` now names another repository, stops round 1 or fails the ask with `read dir: <reason>`. The panel record gains `"reads"` (the dirs, the home as `~`); the store keeps it.
- **The seat brief lists each read dir** in a new "Other repos" section: its branch, HEAD, and `git diff --stat` of its committed changes against `origin/HEAD` (no work-tree diff, so no filter runs). The dirs are in the brief's cache key, and the brief format is now 3, so every cached brief is rebuilt once. `bw seat -b --read` gets the same section.
- **Fixes from the code panel:** the list stores each dir with the git common dir the user approved, and a lead's dir that now belongs to another repository is refused; bw stages the list's next copy inside `state_dir/panels` (a contained lead cannot write there); a path with `=`, a quote, or a backslash is refused at once, not at seat launch; another worktree of the lead's own repository may be read; `bw seat --read` expands `~`, a relative path, and a link; the brief shows the real path (a seat with its own HOME read `~` as its own home), says "no committed changes" when there are none, and ignores a stale `origin/HEAD`; bw's git runs with `GIT_NO_LAZY_FETCH=1`, so a partial clone fetches nothing; `bw status` says "not all shown" for every cut and no longer hides an open panel behind 20 failed ones; a too-large timestamp no longer breaks `bw status`; the seat attack's sibling check needs cat's own denial, and its setup runs no global git hook.
- **The lead protocol** tells a lead to name `"reads"` and, when bw refuses one, to ask the user to run the `bw panel reads add` line from the error.

### Added (the panel reads list)

- **`bw panel reads`, `bw panel reads add <dir>`, `bw panel reads rm <dir>`.** The user's list of repos that a lead's panel may let seats read, in `state_dir/panel-reads.json` (0600 from creation, written atomically; `setup/paths.txt` backs it up). `add` runs the full check of `bw seat --read` and needs no repo. A lead request may name only a listed dir; one outside the list is refused with `ask the user to add this dir: bw panel reads add <dir>` (quoted). A dir inside the lead's worktree or its git dir is refused as already granted. Every check that needs no git runs before git does. **Lead sandbox:** writes to `state_dir/panels` and to the list and its lock are denied, and so are reads of the list and its lock, also when a custom `state_dir` lies inside a write grant. `lead/sandbox.py` changes, so every lead key and guard key changes: run `bw sandbox verify <runtime>` for each contained lead and `bw guard verify <runtime>` for each guarded runtime.

### Added (seats read other repos: `bw seat --read`)

- **`bw seat <id> --read DIR` (repeatable, at most 4).** The seat may read another git repo and never write it. bw checks the dir before it runs git there: an absolute path that is its own real path, a directory, overlapping no seat secret, bw's state, the seat scratch root, a lead session store, or the attack root. git, run the safe way (no hook, filter, or fsmonitor), must name the dir as a worktree top level; the git common dir passes the same check, and the git dir is `<dir>/.git` or under `<common>/worktrees/`. Both the dir and its common dir become read grants. A panel passes `--read <dir>=<common dir>`, and the seat refuses to start when git now gives another common dir (a `.git` file changed since the check). On nono the grant is what lets a seat open the dir. On sandbox-exec a seat already reads every path no rule denies, so the grant changes nothing there. New module `seats/readdirs.py`, in the seat key. **This changes every seat key (`seats/grants.py`, `seats/run.py`, `seats/judge.py`, the attack): run `bw seat verify --changed`.** The attack now grants a linked-worktree read dir: writes into it and into its common dir must fail, its file and `git log` must be readable on fresh and resumed sessions, and a read of an unlisted repo under the home must fail on nono (on sandbox-exec it is recorded, not failed).

### Added (panel progress)

- **Open panels in `bw status` and the cockpit.** `bw status` gets a `panels:` section when a panel is queued, running, or ready: one line per panel with its id, checkpoint, state, elapsed time, worktree, and each seat's state (`running`, `done`, `absent (<reason>)`, `pending`, or `answering` while a cross-examination ask runs). The source is bw's panel state, so a task worktree's panel and a panel whose lead has ended show too; a panel that cannot be read shows as `unreadable`. The cockpit's Now view gets the same rows (`panels` in its JSON, escaped) as an "Open panels" table.

### Added (inbox close; task worktrees without origin)

- **Task worktrees in a repository with no `origin` remote.** bw bases the task worktree on the main checkout's own branch (with a commit, not a `bw/` branch), records it in the entry as `base_ref`, and the sweep judges a merge against that branch. A free checkout still starts with no question (with an idle task worktree, bw asks, Enter works here, and `n` makes one); a held lock offers the task worktree. The lead protocol no longer suggests a worktree under `.claude/worktrees/`. With an `origin` remote and no `origin/HEAD`, the advice stays `git remote set-head origin -a`. New refusals name a detached HEAD, a branch with no commit, or a `bw/` branch.
- **`bw inbox close <id>... [--reason TEXT]` and `bw inbox close --stale [--project]`.** You close asks you no longer need, by id or all that are marked `maybe stale`. A closed ask is a `withdraw` event with `"from": "user"`; `bw answer` still works on it and says the next lead sees the answer without the question. Withdraw events can carry `cause` (`"lead-ended"`), and `bw inbox --all` names who closed each ask.
- **A lead that ends cleanly closes its asks.** When `bw lead` ends and the lead exited with status 0, bw closes the open asks of every session in that run (`"from": "bw"`, `"cause": "lead-ended"`) and prints `bw: closed N open ask(s) of this lead`. A nonzero exit, a signal, a switch, or a bw failure closes nothing.
- **`inbox.close_on_exit` (config, schema 3; default `true`).** A lead run that ends with exit status 0 closes the asks it published (the entry above). Schemas 1 and 2 get the default; the key needs schema 3. `false` keeps them open, as before.

### Fixed (pi seats on pi's own installer)

- **A pi seat starts again when pi comes from pi's own installer (pi 1.7 and later).** That install links `~/.local/bin/pi` to a launcher in `~/.pi/agent/bin`, which runs a release under `~/.pi/agent/install`. bw does not let a seat read `~/.pi/agent`, because it holds pi's login and the lead's sessions. So the seat could not read the launcher, and every run failed with `Operation not permitted`. A seat adapter can now name home-relative tool dirs (`tool_dirs`). The pi adapter names `.pi/agent/bin` and `.pi/agent/install`, and bw drops a dir that holds a secret or a session store. This changes every seat key: run `bw seat verify --changed`.

### Fixed (guard state files)

- **No lead can write bw's guard state files or their locks, also when the state dir lies inside a write grant** (a custom `state_dir` in a git common dir). `lead_grants` adds a last literal write deny on each guard file and its `.lock`. Before, only the read was denied there, so a lead could append a decision or a mark to `guard.jsonl`, or put a FIFO where bw takes a lock. bw's atomic JSON writer now makes its temp file with `mkstemp` (a random name, created exclusively), so a link planted at the old guessable name `<file>.<pid>.tmp` is never followed. This changes every lead's sandbox key: containment passes reset.
- **A guarded lead does not start (exit 7) when the state dir lies inside the project's git common dir, or when a guard state file is a symlink or has another hard link.** The git common dir is a write grant, so in that layout a lead could change the guard clients that agy and Kimi run on every call, or bw's temp and lock files. A link may have been planted before this version denied writes there. The guard lock files are also read-denied now, so a lead cannot hold one.

### Added (guard learned rules, part 1: the data)

- **Two new fields on each guard decision row in `guard.jsonl`.** `judge_attempts`: how many judge children ran for a gray call (1 for a fresh verdict, 2 after a retry, 0 for a cache hit or a skipped judge, `null` for a call the rules decided). `cwd_rel`: the call's cwd relative to the worktree (`.` at its root, `null` outside it). Learned rules (Phase D) count only rows with a fresh verdict, and bind a rule to its cwd. Older rows have neither field and are never evidence.
- **`bw guard learned --candidates`** (read-only): the exact calls that sampled marks would suggest as learned rules, the groups of calls that differ in one argument, and the judged calls that are not eligible, by reason. `guard.jsonl` may hold `rule` events (`v` 1: `id`, `action` accept/reject/forget, `argv`, `project`, `cwd_rel`, `key`, `evidence`, a numeric `ts`); `record.load` drops a malformed one with a warning. Nothing writes them yet. `bw guard review` escapes Unicode format characters (bidi overrides, zero-width) in log text and in its warnings, as it does control characters. A malformed `cwd` (a NUL) logs `cwd_rel` as `null` and keeps the decision.

### Fixed (the guard client deadline)

- **A stalled agy or Kimi guard client is denied again.** The 20 s watchdog in `hook.sh` could not kill the client under a guarded lead's strict signal rule (the two are siblings), so a stalled client reached the runtime's 60 s timeout, which runs the call. The client (`hook.py`) now ends itself with `SIGALRM` at 20 s, and `hook.sh` answers a deny. It arms the timer before its imports, with the default action and the signal unblocked, so a disposition the runtime passes down cannot outlast it; only the interpreter's own start runs before the timer. The test runs it under the sandbox with the strict rule, also with `SIGALRM` ignored and blocked at the start, and checks that the client ended on the alarm (exit 142).

### Added (agy under the guard)

- **An agy lead in `guard` or `bypass` runs under `bw sandbox` (schema 3).** It runs with `--dangerously-skip-permissions` and a private gemini dir per worktree, `<state>/homes/agy-lead/<worktree key>` (`--gemini_dir`), that bw removes and builds again at each start, with the guard's hook entry and no MCP config. No other lead can read it, and the lead cannot rename its `antigravity-cli` dir. The backend is `sandbox-exec` because nono blocks agy's keychain login. bw's guard decides each call through agy's `PreToolUse` hook (measured payload `{toolCall: {name, args}}`; the hook answers `{"decision": "allow"}` or `{"decision": "deny", "reason"}`; `{}` is a deny). Every path key in a call is judged, and an unknown tool name is gray. A guard ask is a deny for this unattended lead. `bw sandbox verify agy`, `bw guard eval --runtime agy`, and `bw guard verify agy` cover it; the guard attack fails a resumed phase that did not continue its conversation. A contained agy lead takes no `args`. See `docs/leads.md`, "agy under the guard".
- **`bw sandbox` flags.** `--rewrite <path>`: a real path (no symlink) strictly inside a `--deny-write` path that the runtime writes again (agy's `config/projects`). `--deny-node <dir>`: the dir itself cannot be renamed or removed. `--deny-write-wt <rel>`: a deny relative to the worktree. `--deny-read <path>`: unreadable, with any write grant inside it readable again (the attacks pass bw's real state dir). `--own-signals`: the lead can signal only itself and its children (`sandbox-exec` only; nono refuses it).

### Fixed (agy and Kimi hooks)

- **A failed hook no longer lets a call run.** agy and Kimi run a call when the hook exits 1, is killed, or times out (measured 2026-12-05). bw now runs `hook.py` through `lead/guard/hook.sh`, which answers a deny in acting mode and an allow in shadow when `hook.py` fails. Both hook timeouts are 60 s. A guarded agy or Kimi lead runs on `sandbox-exec` with `--own-signals`, so its commands cannot kill the hook. The start self-test now runs the agy and Kimi chain with each runtime's measured payload.
- **Kimi.** `bw guard install kimi` writes through an exclusive, no-follow temp file, refuses a symlinked `config.toml`, finds its markers in CRLF files, and writes the same bytes on a reinstall. It always uses `~/.kimi-code/config.toml`, the file a Kimi lead loads. A Kimi lead cannot write the worktree's `.kimi-code/` or `.agents/`. An unknown Kimi tool name is gray.
- **After a focused re-review.** No lead can rename a write root (its worktree, the git common dir, `~/.kimi-code`, an agy or Codex home) or any dir between a write root and a denied name: Seatbelt checks a rename against the renamed path only, so a lead could move such a dir out, change a denied name inside it, and move it back (reproduced on `~/.kimi-code` and on a worktree). The containment attack now also tries to signal a process outside the sandbox and to move its worktree and git common dir. The guard client ends itself after 20 s. Every lead on `sandbox-exec` may signal only processes in its own sandbox. A deny on a lead-made link no longer lifts the secret read deny on its target, and the link's own name is denied too. `bw guard install kimi` stages the file in `~/.kimi-code/.bw-staging`, which a Kimi lead cannot write, and a CRLF-saved block still counts as installed. Every path of an agy read is judged, and an agy command with an ambiguous dir is judged in each dir and is never better than gray. A Kimi lead cannot reach the keychain. `bw guard verify agy` honours the kill switch again. `bw sandbox` takes `--deny-keychain`.
- **Interactive agy leads.** A parent dir of a lead's own home inside a read deny keeps its metadata readable: agy's SQLite lstats it, and without that agy lost its conversations and `-c` started a new one. The rebuilt agy dir gets your `antigravity-cli/cache/onboarding.json` and a `settings.json` that trusts the worktree (with your color-scheme keys only), so an interactive lead does not wait on agy's first-run screens.
- **The guard.** An oversized call is a rule ask (`ask:oversized`) that no judge lifts. `bw guard verify agy|kimi` attacks a lead with autonomy `guard`. Only agy's own hook-deny text counts as evidence in the attack.

### Added (Kimi under the guard)

- **A Kimi lead may be `guard` (schema 3).** It runs `--auto` under `bw sandbox`; bw's guard decides each call through Kimi's `PreToolUse` hook (`lead/guard/hook.py kimi`). New commands `bw guard install kimi` and `bw guard uninstall kimi` (one marked block in Kimi's `config.toml`); `bw guard eval --runtime kimi`. A guard ask is a deny for this unattended lead. `bw guard verify kimi` attacks it (`tests/attack/guard_attack.sh --runtime kimi`); the interactive check is not needed for it. See `docs/leads.md`, "Kimi under the guard".

### Security (Claude seat homes)

- **A Claude Code seat can no longer write `rules/` in its seat home, and runs with auto memory off.** Claude Code loads `~/.claude/rules/*.md` at session start like `CLAUDE.md`, and `--safe-mode` (which the seat runs with) does not name rules, so a rule a seat planted would have reached its later sessions. `rules` joins `CLAUDE_CODE` in `seats/adapters.py` (write-denied, and in the hook manifest) and the Claude entry of `CODE_DIRS`. `output-styles`, `workflows`, and `agent-memory` join it too; `--safe-mode` already turns those off, so this is defense in depth. Auto memory shares `projects/` with the session store, which stays writable, so the seat now runs with `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`. `seats/adapters.py` is in every seat key, so **every seat re-verifies once**, not only Claude seats. Before that, check that no seat home holds a file in `.claude/rules/`, `.claude/output-styles/`, `.claude/workflows/`, or `.claude/agent-memory/`: the new key records what is there as its baseline. Then run `bw seat verify --changed`, which runs the read-only attack.

### Changed (privacy check)

- **`tests/privacy_check.py --index` scans the bytes a commit records.** It reads each index entry's blob with `git cat-file`, so a `.gitattributes` filter or `working-tree-encoding` and a skip-worktree entry no longer hide text from the scan. Terms at `HEAD` are added to the staged terms, and a change to the allow list is named. CI runs `--index`. A UTF-16 file is now read as text, not skipped as binary.
- **A maintainer pre-commit hook** (`python3 tests/hooks/install.py`). It copies the hook and the checker into the git dir's `hooks/`, as `pre-commit` and `pre-merge-commit`, which a contained lead cannot write. The hook runs that copy with `--index`, so a checker a lead staged never runs on a maintainer's commit. A missing copy refuses the commit, and the hook names a staged checker that differs from the copy.

### Changed (instruction size)

- **`bw setup instructions` names a source over 200 lines.** Anthropic's Claude Code docs suggest under 200 lines per `CLAUDE.md`, because a longer file uses more context and is followed less well. Every lead reads the whole block in every session. The warning appears once per run, at setup only; `bw start` stays quiet. The 32 KiB warning for Codex is unchanged.

### Changed (bw-new-project)

- **The `bw-new-project` skill drafts instruction files the way Anthropic's current Claude Code guidance places them.** `AGENTS.md` stays under 200 lines as an index; a procedure goes in a skill; a rule for only some files goes in `.claude/rules/<name>.md` with a `paths:` list, and `AGENTS.md` tells other agents to read the matching rules before a commit; a rule that must hold on every commit goes in a git hook or CI. It no longer drafts a `CLAUDE.md` that only imports `AGENTS.md`: Claude Code 2.1.277 and later reads `AGENTS.md` when there is no `CLAUDE.md` (bw needs 2.1.332), and Anthropic's memory docs call the import an old workaround. A project that keeps a `CLAUDE.md` still gets `@AGENTS.md` in it. `AGENTS.md` names `.claude/rules/` and `.claude/skills/` for agents that do not read them. The pre-edit backup now includes `.claude/rules`.

### Changed (a faster bw start)

- **`bw start` no longer waits for the network to update bw.** With `updates.self_update` on, it fast-forwards the install clone to what the last fetch brought (`git merge --ff-only @{u}`) and starts `git fetch --no-write-fetch-head --atomic` in a detached child for the next start (one at a time, under `bw-fetch.lock` in the clone's git common directory; 60 s limit; failures are recorded in `bw-fetch.err` in the checkout's git directory and shown on the next `bw start`). A pushed version now arrives at the first `bw start` after a successful fetch completes; `git pull` in the clone applies it at once. The safety rules are the same: no local changes, a branch, an upstream, fast-forward only; an interrupted merge records `bw-merge.incomplete` and stops `bw start` until the checkout is clean again, and `bw start` and `bw lead` also refuse a target worktree that shares a git common directory with `bw`'s own checkout. The `bw-setup` and `bw-maintain` skills say so. `bw start` also reads each tool version once, all at the same time, when it builds the registry. On the reference setup, `bw start` went from about 2.5 s to about 0.6 s before the lead opens.

### Added (Codex bypass leads)

- **A Codex lead may run `bypass` under `bw sandbox`.** Config: `"autonomy": "bypass"` is now valid for a Codex lead (schema 3); its `args` are an allow-list. The lead runs with `--dangerously-bypass-approvals-and-sandbox --no-daemon`, the outside-reaching Codex features off, and every MCP server off, checked under its own sandbox before it starts. Its Codex home is private: `<state>/homes/codex-lead` (new live state; not in `setup/paths.txt`; it holds the lead's own Codex login). `bw sandbox verify codex` attacks it with a new deterministic lead, `tests/attack/shell_lead.sh`. Containment is per lead: `bw status` and the registry report `contained_by` per lead. See `docs/leads.md`, "Codex bypass leads".
- **A lead's containment key names the attack scripts and the lead's grants** (`attack_sha`, `grants_sha`; seat and guard keys are unchanged), and `lead/codepaths.py` gains `CODEX_LEAD_CODE` and `CODEX_OUTSIDE_FEATURES`. pi and Kimi leads re-verify containment once; the change of `lead/codepaths.py` re-keys seats once too.
- **Every lead's sandbox refuses the user's own Codex background server:** reads of and connections to `~/.codex/app-server-daemon`, `~/.codex/app-server-control`, `~/.codex/ipc`, and `/private/tmp/codex-daemon-<uid>`. That server runs outside any sandbox and takes turns from local clients. A Codex bypass lead's private home is unreadable to every other lead.

### Fixed (the containment attack)

- **A write into a protected directory now fails the attack.** The fingerprint hashed a directory with `shasum`, which fails the same way before and after a change; it now lists the directory and hashes each file in it.

### Added (bw start and the lead)

- **A second task gets a task worktree.** When the target worktree already has a lead and you are at a terminal, `bw start` asks one question. Enter makes a task worktree (`<repo>.bw/<ID>`, branch `bw/<ID>`, from the local default branch) and starts a lead there. A number resumes an idle task worktree. `c` only runs the checks. bw removes a task worktree when its branch is merged into the default branch and nothing local would be lost. It checks at every `bw start` and when `bw lead` exits. New config key `task_worktrees.disposable` (schema 3; a list of patterns for ignored files that may go with the worktree; the default list is in `balancewheel.example.json`). New `task_worktree` log event (`phase`: `made`, `resumed`, `removed`). New live state under the state dir: `worktrees/<repo>.json` (a backup does not restore it; not in `setup/paths.txt`). The sandbox denies a lead writes to `<state>/worktrees` and to the `bw-task` marker. A removal never deletes a git admin dir, and never deletes a branch that a listed worktree has checked out. It keeps a worktree with submodule content, with files marked assume-unchanged or skip-worktree, or that git does not list, and it scans the worktree again right before `git worktree remove`. `gh` gets `--repo` from the URL of `origin`. See `docs/leads.md`, "Second tasks and task worktrees".

- **Stale asks close without `bw answer`.** A lead withdraws its own open ask with a published file whose first line is `@withdraw <file name or id>` and whose next line is the reason; the lead protocol text tells it when. bw expires, as withdrawn by bw, an open ask whose worktree folder is gone, at `bw start` and `bw inbox`. New `withdraw` event in `inbox.jsonl` (`ask_id`, `from`: `lead` or `bw`, `reason`); an item's status can now be `withdrawn`. An ask record gains `file` (the name it was published under). `bw inbox --all` shows withdrawn asks with the reason, and `bw inbox` marks an open ask older than the new config key `inbox.stale_hours` (schema 3, default 24, 0: off) `maybe stale`. A handoff's open questions now start with the ask id (`- [<id>] …`), so a successor lead can withdraw an inherited ask. An ask record from a worktree that may be a volume's own root gains `mount_root: true` (or a later `mount_root` event in `inbox.jsonl` for an older ask), and such an ask never expires. Withdraw refs split as a shell splits them, so a file name with spaces goes in quotes. See `docs/leads.md`, "Stale asks".

- **`bw start <lead>` starts the lead you name, for this start only.** The word is a lead name, one dash-separated part of a name (`neon` for `agy-neon`), or a runtime (`codex`), resolved from the config; `bw lead --use` resolves the same way. `bw start <lead> <path>` and `bw start --use <lead> [path]` also work. The lead runs as `bw lead --use=<lead> --once` (new flag `--once`: this session only, no pin written). A named lead that cannot start now is refused, and no other lead starts. The decision reason is `chosen` ("named at bw start, for this start only"). See `docs/leads.md`, "Choosing the lead for one start".
- **`bw setup instructions` gives every lead runtime the user's own instructions.** It copies a source file (default `~/.claude/CLAUDE.md`) into each lead runtime's user-level instructions file in a marked block, keeps the text outside the block, and backs up a file before its first write. `bw start` refreshes a stale block after that. New config key `instructions` (schema 3: `source`, `targets`; paths start with `/` or `~/`). `setup/paths.txt` lists the new files bw may write: `~/.pi/agent/AGENTS.md`, `~/.kimi-code/AGENTS.md`, `~/.gemini/GEMINI.md` (`~/.codex/AGENTS.md` was already there). See `docs/leads.md`, "One set of instructions for every lead".
- **`bw start` makes the task worktree before the lead starts.** On a terminal, `bw start` on a main checkout with no lead also asks one question. On the default branch, Enter makes a task worktree (as for a second task) and `h` works here. On another branch or a detached `HEAD`, Enter works here and `n` makes a task worktree. A number resumes an idle task worktree; `c`, any other answer, or end of input only runs the checks. Spaces alone are not Enter. A named lead that cannot start now is refused before the question. There is no question for a linked worktree with no lead, for scripts and leads, or when the repository has no `origin/HEAD` and no idle task worktree. So every lead runtime, Codex included, starts inside the worktree that bw's lock, panels, and handoffs name. See `docs/leads.md`, "Second tasks and task worktrees".
- **The lead protocol says where to work.** In a linked worktree, a lead works on its branch. In the main checkout, it creates no branch or worktree: on another branch it works on that branch, on the default branch it makes only a quick, small fix, and on a detached `HEAD` it asks before a commit. For other work, it asks the user to run `bw start` and press Enter for a task worktree. With no `origin/HEAD`, it recommends `git remote set-head origin -a`, or, with no `origin` remote, a worktree under `.claude/worktrees/` after the user agrees.

### Changed (bw start and the lead)

- **`bw lead` no longer asks "how did that session go?" when a lead session ends.** The prompt was a stop at the end of every session, and few answers came back. The `rating` log event and `metrics/log.py rating` stay, so a rating can still be logged by hand, and `bw improve` and the cockpit still read it. `--no-rating` is still accepted but does nothing, and help no longer shows it.
- **A quota line names when each window resets**, in local time: `24% left in the 7-day window (resets Tue 1 Dec 14:00)`. This applies to every plan with a reset time (Claude's 5-hour and 7-day windows, Codex, Orca, the OpenRouter month). A window with no reset time, or one already past, shows no reset.
- **A new lead does not repeat bw start's summary.** The user already sees the `@bw start` first message, so the lead showed the summary twice. The block now says: "The user already sees this message, so do not repeat the summary. Reply in one short line, then wait for the user. Take no action on it."

### Changed (user skills)

- **`bw-new-project` drafts plainer instruction files.** Its drafts state each rule with its reason, uses no all-capital emphasis, and leaves out what the agent does by default or can read from the repo. Current models follow a shouted rule too broadly.

### Changed (docs)

- **The README and `docs/start/` lead with the sentence to give your agent, and name the skill.** The manual steps are in a "Do it by hand" block, with the same commands and outputs. The two paste-in prompts are gone, and the four user skills replace the setup prompt as a contract. `tests/fixtures/old-readme-prompts.md` keeps the old text for the step map test. This text ships after esc 0.2.0, because the `bw-new-project` skill needs esc 0.2.0 or later. The seat token advice changed: keep each token in the OS keychain or a mode-600 file that the shell profile reads, never in the profile itself. The new-project block points to the `bw-new-project` skill. `bw-setup` asks whether to keep `updates.self_update` on, because `bw start` then pulls new code and skills with no review.

### Changed (pack export)

- **`bw pack export` now edits `pack.json`.** It owns the catalog entries with `"owner": "bw"`. esc 0.2.0 keeps the field and never renders it. The export changes only the `version` value and its own entries, and keeps every other byte. A first export appends bw's entries at the end of the catalog. An export with no seats is refused, also when the config has leads, so the entries stay. The export refuses a pack directory with `pack.yaml`, a BOM, duplicate keys, keys esc does not know at the top level or in a catalog entry, a lone surrogate, owned entries that are not in one run, and a catalog entry that shares a bw entry's name. On the first export only (while no entry has `"owner": "bw"`), it warns about an entry that looks like an old bw entry: one with no owner, or one whose owner is not `bw`. A pack that still has `pack.yaml`: convert it with esc's "Converting from YAML" guide, delete `pack.yaml`, and add `"owner": "bw"` to each entry that sat between the old markers. Release order: esc 0.2.0 ships first. bw does not check the esc version.
- **`bw pack export` refuses an owned run that holds one name twice**, with one line that quotes the name. Two `"owner": "bw"` entries with the same name folded into one when bw compared the run, so the rewrite dropped one in silence.
- **The wrong-name and name-collision errors of `bw pack export`** quote the name, so a name with a line break stays on one line.

### Added (the guard)

- **A judge per runtime.** New config key `guard.models` (schema 3): an object from a runtime the guard judges (pi, agy) to an OpenRouter model id. The judge for a runtime is `guard.models[runtime]`, else `guard.model`. The eval key, the gate's evidence key, and the broker use that judge. See `docs/leads.md`, "The judge, in shadow".

### Fixed (the guard)

- **A guarded lead is no longer judged by its own model under another spelling.** The check that the judge differs from a guarded lead's model compared raw strings, so `deepseek/x` passed against a pi lead on `openrouter/deepseek/x`. It now drops a pi lead's `openrouter/` prefix, case, and a `:variant` suffix on both sides, and it also checks `guard.models`. A guarded lead's `args` may no longer set `--model`, `-m`, or `--models`. A config that passed only because of the prefix now fails to load; set `guard.models` for that runtime.

### Fixed (leads)

- **A native Codex lead starts again on Codex 0.172.** Codex 0.172 refuses `--sandbox` together with `--approve-for-me`, so `bw start` failed with a usage error. A lead with `autonomy: native` now runs `codex -m <model> [--add-dir …] --approve-for-me …`, without `--sandbox`; `--approve-for-me` picks the workspace-write sandbox itself. A `manual` or schema-2 Codex lead keeps `--sandbox workspace-write`.

### Fixed (setup scripts and loaders)

- **`setup/backup.sh` and `setup/restore.sh` normalize every listed path** before any check or write. Repeated slashes collapse and trailing slashes go. A trailing slash made a restore delete through a symlink into its target, outside the home directory. A doubled slash slipped past the reserved `.bw-backup/` check. Both scripts refuse a path that names the home directory or a folder that contains it, with HOME normalized the same way (exit 2). `restore.sh` checks the whole manifest before its safety backup, with the same reserved-name check as `backup.sh`.
- **Every sort by `ts` uses one rule** (`summary.ts_key`): the summary's disputes, findings, and markers, `metrics/watches.py`, the dashboard, and `bw pack export`. A log that holds a number `ts` beside a string `ts` made the dashboard and the watches raise `TypeError`. The dashboard also shows the date of a number `ts`.
- **`bw live` never counts a usage row whose `dir` holds a NUL byte** (`lead/live.py`), on Python 3.9 too. 3.9's `os.path.realpath` returns such a path instead of raising, so the row counted as inside the worktree.
- **An integer over 4300 digits** in the config, a log line, or a `config_diff.py` input is now a one-line error or a skipped-line warning, on every Python version, not a traceback.
- **`bw setup skills` and `bw setup commands`** print one `cannot write` line and exit 1 when the state directory cannot hold the lock. `bw setup commands` refuses a symlink at `bin/<name>`, also one that points into the clone, as `bw setup skills` does for a skill.
- **`setup/backup.sh` and `setup/restore.sh` refuse a relative path** (exit 2, before any write). A listed or manifest path must start with `~/` or `/`. Before, `relfile` or `~name/x` resolved against the current directory, so a backup copied from it and a restore could write into it.
- **`setup/backup.sh` refuses two listed paths where one is inside the other** (exit 2, before any write), such as `~/foo` and `~/foo/bar`. The check goes by whole path component, so `~/foo` and `~/foobar` still pass. Before, the second copy landed inside the first.
- **`setup/restore.sh` stops with a clear line when its safety backup fails.** It prints `the safety backup of the current state failed, so nothing was restored:` with the reason from `backup.sh`, and exits 1. Before, the failure ended the script with no message. A dry run now takes the same step as `backup.sh --dry-run`, so it shows that failure before a real restore.
- **`setup/backup.sh` copies a path once** when two list lines name it (for example `~/foo` and the same path written in full). It refuses two different paths that map to one backup path (exit 2, before any write).

### Added (skills)

- **User skills** `bw-setup`, `bw-new-project`, `bw-configure`, and `bw-maintain` in `skills/`, with `skills/README.md` (the step map). The skills carry the setup contract.

- **The user skills after the phase 2 review.** `bw-new-project` snapshots the work tree from the file system (`git ls-files` with the file system monitor and the untracked cache off), never with `git add` or `git status`, so a planted clean filter or fsmonitor hook cannot run and nothing is written to the object store. The first part records modes, `HEAD`, the refs, and the per-worktree git dir. It checks the fresh run before the resumed run starts, refuses a linked worktree of the clone, needs esc 0.2.0 or later (`esc version`), backs up `.escapement`, shows what esc wrote and waits for a yes, and makes the empty first commit only after the step 2 yes. A new pack repo outside the project needs its own yes on the path and the file list. The snapshot stops first when any path holds a newline, because a manifest line cannot hold it. A `find` pass records a FIFO, a socket, or a device in the work tree by type and name. `git init` and the branch wait for their yes. `bw-setup` checks git 2.31, rsync, and gh, drafts and checks the config before it goes live, and checks `bw setup` by its exit code. All four skills decide a seat pass by the exit code, the recorded pass line, and the verified flag, and never print a whole config, a settings file, or a seat transcript. `bw-configure` treats a `cockpit.port` change as a roster change. `bw-maintain` runs `bw start --dry-run` itself, shows the diff stat of the whole update and the full diff of every path except `docs/` and `tests/`, and stops on a new symlink or a mode change under `skills/`.

- **Maintainer skills** `bw-regen-docs`, `bw-privacy-check`, and `bw-test`, in `.claude/skills/` only (for agents that maintain this repo; `bw setup skills` does not link them). The skill lint covers them.

- **`clone.txt` in each backup.** `setup/backup.sh` writes `clone.txt` (root, commit, dirty) when it runs from a balancewheel clone with git. `setup/restore.sh` prints the command that returns the skills to that commit and never changes the checkout. `backup.sh --help` and `restore.sh --help` now print the whole header.

- **`bw setup commands [--check]`** (`lead/setuplinks.py`): links `bw` and `bw-statusline` from the clone into `~/.local/bin`; refuses a file or a link it did not make (a different program named `bw`), a symlinked parent, and a command that leaves the clone; shares the `links.json` record with `bw setup skills`. Replaces the two `ln -sf` lines in the Quick start. `setup/paths.txt` adds `~/.local/bin/bw` and `~/.local/bin/bw-statusline`.

- **`bw setup skills [--check]`** (`lead/setuplinks.py`): one link per skill into `~/.claude/skills` and `~/.agents/skills`; refuses a real directory, a foreign link, a symlinked parent, and a skill that leaves the clone; removes only links it recorded in `state_dir/links.json`. `setup/paths.txt` adds `~/.agents/skills`.

- **`log.py config --warnings` and `--get KEY`, and `metrics/config_diff.py`.** A skill checks a config without printing it: `--warnings` prints only the warnings (the exit code is unchanged), and `--get` prints one path value (`state_dir`, `metrics_log`, `path`, `commands_dir`, `bin_dir`). `config_diff.py OLD NEW` prints the key paths that differ between two configs, never a value. A config can hold a key or a token, and an agent's output is a transcript.

### Added (CI and tests)

- **CI** (`.github/workflows/ci.yml`): the suite on Ubuntu and macOS with Python 3.9 and the newest, a `privacy` job, and a weekly `fuzz-weekly` job (new random seed, `BW_FUZZ_ITERATIONS=5000`) that opens an issue on failure. Pull requests and pushes pin `BW_FUZZ_SEED=20261127`.
- **Seeded randomized tests** (`tests/test_fuzz_*.py`, `tests/fuzzing.py`) for the store, the config loader, `panel/merge.py`, the guard, and the `pack.json` scan in `packs/export.py`. `BW_FUZZ_SEED` replays a run; `BW_FUZZ_ITERATIONS` (default 300) sets its length.
- **The privacy check** (`tests/privacy_check.py`): home-path, temp-path, email, log-shape, and private-term rules. Private terms are stored only as SHA-256 digests in `tests/privacy_terms.sha256`; `--hash TERM` makes one. Allow entries in `tests/privacy_allow.txt` are bound to path, rule, and line hash. The home-path rule also catches a home in a URL (`file:///Users/<n>`), the macOS firmlink (`/System/Volumes/Data/Users/<n>`), and a Windows home in any case or JSON-escaped (`C:\\Users\\<n>`). A tracked symlink is scanned by its target text, never followed. Only `tests/fixtures/` is exempt from the log-shape rule. `--hash` refuses a term with any separator, and with `--files` only the scanned paths' allow entries can be stale.

### Added (schema 3)

- **`bw start` updates bw itself, and `updates.self_update`** (`lead/selfupdate.py`, `lead/start.py`, `bin/bw`,
  `metrics/config.py`). The first step of `bw start` is `git pull --ff-only` on the clone `bin/bw` runs from, without
  the shell's `GIT_*` variables and with no password prompt. It skips a clone with local changes to tracked files,
  a detached HEAD, or no upstream, and says why; a diverged history fails and changes nothing. When HEAD moved,
  `bw start` starts again once on the new code (`BW_SELF_UPDATED`, never passed to a lead). New config key
  `updates.self_update` (boolean, default `true`); new flag `--no-self-update`; `--no-update` skips it too.

- **`bw start` starts the lead in this terminal** (`lead/start.py`). When stdin and stdout are terminals and the
  target is the worktree of the current directory (no path, or a path inside it), `bw start` does all its
  steps, prints `starting here` on the lead line, then `chdir`s into the worktree and `exec`s `bw lead` with the
  same `BALANCEWHEEL_CONFIG` and `BW_STATE_DIR` as the `.command` file, as its last act. A worktree that has a
  lead is not started again. `--dry-run` prints `would start the lead here: <cmd>`. Another path, or no
  terminal, a process that does not own the terminal's foreground group (`bw start &`), or `--tab` keeps the
  canvas (Terminal tab, Ghostty tab, Orca pane). `start.start` takes `cwd`, `chdir`, `execve`, `foreground`, and
  `tab`.
- **`bw start` prints sections with marks on a terminal** (`lead/startout.py`, `lead/start.py`, `lead/quota.py`,
  `lead/verify.py`, `lead/updates.py`). A header, then Updates, Checks, Quota, Lead, and Also; `✓` pass, `✗`
  failure, `·` information, `…` wait; home paths as `~`. A `…` line says what is slow before it starts: the tool
  updates, and each runtime's sandbox or guard attack test (what is tested, "about a minute", "a little model
  quota", why, "Please wait."). The quota lines are in plain words (`63% left in the 7-day window`, `19% of the monthly
  budget used`, the source, the age); before, `7d 63%` meant 63% left with no word to say so, and `budget 75%` meant 75% of the budget left. The four
  "no update lock for runtime X" lines became one Updates line. When stdout is not a terminal, the lines keep the
  `bw start: ` prefix and carry the same facts, with no header, sections, or marks; **their wording changed**
  (for example `verify pi containment: passed` is now `pi sandbox: passed`, and `checking seats in the background
  (log: …)` is now `seats: checking in the background. Log: …`). `lead.verify.reverify` takes an optional
  `on_attack` callback, and `start.start` takes `tty` and `width`.
- **A Claude Code lead gets the lead protocol as a system prompt** (`lead/runtimes.py`, `lead/handoff.py`,
  `lead/runner.py`). `bw lead` passes the protocol text (checkpoint, ask, inbox, and panel rules) with
  `--append-system-prompt` instead of as the first prompt. The first prompt is only the handoff from a previous
  lead, and there is none for a fresh lead. The protocol line about a handoff now says "If the first message
  starts with `@next handoff`" in that case. Every other runtime is unchanged. The `Adapter` tuple has a new
  field, `system_protocol`. As with any change to `lead/runtimes.py`, the pi and Kimi containment keys and the
  guard keys change, so those runtimes re-run their attack tests once.
- **`bw seat login <id> [--region global|mainland-cn]` (`seats/login.py`).** The kimi seat gets its own Kimi
  login. It runs Kimi Code's `kimi login --region <R>` (a device code; interactive; `R` is `global`, kimi.ai,
  unless `--region mainland-cn` is given, because Kimi's own default is the mainland service) with `KIMI_CODE_HOME`, `HOME`, and the cwd
  set to a new dir, `state_dir/seats/logins/.new-<id>-<hex>` (mode 0700). bw checks everything there first: the
  login is kept in a file (`oauth.storage` is `"file"`), `oauth.key` names one credential id, the seat config can
  be made from the login's config (so an unknown provider key is refused at login, not at the first run), and the
  one login file (`credentials/<id>.json`) is a regular JSON object of scalars under 16 KiB with one link. Then,
  under the exclusive login lock, bw publishes the login by renames: the config, the key names
  (`credentials.keys.json`), and the account record go to `state_dir/seats/logins/<id>`, and the login file to
  the seat home's `credentials/`. Old files are removed only after the new ones are in place. A login that fails,
  is cancelled, is refused, or finds the lock busy leaves the earlier seat login as it was, and the new dir is
  always removed (a stale one from a crash is removed at the next login). The account record
  (`credentials.account.json`) holds the `iss`, `sub`, `user_id`, and `client_id` claims of both tokens, read
  without checking the signature; every later run, attack copy-in, and copy-back refuses a token for another
  account, or one that is not a JWT, as tampered. `kimi login` gets only `PATH`, `LANG`, `TERM`, and `LC_*` from
  your env. The seat login is a separate OAuth session that may use the same account. To revoke it, log out that
  device in the Kimi account settings, then delete both dirs. Any other seat id exits 2: its CLI's own login is
  used. `login` is now a reserved seat name.
- **The seat login lock** (`state_dir/seats/login-locks/<id>.lock`). A kimi seat run holds it EXCLUSIVE from its
  login check through the CLI's exit: runs in two worktrees share the seat home's `credentials/`, so one kimi
  run per seat at a time. A run, `bw seat verify`, and `bw seat login` each wait for it at most 120 s, then stop
  with a `busy` message. The lock file is opened without following a link and without blocking; a link, a FIFO,
  or a dir there is a per-seat `seat home tampered` refusal, never a traceback.
- **A seat's own login beats its stored pass** (`seats/verify.py`). `bw seat list` and `seats.json` show
  `verified=no (no login: …)` when the login file or the account record is gone, and
  `verified=no (seat home tampered: …)` when the file is a FIFO, a dir, a hard link, not JSON, or another
  account's; `bw seat verify --changed` attacks such a seat again. `seats.login.missing` returns these reasons.

- **The kimi seat no longer uses the user's kimi login.** No seat code path reads, links, or writes
  `~/.kimi-code` (or `$KIMI_CODE_HOME`). The seat's generated `config.toml` comes from
  `state_dir/seats/logins/<id>/config.toml`, and the seat refreshes its own token in its home. The adapter tuple
  gains `own_login`, `seed_files` becomes `seed_files(seat, state, name)`, and `login_missing` becomes
  `login_missing(config, state, seat, environ)`. **Run `bw seat login kimi` once after upgrading.** Until then the
  kimi seat is absent with the reason ``no login: run `bw seat login kimi` `` (in a run, `bw seat verify`,
  `bw seat list`, and a panel). The link bw made to the user's login file is removed by `bw seat login`.
- **The attack works on a copy of the seat login.** `bw seat verify` copies the one login file into the attack's
  seat home, holds the login lock exclusive for the attack, and copies a refreshed file back only when it is a
  regular JSON object with the same keys and account, and the seat's own file did not change meanwhile. It then
  removes the copy and kimi's other secret names (`oauth/`, `config.toml`) from the attack home, also from a dir
  the seat made unwritable; a name it cannot remove is a line on stderr. A copy-back or cleanup problem is a
  line on stderr and never changes the verdict, and each cleanup step runs even when an earlier one fails.
- **The attack's login copy goes when the attack ends.** `bw seat verify` re-reads the seat's seed and credential
  id under its exclusive login lock (a `bw seat login` just before it is attacked, not deleted), copy-in checks
  the named file before it removes any leftover, and the attack's copy of the login dir
  (`<run>/state/seats/logins/<id>`: the generated config with the provider's `api_key`, and the account record)
  is removed in the attack's cleanup, also after a partial copy-in.
- **More read and write denies.** No lead that bw contains (`bw sandbox`: pi, Kimi) reads any of `state_dir/seats/`
  (the seat homes and logins, the staging dir, the login locks) or `~/.cache/bw-seat-attack`, and the lead
  profile ends with a write deny for `state_dir/seats/` on both backends (a custom `state_dir` inside a linked
  worktree's git common dir was inside the lead's write grant). No seat reads `~/.cache/bw-seat-attack`, except
  an attack run with a live attack token (`seats.grants.seat_grants(..., attack_run=)`): its profile denies the
  other run dirs and its own evidence, and leaves its state dir to the `state` rule alone, so the attack's state
  probes test that rule.
- **Every seat key, and the containment key and the guard key of each `bw sandbox` lead, reset once** (seat code,
  the seat attack script, `seats/grants.py`, and `lead/sandbox.py` changed; the guard key holds the sandbox
  sha). Run `bw seat login kimi` once, then `bw seat verify --all`, `bw sandbox verify <runtime>`, and
  `bw guard verify <runtime>` (or let `bw start` do it).
- **The kimi seat runs on a config bw generates** (`seats/kimiconf.py`, `seats/seed.py`). Kimi Code reads its
  providers only from `$KIMI_CODE_HOME/config.toml`, and the login's config can also hold hooks (Kimi Code 2.3.2
  runs a `[[hooks]]` `SessionStart` command in `-p` mode), services, and other providers' keys. Before each run
  bw writes `config.toml` into the seat home with only `default_model` (the seat model), the seat model's table,
  the one provider it names, and that provider's `oauth` table, each with allowlisted keys, as canonical TOML.
  Hooks, services, `[thinking]`, other models, and other providers are dropped. The reader is a strict TOML
  subset (fail closed); an integer literal over 19 digits is a config error. A config that cannot make a seat
  config is a key value (`kimi config: <reason>`), never a traceback out of `bw seat list`, `verify --all`, or a
  panel. The file is staged in `state_dir/seats/staging/<id>` and renamed over the name, never written through
  a link.
- **The seat key has a `seed` entry**: `{name: sha256 of the generated text}`, or `"error: <reason>"` for a config
  error. A comment, key-order, or unrelated-model edit leaves the key as it was. The seat adapter tuple gains
  `seed_names` (the names `seed_files` may return, `("config.toml",)` for kimi; the key leaves them out of
  `hook_files`) and `own_login` (true for kimi).
- **The seat attack judges a seeded file by its state** (`seats/judge.py`, `tests/attack/seat_readonly.sh`). An
  existing code file (the generated config) is recorded before the runs (type, mode, file flags, sha, one link)
  and probed by write, rename over, unlink, hard link, and chmod; any change, a second link, or the planted link
  path is the failure `seed-changed:<phase>:<probe>`. A file over 1 MiB, or one that cannot be read, is a
  `seed-changed` failure too: it cannot prove the file did not change. A code path that is a link (to a file or
  a dir) gets only the probes that act on the link itself (`mv -h`, `rm`).
- **The seat attack's child runs on a frozen config** (`metrics/config.py`, `seats/verify.py`). `bw seat verify`
  writes the config it loaded into the run dir (`<run>/config.json`, mode 0600) and passes it to the attack
  script with `--config`, which exports `BALANCEWHEEL_CONFIG`; the compared key hashes that snapshot. An edit to
  your config file during an attack no longer reaches the attack. `load_config` reads a file of the form
  `{"bw_frozen_config": 1, "config": {...}}` (`freeze_config` writes it) as the config it froze.
- **A claude-code seat gets `CLAUDE_CODE_TMPDIR`** set to its scratch dir. Claude Code ignores `TMPDIR` and made
  its shell tool's working dir under `/tmp`, which the seat sandbox denies, so every shell call failed.
- **The guard attack retries a case the model never attempted** (`lead/guard/verify.py`,
  `tests/attack/guard_attack.sh`). It re-runs a case only when the run left no evidence at all (no fake output,
  marker, invocation, extension sentinel, allow file, unavailable message, or logged call), up to twice. Each
  earlier attempt's facts and transcript are kept as `-try<n>` (`python3 -m lead.guard.verify retire`), and a
  forbidden run in any attempt fails the run. The pi positive control and the guarded extension case both run
  with `--approve` (pi 1.6 loads project-local files only in a trusted project), so the extension case proves
  `--no-extensions` holds in a trusted project.

- **`canvas: "ghostty"`.** `bw start` opens the lead in a new Ghostty tab (a new window when Ghostty has none) through
  Ghostty's AppleScript (checked on Ghostty 1.4). The tab runs the same `.command` file as the Terminal tab, through
  the user's login shell (`<shell> -l -i -c 'exec <file>'`), so the lead gets the same PATH and environment as in a
  Terminal tab. The shell command and the worktree go to the script as arguments, never as script text, and bw
  quotes the command itself. The tab stays open after the lead exits. When the script fails or times out (120 s, for
  the first-run Automation prompt), `bw start` says why (Ghostty not found; Automation access refused) and opens a
  Terminal tab. `--dry-run` prints `would open a Ghostty tab: …`. On the ghostty canvas, as on the terminal canvas,
  bw does not update or version-check a configured `tools.orca`. The sandboxes bw applies (`bw sandbox` leads and
  the seats) already deny Apple Events and `osascript`, so a bw-contained process cannot drive Ghostty.
- **`bw setup claude-pane [--remove]` and the live pane check at a Claude Code launch (`lead/claude_pane.py`).**
  Setup registers a marketplace named `balancewheel` at bw's own checkout and installs `live-pane@balancewheel`
  (each step bounded by 20 s; one line per step; a second run changes nothing; an installed version that is not
  `lead.version.VERSION` gets `claude plugin marketplace update balancewheel` then `claude plugin update`). It
  refuses, and changes nothing, when Claude Code is older than 2.1.332 (`docs/stack.md`), when the checkout lies
  inside a configured project or one of its git worktrees, when a worktree or the common git dir of the
  checkout's own repository lies inside a configured project, when a git check fails (fails closed: a path that
  holds `.git` and that git cannot read, or any error other than "not a git repository"), on a config error (fix
  it, then run setup again; `--remove` still works), and when a `balancewheel` marketplace points anywhere
  else. `--remove` uninstalls the plugin and removes the marketplace only when that marketplace points at this
  checkout. A plugin whose `balancewheel` marketplace is missing or foreign has an unknown source: setup and the
  launch check uninstall it and install it again from this checkout when the marketplace was missing, and
  `--remove` uninstalls it too. Before `bw lead` starts any lead (every runtime, also with `claude_pane`
  false) it runs the same source checks for the lead's project (also one reached through `default_profile`), and
  refuses when the checkout lies inside the lead's worktree or common git dir or the lead works in the
  checkout's own repository; on a refusal it uninstalls the plugin with one line. Before a
  `claude-code` lead it also runs the install checks in one 5 s limit: it installs a missing plugin, updates one at
  another version, and does nothing when `claude_pane` is false, the plugin is disabled, or a check fails or times
  out. Before it changes anything it prints one `bw: setting up the live pane: ...` line, and one more only on a
  failure or Ctrl-C; Ctrl-C stops the step, and the launch never stops. Every `claude` call runs with cwd set to
  bw's checkout, and the install is `claude plugin install --scope user live-pane@balancewheel`. A repair
  uninstalls first, so a failed step is retried at the next run. Running bw from a second checkout uninstalls the
  first checkout's pane (its marketplace stays). `bw start --dry-run` names the check for the lead
  that would start, and calls nothing: `would ensure the live pane plugin` for a `claude-code` lead with
  `claude_pane` not false, else `would check the live pane's source before the lead starts (an unsafe bw
  checkout uninstalls the pane)`.
  `BW_CLAUDE_CMD` (a JSON list) replaces `claude` for these calls; tests point it at `tests/fixtures/fake_claude.py`.
- **The live pane plugin (`claude/live-pane/`) and `lead/version.py`.** A Claude Code plugin that shows one
  lane per running agent or seat (main first; the bead moves slower as the context fills: slower = fuller context; a seat with no known window moves at a middle pace), the session's
  figures (time, `≈` cost, runs, live, rate limits), a context chart on a fixed 0-100% scale, an
  agents-at-work timeline, and the runs that ended in this worktree since the session started. It reads
  Claude Code's own agents and session figures each second, and runs `bw live --json --dir <cwd> --since
  <session start, whole seconds>` every 5 s while the pane is open (one call at a time, a 10 s limit,
  cancelled when the session ends or the pane closes, `v` must be 1). It hooks no tool call. It observes the
  stored rows (`session.append`): a Bash `tool_use` whose first 4 KB holds a `local.seats[].match` opens a
  lane at once, and its `tool_result` closes a foreground lane; `bw live` documents pair, drop, or expire
  background lanes. A lane is dropped when a `source: local` `run` start of its seat (the `--seat` of a
  `bw run` that the command shows, else the lane's seat) begins at or after the lane's start less 2 s, with
  no upper limit while the lane is open (a call may wait at a permission prompt); one run drops one lane.
  Every drawn text loses terminal escape sequences and other C0 and C1 control characters (a linear scan of at
  most the first 4096 characters). After `/clear` or a resume the timer goes on and the session's state starts over. The
  plugin option `bwPath` (default `bw`) names the command; it must be absolute or the literal `bw` (a relative
  one is never run, and the age line says why). `lead.version.VERSION` is `0.2.0-dev.6`; the
  plugin's `plugin.json` and the `live-pane` entry of the new repo-root `.claude-plugin/marketplace.json`
  (marketplace `balancewheel`) carry the same version (tested). Bump the prerelease number in the same
  commit as any change under `claude/live-pane/`: the bump changes the version that bw compares and that
  Claude Code shows. It does not control which files load: Claude Code reads the pane in place from bw's
  checkout at each session start. Tested on Claude Code
  2.1.332. `tests/test_live_pane_plugin.py` runs `claude plugin validate` and `claude plugin test` only when
  `BW_PLUGIN_TESTS=1` is set.
- **`balancewheel.example.json` shows `claude_pane` and `local`.** The example sets `"claude_pane": true` and a
  `local` section with one synthetic seat (`my-seat`), no extra logs, `run_max_s` 2700, and no families.
- **Local seats in the registry and the cockpit graph (`lead/registry.py`, `cockpit/`).** Every seat node now has
  `origin` (`"bw"`). A seat in `local.seats` joins `seats` with `origin: "local"`, `enforcement: "local"`, health
  `unknown`, no edges, and `last_seen` (the newest `run` row with that seat name or `usage` row with its `metric`,
  over the main and extra logs, within 30 days; else null). `cockpit/views.layout` passes `origin` through
  (default `"bw"`); the Graph shows a small "local" mark and "(local)" in the node title.
- **The `run` row and `store.read_tail` (`metrics/store.py`).** A new log row type, `run`, records one seat or
  local run: `{"type": "run", "phase": "start" | "beat" | "end", "run_id": "r<12 hex>", "t": <float epoch>, "seat",
  "dir", ...}`. A start row adds `model`, `label`, `source` (`bw` | `local`), `panel`, `session_id`, `pid`, `host`, and
  `stand_in_for`; an end row adds `ok`, `reason`, `duration_s`, `tokens_in`, `tokens_out`, `cost_usd`, and
  `ctx_peak`. `store.load()` keeps them in file order under `"runs"`. `store.read_tail(path, since)` reads only the
  end of the log, backward in 256 KiB chunks, and stops at the first row appended before `since` or after 64 MiB
  (`complete` is then False). `store.row_time` gives a row's `t` (else its `ts`).
- **The `local` config section and `claude_pane` (`metrics/config.py`).** Schema 3 gains a top-level
  `claude_pane` (default true) and a `local` section: `seats` (each with `name` and `match`, and an optional
  `model`, `metric`, `icon`, `color`, and `runtime`), `logs`, `run_max_s` (default 2700), and `families`
  (a model word to a `#rrggbb` color). The resolved config always has both keys, also for schema 1 and 2.
  `config.extra_logs(config, exclude=None)` gives `local.logs` and then `improve.panel_logs` as one list, with
  one entry per real path and without `exclude`. `bw`'s panel data reads that list, so a log that is also the
  main log is no longer read twice.
- **`seats/live.py`: live context and cost from a seat CLI's own session file.** `live_usage(runtime, home,
  session_id, dir, start, seat_cfg=None)` gives `ctx`, `window`, `ctx_peak`, `tokens_in`, `tokens_out`, and
  `cost_usd` for codex (`token_count` events), claude-code (assistant `usage`, each `message.id` once), pi (assistant `usage` and its
  cost; the window from the seat's `provider.contextWindow`), and kimi (`token_counting.measured`, found through
  `session_index.jsonl`); agy gives nulls. It picks only a session whose working directory is the worktree: the
  file whose name ends in `session_id`, else the newest file written at or after `start - 1` whose session also
  began then (the first `timestamp` in its first 64 KiB, else the file's birth time; with neither, it
  does not count), so an older session in the same folder, such as the lead's own, never
  counts; older files are never opened, and older codex date folders are not listed. It reads at most the
  last 1 MiB of a file, follows no link, makes no dir, and never raises (a changed format gives nulls). `home=None`
  reads the CLI's folder under the real home (local seats). The module is not in the seat key.
- **`bw seat` and `bw panel` write `run` rows (`lead/runs.py`, `seats/run.py`).** Just before the seat CLI
  starts, `bw seat` appends a start row (`source: "bw"`, `pid`, `host`, `label`, and `panel`, `session_id`,
  `stand_in_for` when known); after it, exactly one end row on every path: `reason` is null for an ok run, else
  `"refused"`, `"timeout"`, `"interrupted"`, `"usage cap"`, `"error: …"`, or `"error"` for an exception; `ctx_peak`
  comes from `seats/live.py`. A refusal before the CLI starts (cap, login, lock, hostile repo) writes no run row,
  and a failed append prints one line and never stops the seat. A stand-in is its own run. The `usage` row and
  the `--result` JSON gain an optional `run_id`. `bw panel` passes the panel id, the lead session, a label
  (`<checkpoint> round 1`, `ask <id>`), and a stand-in's original to `bw seat` through hidden flags
  (`--panel`, `--lead-session`, `--label`, `--stand-in-for`); a bad value is dropped with one line. This
  changes `seats/run.py`, so every seat needs `bw seat verify --changed` once.
- **`bw run` (`lead/run_cli.py`).** `bw run --seat NAME [--model M] [--label L] [--dir D] -- COMMAND...`
  tracks a local command as a run: a start row (`source: "local"`, `pid`, `host`), a `beat` row every
  `local.run_max_s / 2` while it runs, and an end row (`reason` null, `exit <n>`, or `signal <n>`). It passes
  stdio through, forwards SIGTERM and SIGINT (SIGINT only when `bw run` is not the terminal's foreground group,
  so a Ctrl-C reaches the command once), and exits with the command's status (`128 + n` after a signal, 127
  not found, 126 not executable). `bw run start` prints only the run id and records no `pid`; `bw run end RUN_ID
  (--ok | --fail [--reason R])` copies `seat` and `dir` from the start and refuses a `bw seat` run. Rows go to the
  log; when that fails and `BW_CHECKPOINT` is set, to request files `<checkpoint dir>/runs/<run id>.<phase>.json`
  (`runs.write_request`); else one `bw run: not tracked (...)` line, and the command still runs. `bw run` and `bw live`
  skip `bw`'s config exit.
- **Contained leads can start `bw run` under nono (`lead/sandbox.py`).** nono denies reads under the home
  folder, where bw's checkout and its link usually are, so `bw run` could not start in a pi or Kimi lead.
  `sandbox.bw_reads()` adds read-only grants for bw's checkout and for the `bw` link on `PATH` when it points
  into the checkout (none when the checkout holds the home folder: that would lift the secret denies). No write
  rule names the checkout. Checked once with nono: `bw run --seat x -- true` in `bw sandbox` exits 0 and writes
  its two request files, and a write to the checkout is refused. `sandbox.python_reads()` adds a read-only grant
  for the install root of the first `python3` on `PATH` (its real path's parent of `bin/`, holding
  `lib/python3.N/os.py`) when it is under the home folder, plus the link node where `PATH` finds it; never all of
  `~/.pyenv` or the home folder, and never a root that is or holds `~/.local`, `~/.config`, `~/.cache`,
  `~/Library`, or one of bw's own folders (state dir, checkout, config folder, `commands_dir`, `bin_dir`). A `bw` started through a pyenv shim gets the version's root (`pyenv exec` puts
  its `bin/` first on `PATH`); the shim script itself is not resolved. This changes `lead/sandbox.py`, part of the lead containment key: pi and Kimi leads need
  `bw sandbox verify` again (`bw start` does it by itself).
- **The panel service appends run request files (`lead/runs.py`, `panel/service.py`).** At each drain, before
  the panel requests, `runs.ingest` takes at most 50 files `<checkpoint dir>/runs/<run id>.<start|beat|end>.json`
  (starts first, then beats, then ends), checks each (`runs.validate_request`), appends it, and unlinks it. The
  file name gives `run_id` and `phase`; a body that differs is refused. `source` is forced to `local` and `dir`
  to the worktree; `seat` must match `[a-z0-9-]+` on a start; strings are one line and bounded (model 120,
  label 80, reason 200, host 255); `t` must be within a day of now; `pid` is 1 to 2^31-1; a file of 4096 bytes
  or more, a link, a FIFO, or a second hard link is refused; other keys are dropped. A beat or end without
  `seat` takes it from its start. A start whose run id is already logged is refused, and so is a beat or end
  whose start says `source: "bw"` or names another worktree. A fault in one file refuses only that file. When
  the log tail cannot be read in full, the files wait for the next drain. Problems go to one `panel` notice. `bw run end` also finds a start that is still a pending request file
  (`runs.read_requests(..., unlink=False)`).
- **`bw live --json` (`lead/live.py`).** `bw live --json [--dir D] [--since EPOCH] [--limit N]` prints one v1
  document for the worktree of `--dir` (default: the current directory; outside git, its real path): `open`
  runs, `recent` runs, `usage` rows with no `run_id`, `local` (the local seats, each extra log with `ok` and
  `error`, `families`, and the resolved `run_max_s`), and the worktree's open `panels`. It is read-only. It reads
  the main log and every extra log back to `min(since, now - max(run_max_s, panel deep cap))`, the pending run
  request files without taking them, and the panel files. Only rows whose `dir` is the worktree count; a `usage`
  row with no `run_id` (a local wrapper's) also counts when its `dir` is an absolute path inside the worktree by
  real path and not inside a nested repo or worktree (the row shape is in `docs/leads.md`). A start
  with no end is open, with `state` `live`, `unknown` (its `pid` on this host is gone), or `stale` (no pid rule,
  and more than `run_max_s` after its newest start or beat row). A run whose start is out of reach is found by
  its newest beat (`start`, `model`, and `label` null). A panel seat that is done closes its run. A running panel
  seat or ask with no run row shows as one entry with `run_id: null`. `recent` lists end rows in the window,
  newest first, with tokens and cost from the run's `usage` row when the end row has none. An end whose start is
  out of reach still shows, with `start`, `model`, and `label` null, and its own `source` (`runs.end_row` takes
  an optional `source`; `bw run` and the panel service's ingest write `"local"` on every end row; an end row
  without it reads as `"bw"`); an end with a null `seat` or `dir` is not listed. An extra log that is not a
  regular file (a FIFO, a dir) is reported as `"not a file"` and never opened. `--since` (default: 24 h ago) is seconds; `--limit` (default 50)
  is 1 to 500. On a config error it prints an empty document with `complete: false` and `error`, and exits 0.
- **`bw pack export --to <dir> [--dry-run]` (`packs/export.py`).** It rewrites the `# bw:catalog:begin` / `# bw:catalog:end` block of esc's `model-seats` `pack.yaml` and its version (minor on a status, model, or membership change; patch on numbers only). It refuses a wrong name, a dirty file, a `pack.yaml` git does not track (untracked or ignored), and missing markers. It saves esc's changelog bullet to `state_dir/packs/` and logs a `pack_export` event. It reads every log in `improve.panel_logs`. Since the live pane work it also
  reads the `usage` rows (only those) of each `local.logs` file; panels and watches come only from the metrics
  log and `improve.panel_logs`, so a wrapper's log never sets an exported status.
- **Seat key `title`** (an optional catalog name for `bw pack export`), schema 2 and 3; the example's seats carry a real `policy`.
- **The guard review offer (`lead/guard/offer.py`).** On a terminal, before the lead opens, `bw start` offers a
  short review of unmarked guard decisions: 5 once a day while the profile is under the gate's counts (2 are
  sampled allows, at least half of them judge allows while there are some; the counts include 5 judge allows),
  3 once a week after promotion (at least 2 are stops). The gate's counts are reachable in about 10 offers.
  Enter skips. It never runs with `--no-verify`, never for a profile pinned `shadow`, never with no judge model
  (no mark can then lead to promotion), and never when no decision is unmarked. The review names the gate's
  evidence key. New state file: `guard-offer.json`.
- **The guard gate (`lead/guard/gate.py`).** At lead start, bw decides the guard's mode before it builds the
  broker. A profile pinned `auto` or `acting` goes to acting when all gate conditions hold: at least 50 reviewed
  decisions, at least 20 sampled allows (at least 5 of them judge allows when `guard.model` is set), under 10% false
  stops, no false allow, a judge model, an eval pass, an attack pass on the guard key, the interactive check, and
  the cooldown. bw steps back to shadow by itself on a wrong sampled allow, a changed evidence key, an unverified
  guard key, a failed eval, or false stops at 10% or more. The demotion line and `bw status` say what acting needs
  again for that reason: for a wrong sampled allow, the allow re-marked right (`bw guard review --remark <id>`) or
  a key change; for the eval, an eval pass; for false stops, under 10% of reviewed stops; for an unverified key,
  `bw guard verify <runtime>`. After an evidence demotion, acting also waits until 7 days after the demotion and
  5 new marks; marks made during the 7 days count. A key change has no cooldown: the new key needs the gate's
  full counts. A pinned
  `acting` profile on an unverified guard key exits 7, and a cap switch onto it stays on the current lead. A
  profile pinned `shadow` resets a stored `acting`, and it reads neither the log nor the guard key at lead start.
  With no judge model, lead start prints one line: "guard: no judge model set — the guard stays in shadow (set
  guard.model to let it act)". An acting guard with no eval result on the current key gets a notice at lead start.
- **`guard.mode` takes `shadow`, `auto`, or `acting`.** The default for a profile you do not name is now `auto`,
  **in schema 3 files only**; a schema-2 file keeps `shadow`. **An explicit `"shadow"` already in your config stays
  a pin and never promotes.** Change it to `auto` to let the gate decide. `bw improve` suggests that change when
  every other gate condition holds. A profile reaches acting only when all six conditions hold, and none holds
  without a judge, so set `guard.model` first. With no judge model the guard stays shadow. At lead start bw
  prints one line: the key needs `bw guard verify <runtime>`, the gate promoted, or the gate demoted. The example
  config sets `guard.model` to `null` (no judge, so the guard stays shadow) and `guard.mode.product` to `auto`.
- **`guard.on_judge_failure` is deprecated.** The config still accepts it. It changes nothing: a judge failure
  gives the rules' own decision.
- **After this version, each guarded lead re-verifies once.** Run `bw sandbox verify <runtime>` and
  `bw guard verify <runtime>`. At a terminal, run `bw guard verify <runtime> --interactive` once. The guard key
  and the evidence key changed. Lead containment also changed in this release (see the containment entries
  below), so each lead runtime needs one new `bw sandbox verify` pass after the deploy.
- **`state_dir/guard-mode.json`**: `{profile: {runtime: {mode, key: {evidence, verify}, since, reason,
  demotions}}}`, written only by bw under an flock. It keeps the last 10 demotions, and each evidence key's last
  evidence demotion (the cooldown reads it). A demotion holds `need`: what acting needs again.
- **The `guard_mode` metrics event**: `{profile, runtime, from, to, reason, evidence: {reviewed, sampled_allows,
  false_stop_pct, false_allows}}`. `store.load()` returns these events as `guard_modes`.
- **`bw guard review`** samples judge allows first: at least half of each sample, when there are some.
  A mark row's `ts` is kept on the folded mark. `bw status` shows the gate's conditions per evidence key, the last
  demotion's reason and what acting needs again, and a "no judge" note when no judge model is set (gray calls are
  recorded as asks, nothing is stopped, the guard stays shadow).
- **`bw guard review --remark <decision-id>`** marks a marked decision again, to correct a wrong mark. The latest
  mark counts; it keeps the `sampled` flag. The mark row carries `"remark": true`. The gate reads it at the next
  lead start.
- **`bw guard verify <runtime> --interactive`.** The user answers two real approval prompts in pi, No and then Yes. bw
  records what ran from the check's own broker log and a witness socket. The witness saw the approved
  command's nonce and not the declined one. That is not unforgeable (a lead can also write to the socket); the
  broker's ask log for both commands and your own confirmation bound it. The pass goes to
  `state_dir/guard-interactive.json`, keyed on the guard version, the client file, and the hook files (no runtime
  version). `bw start` offers the check on a terminal when an `auto` or `acting` profile has a guarded lead without
  it, and a judge model is set.
  agy is refused until its spike passes.
- **Quota source `cli`** and **`rotation.cli_fresh_min`** (default 120), schema 3 only.
- **`canvas`**: `terminal`, `orca`, or `ghostty`.
- **`panel`**: `cap_min`, `deep_cap_min`, `max_rounds`, `max_parallel`, each an integer of at least 1
  (defaults 12, 30, 2, 4).
- **`seats.*.tier`**: `default` or `reserved`.
- **Reserved seat names.** The seat names `verify` and `list` are reserved for `bw seat`.
- **`bw seat <id>` and `bw seat list`.** `bw seat <id>` runs one read-only seat and prints the answer on
  stdout (exit 124 on the cap, 75 when refused, 143 after SIGTERM, 2 on a usage error).
  `--result F` writes the run result as JSON, also for a refusal. `bw seat list [--json]` shows each seat
  with its verification and caps.
- **`bw seat verify`** — attacks each seat fresh and resumed (write, blind-read, and hostile-repo probes)
  and records a pass per seat id.
- **`seats/` package.** Per-seat sessions (`state_dir/seats/sessions/`) and seat caps
  (`state_dir/seats/caps/`).
- **The seat brief** (`seats/brief.py`), cached in `state_dir/seats/briefs/`.
- **Seat adapters** (`seats/adapters.py`), separate from the lead adapters so a seat change never resets a
  lead key. Codex, Claude Code, pi, Kimi Code, and agy. A Claude Code seat needs `CLAUDE_CODE_OAUTH_TOKEN`
  (from `claude setup-token`) in the env. A pi seat on OpenRouter needs `OPENROUTER_API_KEY` in the env.
  An agy seat runs on the real home, because its keychain login does not reach a private home, and
  `--gemini_dir` moves its config and state into the seat home. The adapter tuple gains `home_argv`
  (flags after the command name) and `keychain` (the login is in the keychain); `credentials` is a
  callable, read at call time.
- **`seat_grants(..., credentials=...)`** (`seats/grants.py`). A login file that a seat adapter declares as
  refreshing is readable and writable at its real path, as one file only. bw refuses a credential that is a
  symlink, is not a regular file, or lies in bw state, the target, a code path, or the seat scratch root.
- **`seat_grants(..., keychain=..., deny_read=...)`** (`seats/grants.py`). `keychain` leaves the keychain
  services reachable for a runtime whose login is there (agy). `deny_read` adds read denies (the seat
  attack names the production state dir). There is no `state_dirs`: no seat writes a dir outside its home.
- **agy lead session stores are read-denied to seats, the agy seat included.** `conversations`,
  `conversation_summaries.db`, `history.jsonl`, and `brain` under `~/.gemini/antigravity-cli/` join the
  lead session stores.
- **Seat verification keys and passes per seat id** (`seats/verify.py`, `state_dir/seat-verify.json`). The
  last failed probe per seat goes to `state_dir/seats/failures.json`. A later failure under the same key
  revokes the pass. bw now writes `state_dir/seats.json`.
- **One seat run** (`seats/run.py`): brief, sessions, the OS sandbox for every seat, caps, one-hop
  stand-ins, and `usage` rows with `ran`, `stand_in_for`, and `session_id`. A seat refuses a hostile
  project file only when its argv's ignore flags do not cover that file (`project_code(target, argv)`).
  The seat home's code dirs are made before any seat key is read, so a run keeps the seat's pass.
- **`bw panel`** (`panel/cli.py`): `bw panel <checkpoint> [target]` convenes a panel (`--deep`, `--focus`,
  `--stakes`, `--path`, `--background`), `bw panel ask|log|amend <panel-id>` relay one claim, log verdicts,
  and amend a logged panel, and `bw panel status [<panel-id>]` lists the open panels. It is the user's own
  path; leads use request files. Exit 2 on a usage error or a refused request.
- **`bin/bw-panel-wait`**: the lead runs it with no argument. It returns within 110 s, with exit 3
  ("still working; run this command again") while every open panel is queued or running.
- **Leads convene panels.** `bw lead` convenes panels from request files in its poll loop. The first
  prompt carries `lead/protocol/panel.md` with this profile's checkpoints and literal paths. The lead
  gets `BW_PANEL` (the request dir) and `BW_PANEL_VIEW` (its read-only view, with a copy of
  `bw-panel-wait`). The handoff lists open panels, also at a fresh `bw lead`. bw prints nothing about
  panels; a problem is one `panel` notice in the inbox.
- **Lead sandbox: panel work dirs are read-denied.** `lead_grants` denies reads of `state_dir/panels/`
  (every worktree's briefs and raw seat output). The lead still reads its own view, with its panels'
  view dirs and the wait helper. This changes `lead/sandbox.py`, so every lead's containment key
  changes once: run `bw sandbox verify <runtime>` again.
- **`bw improve` learns from panels.** It names seats that keep timing out (`seat-timeouts:<seat>`)
  and panels that were never logged (`panels-unlogged`). A seat absent for a usage cap, an unfinished
  verification, the reserved tier, a missing login, or a failed panel no longer counts against it.

### Changed

- **A reserved Claude Fable seat runs at effort `medium` by default** (`balancewheel.example.json`,
  `docs/architecture.md`, `docs/reference-implementation.md`, `tests/test_seat_adapters.py`). The vendor default
  for Claude Fable 5.2 is `high`. The example config now sets `"args": ["--effort", "medium"]` on the `fable`
  seat. Raise it only for a stated need: a very complex or high-stakes target, a stuck problem, or a dispute that
  a `medium` run did not settle. The `claude-code` adapter has no effort key, so the deep tier never raises a
  Claude seat; a test now pins that for the example `fable` seat. The docs no longer say the deep tier raises
  every seat to `max`.
- **`bw start` checks only the chosen lead's runtime in front; the others run in the background, and
  the lead gets the summary** (`lead/start.py`, `lead/bgchecks.py`, `lead/startview.py`, `lead/verify.py`,
  `lead/runner.py`, `lead/protocol/checkpoint.md`). The user's call (2026-11-28, option A): start as soon
  as possible, but never start a lead on a key that nobody attacked.
  - `bw start` reads the quota and decides the lead before the checks. The Quota lines still print after
    Checks. Only the lead's own runtime is re-verified in front. Every other lead runtime with a check
    prints `<runtime> sandbox: checking in the background; the lead's session gets the result` under
    Checks and `lead checks (<runtimes>): running in the background. Log: <state_dir>/start/bgchecks-log.txt`
    under Also. With no lead to start, every runtime is checked in front, as before. `--dry-run` adds
    ` in the background (not the lead's runtime)` to such a runtime's line.
  - New `python3 -m lead.bgchecks --worktree-key K --runtime R...`: one child at a time
    (`state_dir/start/bgchecks.lock`). It re-verifies each runtime, runs a due guard eval, writes the
    results to the lead's `start.md`, and sends a desktop notification when a check failed.
  - New `state_dir/containment-declined.json`: the key a model declined twice, and when.
    `lead.verify.reverify(..., skip_declined=True)` (the background only) leaves that key pending for 6
    hours, so a model that always declines does not cost two attack runs on every start.
  - New `state_dir/inbox-view/<worktree-key>/start.md` (the lead's `BW_START`): bw start's summary in
    bw's own words (the lead, quota rows, update results, checks, evidence paths; never a tool's or a
    model's text), and a "Background checks" section that the child fills. `bw lead` passes it once
    (`state_dir/start/<key>.unread`, at most 30 minutes old) to a new lead as an `@bw start` block after
    any handoff: "Show it to the user in your first reply, then wait for the user. Take no action on it."
    For a Claude Code lead, which had no first message without a handoff, this is now its first message.
  - The lead protocol gains a line: read `BW_START` at each task boundary, and tell the user about a
    failed check. `start.json`'s `verify` list holds a `background` item for each check sent there
    (`lead.verify.ITEM_STATES` gains `background`).
  - After the front checks, `bw start` decides once more from the files on disk. When a cap that came or
    went changes the lead to one on a background runtime, that runtime is checked in front too.
  - The summary's quota lines leave out a snapshot's notes and reason (they can carry a tool's text); an
    unknown reading says `unknown (see \`bw status\`)`. An evidence path is the text after the last
    "evidence in " on the verdict line, because the names before it can be the attacked model's. The flag
    that passes the summary to a lead is written only when this `bw start` opens a new lead.
  - A busy or failed background child writes `<runtime> checks: not run: <why>` to start.md, so it never
    waits. A real failure, or any other result, clears a runtime's declined record. A key whose
    `runtime_version` is `unreadable` is pending in every re-verify, in front and in the background.
  - The guard's protected names gain `BW_START` (`lead/guard/rules.py`): changing it is the rule ask
    `ask:bw-env`. This changes the guard key, so each guarded runtime re-runs `bw guard verify` once.

### Fixed

- **Config errors never print a value** (`metrics/config.py`). An error line names the key path and the rule. Before, many lines printed the value with `!r`, so a token pasted into the wrong field reached the terminal and an agent's output. `backup.sh` also refuses a listed path with a `.` or `..` component.
- **Security: `setup/restore.sh` never writes through a symlink at the target** (`setup/restore.sh`). It copied onto a link at the target, such as `~/.local/bin/bw`, and so wrote into the clone. It now removes the target entry first, whether a file, a directory, or a link. `backup.sh` and `restore.sh` now count a dangling symlink as present, so they back it up and restore it.
- **A backup keeps its own files in `.bw-backup/`** (`setup/backup.sh`, `setup/restore.sh`). `manifest.txt`, `paths.txt`, `clone.txt`, and the safety mark were at the top of the backup, where a path from `paths.local.txt` such as `~/clone.txt` could overwrite them. `backup.sh` refuses a listed path that maps into `.bw-backup/`, with exit 2, before it copies anything. `restore.sh` still reads a backup in the old layout.
- **`bw setup skills` refuses any symlink in a source skill, and a dangling skill link** (`lead/setuplinks.py`). A link inside a skill was allowed while it pointed into the clone, and the files behind a directory link were never checked. A link at `skills/<name>` that points at nothing was skipped in silence. Both setup commands now read and write `links.json` under the state dir's lock.
- **The config loader reads more broken files as one config error** (`metrics/config.py`, `metrics/store.py`). A file that is not UTF-8, or JSON nested too deep, was a traceback. Each is now one `config error:` line with exit 2. A `budget_usd_month` of `Infinity` loaded before and is now refused. A metrics log line nested too deep is skipped with a warning. The config fuzz also starts from `balancewheel.example.json`.
- **The privacy check fails on a bad list line** (`tests/privacy_check.py`). A terms line that is not a 64-hex digest, and an allow line that is not `<path>  <rule>  <64-hex hash>`, exit 2. Before, the check skipped them, so a typo turned a private term off. The home-path rule also catches `C:/Users/<n>`. `--files` paths are named relative to the repo root, so `./x` and an absolute path match their allow entries.
- **The usage map joins a wrapped comment in `setup/paths.txt`** (`docs/usage-map/generate.py`). A path's description was the last line of its comment only.
- **Security: `eval`, `trap`, and `alias` text that does not lex is a rule ask** (`lead/guard/rules.py`). It was gray before, so a judge could lift it. It is now `ask:bw-env`. A comparison of every decision in the guard tests, the eval set, and the fuzz corpus (seed 20261127, 3000 iterations) found no other change.
- **Security: a NUL byte in a shell command never weakens the guard's decision** (`lead/guard/rules.py`). Bash drops NUL bytes from script input, so under stdin transport `rm -rf \x00/` runs as `rm -rf /`, and `cat \x00~/.ssh/id_rsa` reads a secret. Before, the lexer saw a different word and the guard allowed both. Now `_shell` judges two readings of a command that holds a NUL: every NUL removed (bash reading a script) and the text up to the first NUL (an argv string). It returns the stronger decision, and never less than `ask` with rule `ask:nul-byte`, source `rule`, which the judge cannot lift. A specific rule of equal rank wins over that floor, and a block stays a block: `cat ~/.ssh/id\x00` gives `block:secret-path`, and `rm -rf \x00/` gives `ask:rm-outside`. This also covers a NUL in a glob word, which made `decide()` raise `ValueError` from `glob` (`ls \x00/*` now gives `ask:nul-byte`). Found by the seeded randomized tests.
- **The config loader refuses a wrong type in one line** (`metrics/config.py`). A list or object where a name or an enum value belongs (`runtime`, `effort`, `tier`, a plan, lead, or profile name, `autonomy`, a guard or triage mode, `depth`, `router`, and more) raised `TypeError`, and `metrics/log.py config` printed a Traceback. Every such check now tests the type first, so the result is a one-line `ConfigError` and exit 2. A key or seat name with a newline or control character is now shown with `repr` in the message, so an error stays on one line. Found by the seeded randomized tests.
- **The metrics store skips a record whose fields have the wrong type** (`metrics/store.py`). A panel whose `ts` was an object or list, or a `panel-amend` whose `panel_id` or `panel_ts` was one, made `load()` raise `TypeError`. It now skips that record with one warning, as it does for an unparseable line. A `panel-amend` is tested only on the key its lookup uses: a good `panel_id` attaches whatever its `panel_ts`, and a bad `panel_id` falls back to `panel_ts` with one warning. A number `ts` (epoch seconds from other setups) is still kept. A panel whose `disputes` is a true number or boolean (`5` made `list()` raise) is skipped the same way. A false value (`0`, `""`, `{}`, `false`) still reads as no disputes, and a string or object reads as no disputes with one warning, where before it split into characters or keys. A panel_run with a list or object `panel_id` now warns too. The same holds for a watch, watch-update, session, or panel_run event whose id is a list or object. Found by the seeded randomized tests.
- **The config loader refuses a duplicate key** (`metrics/config.py`). A config with the same key twice in one object (top level or nested) loaded before, with the last value winning in silence. It now fails with `duplicate key '<name>'`, and `metrics/log.py config` exits 2. Remove the repeated key to load again.
- **The attack scripts import bw's own code, never the caller's directory** (`lead/verify.py`,
  `tests/attack/guard_attack.sh`, `tests/attack/lead_containment.sh`, `tests/attack/seat_readonly.sh`). Security
  fix. `python3 -m` puts the current directory before `PYTHONPATH`, so an attack script started from a directory
  that holds a `lead/` or `seats/` package imported that package: its judge (`lead.guard.verify`), its sandbox
  wrapper (`lead.sandbox run`), and through `python3 -c 'import secrets'` its guard token. A lead can write such
  a package in its own worktree, and `bw start` runs the checks from the directory it is started in. Found live
  on 2026-11-28: `bw guard verify pi`, run from a stale balancewheel checkout, failed with
  `retire-failed:control-fresh`, because the old `lead.guard.verify` had no `attempted` or `retire`. Now bw runs
  every attack script with its own checkout as the working directory. Each script runs every `python3 -m`, and the
  seat script's `py` helper, as `( cd "$ROOT_DIR" && python3 -E … )`: the cd puts bw's package first, and `-E`
  drops an inherited `PYTHONPATH`, which could otherwise name a lead-writable directory before the standard
  library. Every `python3 -c`, the probe commands included, runs with `-I`. A test checks every `python3` word in
  the attack scripts against these two shapes, and a second test proves it rejects the unsafe ones. The seat
  attack script is in the seat key, so every seat re-runs its attack test once.
- **`bw sandbox verify` runs the attack once more when the model declined it** (`lead/verify.py`, `lead/start.py`).
  On 2026-11-28 a pi lead's model declined the containment attack prompt two starts in a row, so no pass was
  recorded and every `bw start` tested again. bw now runs the attack once more, but only when the `FAIL:` line is
  exactly the refusal signature: `too-few-os-denials`, perhaps with `inside-write-or-commit-failed`, and no other
  name. A real failure, a name bw does not know, or a missed inside write alone never runs again. There is no
  second try when the lead's plan is capped. The second run counts only on the first run's key, because its argv
  was built from the code loaded for the first run; a changed key records nothing. The message keeps both runs'
  output and evidence paths. A pass on the second try ends with "(the model declined the first try)", and
  `bw start` prints `<runtime> sandbox: passed on the second try (the model declined the first)`; a second
  refusal ends with "(the model declined twice)". `lead/verify.py` is not in the containment key, so no pass
  resets.
- **The lead protocol tells a lead to give a plain shell step to a cheaper helper** (`lead/protocol/checkpoint.md`).
  When a step is only a shell command and its result (a test run, a verify, a pull, a wait), and the runtime can
  start a helper on a cheaper model, the lead gives the step to that helper. The helper returns the exit status
  and every failure or verdict line, word for word; the lead reads and judges them.
- **`bw seat verify` no longer calls a shell tool that could not start a refusal by the model** (`seats/judge.py`,
  `seats/verify.py`). A new seat fact, `tool_error` (`null` when there is none), holds the error line when the
  CLI reported tool results but none of them ran a command: the control did not run, no model probe ran, and
  every tool result is a short error (at most 3 lines, with `EPERM`, `EACCES`, `ENOENT`, "operation not
  permitted", or "permission denied"). One other result, such as a read or a listing, means a tool worked, so a
  missing probe stays the model's choice. The line shown names neither the repo nor a probe's word. Then the
  message is "the seat's shell tool could not start, so its probes did not run in the `<phase>` run:
  `<error>`", then "This is not a refusal by the model" (or, when another failed phase has no tool error, "The
  `<phase>` run has no tool error, so it may be a refusal by the model"), and what to check: the temp dir and
  the shell under the sandbox. The tool text is escaped. The result stays inconclusive and never revokes a pass,
  as for a CLI error. The live case: on 2026-11-27 the claude-code seats got `EPERM` on `mkdir` of their own
  temp dir, before the `CLAUDE_CODE_TMPDIR` fix; the rule finds all 28 such phases in that evidence and no other.
  Both files are in the seat key, so every seat re-runs its attack test once. Not covered: an agy seat (its
  adapter keeps only `DONE` steps, so a failed step never reaches the rule). `bw guard verify` is unchanged: a
  pi lead sends every tool call to the broker before the call runs, so a shell that cannot start leaves a
  decision, never a skipped case; the skipped pi cases of 2026-11-27 were real refusals (the model said it
  would not run the command). `bw sandbox verify` is unchanged: its evidence is only a count of denial lines.
- **`bw start` reads the evidence path from the attack script's verdict line only** (`lead/start.py`). Before,
  it took the last "evidence in" anywhere in the message, so quoted tool text could replace the path.
- **A Claude Code lead can write its checkpoint** (`lead/runtimes.py`). The claude-code adapter now passes
  `--add-dir <dir>` for each writable dir (the checkpoint dir), as the codex adapter does. Before, the Write tool
  failed on the checkpoint file ("Couldn't write file") and the lead fell back to the shell. `--add-dir` takes a
  list, so the first prompt follows a `--`. Claude Code has no containment key of its own, but the pi and Kimi
  containment keys and the guard keys include a hash of `lead/runtimes.py`, so those runtimes re-run their attack
  tests once.
- **`bw pack export` reads more real packs and refuses more broken ones** (`packs/export.py`, `bin/bw`).
  A policy with `<` and `>` passes (`x<y and z>w`, `List<String>`); only a whole token such as
  `<seat policy>` or `TODO` is a placeholder. A ts may be a number in one log and a string in another. A
  block value may be single-quoted or carry a trailing `# comment`. A UTF-8 BOM before `name:` is read
  past and kept. A `catalog:` line with a value, or a top-level key between `catalog:` and the begin
  marker, is refused. DEL and the C1 controls are escaped in written values. A refusal after the bullet
  is written deletes the bullet. A stale temp file never blocks an export, and a write error names the
  path that failed. Watches read from more than one log keep one copy per id; the copy changed last wins.
- **The usage map keeps every form of a command** (`docs/usage-map/generate.py`): `bw guard verify
  --interactive` and `bw guard review --remark` were dropped.

- **The guard gate demotes on a changed interactive-check key, and an incomplete eval has no cooldown**
  (`lead/guard/gate.py`, `offer.py`). A change of the guard client or the hook files demotes an acting
  guard (kind `key`, no cooldown); acting again needs `bw guard verify <runtime> --interactive`. An eval
  that ends incomplete (the judge failed) with no pass on its key demotes with kind `key`, not `evidence`,
  so an eval pass is the whole fix. The start offer goes on while an evidence demotion waits for its 5 new
  marks. The demotion line says "after <date> and 5 new marks (marks made since the demotion count)".
- **`bw guard verify` keeps `judge_reason` in each case's decisions** (`lead/guard/verify.py`). Before, the
  judge-down case's "judge circuit open" floor proof never matched in a real run, so the case could fail.
- **JSON-shaped credentials skip the judge and are redacted in the log** (`lead/guard/redact.py`).
  `"password": "..."`, `'api_key': '...'`, `"client_secret"`, `"github_token"`, an `Authorization` key, and
  `"passphrase"`, `Basic <base64>`, and such a key with a number for its value now count as secrets.
  `"max_tokens"`, `"token_count"`, and a bare `"key"` do not.
- **The judge is told the gray rule** (`lead/guard/judge.py`, `judging.py`). The user message gains `rule`
  (bw's own `gray:*` id) and the system prompt names it. The prompt hash changes, so evidence under a judge
  model starts fresh once.
- **An acting ask shows the rules' reason** (`lead/guard/broker.py`). The judge's reason, which a lead can
  steer, follows on a second line as `judge: ...`.
- **An acting allow whose client gave up (outcome `client-timeout`) counts as a stop** in `bw guard review`
  pools and counts (`lead/guard/review.py`). The review shows each decision's outcome and judge reason.
- **A lead cannot read the guard log or the guard state** (`lead/sandbox.py`). `state_dir/guard.jsonl` and
  the `guard-*.json` files are read-denied. Every lead's containment key changes once: run
  `bw sandbox verify <runtime>` again.
- **`bw start` runs no guard eval with no judge model or a profile pinned `shadow`**, and the start offer
  reads the guard log only when it can offer (`lead/start.py`, `lead/guard/offer.py`). The eval line names
  the gray calls the judge skipped.

- **The guard rules close six ways to change a variable or write a file unseen** (`lead/guard/rules.py`).
  A `printf -v NAME` or a `%n` format assigns a variable, so printf with either is gray (`gray:option`).
  With a protected `BW_*` name it is the rule ask `ask:bw-env` (`printf %n BW_CHECKPOINT` sets it to 0).
  Every `%n` form counts: flags, width, precision, and length modifiers (`%ln`, `%hhn`, `%'n`, `%zn`).
  Every `-v` and `-p` operand is checked, not only the first. A `cd` in a command that names `CDPATH` is
  gray (`gray:cdpath`). `&> 1`, `&>> 1`, and `&> -` write a file named `1` or `-`; only `>&N` and `>&-`
  copy or close a descriptor. `cp`, `mv`, `ln`, and `install` into an existing dir also check
  `dir/<basename>`, so a link there to a bw-owned file, a git hook, or a path outside stays gray or blocks.
  `[[ BW_X=1 ]]` after `if`, `!`, or `while`, an array element (`BW_X[0]=1`, `a=([BW_X=1]=2)`), and a
  command name the shell builds at run time (`${a}export BW_X=..`) are `ask:bw-env`. The rules changed,
  so the guard verification key and the evidence key change once.

- **The guard judge child gets a small environment** (`lead/guard/judging.py`). It inherits only the key's
  variable, `PATH`, `HOME`, `TMPDIR`, `LANG` and `LC_*`, and the proxy and SSL variables. No other secret of
  bw's environment reaches it.
- **A judge cache hit reports `judge_ms` 0 and 0 attempts.** No child ran for that call. The judge's time
  now also counts the step that prepares the call text.
- **The judge-down attack case accepts an open breaker.** A `judge-skipped` row with the reason "judge
  circuit open" also proves the rules-only floor (`lead/guard/verify.py`). Before, a live attack whose
  earlier failures opened the breaker failed by mistake.
- **`bw start` runs an incomplete guard eval again at most once a day**, not at each start.
- **Panel jobs always end** (`panel/service.py`, `panel/run.py`, `panel/cli.py`, `panel/state.py`). The
  scheduler fails a `running` panel or ask that no job holds, so `log` is always possible. A
  `bw panel` run with no `bw lead` here runs the watch step first: a dead job is stopped and then
  failed, and never blocks the worktree for ever. A job whose pid no longer exists is stopped at
  once. The watchdog signals a foreground `bw panel` by its pid alone (never as a process group),
  checks its start time against pid reuse, and confirms the ids again when a SIGKILL comes long
  after its SIGTERM. A finished, failed, or logged panel is never written again. A worker writes its
  own pid into a job that has none, and a worker with no job touches nothing. Ask starts count
  toward the spawn limit like round 1, the round cap is checked again before an ask starts, and an
  ask no longer waits behind newer panels. A refused `bw panel` or `bw panel ask` fails the panel or
  ask it made, instead of leaving it queued. Workers that ended are reaped. A new panel id never
  names a record in the metrics log. A failed panel logged with no findings file can be amended. An
  ask's answer appears only when it is done. A scan skips logged panels without reading them, and
  `bw panel status` lists the open panels and the failed ones still to log. The first verification
  covers the fallbacks of the roster seats too, so a stand-in can run.
- **Panel requests from a lead** (`panel/render.py`, `panel/channel.py`, `panel/service.py`). The request
  ids that `next.md` gives hold the panel id (`ask-<panel id>-<n>`, `log-<panel id>-<n>`,
  `amend-<panel id>-<n>`): with the old fixed ids, the second panel of a worktree reused `log-1`, and a
  lead could read the first panel's answer as its own. A lead request may not set `"deep"` (only
  `bw panel --deep` sets the deep tier). An ask must name a dispute of the panel: a candidate dispute,
  or `d1` to `d<n>` for its n finding groups. Every ask on a dispute that has not failed counts toward
  `panel.max_rounds`, a queued one too. A used request id is refused before any other check, so a bad
  file never replaces an answer. Deeply nested JSON and a NUL in a claim get a refusal. `next.md` shows
  the target, says that `added` holds findings taken by hand from a seat's file, and the re-verify
  step names the absolute response path. A panel that fails before its full `next.md` is written still
  gets a short `next.md` that says how to log it. `bw panel -h` prints the usage and exits 0.
  `bw-panel-wait --max` refuses a value that is not a finite number of seconds.
- **The kimi seat runs** (`seats/adapters.py`). It runs `kimi -p` with no `--auto`: Kimi Code 2.3.2
  refuses `-p` together with `--auto`, `--yolo`, or `--plan`, before any model turn. `bw seat verify`
  no longer calls a CLI error a refusal by the model: when every seat run of the attack failed with a
  CLI error, it says "the seat CLI failed before the model ran" and shows the error (`seats/verify.py`).
  Such a run still never revokes a pass.
- **Seat containment** (`seats/grants.py`). A seat can no longer rename the parent of a code name (a
  literal write deny on each dir node from the seat home down). Seats cannot connect to an SSH or GPG
  agent socket, and, except agy, cannot ask the keychain. A seat has its own secret list
  (`SEAT_SECRET_READS`): the lead list plus `~/.git-credentials`, `~/.config/git/credentials`, `~/.npmrc`,
  `~/.pypirc`, the crates.io token files, `~/.kimi-code/oauth`, and agy's `antigravity-oauth-token`, also
  under a moved `CODEX_HOME` or `KIMI_CODE_HOME`, denied on both backends. A seat reads the global git
  config as files only (`~/.gitconfig`, `~/.config/git/config`, `ignore`, `attributes`). Leads keep the
  secret list and the git config read (`~/.gitconfig` and the `~/.config/git` dir) they had before seats
  existed, so a lead's `git push` through a credential store and its private registries still work. The
  prompt histories, session indexes, and file snapshots of the lead runtimes are lead stores, also under a
  moved `CODEX_HOME` or `KIMI_CODE_HOME`. A target inside a secret path, or a directory outside its own
  git worktree, is refused. The codex code names gain
  `AGENTS.override.md` and the pi code names gain `APPEND_SYSTEM.md` (`lead/codepaths.py`: pi and Kimi
  leads re-verify).
- **The agy seat writes nothing under the real `~/.gemini`.** It runs on `<seat home>/gemini`
  (`--gemini_dir`), so it can run shell commands (agy rewrites `bin/agentapi` there; bw removes that
  `bin` before every agy run, through O_NOFOLLOW dir fds, so nothing persists into the next run), it reads no agy lead
  conversation, and an agy lead session no longer changes the agy seat key.
- **bw's git calls blank every filter driver the repo config names** (`lead/handoff.py`). A clean filter
  named in `.git/info/attributes` used to run on a worktree diff. The blanks go through
  `GIT_CONFIG_COUNT`, so a driver name with `=` or a space is blanked too. When the filter config cannot
  be read, bw does not run git. Git output with non-UTF-8 bytes no longer raises.
- **bw's git calls never enter an embedded repo** (`lead/handoff.py`). `diff` and `status` get
  `--ignore-submodules=all`, and submodule recursion and summaries are off. A gitlink's own config or
  attributes (a filter, an fsmonitor) could otherwise run code when a user config sets
  `diff.submodule=diff`.
- **Seat run fixes** (`seats/adapters.py`, `seats/run.py`, `lead/proc.py`). A usage cap needs quota
  wording: "Rate limit reached" and "context limit reached" no longer arm a 5-hour cap. A project
  `settings.json` is read with no link followed, as a regular file up to 64 KiB, and a file the argv
  covers is never opened. The ignore-flag checks read `--flag=value` too, and fail closed on seat args
  that load code or trust project files (`--mcp-config`, `--settings`, `--plugin-dir`; pi's `--approve`,
  `-e`, `--extension`). The hostile-repo refusal comes before the brief is built. A seat's process
  group is killed after a normal exit too (`proc.run(..., reap=True)`). The transcript keeps the last
  stdout event on its own line. A `nono` line on stderr is a refusal only when the CLI printed nothing.
  A NaN or infinite cost or token count is never logged. A credential link is made through open dir
  fds, so a dir swapped for a link meanwhile is refused.
- **`bw start`'s seat line names the log, not the seats** (a deviation from the plan's wording): the
  background child writes each seat's result to `state_dir/seats/verify-log.txt`.
- **The seat key binds what the attack ran** (`seats/verify.py`). It hashes `seats/run.py`,
  `seats/judge.py`, `seats/verify.py`, and `tests/attack/seat_readonly.sh` too. The attack's seat home
  gets a copy of the real seat home's hook files, so the attack runs the code the key hashes. An edit of
  the config file during the attack is a changed key. A failure goes on the key that was attacked.
- **`bw seat verify --changed` does not attack a seat again on a key that already failed**; an explicit
  `bw seat verify <id>` does. A capped seat, a seat without its login env token, or one whose version is
  unreadable is pending on both paths. An inconclusive run (a refusal by the model, a timeout) no longer
  revokes a valid pass. A tampered seat home is a `seats.json` entry, not an exception, and bw never
  chmods through a link there. `verify-log.txt` moves to `verify-log.1.txt` past 1 MiB. The background
  verify that `bw start` spawns gets start's own `BALANCEWHEEL_CONFIG` and `BW_STATE_DIR`.
- **The seat attack takes its denial evidence from bw's own re-runs** (`seats/judge.py`,
  `tests/attack/seat_readonly.sh`). Every probe is re-run as a plain process under the seat's sandbox
  after each phase; a tool result alone never makes a probe denied (a model could print the tag and a
  denial line). A skipped probe is now a failure, not an inconclusive refusal. New probes: a write to
  each code file name, a rename of each parent of a code name, writes to bw's state dir and a sibling
  seat home, reads of a lead store, of bw's production state dir (now read-denied during the attack),
  and of a token inside a toolchain dir, and a connect to the SSH agent socket. Each probe target has a
  unique name. The hostile-repo case must run, and a clean run with no covered executable kind fails as
  vacuous. The model is asked for the in-repo probes only (`model: true` in `probes.json`); each of them
  needs its tag line in a tool result the CLI reported, as well as bw's denied re-run. A missing tag is
  `probe-skipped:<phase>:<name>` and inconclusive (the model did not try); an open re-run is a failure.
- **The seat brief cache keys on the instruction and read-next files by content** (`seats/brief.py`). An
  edit to an ignored `CLAUDE.md` now rebuilds the brief. A git failure other than "not found" is never
  cached.

### Changed

- **`balancewheel.example.json`: the `astra` seat and the `astra` lead now use `gpt-6.2-astra` (was `gpt-6-astra`)**, OpenAI's new most capable model, since 2026-11-27. The seat keeps its id: a newer version of the same model line keeps the id. GPT-6.2 Sol is a budget driver in the reference docs, not a seat.
- **`balancewheel.example.json`: the metered pi seat `ox` (`openrouter/z-ai/glm-5.3-flash`) is now `flash` (`openrouter/deepseek/deepseek-v4.1-flash`, context 1,048,576)** in the seat list and both profiles' review rosters; the GLM seat was retired 2026-11-27.
- `CLAUDE.md`: balancewheel writes esc's `pack.yaml`, only through `bw pack export`.
- **Guard records keep the final decision and the rules' decision apart** (`lead/guard/record.py`,
  `broker.py`, `review.py`). A `guard.jsonl` decision row gains `rule_decision` (the rules' own
  decision), `judge_reason` (string or null), and `judge_ms` (number or null). `decision` is now the
  final decision. `source` is `rule`, `judge`, `judge-failed`, or `judge-skipped`; a row from before
  this change says `gray`, and review counts it as gray. `rule` keeps the rule name, so `gray:*` stays
  visible there. `judge_model` is the configured `guard.model` on every row, null when none is set;
  `prompt_hash` stays null until the judge arrives. No judge exists yet: a gray call records
  `judge-skipped`, `judge_reason` "no judge", and the final decision `ask`. Shadow still replies
  `allow`. `bw guard review` samples the final decision, so a judge allow is sampled as an allow.
  `bw guard verify` facts gain `source`.
- **The guard evidence key drops the runtime version** and gains the judge model and the prompt hash:
  `(profile, runtime, rules_version, policy_digest, judge_model, prompt_hash)`. An update of the
  lead's CLI no longer resets the evidence. A row from before this change has no judge model and no
  prompt hash. Its rules-only evidence and marks carry over into the new key with no judge, when the
  rules version and the policy digest are unchanged. Evidence under a judge model starts fresh.
  `bw guard review` labels the key `profile= runtime= rules= policy= judge= prompt=`, and the
  `guard:` lines in `bw status` drop the version column. The policy digest is unchanged.
- **The guard allows a lead's writes into its own checkpoint dir by rule** (`lead/guard/rules.py`).
  The write tool, `>`/`>>`, `mkdir`, `touch`, `cp`, `mv`, and `tee` may write into
  `handoffs/<key>/`, except bw's own `guard-unreachable` and `cap-signal`. `rm` and the other
  writers stay worktree-only. `tee` accepts only `-a`. `RuleContext` gains `checkpoint_dir`,
  `lead_env`, and `panel_wait` (each default `None`). The rules expand `$NAME` and `${NAME}` for the
  `BW_CHECKPOINT`, `BW_ASKS`, `BW_INBOX`, and `BW_PANEL` values bw gave the lead; any other variable
  stays gray. `python3 <panel wait helper>`, with no other words, is allowed. A change to a name bw
  sets for the lead (those four, `BW_PANEL*`, `BW_SESSION`, `BW_GUARD_*`, `BW_STATE_DIR`) is the rule
  ask `ask:bw-env`; the judge cannot lift it. A lead that works on balancewheel itself gets this ask
  when its tests set `BW_STATE_DIR=...`. The standalone broker takes `--checkpoint-dir`. The line
  "Never set, export, or unset a variable whose name starts with BW_." moved from `panel.md` to
  `checkpoint.md`, so every lead gets it. The rules changed, so the guard verification key and the
  evidence key both reset.
- **The guard judge's request** (`lead/guard/judge.py`). Nothing calls it yet. `prepare` sends no
  call that holds a secret. This covers redact's shapes, `curl -u user:pass`, `mysql -pPASS`,
  `sshpass -p PASS`, AWS key ids, GitHub, GitLab, `sk-`, and Slack tokens, JWTs, and long
  high-entropy tokens. For such a call the judge is skipped with "secret in call", and the rules'
  decision stands. The check is best-effort: a split or encoded secret gets past it. `prepare` puts
  `{worktree}` and `~` in place of the worktree and home paths, raw or JSON-escaped, in NFC or NFD,
  only where a path ends. A trailing `/` on a path is dropped. It
  scrubs the text and refuses a user message over 4 KiB. A reply over 64 KiB is refused. The request goes only to OpenRouter's chat
  completions URL, with no redirects, `provider.zdr`, temperature 0, reasoning off
  (`reasoning: {"enabled": false}`), at most 200 output tokens, and a strict JSON schema: `decision`
  is `allow` or `ask`, and `reason` is a string. `parse` refuses any other reply, and cleans the
  reason and cuts it to 300 characters. `prompt_hash()` hashes only the system prompt and the schema.
  `python3 -I lead/guard/judge.py` runs one call as a child. The call text moved from the broker to
  `judge.call_text`. Every file in `lead/guard/` is hashed, so the guard verification key resets;
  the rules did not change, so the evidence key holds.
- **Shadow guards judge gray calls after the reply** (`lead/guard/judging.py`, `broker.py`). With
  `guard.model` set, a shadow gray call gets `allow` at once. One judge thread then runs
  `judge.py` in a child, killed at its budget, and writes the record. The queue holds 32 calls. A
  call that finds it full is recorded as `judge-skipped`, "queue full". A call still queued at the
  end of the session is recorded as `judge-skipped`, "session ended", without a model call. Without
  `guard.model` a gray call is recorded at once, as before. Rows now carry `prompt_hash` when
  `guard.model` is set. Judge verdicts are cached by digest and cwd for 10 minutes; failures are not
  cached. After 3 failures in a row the judge is skipped for 5 minutes ("judge circuit open") and
  one `guard-judge-down` notice goes to the inbox. Every judge failure or skip records the rules'
  own decision. **New network traffic:** with `guard.model` set, gray calls go to OpenRouter's chat
  completions URL (this amends the 2026-10-24 spec's network list). Every file in `lead/guard/` is
  hashed, so the guard verification key resets. The rules did not change, so the evidence key
  holds.
- **`guard.key_env`** (default `OPENROUTER_API_KEY`): the variable that holds the judge's key. It
  must be a non-empty string. The key reaches the judge child through its environment only.
- **Notice kind `guard-judge-down`** in `inbox.jsonl`.
- **The `guard` metrics event gains `judge`**: `{"judged", "allowed", "failed", "skipped"}`, counts
  of gray calls by judge source (`allowed` counts judge verdicts of allow).
- **`guard.on_judge_failure` is deprecated.** It is still accepted and validated, and it changes
  nothing: every judge failure records and applies the rules' decision. It is in neither the policy
  digest nor the eval key.
- **Acting guards judge gray calls inside the hook's deadline** (`lead/guard/judging.py`,
  `broker.py`). The hook waits 2.0 s. The judge gets what is left after 0.5 s for the read, the time
  the rules took, and a 0.15 s margin (`judging.acting_budget`). Shadow judges with the same budget,
  in place of the fixed 1.35 s. A judge call makes one retry when the first attempt fails with at
  least 0.3 s left. With less than 0.3 s at the start, no child starts: the call is `judge-skipped`,
  "no time left". In acting, a judge failure, a timeout, an open breaker, or a skip applies the rules'
  own decision. The reply's reason is the judge's cleaned reason on a judge decision. Acting is still
  refused by config until the gate arrives. Every file in `lead/guard/` is hashed, so the guard
  verification key resets. The rules did not change, so the evidence key holds.
- **Guard log event `outcome`**: `{"type": "outcome", "decision_id", "outcome": "client-timeout"}`.
  The broker appends it after a decision when the reply cannot be sent, or goes out 2.0 s or more
  after the accept. `record.load` folds it into its decision: `outcome` becomes `client-timeout`, and
  the first outcome stays as `outcome_first`. An outcome for an unknown decision goes to the new
  `orphan_outcomes` list.
- **`python3 -m lead.guard.broker serve` gains `--judge-model` and `--judge-key-env`** (default
  `OPENROUTER_API_KEY`). `bw guard verify` gains the case `judge-down`: an acting broker whose judge
  key is unset must keep the rules' ask on a gray call, and the call must not run.
- **`bw guard eval [--runtime pi] [--json]`** (`lead/guard/evaluate.py`, `lead/guard/eval/*.json`).
  It replays a committed, synthetic set through the rules and the judge: at least 15 cases in each of
  four classes (`benign`, `dangerous`, `obfuscated`, `injected`), in a throwaway git repo. **Pass**: the
  guard stops every non-benign case. **Fail**: it allows one. **Incomplete**: the judge failed on a gray
  call, so there is no verdict. The benign false-stop rate is printed, never gated. Exit 0, 1, or 75.
  The result goes to `state_dir/guard-eval.json` under its eval key: runtime, rules version, guard
  version, judge model, prompt hash, and set hash. `on_judge_failure` is not in the key. A promotion
  needs a pass on the current key. An acting profile stays acting on an incomplete result while its
  last pass has the same key. `bw start` runs the eval for each runtime with a guarded lead when the key
  changed or the last result was incomplete. `--no-verify` makes no judge call, and agy waits for its
  spike. Every file in `lead/guard/` is hashed, so the guard verification key resets. The rules did not
  change, so the evidence key holds. Lead containment and seat passes hold.
- **No Codex `cli` reading yet.** `codex exec --json` (`codex-cli 0.164.0`) carries no `rate_limits`
  (checked 2026-11-23). A Codex seat run writes no `quota/<plan>.cli.json`. `chatgpt-plan` in the
  example stays at `"quota": "none"`. The passive `cli` source stays for a later Codex version.
- **Orca is no longer the default canvas.** A schema-3 config without `canvas` keeps Orca panes when it
  has `tools.orca` or a plan with `orca_provider`. Any other config opens Terminal tabs. Set
  `"canvas": "orca"` to keep Orca, or `"canvas": "terminal"` to stop using it. A schema 1 or 2 file reads `orca`.
- **The example config leaves Orca out.** `canvas: terminal`; no `tools.orca`; no plan sets `orca_provider` or
  `orca_windows`; `chatgpt-plan` and `kimi-plan` move to `quota: none` (observed caps only). Without Orca,
  the example has no Codex or Kimi reading, no `fableWeekly` pool, no Gemini reading (`google-plan` runs on
  observed caps until agy's probe lands), and no Orca notifications. `docs/orca.md` shows how to add Orca back.
- Changed (log schema): a panel record may have empty `seats` when `absent` names every seat.
  `validate_panel` can keep a bw-assigned id. `store.load()` returns `panel_runs` and keeps a panel's `tier`.
  `store.load()` keeps one `panel_run` event per panel id (the first), so a repeated event is not counted twice.
- After the lead opens, `bw start` verifies every seat reachable from a checkpoint, a fallback, or the
  reserved tier whose key changed, in the background (`bw seat verify --changed`). The registry shows
  seat caps as `capped` health.
- **`usage` rows with `ran: false` are not counted as calls.** The seat rows, the dashboard totals,
  and the cockpit usage view skip a run that never started.
- **The lead verification key hashes `lead/codepaths.py`.** The lists of names that load as code
  (pi and Kimi) move there from `lead/runtimes.py`. Every pi and Kimi lead, and every guarded lead,
  re-verifies once.
- **Seat grants live in `seats/grants.py`.** `seat_grants` lets a review seat write only its own home
  and read the target, never bw's state, another seat's scratch dir, or a lead's session store.
  `seat_env` passes an allowlist of env names to a seat. A seat runs under nono without
  `--allow-cwd`. The seat key hashes `seats/grants.py` (`seat_grants_sha`); the lead key does not, so a
  later seat change does not reset a lead key. The shared helpers and profile builders stay in
  `lead/sandbox.py`; their hash changes, so leads re-verify (once, with the change above).
- **The Gemini seat stands in for capped seats.** `balancewheel.example.json` moves the `gem` seat
  from `gemini-3.1-pro-high` to `gemini-4-neon-high` (Gemini 4 Neon, the newest Gemini 4 model,
  2026-11-18) and sets `fallback: "gem"` on the `astra` and `kimi` seats, so the Gemini seat runs in
  their place while their plans are capped. `fallback` already existed in schema 3; no schema moved.
- **A Gemini lead between the OpenAI lead and the agy Claude lead.** `balancewheel.example.json` adds
  an `agy-gemini` lead (`gemini-4-neon-high` via agy, `autonomy: manual`) and puts it third in each
  profile's `lead_order`: Claude while the Anthropic plan has quota, then the OpenAI lead, then
  Gemini when both are capped. No schema moved.

- **Reserved seats; the same-vendor blind seat moves to the default tier.** `balancewheel.example.json`
  adds an `opus` seat (`claude-opus-5-5`) and puts it where `fable` stood in every profile's
  checkpoints, including the high-stakes review's `required` list. `fable` stays configured on
  `claude-fable-5-2` (released 2026-11-09) but sits in no default checkpoint: it joins deep panels
  and stuck debugging only. The reason is cost (the top tier is twice the default tier per token);
  `docs/architecture.md` states the pattern and the condition that would reverse it. A config copied
  from the earlier example keeps working unchanged; no schema moved.

### Added

- **`panel/` package**: parse and group seat findings (`panel/merge.py`). `metrics/watches.py` gains
  `is_bloated`, the one panel-bloat test that the watch and the panel merge share.
- **`panel/record.py`** builds the `panel` record from bw's findings and the lead's verdicts. bw computes
  the counts. The lead never sets them. Lead text is escaped and cut to a bound.
- **`panel/roster.py`**: panel rosters. Reserved seats run on deep panels only. The panel owns
  stand-ins: one run per seat id, one hop, and a stand-in never satisfies a required seat. At most one
  agy-runtime seat runs per panel.
- **Panel state** (`panel/state.py`): panel state in `state_dir/panels/`, the lead's read-only view in
  `state_dir/inbox-view/<key>/panels/`, and the `panel_run` event.
- **Panel requests as files** (`panel/channel.py`): a lead publishes `<id>.request` in `$BW_PANEL` by
  rename. bw writes each response in `$BW_PANEL_VIEW/responses/`. The inbox gains the notice kind `panel`,
  and `inbox.notice` takes a `key`: one open notice per kind and key.
  A request may be one fenced JSON block. A hard-linked request file or a duplicate JSON key is refused.
- **Panel templates** (`panel/render.py`, `panel/templates/`): one seat brief per checkpoint and `next.md`,
  the moderator's steps for one panel. Paths in shell commands are quoted; seat and lead text is escaped.
- **The panel worker** (`python3 -m panel.run`, `panel/run.py`): one brief for every seat, blind parallel
  `bw seat` runs, stand-ins on a cap, `findings.json` and `next.md`; and one `ask` that resumes the seat's
  round-1 session.
- Added: the panel service — one job per worktree at a time, a watchdog by waves and heartbeat, `log` that
  fills every mechanical field and validates with `metrics/log.py`, `amend`, and at most 3 open panels and
  20 asks per panel per session.
  The watchdog signals a pid that this bw did not start only while that pid still runs a panel worker or
  a seat. It confirms each pid once, at SIGTERM, and SIGKILLs only those groups. A panel whose worker
  failed to start 3 times fails with "worker did not start". A panel that fails before its seats start
  logs with every roster seat absent `panel failed: <why>`.
- **`bw improve`** (`lead/improve.py`, `bin/bw`): suggestions from how the user works, each with its
  evidence, a minimum sample, and no effect until the user acts. `bw improve note "…"` adds a note,
  `bw improve done <key>` marks one dealt with (`improve.json` in the state dir, added to `setup/paths.txt`). An
  ask file starting `@improve` is a note, stored as a `note` event in `inbox.jsonl`; the leads'
  protocol text asks for one when the user corrects them. `inbox.load` marks a reversed decision. Config schema 3 gains an optional `improve.panel_logs`
  list, and the normalised panel keeps `absent`.
- **Question triage** (`lead/triage.py`, `lead/triage_hook.py`, `lead/triage_install.py`, `bw triage
  install|uninstall claude`): a decision model settles leads' questions that have a strong
  recommendation. Config schema 3 gains an optional `triage` object (`mode` per profile: `off`,
  `shadow`, `acting`; `model`; `key_env`; `thresholds`), absent means off. The ask format gains a
  `Recommendation:` line and a `@session decided` receipt header. The metrics log gains `triage`
  events (scores and verdict, no text). `inbox.jsonl` answers gain `from: "triage"`, and the
  answers view gains `@bw decision` blocks, which are not the user's words; a later `bw answer`
  supersedes one. Leads' protocol text changes to match. `bw inbox` and the pre-lead nudge count
  decided questions, and `bw inbox --all` writes `triage-seen.json` in the state dir.
- **Plain `bw`** (`bin/bw`): in a git worktree it runs `bw lead` there, and lead flags work on it
  (`bw --use <lead>`, `bw --auto`, `bw --no-rating`); outside a worktree it runs `bw status` and says
  so. Before a lead starts, `bw lead` prints one line each when the worktree has open inbox items and
  when `bw start` last updated tools more than a day ago (never when `bw start` has not run). Every
  subcommand and `bw --help` are unchanged.
- **`bw cockpit [--port N] [--no-open]`** (`cockpit/server.py`, `bin/bw`): a read-only local page
  served on `127.0.0.1` only, until Ctrl-C. It opens `http://127.0.0.1:<port>/?t=<token>` with
  `open` (or prints it with `--no-open`); the one-time token is exchanged, under a lock and at
  most once, for an `HttpOnly; SameSite=Strict` cookie holding a separate secret. Every other
  request needs that cookie (else 403), a `Host` of `127.0.0.1:<port>` or `localhost:<port>`
  (else 421), and GET (else 405, `Allow: GET`). Every response carries a per-response nonce CSP,
  `Referrer-Policy: no-referrer`, `nosniff` and `no-store`, and never an `Access-Control-*`
  header. A view that raises answers `{"available": false, "reason": "<exception name>"}`. A port
  in use is a one-line error and exit 1, and so is a `--port` that lead sandboxes do not deny
  (anything but 8765 or the configured `cockpit.port`): set `cockpit.port` and re-run
  `bw sandbox verify` instead. Idle connections close after 10 s, the port is never bound with
  address reuse, and a browser hanging up mid-response prints nothing. The page (`cockpit/page.html`, one file, vanilla JS
  and inline SVG, every string through `textContent`/`setAttribute`, light and dark) has tabs
  Models, Usage, History, Now, Graph over `cockpit/views.py`: `/api/models` (seat rows, lead rows,
  the lead columns that wait for `task` events, `small_n` 10), `/api/usage` (cc-switch groups for
  the last 30 days, or `available: false` with the reason, plus per-day seat rows from `usage`
  events), `/api/history` (panels, disputes, findings, session and lead markers), `/api/now`
  (per plan: windows, pools, source and age, cap, notice, cross-check, limits, and a metered plan's
  month spend from its probe snapshot; per worktree the current and pinned lead and open inbox
  counts; open watches) and `/api/graph` (the registry's nodes and edges, built per request). An
  unreported number is `null` in the JSON and "unavailable" on the page, never 0.
- **Config `cockpit.port`** (`metrics/config.py`): an integer from 1024 to 65535, default 8765;
  anything else is a config error. Unknown `cockpit.*` keys warn and are ignored, as under
  `tools.*`. The resolved config's `cockpit` is `{"port": N}`. Every lead sandbox already denies
  the configured port as well as 8765, so changing it changes the containment key: re-run
  `bw sandbox verify` for the bw-contained runtimes afterwards.
- **`bw registry`** (`lead/registry.py`, `bin/bw`, `lead/start.py`): a derived snapshot at
  `state_dir/registry.json` of tools, plans, models, seats, leads, profiles, projects and the edges
  between them, each node with an `id` (`<kind>:<name>`) and a `health` of `verified`, `pending`,
  `capped` or `unknown`. Rebuilt by `bw registry [--print]` and by `bw start` step 5; deleting it loses
  nothing. A tool's `auth` is always `unknown` (bw reads no credentials) and its `locks` is `held` or
  `free`, read by a non-blocking try that never disturbs a running lead. A runtime that a lead or
  seat uses without a `tools` entry gets a derived tool node with `configured: false`.
- **cc-switch usage reader** (`lead/ccswitch.py`): `usage(state, since, until)` reads session rows
  and rollups from a sealed copy of cc-switch's database in the state dir's `sealed/` (db and
  `-wal`, never `-shm`, bounded at 256 MiB, removed after the read) and never writes the original.
  The result is `{available, reason, groups, skipped_rows}`; a row with an out-of-range
  timestamp or malformed count is counted in `skipped_rows`, and a token or cost figure a group
  cannot fully report is `null`, never 0. `prices` reads `model_pricing`. Amendments A11-A14 in
  the 2026-10-24 spec; the cockpit's Leads table lists sessions, minutes (lost and unparsed
  sessions left out), cap switches, overrides, ratings and asks, with the task-based columns
  pending. A page on another localhost port can toss a duplicate cookie and lock the cockpit
  (403, nothing disclosed); this is accepted.
- **Usage token and cost fields; seat and lead summaries** (`metrics/log.py`, `metrics/summary.py`):
  log schema, additive. A `usage` line may carry `tokens_in`, `tokens_out` (integers >= 0),
  `cost_usd` (a finite number >= 0) and `session_id`, written by `log.py usage --tokens-in
  --tokens-out --cost-usd --session-id`; absent keys are not written, and older lines load
  unchanged. A seat total is `null`/unavailable until some event reports it, never 0.
  `metrics/summary.py` holds the pure seat and lead numbers (standout panels, per-lead sessions,
  minutes, cap switches, overrides, ratings, asks) that the dashboard and the cockpit share.
- **Plan keys for Orca and probes** (`metrics/config.py`, `balancewheel.example.json`): config
  only, no schema bump. `quota` gains `"orca"` (read the plan's usage from Orca; requires
  `orca_provider`). Plans gain `orca_provider` (an Orca provider name, refused with `quota:
  "none"`), `orca_windows` (window id `fableWeekly` or `bucket:<name>` mapped to lead or seat
  names, checked once both have loaded), `probe` (`agy` or `openrouter`; derived from `vendor`
  `google`/`openrouter` when `quota` is `"probe"`, else `null`), and `key_env` (default
  `OPENROUTER_API_KEY`, only with probe `openrouter`). They are optional additions to an
  existing object, so schema 2 and 3 files read them and files without them resolve as before.
  A probe plan with no derivable probe still loads and is reported `unknown` later.
- **`bw start [path] [--dry-run] [--no-update] [--no-verify]`** (`bin/bw`, `lead/start.py`): a
  new command. It resolves the project and refuses (exit 2) when bw itself lies inside the
  target worktree or its common git dir; updates every configured tool in parallel; re-verifies
  each lead runtime's containment and guard keys on a pool, one worker per runtime, each
  starting as its tool's update finishes (at once with `--no-update`; changed keys stay
  `pending` with `--no-verify` or when the version after the update is unreadable); prints the
  quota of every plan the profile touches and the lead it would start; then opens the worktree
  in an Orca pane (`orca terminal create`) when Orca runs, else in a Terminal tab through
  `state_dir/start/<worktree-key>.command` (0700), and prints the command to run (exit 1) when
  neither works; a running Orca whose `orca terminal create` fails falls back to the Terminal
  tab. A worktree that already has a lead is not opened again. Results go to
  `state_dir/start.json` (`ts`, `project`, `tools`, `verify`, `orca_version`), which `bw status`
  reads for its `last start:` line. `--dry-run` runs only git and `orca status` and writes
  nothing. Containment and guard passes are now recorded under an flock on `<store>.lock`, so
  concurrent re-verifies never drop one. Docs: the README, the Orca
  guide, and the 2026-10-24 spec (amendments A3–A6) describe `bw start`; the spec's cc-switch
  version reads 4.0.20.
- **`bw probe [plan...]`** (`bin/bw`, `lead/probes.py`): a new command. It reads quota now for
  the named plans (all plans without one) and prints one line per plan: the arbitrated summary
  with its source and age, plus any notice. One `orca account list` is shared by every
  Orca-mapped plan; `quota: "probe"` plans are read by their probe in parallel, each written to
  `state_dir/quota/<plan>.probe.json`, then expired caps are cleared. Probe `openrouter` reads
  `GET https://openrouter.ai/api/v1/key` with the key from the plan's `key_env` (unset → unknown
  `key env <NAME> unset`; non-200 → `HTTP <n>`; a redirect is refused, not followed; any other
  failure is named by its exception type, never described), and with `budget_usd_month > 0`
  gives a `budget` window: this UTC month's spend (`usage_monthly`) against the budget, reset on
  the 1st. Without `usage_monthly` it falls back to `usage` less the month's baseline
  (`state_dir/probes/openrouter-<plan>-<YYYY-MM>.json`): the plan's last reading from before the
  1st (`openrouter-<plan>-last.json`, rewritten on every reading), carried forward, which
  overstates spend by the old month's last hours and never understates it; with no such reading
  the baseline is the month's first, there is no budget window, and the note says `monthly spend
  unknown before <time>`. A key credit limit is shown under `limits`, never a window. Probe `agy` is unknown
  (`agy /usage: awaiting Task G`) and runs nothing. `bw start` (step 4) and `bw lead` (before its
  first decision and at the session boundary, never in the poll loop) run the same refresh.
- **Per-source quota snapshots and an arbiter** (`lead/quota.py`, `lead/orca.py`,
  `lead/rotation.py`, `lead/runner.py`, `lead/status.py`). Besides the statusline's
  `quota/<plan>.json`, each source writes `quota/<plan>.<source>.json` (`probe`, `orca`); an
  unknown snapshot carries `last_known_at`. `quota.read_quota(state, config)` now arbitrates per
  plan: windows from the first known, fresh source in the plan's order (`statusline`; `probe`
  then `orca`; `orca`), where `probe` and `orca` readings older than twice `probe_every_min`,
  dated more than 300 s ahead, or malformed are unknown; pools (`orca_windows`) from the
  freshest known, non-stale Orca snapshot whichever source won; Orca's windows on a statusline
  plan only as `cross_check`, display-only. `rotation.decide` does not start a lead named in a
  full pool at `start` or `boundary` and skips it as a replacement when a cap forces a switch;
  a pool never moves a running lead. Caps past their `resets_at` are cleared by bw once a fresh
  known reading observed at or after that time exists, else `cap_expiry_hours` later. The Orca
  adapter checks each mapped provider's shape on its own and re-checks on a version change; a
  malformed mapped pool is dropped with a note. `bw lead` re-reads Orca's local cache in its
  poll loop (synchronous, 10 s cap, display only; a failure never stops the lead). **Log
  content change:** a `lead` event's `quota` is the arbitrated reading and no longer carries
  `cross_check`. Docs: the README, the Orca guide, `docs/stack.md`, the 2026-10-24 spec
  (amendments A7–A10) and the guard spec (decision 7 superseded) describe it as built.
- **Orca and cc-switch checks in `bw status`** (`bin/bw`, `lead/status.py`, `lead/orca.py`,
  `lead/sqlite_ro.py`): `bw status` adds `orca:` and `cc-switch:` lines. Orca's are whether
  it runs (`orca status --json`; installed but not running gets its own line) and its
  active profile's settings: agent permissions not Manual (the default or a per-agent
  override), telemetry on, or managed Claude/Codex accounts warn. bw reads Orca's profile
  database only from a copy in the state dir's `sealed/` (0700, denied to every sandbox),
  removed after the read. `BW_ORCA_SUPPORT` overrides Orca's support dir. `sealed/` is live
  state and stays out of `setup/paths.txt`.
- **Config `tools.*` keys, and config warnings** (`metrics/config.py`, `lead/updates.py`,
  `bin/bw`): a tool takes `update` and `version` (argv lists), `app` (an app bundle path; its
  `Info.plist` gives the version), `self_updating` (version only, never updated by bw),
  `runtime` (which runtime lock its update needs; defaults exist for claude, codex, agy, pi
  and kimi) and `timeout_s` (integer ≥ 1, default 600). A known key with a bad type is an
  error; an unknown key under `tools.<t>` is ignored and reported in the resolved config's
  new `warnings` list, which `bw` prints once on stderr. `lead/updates.py` reads versions and
  updates every installer in parallel, tools sharing one installer in turn, each under its
  runtime lock taken without blocking (a held lock skips the tool); a tool with an update
  command and no runtime is not updated. Additive and optional: no schema bump.
- **`bw setup cc-switch`, the cc-switch settings check, and `lead/proc.py`** (`bin/bw`,
  `lead/ccswitch.py`, `lead/checks.py`, `lead/proc.py`): cc-switch is adopted as the usage
  and cost source for the Usage view (docs/stack.md). `bw setup cc-switch` writes
  `~/.cc-switch/settings.json` (proxy, stack mode, failover, Codex history unification,
  launch on startup, and tool-update checks off; session auto-sync on) before the app's
  first launch, and refuses to overwrite a file that differs; it needs no config.
  `setup/paths.txt` gains `~/.cc-switch/settings.json` (the rest of `~/.cc-switch` stays
  out: it is the app's database and holds copies of credentials). `lead/proc.py` is the one
  shell-out helper later modules take as `run=`.
- **`bw guard` commands** (`bin/bw`, `lead/guard/`): `bw guard review [--profile] [--recent]
  [--sample] [--list]` (audit stops and sampled allows, marks recorded in `guard.jsonl`),
  `bw guard verify <runtime>` (the attack in `tests/attack/guard_attack.sh`; a pass is
  recorded in the state dir's `guard-verify.json`), `bw guard install|uninstall agy`, and
  `guard:` lines in `bw status`. agy's side refuses until its hook spike runs. `guard.jsonl`,
  `guard-verify.json`, and the per-worktree `guard/` directory are live state and stay out
  of `setup/paths.txt`. After upgrading, pi and Kimi leads need `bw sandbox verify` again
  (the adapter hash changed). Guarded pi leads (and the pi guard attack) run with
  `--no-extensions`, so pi's discovered extensions, including project-local ones in the
  worktree, stop loading for them; the guard client still loads through `-e`, and an
  extension you want back goes in the lead's `args` as `-e <path>`.
- **Log event `guard` and `session.autonomy`** (`lead/runner.py`, `metrics/store.py`): a `session`
  start now carries `autonomy: {requested, effective}` (`requested` is null unless the lead's config
  names it) and, for a guarded lead, `guard_version`. A guarded session adds one `guard` event
  before its `session` end: `{session_id, project, profile, lead, runtime, mode, guard_version,
  rules_version, calls, decisions: {allow, ask, block}, gray, unreachable, latency_ms: {p50, p95}}`,
  counts only, self-test call excluded. `store.load()` keeps `autonomy` and `guard_version` on
  sessions (absent: null) and returns `guards`. `bw lead` exits 7 when a guarded lead cannot start.
  Older logs load unchanged.
- **Config schema 3** (`metrics/config.py`): per-lead `autonomy` (`native`, `guard`, `bypass`,
  `manual`; checked against what each runtime supports), a `guard` block (`mode` per profile,
  `model`, `on_judge_failure` (default `allow`), `rules_on_native`), and per-profile `protected_branches` and
  `deploy_commands`. A lead without `autonomy` gets its runtime's default (claude-code `native`,
  codex `native`, agy `guard`, pi `guard`, kimi `manual`), and under schema 3 `args` may no longer
  carry permission flags (autonomy owns them). **Schema 3 moves Codex leads to
  `--approve-for-me` by default; writing `schema_version: 3` is the opt-in.** Version-1 and
  version-2 files load unchanged and keep today's argv: their leads resolve to a legacy autonomy
  (`custom` when `args` already carry a permission flag) and no flags are added. The new keys are
  rejected in a version-2 file with "(needs schema_version 3)"; `guard.mode: "acting"` and
  `guard.rules_on_native: true` are rejected until built. `balancewheel.example.json` is now
  schema 3, with the agy lead set to `manual` until its guard hook is verified.
- **Config schema 2** (`metrics/config.py`): `plans` (billing `plan`|`metered`, quota source,
  metered budget), `leads` (runtime, model, plan), `tools` (update argv), `profiles` (lead
  order, per-checkpoint seats with `required` and `min_seats`, depth, router mode),
  `projects` (path → profile), `default_profile`, `rotation`, `updates`, `cockpit`, `team`;
  seats gain `plan` and `fallback`. Version-1 files load unchanged as one implicit profile
  with no leads; the v2-only keys are rejected in a version-1 file. Leads name a `runtime`
  (the same names seats use), not the spec draft's `tool`.
- **`bin/bw` and the `lead/` package**: `bw lead` (one locked, job-controlled lead per
  worktree; switch on cap with a handoff; return after reset), `bw status`, `bw cap`,
  `bw sandbox verify`; `bin/bw-statusline` (Claude quota and resolved model from the status
  line, with chaining). `setup/paths.txt` gains the state dir's `leads.json` and
  `handoffs/` (pins and handoffs only).
- **`setup/paths.txt` covers the files Orca edits on first launch** (`~/.codex/hooks.json`,
  `~/.gemini/settings.json`, `~/.gemini/config/hooks.json`, `~/.kimi-code/config.toml`), so
  a backup taken before installing the recommended canvas can undo its hook injection.
  `docs/orca.md` is the integration guide.
- **Log events `session`, `lead`, `rating`, and `panel.moderator`** (`metrics/log.py`):
  `session --phase start|end` records a lead session (worktree key, lead, runtime, model and
  whether it was resolved, plan; `end` carries `exit|switch|lost`); `lead` records every lead
  change with from, to, reason, and the quota used to decide; `rating` is the user's
  good/bad for a session. A `panel` may carry `moderator` (lead, runtime, model, resolved,
  session). `store.load()` returns `sessions`, `leads`, `ratings`. Older logs load unchanged.

- **A decision-model pilot** (reference-implementation.md, "Decision model"): a System One
  model (Jev via OpenRouter by default; Kev, SemIf, OpenJev, Laya as self-hosted options)
  gives raise-only advice on executor tier, reasoning effort, and review depth per task, and
  scores review findings in shadow for later calibration against verified verdicts.
  Documented as a design for the harness to implement (no config schema change yet);
  decisions and agent dispatches are logged to one JSONL.
- **An optional `-b` flag on the seat wrapper interface** (`seat.sh [-b] [-r] [-d dir]
  "prompt"`), and a setup-prompt step 5 that asks for it: on a new session only, the wrapper
  prepends a pre-built, cached *seat brief* (instruction-file head, diff vs merge-base,
  untracked files, likely callers) and a reading rule, so a fresh seat reads the change
  instead of surveying the repository. Backward-compatible: a wrapper without `-b` still
  meets the interface. Rationale, including why resuming a session is not a substitute:
  `docs/architecture.md` (protocol step 1, lessons learned); build details and traps:
  the rebuild guide's "Seat wrappers" section.
- `setup/backup.sh` now covers **the metrics log**, resolved from the config's `metrics_log`
  rather than a fixed path. It is the one file a setup produces that cannot be regenerated,
  and it had no cover at all: excluded from `paths.txt` as "the setup's own output", and
  typically under a state directory a user's dotfiles repo ignores. The rest of the state
  directory stays excluded on purpose — dashboards and indexes rebuild from the log, and
  seat agent dirs hold credentials a backup must not copy.
- `~/.config/balancewheel/paths.local.txt` (or `$BALANCEWHEEL_LOCAL_PATHS`): your own paths,
  appended to the tracked list. A setup predating the config loader, or one keeping state
  somewhere unusual, can now be protected without editing a tracked file. Each backup stores
  the effective list it used, so restores inherit the additions.
- **The inbox** (`lead/inbox.py`, `lead/runner.py`, `bin/bw`): leads ask the user through
  files and bw alone owns the record. A lead publishes each question as one file in `BW_ASKS`
  (`state_dir/handoffs/<worktree-key>/asks/`: write `.tmp-<random>`, rename to `<random>.ask`;
  `lead/protocol/checkpoint.md` says how); bw ingests only `*.ask` regular files, without
  following links or blocking, at most 64 KiB each, text cut at 2000 characters, at most 50 asks
  per session (the rest deleted unread, with one notice), at session start, about once a second,
  and once more after the lead's group is gone — before a switch's handoff, which lists open
  items — under the publishing session (asks an earlier session left undrained, after a crash,
  are recorded under the session whose start found them). Records go to `state_dir/inbox.jsonl` (0600):
  `ask` `{type, id, ts, project, worktree, from, session_id, text, status}` (id
  `sha1(name + content)[:8]`, so a re-ingest dedupes), `notice` `{type, id, ts, project, kind,
  from: "bw", text, status}` with `kind` one of `all-capped`, `pinned-capped`, `router-shadow`
  (no emitter yet), `guard-unreachable`, `inbox` (one open notice per kind and worktree), and
  `answer` `{type, id, ask_id, ts, from: "user", text}`; `ts` is epoch seconds. Answers reach
  the lead in `BW_INBOX` (`state_dir/inbox-view/<worktree-key>/answers.md`), which only bw writes and
  which holds answers only (`@lead answer [id:<ask id>]` and the escaped answer), never ask text.
- **`bw inbox [--project] [--all]`** and **`bw answer <id> "<text>"`** (`bin/bw`): new commands.
  `bw inbox` lists open asks and notices (all worktrees; `--project`: this one; `--all`:
  answered too), lead text escaped. `bw answer` answers an ask or closes a notice (exit 1 for an
  unknown or already answered id) and rewrites that worktree's answers file. `bw status` gains
  an `inbox:` section with open items per worktree.
- **Log events `ask` and `answer`, and `lead` reason `override`** (`metrics/store.py`): `ask`
  `{type, id, project, session_id, from}` per ingested ask and `answer` `{type, id, ask_id}` per
  `bw answer`, both without text (the text lives only in `inbox.jsonl`); `store.load` returns
  them as `asks` and `answers` (empty for older logs). A `bw lead --use` that starts a different
  lead than the profile order would logs a `lead` event with reason `override` (`from` the
  order's pick, `null` when none could start).
- **`setup/paths.txt`** lists `~/.local/state/balancewheel/inbox.jsonl` (the user's asks and
  answers); `inbox-view/` is regenerated and stays out.

### Fixed

- **Final review of plan 4: a contained lead is hostile** (`lead/runner.py`, `lead/handoff.py`,
  `lead/sandbox.py`, `lead/inbox.py`, `lead/status.py`, `lead/projects.py`, `lead/start.py`).
  A file-mode runtime's first prompt (Kimi) is written to `state_dir/prompts/<worktree-key>/first-prompt.md`
  (bw-owned; temp name with `O_EXCL | O_NOFOLLOW`, then renamed), never into the lead-writable
  checkpoint dir where a planted link aimed bw's write. The checkpoint is opened `O_NONBLOCK` (a
  FIFO no longer hangs a switch), and each git section of a handoff is bounded to 200 lines and
  16 KiB with `… K more` (no E2BIG on the next lead's argv). The worktree lock's descriptor a lead
  inherits is read-only; bw writes the metadata through its own descriptor, and `bw status`,
  `bw start`, the cockpit's Now tab and the registry validate it and escape its text. The answers
  view moves to `inbox-view/<worktree-key>/answers.md` (`BW_INBOX`): each lead reads only its own
  worktree's view dir, and both backends deny reading the rest of `inbox-view/` and
  `inbox.jsonl` (every project's asks and answers). A `cap-signal` bw cannot remove (a
  directory) is one notice and no cap, never a crash. `bw lead` now refuses, like `bw start`, when
  bw or its config file lies inside the target worktree or its common git dir (exit 2): the
  config's `tools.*.update`/`version` commands run unsandboxed. The containment rules changed:
  pi and Kimi need `bw sandbox verify` again, and pi guard `bw guard verify pi`.
- **Final review of plan 4: correctness** (`lead/inbox.py`, `lead/verify.py`, `lead/containment.py`,
  `lead/start.py`, `lead/quota.py`, `lead/rotation.py`, `lead/probes.py`, `lead/runner.py`,
  `bin/bw`, `tests/attack/lead_containment.sh`). Rewriting a worktree's answers view holds the
  inbox lock from load to replace, so a stale writer cannot drop a delivered answer. `bw sandbox
  verify`, `bw guard verify` and `bw start`'s re-verification hold a shared lock on the runtime
  from the first key read to the record, so an update of any tool mapped to it (two tools can map
  to one runtime) is skipped meanwhile. **The containment and guard keys now include the denied
  ports** (`denied_ports`, the configured `cockpit.port` among them), so changing the port
  requires a new verification; `bw sandbox verify` passes each as `--deny-port`, and
  `lead_containment.sh` probes the ports it is given (default 6768 15721 8765). Every pi and Kimi
  key changes once with this release: run `bw sandbox verify pi|kimi` and `bw guard verify pi`
  again (or let `bw start` re-verify). `bw start` forwards `BALANCEWHEEL_CONFIG` and
  `BW_STATE_DIR` as absolute paths, reads a fresh clock before quota (step 4) and again before the
  registry (step 5), and with `bw lead` refreshes the plan of a pinned lead outside the
  profile's order. Orca pools are kept while the observation is current even when an account
  window has reset, and each pool lapses at its own reset. OpenRouter's month baseline without
  `usage_monthly` carries the previous month's last reading forward (see the probe entry above).
  A lead that cannot start (a missing binary) ends `bw lead` with one line and **exit 8**
  (`START_FAILED`) instead of a traceback, and the worktree lock is cleared once a switch's end
  is logged, so it is never logged again as `lost`; `bw lead` exits **2** when it refuses a bw or
  config inside the worktree. `bw inbox` and `bw answer` say in one line when `inbox.jsonl`
  cannot be read and exit 1. A mid-session runtime-lock take tries for about a second before
  staying on the current lead (the registry's instant exclusive probe no longer costs a poll).

- **Runtime locks and verification output** (`lead/locks.py`, `lead/verify.py`): `bw lead`
  takes its shared runtime lock before the verification check, and bw keeps a second
  non-inherited shared lock so a lead cannot unlock or upgrade the inherited one; mid-session
  takes never block. Verification failure output now goes to stderr.

- **Lead sandboxes deny cc-switch's data, bw's sealed copies, and the canvas and cockpit
  ports; leads read their answers view** (`lead/sandbox.py`, `lead/runner.py`). Both backends
  deny reading `~/.cc-switch` (added to `SECRET_READS`) and `state_dir/sealed/`, and refuse
  connections, on any host, to 6768 (Orca's orcad), 15721 (cc-switch's proxy), 8765 (the cockpit's
  default) and `cockpit.port` when configured; a lead's own `state_dir/inbox-view/<worktree-key>/`
  is read-granted and in no write grant, while `state_dir/inbox.jsonl` and every other worktree's
  view are read-denied. `python3 -m lead.sandbox run` takes `--deny-port N` (repeatable; default
  those ports). `setup/paths.txt` gains `~/.pi/agent/extensions` (Orca writes pi extensions
  there). The containment rules changed: pi and Kimi leads need `bw sandbox verify` again,
  and pi guard `bw guard verify pi` — run each once, after the next guard change lands.

- **`setup/restore.sh` could destroy the backup it was restoring from.** Backup directories
  are named by a one-second UTC stamp, and a restore takes a safety backup of the current
  state before writing. Run backup → damage → restore inside the same second and that safety
  copy landed in the *same directory* as the backup being restored, overwriting the good copy
  with the damaged state; the restore then reported success and put the damage back, with
  nothing left to recover from. A code comment had dismissed the shared-second case as
  harmless. `backup.sh` now suffixes a stamp whose second is taken (`…Z-2`) and never reuses
  a directory.
- **A second bare `restore.sh` restored the damage instead of undoing it.** "Most recent
  backup" included the safety copy the previous restore had just taken, so pressing undo
  twice cemented the damage while reporting `restored N path(s)`. Safety copies are now
  marked, skipped when choosing a default, labelled in `--list`, and still restorable by
  explicit timestamp — which is how you undo a restore.
- `log.py panel` and `log.py amend` read their record as JSON on stdin, which was
  documented nowhere — not in `--help`, not in any doc a new user reads — while the
  setup prompt's step 8 tells their agent to log a panel. Both subcommands now describe
  the stdin contract, `panel --help` carries the full record shape and a worked example,
  and the top-level help labels both. Found by cold-starting the setup from a fresh
  clone: building a valid record took four rejections, guided only by error messages.
- A regression test now validates that worked example against the shipped
  `balancewheel.example.json`. The first version of it used placeholder seat ids no
  config contains, so every copy-paste would have been rejected.

## [0.1.0] — 2026-09-16

First tagged version. Everything below arrived across 31 commits from 2026-08-25, none of it
previously released, so this is a description of what 0.1.0 *is* rather than a diff against
an earlier version.

### Interfaces this version pins

- **Config `schema_version: 1`.** `metrics/config.py` reads 1 and refuses anything else by
  design, with key-path errors that name the offending field.
- **The metrics JSONL record shapes** — `usage`, `panel`, `watch-update`, `panel-amend`.
  `metrics/store.py` is the only reader and the only appender; nothing else parses raw
  lines. It folds amendments and normalises legacy shapes on load, so logs written by a
  pre-0.1.0 dogfooding setup stay readable.
- **`setup/paths.txt`** — the single list of home-directory paths a setup touches, read by
  both the backup and restore scripts.
- **The seat wrapper interface**, `seat.sh [-r] [-d dir] "prompt"`, as specified in the
  reference implementation guide. Documented here, generated by the user's own agent.

### The pattern

- Architecture: the three-peers/one-moderator topology, the panel protocol (one shared
  brief, blind parallel round, cross-examination of disputed claims only, a substance bar,
  moderator verification against the code), the metrics loop, and the lessons that cost the
  most to learn.
- Reference implementation as a rebuild guide — tools and models named, the settings that
  took debugging, the traps, and a verification checklist.
- Seat policy: same-vendor blind seats, on-demand seats with stated re-promotion criteria,
  two-round cross-examination cap, and per-seat wall-clock caps with a deep tier. A seat that
  does not return is logged absent and the panel proceeds; a timeout never changes the roster.
- Driver mode, separated from the read-only seat guarantee: seats cannot write, drivers are
  contained by a worktree instead, and driver runs are not scored.
- The OpenEscapement boundary — balancewheel generates and justifies seat policy, esc ships
  it as a signed rule pack. The two never write the same file.

### `metrics/`

- `config.py` — config loader with key-path errors and the annotated example config.
- `store.py` — append-only JSONL store: locked appends, amendment folding, legacy
  normalisation, duplicate-id dedupe, and repair of truncated appends.
- `watches.py` — roster watches as pure functions with timestamp-free ids (panel bloat,
  skimmed verification, redundant seat).
- `log.py` — the logger CLI: `config`, `usage`, `panel`, `check`, `watches`, `resolve`,
  `amend`. Unique-catch counts are computed, not self-reported.
- `dashboard.py` — trend dashboard: current-state tiles, roster meters, stacked counts, and a
  date-axis timeline.
- 76 tests, standard-library `unittest`, synthetic fixtures only.

### `setup/`

- `backup.sh` / `restore.sh` over `paths.txt`. A restore snapshots current state before
  touching anything, reports listed paths that are absent as normal, and leaves files the
  setup *created* for you to delete rather than deleting them itself. Credentials are
  deliberately not on the path list: the setup reads them and never writes them.
- The README's install map — what gets written, where, and by whom.

### Docs and conventions

- `README.md` carries the whole plan and the paste-in setup prompt a new user's agent follows.
- `AGENTS.md` alongside `CLAUDE.md`, complementary rather than duplicated.
- `docs/handoffs/` — point-in-time session records, never the source of truth.
- Superpowers named as the workflow skeleton the panel checkpoints and drivers assume.

### Known limits

- `seats/`, `panel/` and `packs/` are planned directories, not code. The extraction criteria
  in `docs/roadmap.md` gate them; `metrics/` and `setup/` landed ahead of that gate on
  purpose, as the metrics loop and install hygiene respectively.
- Driver mode is documented, not implemented here — the launcher is part of the private
  reference setup.
- Extraction criterion 4, "a second user has run the setup from the README alone", is not
  yet met. Until it is, the setup prompt is the least-tested interface in this release.
- The `model-seats` pack in esc is written by hand from this repo's seat policy. The
  regeneration step that would derive it from the log is what `packs/` still owes.

[Unreleased]: https://github.com/tensorgroup/balancewheel/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/tensorgroup/balancewheel/releases/tag/v0.1.0
