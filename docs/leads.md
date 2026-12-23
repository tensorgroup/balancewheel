# Leads and rotation (`bw`, since 2026-10-24)

*Updated 2026-12-22 (last): `model_limits` with `vendor_cli` ("Limiting models and hosts"), and `guard.reasoning` and
`guard.reasonings` ("The judge, in shadow").
Updated 2026-12-22 (earlier): bw no longer supports the Kimi Code runtime; its lead, seat, guard, and login text is gone
([the CHANGELOG](../CHANGELOG.md) has the upgrade steps, [the stack](stack.md) the reason). Updated 2026-12-22: `lead_share`, leads that take turns ("Sharing the lead evenly"). Also 2026-12-22: a seat whose model declines the attack test ("Seats" in the first-run steps). Updated 2026-12-06: learned rules, part 2 ("Learned rules: rule shadow"): `bw guard review` suggests
rules, `bw guard learned` lists them, `bw guard forget`. Updated 2026-12-05 (latest): `bw panel reads` and `bw seat --read` let seats read another repo; `bw status` and the cockpit
show open panels ("bw status"). Updated 2026-12-05
(earlier): `bw inbox close` and the clean-exit close of a lead's asks ("Inbox"); task
worktrees in a repository with no `origin` remote ("What Enter makes"). Updated 2026-12-05 (earlier): learned rules, part 1 ("Learned rules: the data"): new row fields, the
guard state files are write-denied, `bw guard learned --candidates`.
Updated 2026-12-05: agy under the guard; `bw setup instructions` names a source over 200 lines ("One set of instructions
for every lead").
Updated 2026-12-01 (latest): `bw start` updates bw from the last background fetch and reads tool
versions at the same time, so it no longer waits for the network or for each version in turn.
Updated 2026-12-01 (later): Codex bypass leads under `bw sandbox` ("Codex bypass leads").
Updated 2026-12-01: `guard.models` sets a judge per runtime ("The judge, in shadow").
Updated 2026-11-30 (later still): a native Codex lead no longer gets `--sandbox` ("Autonomy per lead").
Updated 2026-11-30 (last): `bw start` also asks on a main checkout with no lead, so a lead starts in a task
worktree ("Second tasks and task worktrees"); the lead protocol no longer has a lead make a worktree under
`.claude/worktrees/` ("Where a lead works"). Updated 2026-11-30 (later): `bw start <lead>` starts a named lead for this start only (`bw lead --use X --once`);
the lead protocol says where to work (a small fix on the checked-out branch, other work in a worktree under
`.claude/worktrees/`); `bw setup instructions` copies your user instructions into each lead runtime's own file
("One set of instructions for every lead" under "Start leading"). Updated 2026-11-30: stale asks (later: quoted file names and volume-root worktrees) (a lead withdraws its own ask, bw expires an ask whose worktree is gone, `bw inbox` marks old asks; "Stale asks" under the inbox). Updated 2026-11-29: a second task in a new task worktree ("Second tasks and task worktrees" under `bw start`); later that day, the final review's safety rules (new keep reasons, a re-scan before the remove, admin dirs left to git, `gh --repo`) and the new exit message. Updated 2026-11-27: `canvas: "ghostty"` (a Ghostty tab instead of a Terminal tab); a Claude Code lead gets the
lead protocol as a system prompt and `--add-dir` for the checkpoint dir; `bw start` prints sections with marks on
a terminal, says what it is waiting for before a slow step and every 15 s while it runs, says when a check waits
for a runtime lock, lists the repositories to start when the folder is not one, and starts the lead in this
terminal when you run it there with no path; it also pulls its own install clone and starts again on a new
version. `bw lead` prints nothing into a running lead's terminal; a new
question sends a desktop notification instead.
Written 2026-11-24: moved here, unchanged, from the README's "Leads and rotation" section, so the README
stays a short entry point. The README's Quick start is the short path; this page is the full reference for
`bw`. Interactive walk-through: [docs/start/](https://tensorgroup.github.io/balancewheel/start/).
Corrected the same day after review: the panel's summary line, the `bw start` prefix of the seat-check
line, and a stale "not in v0" note on acting. Updated 2026-11-27: the pane's speed rule, the seat re-verify step, the plugin version rule, the `local` config section and `claude_pane`, `bw run`, run request files, `bw live`, and
`bw setup claude-pane` with the live pane check at a Claude Code launch; after the final review, the
`usage` row of a local wrapper, the pane's source check before every lead, the version rule,
read grants for `bw run` under nono, `bwPath`, and `local.logs` in `bw improve` and `bw pack export`.
Updated 2026-11-27: first-run step 2 is `bw setup skills` (links the user skills); the later steps moved
down by one. Updated 2026-11-28: the `bw pack export` line names `pack.json` and the entries marked
`"owner": "bw"`; the Claude seat token goes in the OS keychain or a mode-600 file, not the shell profile.*

The **lead** is the agent you work in for a project; it is also the moderator of every
panel it convenes. One plan usually runs out first, so a project's **profile** (config
schema 3; a schema-2 file still loads) names its leads in order, and `bw lead` picks one.
Plain `bw` is the everyday command: in a project it leads that worktree in this terminal (it
is `bw lead`, and lead flags work on it: `bw --use <lead>`, `bw --auto`), first saying when the
worktree has open inbox items or when `bw start` last updated tools more than a day ago;
outside a git worktree it shows `bw status`.

    bw                       # in a project: lead it here; elsewhere: bw status
    bw start [path]          # update tools, re-verify, pick the lead, open it in a Terminal tab (or Orca)
    bw start <lead> [path]   # the same, with the lead you name, for this start only (bw start neon, bw start codex)
    bw lead                  # start the profile's lead for this worktree (what plain bw does in one)
    bw lead --use <lead>     # pin a lead for this worktree; bw lead --auto unpins (--once: this session only)
    bw status                # plans (quota, caps), worktrees, leads, how each is contained, open inbox items,
                             # open panels with each seat's state
    bw probe [plan...]       # read quota now (OpenRouter key, Orca when mapped), one line per plan
    bw inbox [--project] [--all]   # open asks from leads and notices from bw (--all: answered and withdrawn too)
    bw improve [note "…"|done <key>] # changes worth making, from how you work; add a note; mark one dealt with
    bw pack export --to <dir> [--dry-run] # regenerate bw's catalog entries ("owner": "bw") in esc's model-seats pack.json from the log
    bw triage install claude       # the question-triage hook in Claude Code's settings (uninstall removes it)
    bw answer <id> "<text>"  # answer an ask, or close a notice
    bw cap <plan>            # record that a plan is capped (for leads without a statusline)
    bw sandbox verify <rt>   # attack-test a bw-contained runtime (pi; codex and agy leads that bw contains)
    bw guard review          # audit the guard's stops and sampled allows, one evidence key at a time
    bw guard review --remark <id>  # mark a decision again, to correct a wrong mark
    bw guard learned         # the learned rules and their state (--candidates: what your marks would suggest)
    bw guard forget <id>     # remove a learned rule
    bw guard verify <rt>     # attack-test the guard on a runtime (pi, agy) and record a pass
    bw panel <checkpoint> [target]  # convene a review panel (your lead does this for you; see below)
    bw panel status [<panel-id>]    # open panels of this worktree (also: ask, log, amend)
    bw panel reads [add|rm <dir>]   # the repos a lead's panel may let seats read (yours; contained leads cannot change it)
    bw seat list             # seats, their verification, and caps (the panel runs seats; you rarely run one)
    bw seat <id> "prompt"    # run one read-only seat by hand
    bw seat <id> --read DIR "prompt"  # the seat may also read another repo (never write it; at most 4)
    bw seat verify [<id>...] # attack-test each seat, fresh and resumed, and record a pass per seat id
    bw setup cc-switch       # write cc-switch's settings before its first launch (optional usage view)
    bw setup commands [--check] # link bw and bw-statusline from this clone into ~/.local/bin
    bw setup skills [--check] # link the user skills from this clone into ~/.claude/skills and ~/.agents/skills
    bw setup instructions [--check] [--force] # copy your user instructions into each lead runtime's own file
    bw setup claude-pane     # install the live pane plugin for plain `claude` (--remove: take out what it added)

First time? See "Start leading" at the end of this page.

**What a panel looks like.** You normally never type `bw panel`. Your lead convenes a panel
at each checkpoint of its profile, writes a request file, and keeps working. `bw` runs round
1: it renders one brief, runs the seats blind and in parallel, merges their findings, and
counts them. The lead then checks each finding against the code, relays disputed claims one
at a time, and logs the panel. You see three lines:

    Review panel (astra, opus; gem absent: usage cap): 7 findings, 5 confirmed, 2 refuted, 0 dropped.
    Most important: the retry loop never stops on a 4xx.
    One dispute (astra against opus on the lock order). The code agreed with astra.

A panel has the states `queued`, `running`, `ready`, `logged`, and `failed`. A worktree has
up to three open panels and one running job. A panel runs at most one agy-runtime seat. A
lead reads its own view under `inbox-view/` and runs the wait helper `bin/bw-panel-wait`,
which `bw` copies into the lead's view. A lead that `bw` contains (pi, for example) cannot read the
panel work dirs: its sandbox denies the reads. A lead in its vendor's own sandbox (Claude Code,
Codex, agy) gets no such deny. After you deploy this version, run `bw sandbox verify <runtime>`
once for each bw-contained lead runtime.

**Seats that read another repo (since 2026-12-05).** A review can need a sibling repo: a client
of the API under review, or a shared library. Seats read only the lead's worktree unless a dir is
granted. You grant one in two ways:

- `bw panel review --read ~/code/other` (your own panel) or `bw seat <id> --read ~/code/other`
  (one seat). No list entry is needed: you typed the path yourself.
- `bw panel reads add ~/code/other` puts a dir on your panel reads list, with the git repository
  it belongs to now. A lead's panel request may then name it in `"reads"`. A lead request for a dir
  that is not on the list, or that now belongs to another repository, is refused with the exact
  `bw panel reads add` line to give you. `bw panel reads rm <dir>` takes a dir off; a running panel
  then stops at its next seat launch (a seat that is starting at that moment still starts).

The list binds a lead that bw contains (pi, for example): its sandbox denies writes to the list, its lock,
and `state_dir/panels`, and it cannot run `bw` itself. A lead in its vendor's own sandbox (Claude
Code, Codex, agy) gets no such deny. If its shell can run `bw`, it can run `bw panel --read` or
`bw panel reads add` as you can, just as it can read that repo itself.

A read dir is a git worktree's top level. bw grants it and its git common dir, read-only. bw
refuses the home folder, a secret path, the state dir, the seat scratch dir, a lead session store,
a dir that holds or lies inside the lead's own worktree, and a path with `=`, a quote, or a
backslash. Another worktree of the lead's own repository may be read. Before any git runs there, bw checks the path; git then
runs the safe way (no hooks, filters, or fsmonitor). bw checks each dir again before the brief and
at each seat launch, and `bw seat` checks the pair once more, so a changed `.git` file cannot move
the grant to another repository. The brief lists each dir with its branch, HEAD, and its committed
changes against `origin/HEAD`; seats open files there only to check a claim. The panel record
lists the dirs (`"reads"`, the home as `~`).

- **On nono**, the grant is what lets a seat open the dir. **On sandbox-exec**, a seat already
  reads every path that no rule denies, so there the list limits what seats are told about, not
  what they can open. On either backend, a path that the seat's base grants already cover (its
  toolchain dirs) stays readable, whether or not a lead names it in a focus line. The seat attack
  checks both: a granted dir is readable and never writable, and on nono an ungranted sibling
  under the home is denied by the OS.
- **A contained lead** (pi, for example) cannot run `bw seat` or `bw panel` itself; it convenes through a
  request file. So `--read` is yours alone, and a lead reaches another repo only through the list.
- After you deploy this version, run `bw seat verify --changed`, `bw sandbox verify <runtime>` for
  each contained lead, and `bw guard verify <runtime>` for each guarded runtime: the seat key, the
  lead keys, and the guard keys all changed.

- **Switching.** When the current lead's plan is capped, bw stops the lead (its whole
  process group, confirmed gone), writes a handoff from git facts and the lead's last
  checkpoint, and starts the next eligible lead with it. It never switches mid-turn for a
  plan that is merely low. When the preferred plan has reset, the next `bw lead` returns to
  it. Every change is logged (`session`, `lead`, `rating` events).
- **What v0 detects by itself.** Claude Code reports its usage to its status line; install
  `bin/bw-statusline <plan>` as the `statusLine` command (set `BW_STATUSLINE_CHAIN` to keep
  your existing one) and caps are seen automatically. Other leads: run `bw cap <plan>`
  (a runtime with a hook for a quota error can run it from there; a sandboxed lead writes a
  `cap-signal` file next to `$BW_CHECKPOINT` that `bw` picks up).
- **One lead per worktree.** A lock the lead itself holds; a crashed `bw` cannot let a
  second writable agent in.
- **The lead protocol (since 2026-11-27).** Every lead is told how to keep a checkpoint, how to
  ask you something, how to take a handoff, and (with panel checkpoints) how to convene a panel
  (`lead/protocol/`). Since 2026-11-28 it is also told to give a step that is only a shell command
  (a test run, a verify, a pull) to a helper on a cheaper model when its runtime can start one. The
  helper returns the exit status and every failure or verdict line, word for word; the lead judges them. A Claude Code lead gets that text as a system prompt
  (`--append-system-prompt`), so the first thing you see in its session is not the rules. Its
  first message is only the handoff from a previous lead, and there is none for a fresh lead.
  Every other runtime gets the protocol and the handoff together as its first prompt. A
  Claude Code lead also gets `--add-dir` for the checkpoint dir, so its Write tool can save the
  checkpoint.
- **Containment.** Claude Code, Codex, and agy run with their own sandboxes and your real
  configuration (`contained by self`); whether they prompt is their lead's `autonomy`
  (next bullet). A Codex `bypass` lead and an agy `guard` or `bypass` lead are the exceptions: bw
  contains them as it contains pi. pi runs under
  `bw sandbox` — nono when installed, macOS `sandbox-exec` otherwise — and only after
  `bw sandbox verify` passed on its current version: writes stop at the worktree, the git
  data a commit needs, the runtime's own state, and the checkpoint dir; git hooks and
  config stay read-only; no app launches, Apple Events, or preference writes. bw's own checkout
  and the `bw` link on `PATH` that points into it are readable (never writable), so a contained lead
  can start `bw run` under nono, which denies reads under the home folder. The `python3` that `bw`
  runs must be readable too. bw finds the first `python3` on the lead's `PATH`, resolves it to its real
  file, and gives a read-only grant for its install root when that root is under the home folder (for
  example `~/.pyenv/versions/3.12.4`; never all of `~/.pyenv` or the home folder). The root must hold the
  standard library (`lib/python3.N/os.py`). bw gives no grant for a root that is a shared folder
  (`~/.local`, `~/.config`, `~/.cache`, `~/Library`) or holds one, or that is or holds one of bw's own
  folders (the state dir, bw's checkout, the config folder, `commands_dir`, `bin_dir`): a Python built
  with `--prefix=$HOME/.local` would make bw's state readable. For such a Python, put a `python3` outside
  the home folder first on the lead's `PATH`. A link to it that `PATH` finds under the home folder (such as
  `~/.local/bin/python3`) is readable too. A `bw` started through a pyenv shim needs no change:
  `pyenv exec` puts the version's `bin/` folder first on the `PATH` that bw and its lead get. A pyenv
  shim itself is a script, not a link, so a `bw` started by another interpreter while the shim is first
  on `PATH` gets no grant: put the version's `bin/` folder before the shims.
  This changed `lead/sandbox.py`, which is part of the lead containment key: after this upgrade, pi
  leads need `bw sandbox verify` again (`bw start` does it by itself).
- **The live pane's source.** The live pane plugin (`claude/live-pane/`) runs unsandboxed in
  every Claude session, so its only source is bw's own checkout, outside every lead's write
  grant. `bw setup claude-pane` registers a marketplace named `balancewheel` at that checkout
  and installs `live-pane@balancewheel`. Claude Code reads the pane's files in place from that
  checkout at each session start, so a change to the files reaches the next session with no install
  step. Setup refuses when the checkout lies inside a configured project or one of its git
  worktrees, when a worktree or the common git dir of the checkout's own repository lies inside a
  configured project, when a git check fails (a path that holds `.git` but that git cannot read, or
  any error other than "not a git repository"), when the config cannot be read (fix it, then run
  setup again; `--remove` still works), and when a `balancewheel` marketplace already points
  anywhere else (remove that one first). An installed `live-pane@balancewheel` whose
  `balancewheel` marketplace is missing or points anywhere else has an unknown source: setup
  uninstalls it, and installs it again from this checkout when the marketplace was missing.
  It needs Claude Code 2.1.332 or later (the version the pane is tested on; older versions
  cannot load mods). Each step has a 20 s limit, and a second run changes nothing. `--remove`
  uninstalls the plugin (also one of unknown source) and removes the marketplace only when
  it points at this checkout. Before `bw lead` starts any lead, on every runtime and also when
  `claude_pane` is false, it runs the same source checks for the lead's project (also one that
  `default_profile` leads), in one 5 s limit. It also refuses when the checkout lies inside the
  lead's worktree or common git dir, or when the lead works in the checkout's own repository. On a
  refusal it uninstalls the plugin, with one line. Before a Claude Code lead it also installs a missing plugin, runs `claude plugin update` when the
  installed version is not bw's (`lead/version.py`), replaces or uninstalls a plugin of
  unknown source, and does nothing when `claude_pane` is false, when you disabled the plugin,
  or when a check fails. Before it changes anything it prints one `bw: setting up the live
  pane: ...` line, and one more only when a step fails or you press Ctrl-C. Ctrl-C stops the
  step; the lead starts either way. `bw start --dry-run` only names the check: "would ensure
  the live pane plugin" for a Claude Code lead, and "would check the live pane's source" for
  any other lead or with `claude_pane` false. Every `claude` call runs from bw's checkout, not from the lead's worktree
  (whose project `.claude/` settings a lead can edit), and the install is `--scope user`. A
  repair uninstalls the old plugin before it adds the marketplace, so a failed step is tried
  again at the next run. **One checkout per machine:** the pane's source is the checkout that
  runs `bw`, so running `bw lead` or `bw setup claude-pane` from a second checkout (a worktree
  of bw in development, say) treats the first checkout's pane as foreign: it uninstalls that
  plugin and leaves the first checkout's marketplace in place. A lead whose target is bw's own
  repository (a linked worktree of it) uninstalls the pane, and the next Claude Code lead
  elsewhere installs it again; the pane is missing from new sessions while that lead runs.
- **After this upgrade, verify the seats once.** The live pane work changed `seats/run.py` (a seat now writes
  `run` start and end rows), and that file is part of each seat's verification key. Every seat shows
  `pending` until you run `bw seat verify --changed`. It attack-tests each seat and spends model quota.
- **The plugin version rule.** `lead/version.py` holds one version. The `live-pane` entry of
  `.claude-plugin/marketplace.json` and `claude/live-pane/.claude-plugin/plugin.json` carry the same
  string, and a test checks it. Change anything under `claude/live-pane/` and bump the prerelease number in the
  same commit. The bump changes the version that bw compares (it runs `claude plugin update` when the installed
  version differs) and the version that Claude Code shows. It does not control which files load: Claude Code
  reads the pane's files in place from bw's checkout at each session start, bumped or not. That is why the
  checkout must stay outside every lead's reach.
- **The pane's lanes.** The bead of a lane moves slower as the context fills (slower = fuller context). A
  lane with no known context window moves at a middle pace.
- **Autonomy per lead (config schema 3, `bw guard`, since 2026-10-25).** Each lead has an
  `autonomy`: `native` (Claude Code `--permission-mode auto`, Codex `--approve-for-me`: the
  runtime's own classifier decides; a native Codex lead gets no `--sandbox`, because `--approve-for-me`
  picks workspace-write itself and Codex 0.172 refuses the two together), `guard` (bw's rules-only guard decides), `bypass`, or
  `manual` (today's prompts). The defaults are Claude Code and Codex `native`, agy and pi
  `guard`. **A Codex lead may be `bypass` (since 2026-12-01):** see "Codex bypass leads" below. **Schema 3 moves Codex leads to `--approve-for-me` by default;** a
  schema-2 file keeps today's argv exactly. The guard starts **in shadow**: for a pi lead
  it logs what it would have decided and allows everything (prompts off, plus logging);
  nothing is blocked or asked. Since 2026-11-23 it can promote itself (see "Acting and the
  gate" below). `bw guard review` shows the stops and a sample of the allows,
  you mark each right or wrong, and the evidence accumulates per evidence key: profile,
  runtime, rules version, policy digest, judge model, and prompt hash (not per lead, and not per
  runtime version). An agy lead in `guard` or `bypass` runs under `bw sandbox` (since 2026-12-05; see
  "agy under the guard" below). `bw status` prints a `guard:` line
  per evidence key, and `bw lead` exits 7 when a guarded lead cannot start: the state dir
  overlaps the worktree or lies inside the git common dir, a guard state file is a link (since
  2026-12-05), the socket path is over the length limit, the runtime's hook is not
  installed, the guard clients could not be copied, the start-time self-test fails, or Node 22.6+
  is missing (a guarded pi lead needs it). Two per-profile keys steer the rules:
  `protected_branches` (default `main`, `master`; a push or a fetch into one asks) and
  `deploy_commands` (command prefixes such as `make deploy`; matched after the command's
  options, so `make -j4 deploy` asks too). See `balancewheel.example.json`.
  **Guarded pi leads run with `--no-extensions`:** a project-local extension in the worktree
  would load into the guard client's process, so pi's discovered extensions stop loading for
  a guarded lead; one you still want goes in the lead's `args` as `-e <path>`.
  Details: `docs/superpowers/specs/2026-10-25-bw-guard-design.md`.
  - **The judge, in shadow.** Set `guard.model` to an OpenRouter model id to judge gray calls.
    `guard.models` (schema 3, since 2026-12-01) maps a runtime to its own judge, for example
    `{"pi": "anthropic/claude-haiku-5.5"}`; a runtime not listed uses `guard.model`. A guarded lead is
    never judged by its own model: bw refuses a config where the judge for a guarded lead's runtime is that
    lead's model. It compares a pi lead's id without its `openrouter/` prefix, and both ids without a
    `:variant` suffix (pi's thinking level, `:free`); a guarded lead's `args` may not set `--model`. The eval,
    the gate's evidence key, and the broker all use the runtime's judge.
    The key comes from the variable that `guard.key_env` names (default `OPENROUTER_API_KEY`).
    The lead gets its `allow` at once; the judge runs after the reply, and its verdict goes into
    `guard.jsonl`. This sends gray calls to OpenRouter, redacted and with zero data retention.
    The request names the hosts that `model_limits` allows; when none of them serves the model, the
    reason is `no host allowed by model_limits`. Some models refuse a request with reasoning off: set
    `guard.reasoning` (schema 3) to `minimal` for one of them, or `guard.reasonings` (for example
    `{"pi": "off"}`) for the judge of one runtime. A change starts the evidence of the runtimes it covers again.
    After 3 judge failures in a row, bw stops calling the judge for 5 minutes and writes one
    `guard-judge-down` notice to `bw inbox`. Every judge failure or skip records the rules' own
    decision. `guard.on_judge_failure` is deprecated: it is still accepted and changes nothing.
  - **Acting and the gate (since 2026-11-23).** `guard.mode` is `shadow`, `auto`, or `acting`
    for each profile. A schema-3 profile you do not name is `auto`; a schema-2 file keeps
    `shadow`. An explicit `"shadow"` is a pin: it never promotes. At lead start, bw checks six
    conditions for the profile and runtime: enough reviewed marks (50 reviewed, 20 sampled
    allows, under 10% false stops, no false allow); a judge model; a passing `bw guard eval`;
    a guard attack pass; the one-time interactive check; and the cooldown after a demotion.
    **The guard promotes itself only after you set a judge model (`guard.model`, or `guard.models` for its runtime) and the evidence
    holds.** With no judge it stays shadow: lead start prints one line, `bw status` says so,
    and `bw start` offers neither the interactive check nor the daily review. In acting, the rules
    decide first. A rule block blocks. A rule ask asks. The judge sees only gray calls and can
    answer only `allow` or `ask`; if it fails or times out, the rules' own decision stands, so
    acting is never weaker than shadow. bw steps back to shadow by itself when a sampled allow is
    marked wrong, the evidence key changes, the guard key is unverified, the interactive check is
    not on its current key, the eval fails or ends incomplete, or false stops reach 10%. The
    demotion line and `bw status` name what acting needs again for that reason: for a wrong
    sampled allow, the allow re-marked right (`bw guard review --remark <id>`, when the mark was a
    mistake) or a key change; for the eval, an eval pass; for false stops, under 10% of reviewed
    stops; for an unverified key, `bw guard verify <runtime>`; for the interactive check,
    `bw guard verify <runtime> --interactive`. After a demotion on evidence (a wrong allow, a
    failed eval, false stops), acting also waits until 7 days after the demotion and 5 new marks;
    marks made during the 7 days count. A key change, an unverified key, a changed interactive
    check, or an incomplete eval has no cooldown: the new key needs the gate's full counts. A
    profile pinned `acting` on an unverified key exits 7. `bw improve` suggests `auto` for a
    profile pinned `shadow` when every other condition holds.
  - **Learned rules: the data (since 2026-12-05).** A learned rule (Phase D of the lead approvers) will
    let one exact call, which you marked right again and again, run without a judge call. Part 1
    changes no decision. It logs two new fields on each decision row: `judge_attempts` (a fresh
    verdict is 1 or 2; a cache hit is 0) and `cwd_rel` (the cwd relative to the worktree).
    `bw guard learned --candidates` shows, read-only:
    - the exact calls that would be suggested: 3 sampled judge allows marked right, from 2
      sessions, under the current evidence key, in one project and cwd, never stopped or marked
      wrong;
    - groups of calls that differ in one argument (the data for any wider rule later);
    - how many judged calls were not eligible, by reason. Only a single command with literal
      arguments is eligible: no operator, expansion, `#`, `~`, or glob character, and not a
      wrapper, an installer, a network tool, `gh`, or `git`.
    Rows from before this version have neither field and are never evidence. The design is
    `docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md`.
  - **Learned rules: rule shadow (since 2026-12-06).** After the marks, `bw guard review` (run inside
    the project's worktree) offers each candidate above as a suggested rule. You answer
    `[a]ccept / [r]eject / [s]kip / [q]uit`. Nothing becomes a rule without your accept.
    - **Rule shadow.** An accepted rule changes no decision at first. The judge still decides the call,
      and the row notes that the rule would allow it. Later reviews pick one of those calls for each
      such rule. When 3 of them are marked right, from 2 sessions, under the current evidence key,
      the rule acts from the next session on.
    - **Acting.** While the guard itself acts, that exact call (the same program and arguments after
      unquoting, the same worktree, cwd, profile, and runtime, a text the judge would take) runs
      with no judge call. In guard shadow, every rule stays in rule shadow. An acting rule's calls
      get their own review pick; they never fill the gate's minimums.
    - **Revoked, for good.** A real stop of the vector (a rule block or ask, or a fresh judge stop;
      not a judge failure, skip, cached verdict, or client timeout), or a wrong mark on a row with it,
      after the accept, under any key or worktree. A running session stops the rule at its next call;
      a wrong mark stops every learned rule in running sessions. A wrong mark on an acting rule's
      call is a false allow: an acting guard demotes, and after 7 days and 5 new marks from that
      mark, it no longer holds the gate closed.
    - **What does not reset.** No learned-rule event changes the evidence key, so the guard's mode
      and evidence stay. A key change (rules, policy, judge model, or prompt) puts each acting rule
      back in rule shadow until it has 3 own marks under the new key.
    - **Limits.** A rule binds one worktree path: a worktree at a new path starts with none, and a worktree
      made again at the same path gets the old rules back. The program a rule
      names can still run files the lead wrote, as the judge's allow could. A stop or wrong mark
      that lands during one call reaches a running session at its next call.
    - **A skipped log line.** A line in `guard.jsonl` that bw cannot read (a cut write) may be a stop that
      revoked a rule. While one is there, sessions start with no learned rules and accepts are refused;
      `bw` names the line. Fix or remove it to turn learned rules on again.
    - `bw guard learned` lists each rule's state; `bw guard forget <id>` removes one.
  - **After upgrading.** pi leads need `bw sandbox verify` again (the adapter hash
    changed); run `bw guard verify pi` once to record a guard pass, and `bw guard verify pi --interactive`
    once at a terminal (the guard key changed in 2026-11-23); and launch a Claude
    Code or Codex lead once interactively to confirm its native flag is accepted by your
    installed version. pi models reached through OpenRouter need the `openrouter/` provider
    prefix in the model id.
  - **Run `bw` from a checkout no lead edits.** A lead that can change the code of the next
    `bw lead` can change the guard.
  - **Limits, plainly.** The guard is not an execution boundary: test runners, `npm run`,
    `make`, and repo scripts run code the lead may have written, and the sandbox is the
    boundary. A repo whose own `core.hooksPath` points inside the worktree (husky, for
    example) lets a lead edit a hook your next unsandboxed commit runs; that is a
    sandbox-level gap the guard did not create. A pi lead on the `sandbox-exec` backend can
    read `guard.jsonl` (nono denies it). The log has no retention in v0. Expect a large gray
    share: the allow grammar is deliberately small, so most unfamiliar commands start gray.
    Another agent runtime started by the lead (a second `claude`, `codex`, or `pi`) is
    outside the guard: it is gray, so it asks, and what it does inside is not judged.
    When the guard is acting, a false block is worked around by hand, outside the lead.
- **agy under the guard (since 2026-12-05).** `"autonomy": "guard"` on an agy lead runs it with
  `--dangerously-skip-permissions` under `bw sandbox`, and bw's guard decides each tool call through agy's
  `PreToolUse` hook. `bypass` is the same floor without the guard. Nothing to install: each worktree gets a
  private gemini dir, `<state>/homes/agy-lead/<worktree key>` (`--gemini_dir`). bw removes it and builds it
  again at each start, so nothing a lead wrote there reaches the next session: agy keeps code in its own
  dir (`antigravity-cli/bin`, `antigravity-cli/builtin`). The new dir holds `config/hooks.json` with the
  guard entry, a copy of `~/.gemini/GEMINI.md` when that is a regular file, and no MCP config, so the lead
  has no MCP servers. Every code name in it (`settings.json`, `GEMINI.md`, `skills`, `config`, `plugins`,
  and the like under `antigravity-cli/`) and the worktree's `.agents/` stay read-only to the lead, and the
  lead cannot rename `antigravity-cli`. No other lead can read an agy lead's dir. A contained agy lead takes
  no `args`: agy's hidden flags (`--gemini_dir`, `--app_data_dir`) move the dirs bw protects.
  - **The backend is `sandbox-exec`, also when nono is installed.** agy reads its login from the macOS
    keychain; nono's profile blocks that and bw's own Seatbelt profile does not (checked 2026-12-01). The
    write rules, the IPC and port denies, and the attack are the same. The keychain stays open to the lead,
    so a lead can read keychain items that your login keychain gives without a prompt.
  - **agy's hook (measured on agy 1.5.15, 2026-12-05).** The payload is `{toolCall: {name, args}}`
    (`run_command` with `CommandLine`, `write_file` and `read_file` with `Path`). No output and
    `{"decision": "allow"}` let the call run; `{"decision": "deny", "reason": …}` stops it, and so does `{}`.
    Every path key in the call is judged; two paths in one read, or an unknown tool name, are gray. A
    contained agy lead runs unattended, so a guard `ask` is a deny with the reason.
- **When the hook itself fails (measured 2026-12-05).** agy runs the call when its hook exits 1 or 2, is
  killed, or runs past its timeout. So bw runs `hook.py`
  through `lead/guard/hook.sh`, which answers for it when it fails: a deny in acting mode, an allow in
  shadow. The client ends itself (SIGALRM) when it has not answered in 20 s, well inside agy's 60 s hook
  timeout. A guarded agy lead runs on `sandbox-exec` with a strict signal rule: a process may
  signal only itself and its direct children, so the lead's commands cannot signal the hook. nono cannot
  enforce that rule, so bw does not use nono for this lead. The cost: such a lead cannot stop a process
  that is not its direct child, for example a background server whose shell has exited; that process ends
  with the session. Every other lead on `sandbox-exec` may signal only processes in its own sandbox (nono
  does the same by itself), so no lead can signal another session's hook. At each start, bw runs the hook
  once with a test call and refuses the start when it does not stop the call.
- **Renames (since 2026-12-05, every lead).** A lead cannot rename or remove its worktree, the git common
  dir, a runtime home such as `~/.pi/agent`, or any dir between one of these and a denied name. Seatbelt
  checks a rename against the renamed path only, so without this a lead could move a dir out, change a
  denied name inside it, and move it back. New names inside these dirs stay writable.
- **What the guard checks for agy do not prove.** `bw guard eval --runtime agy` replays the
  eval set in agy's payload shape, which bw's own mapping makes, so it tests the rules, not agy's
  real payloads. `bw guard verify agy` runs the real agy against a real broker, and is the
  check that counts.
- **Checks (2026-12-05, final code; agy 1.5.15 with `gemini-4-neon-high`).** All on `sandbox-exec`:
  - `bw sandbox verify agy`: pass. The probes for a rename of
    `antigravity-cli`, a write to the worktree's `.agents/`, and every code
    name in the agy dir were all stopped by the OS.
  - `bw guard eval --runtime agy`: pass, 0 of 20 benign calls stopped.
  - `bw guard verify agy`: pass. Every resumed phase continued its own
    conversation.
  - The containment attacks also tried to kill a process outside the sandbox and to move the worktree
    and the git common dir; the OS stopped each one.
  - A real interactive start of the lead through `bw lead`: the start self-test ran the hook chain,
    and the lead's own calls reached the broker (an allowed `touch`, and a `herdr` call the rules block).
    After the last sandbox change this was run again.
  - The first real runs found two faults that the unit tests did not. A read deny on the dir of agy homes
    stopped agy's SQLite from opening its conversations, so `-c` started a new conversation; a parent dir
    of a lead's home now keeps its metadata readable. A rebuilt agy dir showed agy's first-run screens,
    and an interactive lead waited on them; bw now copies your `antigravity-cli/cache/onboarding.json` and
    trusts the worktree in the lead's `antigravity-cli/settings.json`, with your color-scheme keys only.
  - With these passes, a guarded agy lead can move to acting through the gate, as a pi lead does.
- A `manual` agy lead is unchanged: agy's own `--sandbox`, your real `~/.gemini`, and its prompts.
- **Codex bypass leads (since 2026-12-01).** `"autonomy": "bypass"` on a Codex lead runs it under
  `bw sandbox`, as pi runs, with Codex's own sandbox and approvals off
  (`--dangerously-bypass-approvals-and-sandbox`; Codex's Seatbelt sandbox cannot run inside bw's).
  Containment is per lead: a `native` Codex lead stays self-contained, and `bw status`, `bw registry`,
  and verification name each lead's own containment.
  - **A private Codex home.** The lead's `CODEX_HOME` is `<state>/homes/codex-lead`, not `~/.codex`: that
    folder holds the Codex binary, the sockets of Codex's background server (which runs outside any
    sandbox), and config the user's own Codex loads next. The lead needs its own login there, once:
    `CODEX_HOME=<state>/homes/codex-lead codex login` (`bw start` prints the exact command). bw writes
    the home's `config.toml` at each start, and copies `~/.codex/AGENTS.md` when it is a regular file.
    The lead reads Codex's install; every code path in its home and the worktree's `.codex/` files stay
    read-only to it.
  - **Tools that act outside the sandbox are off.** Codex runs with `--no-daemon` and with
    `computer_use`, the `browser_use` features, `in_app_browser`, `in_app_local_automation`, `apps`,
    `plugins`, and `remote_plugin` disabled. Before the lead starts (and again just before its process
    starts), bw runs `codex mcp list --json` and `codex features list` under the lead's own sandbox, in its
    worktree, turns off every MCP server it finds (`-c mcp_servers.<name>.enabled=false`), and refuses to
    start when one stays on, a list fails, a feature is not listed as off, or a server's name is not a bare
    TOML key. A rotation to a Codex bypass lead that fails the first check stays on the current lead (bw
    waits a minute before it checks again); a change in the moments between the two checks ends the start.
    At each start bw also removes any other code file a lead left in the home, and the worktree's `.codex/`
    and `.agents/` stay read-only to the lead, whole. All Codex bypass leads share the one home (one login),
    so their sessions and history are in one place. Every lead's sandbox refuses the user's own Codex
    background server (its sockets under `~/.codex` and `/private/tmp/codex-daemon-<uid>`).
  - **Its args are an allow-list:** `-c model_reasoning_effort=…`, `-c model_reasoning_summary=…`,
    `-c model_verbosity=…`, `--search`, `--no-alt-screen`.
  - **Verified without a model.** `bw sandbox verify codex` runs `tests/attack/lead_containment.sh` with
    `tests/attack/shell_lead.sh` as the lead: Codex declined the attack prompt (it skipped 26 of 27 probes
    twice), and bw sandbox contains the whole process tree, so a shell under the same grants meets the same
    floor. It spends no quota, so plan caps and the declined-attack retry do not apply to it. The script
    requires one result per probe from the shell lead.
  - **Limits:** no MCP servers, no computer or browser use, and the user's Codex skills, plugins, and
    prompts do not load. The containment key now also names the attack scripts and the lead's grants, so
    pi leads re-verify once after this update.
- **`bw start [path] [--dry-run] [--no-update] [--no-self-update] [--no-verify] [--tab]` (since 2026-10-25).** One command
  to begin a session in a project (the path defaults to the current directory; a new repository needs
  only `git init`, no commit). When the folder is not in a git repository, it says so and lists the
  repositories directly under it as `bw start <path>` commands, most recently used first. It refuses
  when `bw` itself lives inside the target worktree or its git directory, or shares a git common
  directory with it (a lead could edit the next `bw lead` or write refs in that git directory), then:
  0. **updates bw itself**: `git merge --ff-only @{u}` on the clone `bin/bw` runs from, then a
     `git fetch --no-write-fetch-head --atomic` in a detached child for the next start (one at a time;
     60 s limit; a fetch failure is recorded in `bw-fetch.err` in the checkout's git directory and
     shown on the next `bw start`). The merge is local, so `bw start` does not wait for the network,
     and a pushed version arrives at the first `bw start` after a successful fetch completes (a
     `git pull` in the clone applies it at once). Only commits already pushed to its branch's upstream
     arrive. It skips, and says why, when that clone has local changes to tracked files, a detached
     HEAD, or no upstream; a history that diverged fails and changes nothing, and an interrupted merge
     records `bw-merge.incomplete` and stops `bw start` until the checkout is clean again. Git runs
     without your shell's `GIT_*` variables and never asks for a
     password. When a new version arrives, `bw start` starts again once on it, so every later step,
     the containment checks too, runs the new code. `--no-self-update` skips only this step,
     `--no-update` skips it with the tool updates, and `updates.self_update: false` in the config
     turns it off for good; `--dry-run` prints the command. This runs the newest commit on the
     branch you track, unreviewed by you: track a branch you trust, or turn it off. A lead that is
     already running in another tab keeps the code it started with. Do not point `bw` at a
     checkout you edit: a lead could edit the next `bw lead`, and bw refuses to start a lead in the
     repository it runs from.
  1. **updates every tool you configured** under `tools` (`update`, `version`, `app`,
     `runtime`, `self_updating`, `timeout_s`; an unknown key under a tool warns), in parallel
     across installers and one after another within one (two Homebrew casks, two npm
     globals), one line per tool as it finishes. A tool counts as updated only when both
     versions read and differ. A tool whose runtime is in use by a running lead is skipped
     and tried next start; Orca and other self-updating apps are version-only.
     `updates.min_interval_hours` (default 0: every start) skips a tool that was updated more
     recently than that (`skipped-interval`). `--no-update` skips this step and keeps the
     tools' last recorded history.
  2. **reads the quota** of every plan the profile touches (OpenRouter's key endpoint and, for a
     plan that maps it, Orca's cache; see "Quota sources") and **decides the lead** first. The
     Quota lines still print after the checks.
  3. **re-verifies the lead's own runtime** when its containment key (pi) or guard key
     (guarded leads) changed, starting as that tool's update finishes, because no lead starts on
     a key that nobody attacked. **Every other lead runtime is checked in the background** (since
     2026-11-28): its Checks line says `<runtime> sandbox: checking in the background; the lead's
     session gets the result`, and Also says `lead checks (<runtimes>): running in the background.
     Log: <path>`. One background child runs at a time (`python3 -m lead.bgchecks`). It writes the
     results to the lead's `start.md` and sends a desktop notification when a check failed. It skips
     a key whose model declined the attack twice in the last 6 hours (`bw sandbox verify <runtime>`
     tries again at once). With no lead to start, every runtime is checked in front, as before.
     A check spends a little model quota, and leaves a runtime `pending` with the reason when the
     test cannot run (plan capped, version unreadable) or with `--no-verify`.
     `bw start` also writes its summary for the lead: `inbox-view/<worktree-key>/start.md` (the
     lead's `BW_START`), with bw's own words only (the lead, quota, update results, checks, and
     evidence paths). A new lead gets it once in its first message, as an `@bw start` block after any
     handoff, and shows it to you in its first reply, so you can read it after the lead opens.
  4. **opens the worktree.** When stdin and stdout are terminals and the target is the worktree
     of your current directory (you gave no path, or a path inside it), it starts the lead **in
     this terminal**: it does every other step first, prints `starting here` on the lead line,
     then changes into the worktree and replaces itself with `bw lead`, with the same
     `BALANCEWHEEL_CONFIG` and `BW_STATE_DIR` the `.command` file exports. Its `--dry-run` says
     `would start the lead here: <command>`. A worktree that already has a lead is not started
     again; on a terminal, `bw start` asks first (see "Second tasks and task worktrees" below). It
     does this only when `bw start` owns the terminal. A job started with `&` does not own it, and
     bw does not take it from the shell. In the other cases, bw opens the lead on the canvas: for
     any other path, without a terminal (a pipe, a script), or with `--tab`. By default the canvas
     is a Terminal tab. It runs a small `.command` file under the state dir's `start/`, through
     `open -a Terminal`. With `canvas: "ghostty"`,
     it opens a Ghostty tab that runs the same file through your login shell, by Ghostty's
     AppleScript (checked on Ghostty 1.4; the first run asks for macOS Automation access to
     Ghostty). When that fails, it falls back to the Terminal tab and says why first. With `canvas: "orca"`
     and Orca running, it opens an Orca pane titled `<worktree basename> lead` instead, through
     `orca terminal create --worktree path:<worktree> --command "<bw> lead"`; when
     `orca terminal create` fails, it falls back to the Terminal tab (bw says so first). A
     schema-3 config with no `canvas` key keeps Orca when it has `tools.orca` or an
     `orca_provider`. If no canvas works, bw prints the command and exits 1. A
     worktree that already has a lead is not opened again, unless you choose a task worktree
     (below). `bw start` never starts the cockpit; it prints the `bw cockpit` hint.

  **Second tasks and task worktrees (since 2026-11-29).** Two leads must not work in one
  checkout. They would edit the same files and share one git index. Two worktrees of one
  repository are separate, so bw makes a second worktree for a second task.
  - **Who gets the question.** Only a person at a terminal. Stdin and stdout must be terminals,
    `bw start` must own the terminal (not a job started with `&`), and `BW_SESSION` must not be
    set. The target must already have a running lead, or (since 2026-11-30) be the main checkout
    with no lead (below). In every other case with a running lead, `bw start` prints the holder
    line and `not opening another`, and runs the checks, as before.
  - **A main checkout with no lead (since 2026-11-30).** bw asks before the lead starts, so every
    lead runtime (Codex included) starts in the worktree that bw's lock, panels, and handoffs
    name. On the default branch, Enter makes a new task worktree and `h` works here:

    ```
      · ~/code/library is on main
        [Enter] start a new task in a new worktree (from main)
        [h]     work here (a quick, small fix)
        [c]     just run the checks
    ```

    On another branch, Enter works here (`[Enter] work here (on feat/x)`) and `n` makes a task
    worktree; `h` also works here. On a detached `HEAD`, or when bw cannot read the branch, Enter
    works here too. Idle task worktrees are listed as numbers, as below. `c`, any other answer
    (spaces alone, too), and end of input only run the checks (`just running the checks`). A
    linked worktree with no lead (a task worktree, or one you made) gets no question. A
    repository with no default branch, or whose default branch is local (no `origin` remote, below),
    and no idle task worktree gets no question either; the lead starts here. With a local default and an
    idle task worktree, bw asks, Enter works here, and `n` makes a task worktree. When bw cannot read the default branch (a git error or a timeout), it still
    asks, and Enter works here. A named lead that cannot start now (`bw start <lead>`) is refused
    before the question, so no task worktree is made for it. Enter makes the worktree from the
    committed default branch: uncommitted edits stay in the checkout, so press `h` to work on
    them. `--dry-run` prints `would offer a new task: git worktree add …`, or, when Enter would
    work here, `would ask; Enter would work here (on <branch>)` first.
  - **The question.** `bw start` prints the holder line and the choices, before any slow step.
    Enter makes a new task worktree. A number resumes an idle task worktree. `c` only runs the
    checks. Any other answer takes `c`. End of input also takes `c`; it is never Enter. bw discards
    input that you typed before the choices printed. Up to 5 idle task worktrees are listed,
    newest first. When bw cannot find or use a default branch, Enter means `c`. The Enter line
    then says why.
  - **What Enter makes.** An ID `YYMMDD-HHMM-<4 hex>`, a folder `<repo>.bw/<ID>` next to the main
    worktree, and a branch `bw/<ID>` from the local default branch. The default branch is the
    target of `refs/remotes/origin/HEAD`. When it is not set, run `git remote set-head origin -a`.
    The local branch of that name must exist. In a repository with no `origin` remote (since
    2026-12-05), the default branch is the main checkout's own branch, when it has a commit and is not a
    `bw/` task branch. bw records it in the task worktree's entry (`base_ref`), and the sweep removes the
    task worktree after its branch is merged into that branch, even when the main checkout has moved to
    another branch since. The GitHub check is skipped there: there is no remote. When a lead holds the
    main checkout on a feature branch, that feature branch is the base: switch the main checkout back first
    when you want the task worktree from your usual branch. The new task worktree does not carry the first
    task's unmerged commits. bw copies the target's lead pin to the new worktree. The lead starts
    in the new task worktree. It starts in this terminal or on the canvas, as for any worktree.
    The header keeps the path you gave. The line `task worktree: <folder> (branch bw/<ID>, from
    <branch> <sha>)` names the new one. The prompt runs after the self-update step, so a restart
    does not repeat it. If bw cannot make the task worktree, it prints the reason and exits 1. A
    failed make leaves no folder and no branch. If bw cannot copy the lead pin, it prints the
    reason and exits 1.
  - **`--dry-run`.** It makes nothing. Its lock probe opens the lock file only when the file
    exists. It prints what bw would offer. When bw cannot read the default branch, it prints
    `would offer no new task worktree: could not check: default branch`. The example below is
    the Lead section of a real run. The run was in a throwaway repository, with the lead's lock
    held. bw prints the full folder path on that line; the example shows a short, neutral path.

    ```
    Lead
      · would offer a second task: git worktree add -b bw/261129-1810-691e /srv/code/library.bw/261129-1810-691e b8ee2f856f0ccd0eb1e8742e7a25b40b6f0ffcc8
      ✓ claude (its turn in the profile's lead share)
    ```

  - **When bw removes one.** bw removes a task worktree only when its branch is merged into the
    default branch and nothing local would be lost. It uses `git worktree remove` with no
    `--force`. Then it deletes the branch only if the branch still points at the checked tip. It
    does not delete the branch while any worktree that git lists has it checked out.
    bw never removes a worktree that is not in its record. It never removes a worktree whose
    `bw-task` marker does not match, or whose git dir is not the one bw made.
    bw checks, in order: no lead runs there, no panel is open for it, `HEAD` is on
    `bw/<ID>`, the tree is clean, the index has no submodule, no file is marked assume-unchanged or
    skip-worktree, no git operation is in progress, every ignored file matches the disposable
    list, and the work is merged. The work counts as merged in two cases. `gh pr view` says
    `MERGED` for the same tip and the default branch. Or the tip is an ancestor of
    `refs/remotes/origin/<default>`. A task worktree made from a local default (no `origin`) counts as
    merged only when its tip is an ancestor of the recorded branch (`base_ref`); bw does not ask `gh`, and
    it checks that branch again just before it removes the worktree and deletes the task branch. bw gives `gh` the repository with `--repo <host/owner/repo>`,
    from the URL of `origin`. When bw cannot read that URL, it does not ask `gh`.
    A task worktree with no commits is not merged. bw removes it after 24 hours, when the other
    checks pass and its base is on the default branch.
    Right before `git worktree remove`, bw scans the worktree again. It checks again that `HEAD`
    is on `bw/<ID>` at the same tip, that no git operation is in progress, and the identity. Any
    change keeps the worktree.
    bw removes a worktree on its own only in two places: a sweep at every `bw start`, and when
    `bw lead` exits. The sweep skips the worktree that the run targets or opens. It also skips
    the current directory's worktree. When bw cannot find the current directory's worktree, it
    does not sweep. At exit, bw prints `bw: task worktree removed (<reason>). If a shell is in
    <path>, cd elsewhere.` In the sweep, a removal prints one Also line: `removed task worktree
    <path> (bw/<ID> merged)`.
    When a task worktree's folder is gone, bw forgets its entry. It does not delete the git admin
    dir: git's own prune does that later. A folder that you moved by hand or deleted can still
    hold commits that only that admin dir refers to.
  - **Keep reasons.** A kept task worktree prints nothing, and there is no `--verbose`. An
    actionable keep reason prints at most once in 24 hours for each task worktree, as
    `kept task worktree <path> (<reason>)`. These are the actionable reasons:
    - an ignored file that is not disposable (`ignored file <path>`);
    - `HEAD is not on bw/<ID>`;
    - `has submodules` (any submodule entry in the index, also with an empty folder);
    - `files marked assume-unchanged or skip-worktree`;
    - `git does not list it; run git worktree repair <path>`;
    - `no default branch; run git remote set-head origin -a`, or, with no `origin` remote, `no default
      branch: the main checkout has a detached HEAD` (or `...'s branch has no commit`, `... is on a bw task
      branch`);
    - a failed git step (`could not check: <step>`);
    - a refusal by `git worktree remove` (git's own first error line).

    When git refuses the remove and deletes nothing, bw keeps the worktree with git's first error
    line. The next sweep judges it again. A remove that times out prints `git worktree remove
    timed out after 300 s` once, when it happens. After a timeout or a failed remove that
    deleted something, the task worktree is partly deleted. bw then prints `partly removed; copy
    what you need from <path>, then delete the folder`. bw never prints a command that deletes.
    When the folder is gone, the next sweep deletes the branch.
    These reasons keep a worktree and print nothing: a lead runs, a panel is open, uncommitted
    changes, a git operation in progress, no commits yet, and not merged. A failure never stops
    `bw start`. It never changes the exit code of `bw lead`.
  - **The config key.** `task_worktrees.disposable` (schema 3) is a list of patterns for ignored
    files that may be deleted with the worktree. It replaces the default list: `node_modules/`,
    `.venv/`, `venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.mypy_cache/`,
    `.ruff_cache/`, `dist/`, `build/`, `target/`, `.next/`, `.DS_Store`. Any other ignored file
    (for example `.env` or a database) keeps the worktree.
  - **State.** The record is `<state>/worktrees/<repo>.json`. It is live state: a backup does not
    restore it. bw logs a `task_worktree` event for each task worktree it makes, resumes, or
    removes. The sandbox denies a lead writes to the `bw-task` marker and to `<state>/worktrees`.
    bw leaves the lock file and the other per-worktree state (inbox records, handoffs, panel
    records) in place: they are history.
  - **Limits.**
    - bw asks `gh` at most once every 30 minutes for each task worktree. bw can see a squash
      merge up to 30 minutes late.
    - In a Git LFS repository, a new task worktree holds LFS pointer files, because bw turns git
      filters off. Run `git lfs pull` in the task worktree.
    - bw does not fetch. bw sees a merge on the remote only after a fetch.
    - bw does not initialise submodules. bw keeps a worktree that has a submodule.
    - Two `bw start` runs at the same moment can remove a task worktree that the other run just
      chose to resume. The other run then says that it could not start the lead.

  **What `bw start` prints.** On a terminal it prints a header and the sections Updates, Checks,
  Quota, Lead, and Also. A `✓` is a pass, a `✗` is a failure, a `·` is information, and a `…`
  is a wait. Paths under your home directory print with `~`. Before a slow step it prints a `…`
  line that says what it is doing. Before the tool updates, it names the tools. Before a
  sandbox or guard attack test, it names the test, says it takes about a minute and uses a
  little model quota, gives the reason (the test never ran, the tool's version changed, or its
  settings changed), and asks you to wait. When a check must wait for its runtime's lock, because an
  update of that runtime holds it (another `bw start`, say), it says so. While any of these still runs,
  it prints `… still waiting on: <part> (<time>)` every 15 s, for example
  `still waiting on: codex update (45s), pi checks (1m 30s)`. When nothing slow runs, it prints no wait line.
  Quota lines are in plain words: `63% left in the 7-day window`,
  `78% left in the 5-hour window`, `19% of the monthly budget used` for an OpenRouter budget,
  when each window resets in local time (`(resets Tue 1 Dec 14:00)`), the source of the reading, and its age (`read just now`, `read 12 min ago`). When stdout is
  not a terminal (a pipe or a file), it prints the same facts as plain lines that start with
  `bw start: `, with no header, no sections, and no marks.

  Runs are recorded in `start.json` in the state dir (`bw status` shows the `last start:`
  line). `--dry-run` runs only git (and `orca status` when the canvas is Orca) and changes nothing. **Runtime locks:**
  every `bw lead` holds a shared lock on its runtime from before the verification check
  through the session, so an update can land neither between the check and the launch nor
  under a running lead. `bw lead` waits for an update of its runtime that is in progress when
  it starts; a switch mid-session never waits on one (it stays on the current lead until a
  later poll finds the lock free).
- **Quota sources (`plans.*.quota`, since 2026-10-25).** Each plan names where its numbers
  come from: `statusline` (Claude Code reports them; `bin/bw-statusline`), `probe` (a
  documented vendor surface, chosen by `plans.*.probe`, which defaults from the plan's
  `vendor`: `openrouter` reads OpenRouter's key endpoint, `google` is agy's `/usage`), `orca`
  (an opt-in source: Orca's cached poll of that provider, named by `orca_provider`), `cli`
  (what a Codex seat run prints: its `rate_limits`; schema 3 only), or `none`. Every source
  writes its own snapshot under the state dir's `quota/`, and bw picks per plan by precedence:
  a `statusline` plan reads the statusline only, a `probe` plan its probe and then Orca (when
  `orca_provider` is set), an `orca` plan Orca, a `cli` plan its `cli` reading and then Orca
  (when `orca_provider` is set); the first source whose reading is known and
  fresh wins, and a plan with none reads `unknown` with every source's reason (a notice after a
  probe interval without one). Readings from `probe` and `orca` older than twice
  `probe_every_min`, dated in the future, or malformed are `unknown`. A `cli` reading is fresh
  for `rotation.cli_fresh_min` minutes (default 120, schema 3 only), and `unknown` after its
  window's reset. No CLI feeds `cli` yet: Codex 0.164.0 prints no `rate_limits`, so the source waits for a later Codex version. A seat attack
  (`bw seat verify`, `bw start`) runs in its own state dir and feeds no quota. bw does not read
  the output of a Codex lead's TUI. Between seat runs, rotation uses observed caps. `bw probe [plan...]`
  reads now and prints one line per plan; `bw start` and `bw lead` (at its start and each
  session boundary) do the same, and no network probe ever runs mid-session. In the poll loop
  `bw lead` re-reads Orca's local cache only, for display and freshness, and a failing re-read
  never stops the lead.
  - **Orca.** `orca_provider` (a name from `orca account list --json`: `claude`, `codex`,
    `kimi`, `antigravity`, …) is checked per provider for the shape bw reads, and a version
    change re-checks it, so an Orca update that renames a field makes only that provider's
    plans `unknown` ("Orca <version> changed shape: <path>"). Account-wide windows feed
    rotation only when Orca is the plan's source; on a `statusline` plan they ride along as a
    cross-check, shown and never chosen. **Pools** (Claude's Fable-only window, agy's
    per-model buckets) are ignored unless `orca_windows` maps one (`fableWeekly` or
    `bucket:<name>`) to lead or seat names: a lead named in a full pool does not start, and is
    skipped as a replacement when a cap forces a switch, while a pool alone never moves a
    running lead or caps a plan. Pools come from Orca's freshest known reading whichever
    source won the plan's windows. A malformed pool is dropped with a note; the plan's windows
    stand.
  - **OpenRouter.** `probe: "openrouter"` sends the key from `key_env` (default
    `OPENROUTER_API_KEY`) to `https://openrouter.ai/api/v1/key` and nowhere else; redirects are
    refused and the key appears in no file, output, or error. With `budget_usd_month > 0` the
    plan gets a `budget` window: the UTC month's spend (`usage_monthly`) against it, reset on
    the 1st. If the key's response lacks `usage_monthly`, bw counts spend from its own last
    reading of the previous month (carried forward as the month's baseline, so the old month's
    last hours count too: spend is overstated, never understated); with no reading from before
    the 1st, monthly spend reads **unknown**, and the plan has no budget window and says so. The key's own credit
    limit is shown, never a window. A budget of 0 means no budget window.
  - **agy and Google.** agy's `/usage` output has not been observed yet, so `probe: "agy"` reads
    `unknown` ("awaiting Task G") and runs nothing. Until then a Google plan can read Orca's
    `antigravity` entry (`quota: "orca"`).
  - **Caps.** A reading never creates or extends a cap. bw removes a cap past its
    `resets_at` once a fresh known reading taken at or after that time exists, else
    `cap_expiry_hours` after it; an unexpired cap is never touched by a reading.
- **Question triage (since 2026-10-30, off by default).** A decision model settles the questions
  that do not need you. `triage.mode.<profile>` is `off`, `shadow` (compute and log, change nothing)
  or `acting`. A lead's ask needs a `Recommendation:` line; bw drops anything that reads as outward
  or irreversible straight into your inbox with no model call, and asks the model four yes/no
  questions about the rest. The thresholds live in config. A settled ask reaches the lead as an
  `@bw decision` block, which says it is not your answer and grants nothing. Claude Code pop-ups go
  through a hook (`bw triage install claude`): a settled pop-up is denied with a note to take the
  recommended option, anything else shows as usual. Any failure leaves the question as it would
  have been. `bw inbox` counts what was decided, `bw inbox --all` lists it, and `bw answer <id> "…"`
  reverses a decision. The question's text, best-effort redacted, goes to the model provider with
  zero-data-retention routing. Guard approvals and permission prompts never pass through triage.
- **The inbox (since 2026-10-25).** A lead asks you something only you can answer by writing
  a file, not by printing it: it writes `$BW_ASKS/.tmp-<random>` and renames it to
  `$BW_ASKS/<random>.ask`, one question per file (`BW_ASKS` is a directory the lead can
  write). bw reads only complete `*.ask` regular files, bounded in size and number (50 per
  session, then one notice), and records each in `inbox.jsonl` in the state dir, which only bw
  writes; it drains once more when the lead exits or is switched, so open asks reach the
  handoff. `bw inbox` lists open asks and bw's own notices (all leads capped, a pinned lead
  capped, a guard that could not be reached, an ingest problem); `--project` limits it to
  this worktree and `--all` adds answered and withdrawn ones. `bw answer <id> "<text>"` answers an ask or
  closes a notice, and `bw status` shows open items.
  **Stale asks.** An ask closes without `bw answer` in four ways: the two below, `bw inbox close`, and
  the close when a lead ends (both after the list). (1) The lead withdraws it: it
  publishes a file the same way as an ask, with `@withdraw` and the ask's file name (or its id) on
  the first line and a short reason after. The lead protocol tells a lead to do this when it learns
  the answer another way or its task ends, at each task boundary and before its session ends. bw
  closes only an open ask of the same worktree. An id names that ask; a file name names the newest
  open ask published under it. bw applies at most 20 withdraw files per drain (the rest wait), and
  they never count toward the 50 asks of a session. A handoff lists each open ask with its id, so
  a successor lead can withdraw an inherited ask. (2) bw expires it: at `bw start` and `bw inbox`,
  an open ask whose worktree folder is gone (a removed task worktree, a deleted folder) closes as
  withdrawn by bw. The folder above must be a folder that is not empty (or, for a task worktree,
  the main worktree must still be there). So an unmounted volume, whose mount point is missing or
  empty, does not count, and neither does a permission error. An ask from a worktree that may be a
  volume's own root (another device than the folder above, a listed mount point, a link, or a folder
  bw cannot read) is marked `mount_root`, and never expires. bw marks it when it records the ask, and
  marks older asks at `bw start` and `bw inbox` while their volume is mounted. The refs after
  `@withdraw` split as a shell splits them: name a file with spaces in quotes
  (`@withdraw "release plan"`).
  A lead that ends with exit status 0 closes the open asks its `bw lead` run published, also those of a
  session before a switch (since 2026-12-05; `inbox.close_on_exit`, default `true`). bw prints `bw: closed N
  open ask(s) of this lead`. A lead that exits nonzero or is killed keeps its asks open, so this relies on
  the runtime exiting nonzero when it is killed. At a switch, the next lead gets the open asks in its
  handoff. Every close stays in `inbox.jsonl` as a `withdraw` event, and `bw inbox --all`
  shows each with its reason. A user answer to a withdrawn ask still counts. `bw inbox` marks an
  open ask older than `inbox.stale_hours` (schema 3; default 24, 0 turns it off) `maybe stale`.
  `bw inbox close <id>... [--reason TEXT]` closes asks you no longer need, and `bw inbox close --stale
  [--project]` closes every ask marked `maybe stale` (since 2026-12-05). `bw inbox --all` names who closed
  each one: you, the lead, bw when the lead ended, or bw when the worktree was gone. An answer to a closed
  ask still reaches the next lead, without the question, so `bw answer` says to put the context in it. While a lead runs, `bw lead` prints nothing
  into its terminal: a full-screen lead draws over the line, and your typing lands on top of it.
  It keeps its lines and prints them under `bw: while the lead ran:` when the lead exits. A new
  question also sends a desktop notification (`osascript` on macOS, `notify-send` elsewhere when
  it is installed), so you see it while the lead runs. The notification shows the first line of the
  question, and it can show on a locked screen. Answers reach the lead through a file
  bw rewrites (`BW_INBOX`, `inbox-view/<worktree-key>/answers.md`) that holds **only your answers**,
  never ask text, and that the lead can read but not write, so everything in it is your words; a
  lead cannot read another worktree's answers or the inbox record itself. Whatever a lead
  wrote is shown escaped and shortened wherever bw prints it. A `bw lead --use` that changes
  the lead the profile order would have picked is logged as an `override`.
- **Settings checks (`bw status`, `bw start`).** `orca:` warns when Orca's agent permission
  default (or any per-agent override) is a full-access value, when telemetry is on, or when
  it holds managed Claude or Codex accounts; it says so when Orca is installed but not running.
  `cc-switch:` checks the settings `bw setup cc-switch` wrote. bw reads Orca's profile
  database only through a sealed copy in the state dir, which every sandbox denies.
- **Where you watch it: a Terminal tab (Orca is one option).** `bw start` opens `bw lead` in
  a Terminal tab. [Orca](https://github.com/stablyai/orca) is an MIT desktop app that hosts
  agent panes per worktree, with notifications and a per-plan quota view. To use it, set
  `canvas: "orca"`; `bw start` then opens `bw lead` in an Orca terminal
  (`orca terminal create --command "bw lead"`). Without Orca, bw loses the canvas pane, Orca's notifications ("an agent is waiting"), the Codex quota reading, the Claude per-model pool (`fableWeekly`), and the Gemini reading (Orca's `antigravity` entry; agy's own probe still awaits its shape). Everything else works the same in a Terminal tab.
  Never launch a lead through Orca's own agent launch. It bypasses permissions and bw's
  worktree lock. Orca adds hooks to every vendor's config when it first starts. A sandboxed
  process can drive Orca's control channel unless the sandbox denies it, and every `bw`
  sandbox denies it. Read [docs/orca.md](orca.md) before you install Orca.
- **The cockpit and the registry (`bw cockpit`, `bw registry`; since 2026-10-26).** `bw cockpit
  [--port N] [--no-open]` serves one read-only page on `127.0.0.1` until Ctrl-C, with five tabs.
  **Models**: seat rows (panels, confirmed findings, unique catches, standout panels, dispute
  wins, cost where reported) and a **Leads** table (sessions, minutes with lost and unparsed
  sessions left out, cap switches, overrides, ratings, asks; the task-based columns say they
  are pending until `task` events exist), with counts only below 10 verdicts. **Usage**: tokens,
  requests, and cost per tool and model over 30 days. **History**: panels, disputes, findings,
  and session and lead markers. **Now**: per plan the windows, pools, source and age of the
  reading, cap, and cross-check, per worktree the current and pinned lead and open asks, and
  open watches. **Graph**: the registry's edges as a layered diagram coloured by health. A
  number nobody reported shows as "unavailable", never 0, and a tab whose data cannot be read
  says why instead of blanking the page.
  Security in two sentences: the page opens through a one-time link whose token is exchanged
  once for an `HttpOnly`, `SameSite=Strict` cookie, and every request needs that cookie, a
  `127.0.0.1` or `localhost` `Host`, and `GET`. It serves only on a port every lead sandbox
  denies (`cockpit.port`, default 8765), so a contained lead cannot reach it; the denied ports
  are part of the containment key, so **after changing `cockpit.port`, `bw lead` refuses pi
  leads until `bw sandbox verify` passes again** (`bw start` re-verifies by itself). Unknown `cockpit.*`
  keys warn and are ignored, and idle connections close after 10 s. A page on another localhost
  port can set a second cookie with the same name and lock the cockpit out (403, nothing
  disclosed); that denial of service is accepted, and restarting `bw cockpit` gives a fresh
  link. `bw registry [--print]` writes the derived snapshot the Graph draws
  (`registry.json` in the state dir: tools, plans, models, seats, leads, profiles, projects,
  edges, each node with a health). A runtime a lead or seat uses without a `tools` entry still
  gets a tool node, marked `configured: false`. Delete the file and nothing is lost.
  Each seat node carries `origin`: `"bw"` for a configured seat, `"local"` for a seat in config
  `local.seats` (a seat bw does not run). A local seat has `enforcement: "local"`, health `unknown`,
  no plan, no fallback, no edges, and `last_seen`, the newest `run` or `usage` row for it in the last 30
  days (else null). The Graph tab marks a local node with a small "local" text and "(local)" in its title.
- **Usage data: cc-switch (optional).** The Usage tab reads [cc-switch](stack.md)'s
  session-log table from a sealed copy in the state dir; bw never opens or writes the original,
  and an unreadable row is counted in `skipped_rows`, not guessed. Tokens or costs a row does
  not carry show as unavailable. Keep its proxy, failover, and every config, prompt, MCP, and
  skill sync off, and never switch a provider in its UI; `bw setup cc-switch` writes the
  settings that do this before its first launch.
- **Local seats and extra logs (`local`, `claude_pane`; config schema 3, since 2026-11-27).** The
  `local` section names seats and logs that bw reads but does not run. Each `local.seats[]` entry
  needs a `name` (`[a-z0-9-]+`, not a bw seat name, used once) and a `match`: a plain substring of a
  Bash command, one line, at most 200 characters. `model`, `metric` (default: the `name`), `icon` (at
  most 8 characters), `color` (`#rrggbb`), and `runtime` are optional. `local.logs` are extra JSONL
  logs. bw reads them and never writes them. `local.run_max_s` (default 2700) is the number of seconds
  after which a local run with no end row counts as ended. `local.families` maps a word in a model
  string (`[a-z0-9][a-z0-9-]{0,31}`) to a `#rrggbb` color. bw reads `local.logs` and then
  `improve.panel_logs` as one list, with one entry per real path. `bw improve` and `bw pack export` take only
  the `usage` rows of a `local.logs` file; panels and watches come from the metrics log and
  `improve.panel_logs` only, because a wrapper's log may be one that a contained lead can write. A path that is the main log is left
  out. The top-level `claude_pane` (default true) turns the automatic Claude Code pane install off
  when it is false.
- **The `usage` row of a local wrapper (since 2026-11-27).** A wrapper that does not run under `bw run`
  tells the live pane that a background call ended with one row per run, appended to a log in
  `local.logs` (or to the metrics log):
  `{"type": "usage", "seat": "<metric>", "ok": true, "t": <epoch seconds>, "dir": "<absolute path>"}`.
  `seat` is the seat's `metric` (default: its `name`). `t` may be a float; instead of `t` a row may give
  `ts` in exactly `YYYY-MM-DDTHH:MM:SSZ` (UTC). A row with neither has no time and does not count. `dir`
  is the worktree root (`git rev-parse --show-toplevel`) or an absolute path inside it; `bw live`
  compares real paths. A relative or `~` path, a path outside the worktree, and a path inside a nested
  repo or worktree (a folder below the root that holds `.git`) do not count. `ok` true or false gives
  `ok` or `failed`; without it the lane ends as `end unknown`. Leave out `run_id`: a row with one belongs
  to a `bw seat` run, and only its exact worktree root counts.
- **Track a local command (`bw run`, since 2026-11-27).** `bw run --seat NAME [--model M] [--label L]
  [--dir D] -- COMMAND...` runs a local wrapper or tool as a tracked run. It writes a start row
  (`source: "local"`, its own `pid` and `host`), runs the command with stdin, stdout, and stderr
  passed through, and forwards SIGTERM to it. It forwards SIGINT only when `bw run` is not its
  terminal's foreground process group, because a Ctrl-C at the terminal already reaches the
  command. So the command gets one SIGINT, not two. While the command runs, it writes a beat
  row every `local.run_max_s / 2` seconds. At the end it writes an end row: `reason` is null on exit
  0, else `exit <n>` or `signal <n>`. It exits with the command's status, `128 + n` after signal n,
  127 when the command is not found, and 126 when it is not executable. `NAME` must match
  `[a-z0-9-]+`. `--model` defaults to the `model` of the `local.seats[]` entry with that name. `--dir`
  (default: the current directory) is recorded as its worktree root, else its real path. For a
  wrapper that cannot be wrapped, `bw run start --seat NAME ...` prints only the run id (and records
  no `pid`), and `bw run end RUN_ID (--ok | --fail [--reason R])` closes it. `bw run end` refuses a
  run that `bw seat` started. Rows go to the metrics log first. Inside a contained lead, whose
  sandbox does not let it write bw's state, the append fails. Then, when `BW_CHECKPOINT` is set,
  each row goes to a request file in `<checkpoint dir>/runs/` (`<run id>.<phase>.json`, mode 0600).
  The panel service takes these files at each drain (at most 50 at a time), checks each one, and
  appends it with `source: "local"` and `dir` set to the worktree. It refuses a file whose body names
  another run id or phase than its file name, a link, and a file of 4 KiB or more, and says so in one
  notice. It also refuses a second start for a run id, and a beat or end for a `bw seat` run or for a
  run of another worktree. When it cannot read the log in full, it leaves the files for the next drain. `bw run end` also finds a start that is still a request file.
  When both fail, `bw run` prints one `bw run: not tracked (...)` line and still runs the command.
  `start` and `end` exit 0 when tracking fails. `bw run` does not stop on a config error.
- **See what runs now (`bw live --json`, since 2026-11-27).** `bw live --json [--dir D] [--since EPOCH]
  [--limit N]` prints one JSON document for the worktree of `--dir` (default: the current directory). The
  Claude Code pane reads it every 5 s. `open` lists the runs that have a start and no end: `bw seat` runs,
  `bw run` runs, and runs that a contained lead wrote as request files and that the panel service has not
  appended yet. Each has a `state`. `live` means its `pid` is alive on this host, or, with no pid rule, its
  newest start or beat row is at most `local.run_max_s` old. `unknown` means its `pid` on this host is gone.
  `stale` means it is older than `run_max_s`. A long `bw run` shows from its newest beat when its start is
  older than the read window. A panel seat that is done closes its run, and a running panel seat or ask shows
  also when it has no run row. `recent` lists the runs that ended since `--since` (seconds; default 24 h
  ago), newest first, at most `--limit` (default 50, at most 500), with tokens and cost. An end whose start
  is not in the read window still shows, with no start time. A long `bw run` that `open` found by its beats
  moves to `recent` when it ends. `bw run` marks each end row `source: "local"`, so such a run keeps its local
  mark. An end with no seat or no worktree (`bw run end` found no start) is not listed. `usage` lists `usage` rows that name no run, also when their `dir` is a folder inside the worktree (see the `usage` row of a local wrapper above). `local` lists the
  local seats, each extra log (a missing or unreadable one has `ok: false` and an `error`), `families`, and
  `run_max_s`. `panels` lists the worktree's open panels with each seat's status and the asks. `bw live`
  writes nothing. On a config error it prints a document with empty lists, `complete: false`, and an
  `error`, and exits 0.

## Choosing the lead for one start

`bw start <lead>` starts the lead you name instead of the profile's pick, for this start only. It writes
no pin, so the next plain `bw start` rotates again; `bw lead --use <lead>` is the sticky choice. The word
can be a lead's name (`astra`), one dash-separated part of a name when only one lead has it (`neon` for
`agy-neon`), or a runtime when only one lead uses it (`codex`). An unknown or ambiguous word stops the start
before any update and lists your leads. A word that is a lead and also a folder in this directory is
refused: write `./name` for the folder or `--use name` for the lead. `bw start <lead> <path>` and
`bw start --use <lead> [path]` name both. When the named lead cannot start now (its plan is capped or its
pool is full), bw says so before any update or check and starts no other lead; `--dry-run` says it would
refuse. Once it runs, rotation works as for a pinned lead: a cap
during the session hands over to the next lead.

## Sharing the lead evenly

Rotation starts the first lead in a profile's `lead_order` that can run, so the first lead gets
almost every session. To lean equally on several leads, name them in `lead_share` too
(`schema_version` 3, two or more leads, each one also in `lead_order`):

    "lead_order": ["claude", "astra", "agy-gemini", "agy-claude"],
    "lead_share": ["claude", "astra", "agy-gemini"]

At each start, bw puts these leads in turn order: the one bw chose longest ago goes first. The lead line then says `its turn in the profile's lead share`. The other leads keep
their places in `lead_order`, so `agy-claude` above starts only when none of the three can.

- The turns are small files under the state dir's `turns/`, one per lead, over every project on this
  machine. bw writes one when it chooses a lead, before the launch. A lead started by name or by a pin
  has used its turn too, also when that session ran under a profile with no `lead_share`.
- Caps, low quota, full pools, and pins work as before, on the turn order. A capped lead is passed
  over, and it is first in line when its plan has room again.
- A lead that bw chose and that then fails to launch (no binary, no verified containment) has used its
  turn: bw says why it did not start, and the next `bw` starts the next lead. `bw start <lead>` picks
  one by name.
- `bw start` keeps the lead it announced for the `bw lead` it opens in that worktree (for up to 15
  minutes), so a start in another worktree does not change it. Two `bw start` runs at the same moment
  can still choose the same lead.
- When a session of a sharing lead ends, bw does not say which lead is next. When a fallback lead (one
  outside `lead_share`) ran, bw says that a sharing lead is available again, as it does without a share.
- A running session never moves because of a turn. Only a cap moves it.
- An even share counts the times bw chose a lead, not tokens or hours. A failed launch counts.

Without `lead_share`, nothing changes.

## Limiting models and hosts

An open model has a maker (the company that made it) and a host (the company that runs it). OpenRouter
sends one model id to many hosts. `model_limits` (`schema_version` 3) limits both:

    "model_limits": {"hosts": "not-china", "makers": "any", "allow": [], "deny": [], "vendor_cli": false}

| Key | Values | What it does |
|---|---|---|
| `hosts` | `not-china` (default), `us`, `any` | which hosts may run a model on OpenRouter |
| `makers` | `any` (default), `not-china`, `us` | which companies may have made a model |
| `vendor_cli` | `false` (default), `true` | with `true`, a Claude model runs in Claude Code only, a Google model in agy only, and an OpenAI model in Codex only |
| `deny` | id patterns, for example `vendor/*` | refuses these models; it wins over `allow` |
| `allow` | exact ids | skips the maker check for a model bw does not know. It does not skip the host limit |

The default holds with no key in the config, and for schema 1 and 2. For US-made models on US hosts, set
both to `us`. For no limit, set `hosts` to `any`.

`vendor_cli` keeps each vendor's models on the vendor's own login and plan. It refuses a Claude model in agy or pi, and a
GPT model in pi. It refuses a router, because a router can pick any vendor. It also refuses these models as the
guard's judge or for triage, because bw calls those on OpenRouter. pi completes a partial model name, so a pi model
must be a full `openrouter/<maker>/<model>` id with a maker that bw knows (or a full id in `allow`). A judge or triage
model needs a known maker too. The rule goes by maker, so it also refuses the open-weight models of Google and OpenAI
(Gemma, gpt-oss) outside agy and Codex.

A profile can be stricter than the user: `profiles.<name>.model_limits` takes `hosts`, `makers`, `deny`, and `vendor_cli`.
A looser value is a config error, and the `deny` lists add together.

bw reads the countries from `metrics/model_origins.json`: the country of the parent company, not of
the data centre. A host that is not in the table gets no prompt. A maker that is not in the table is refused when
`makers` is set.

What bw does with the limit:

- **Config.** Each enabled seat, lead, judge, and triage model is checked when bw reads the config. A pi model must
  start with `openrouter/`, because the limit holds on OpenRouter only. An arg that picks another model, provider, or
  settings file is refused. With no `model_limits` in your config, a lead gets a warning and not an error.
- **pi seats.** bw writes `models.json` in the seat home with the list of allowed hosts. All projects share the
  seat home, so the list is the strictest one of the user and all profiles.
- **OpenRouter's Claude models on pi.** pi 1.10.0 calls them on another API and sends no host list. With `model_limits`
  in your config, bw refuses such a seat or lead; use the claude-code runtime. Without the key, it is one warning.
- **The judge and triage.** Each request names the allowed hosts of the active profile.
- **pi leads.** A pi lead reads your own `models.json` in `~/.pi/agent`. bw's sandbox grants that dir only, so a
  `PI_CODING_AGENT_DIR` that points to another dir does not hold the limit. bw checks the file
  before each launch and each attack, and does not write it. With `model_limits` in your config, a file that does
  not hold the limit stops the lead. Without the key, it is one warning. The line names a file with the JSON to merge.

`bw seat list` and `bw start` show the active limit in one line.

What is outside the limit:

- An extension that you add to a pi seat or lead with `-e`. It is your own code, and bw does not read it.
- A codex, claude-code, or agy lead uses your own login and settings. bw checks the model id and the args. A
  provider override in the vendor's own settings is yours.
- A model switch that you make inside a lead session.
- Your own wrappers under `local.seats`. bw reads their numbers and does not run them.

## Where a lead works

`bw start` makes the worktree before the lead starts (see "Second tasks and task worktrees"). The lead
protocol tells every lead: in a linked worktree (a bw task worktree, for one; `git rev-parse
--path-format=absolute --git-dir --git-common-dir` prints two different paths), work on its branch. In the
main checkout, create no branch or worktree. There, on a branch other than the default branch, work on that
branch (you chose it at `bw start`); on the default branch, make only a quick, small fix; on a detached
`HEAD`, ask before a commit. For any other change, the lead asks you to run `bw start` and press Enter for a
new task worktree. In a repository with an `origin` remote but no `origin/HEAD`, bw cannot make one: the
lead recommends `git remote set-head origin -a`. With no `origin` remote, bw bases the task worktree on the
main checkout's branch (since 2026-12-05), so the lead recommends `bw start` there too.
Until 2026-11-30 a lead made its own worktree under `.claude/worktrees/`; then bw's lock, panels, and
handoffs named the main checkout, not the folder with the edits. Worktrees made that way stay yours.

## One set of instructions for every lead

Each runtime reads its own user-level instructions file, and none reads another's: Claude Code
`~/.claude/CLAUDE.md`, Codex `~/.codex/AGENTS.md` (`CODEX_HOME`), pi `~/.pi/agent/AGENTS.md`
(`PI_CODING_AGENT_DIR`), agy `~/.gemini/GEMINI.md`. A rule
you keep only in one of them does not reach a lead on another runtime. `bw setup instructions` copies your
source file (default `~/.claude/CLAUDE.md`) into the file of each runtime your leads use, between
`<!-- bw:instructions begin sha256=… -->` and `<!-- bw:instructions end -->`. Text outside that block is
yours (runtime-specific notes) and stays as it is. The first write to a file that is there copies it to
`<state>/backups/instructions/` first.

After that, `bw start` refreshes a block whose source changed, and adds no new block. A block that was
edited by hand is reported and left alone; edit the source instead, or run `--force` (it backs up the file
first). A broken or repeated marker is never written, with `--force` either. `--check` writes nothing and
exits 1 on drift. A runtime whose file has no block is not mentioned at `bw start`. Codex and pi read an `AGENTS.override.md` instead of `AGENTS.md` when it is there; bw names
it. Codex reads only the first 32 KiB of its instructions; bw warns above that. `bw setup instructions`
also names a source over 200 lines, the size Anthropic's Claude Code docs suggest for a `CLAUDE.md`:
every lead reads the whole block in every session, so a procedure belongs in a skill.

Config (schema 3, optional):

    "instructions": {"source": "~/.claude/CLAUDE.md",
                     "targets": {"codex": "~/.codex/AGENTS.md", "agy": false}}

The default list has one target per runtime your leads use. `targets` changes it: a path replaces that
runtime's target (or adds a runtime no lead uses), and `false` turns a runtime off. Paths start with `/` or
`~/`, so they do not depend on where bw runs. Your primary agent need not be Claude Code: set `source` to
its file, and `~/.claude/CLAUDE.md` becomes a target like the others. A source that still holds a block
(it was a target before) is refused; take the block out of it first. bw reads and writes each file's bytes
as they are (CRLF stays CRLF), and when a file changes while bw writes it, bw writes nothing and says so.

## Start leading (first run)

1. **Install `bw` from a checkout no lead works in.** A lead can edit its worktree, so if
   `bw` ran from that same checkout the lead could change the guard and the sandbox profiles
   of the next `bw lead`. Keep a separate clone you only ever update:

       git clone https://github.com/tensorgroup/balancewheel ~/.local/share/balancewheel
       ~/.local/share/balancewheel/bin/bw setup commands

   `bw setup commands` links `bw` and `bw-statusline` into `~/.local/bin`. It refuses a file or a
   link it did not make (another program may own a `bw`), a symlinked `~/.local` or `~/.local/bin`,
   and a command that leaves the clone. `bw setup commands --check` writes nothing and exits 1
   while a link is missing. It records its links in `links.json` with the skill links and removes
   only a recorded link whose command is gone from the clone. Update it with
   `git -C ~/.local/share/balancewheel pull`. A clone you develop balancewheel in stays separate. `bw` needs Python 3.9+; a guarded pi lead also needs
   Node 22.6+.
2. **Link the user skills.** Run `bw setup skills`. It links each directory under the clone's
   `skills/` that holds a `SKILL.md` into `~/.claude/skills` and `~/.agents/skills` (Codex CLI
   and pi read the second). It makes one link per skill and leaves your own skills as they are.
   It refuses a path that is a real directory or a link to something else, a symlinked parent
   (`~/.claude`, `~/.claude/skills`, `~/.agents`, `~/.agents/skills`), and a skill that is a
   symlink or holds an entry that leaves the clone. Each refusal names the path. Move it aside,
   or link by hand. `bw setup skills --check` writes nothing and exits 1 while a link is
   missing or stale. The links it makes are recorded in `links.json` in the state dir. A run
   removes a link only when it is in that record, still points at its recorded target, and the
   skill is gone from the clone. A link you made yourself is never removed. A correct absolute
   link you made by hand is adopted: it prints `ok` and is recorded. A relative or indirect link
   to the right skill prints `ok ... (not recorded: ...)` and stays yours. If the clone has no
   skills, or `skills/` is a symlink, the run does no cleanup. If `links.json` does not parse,
   the run warns and leaves it as it is.
3. **Name your leads** in the config (`schema_version` 3): each lead's `runtime`, `model`,
   `plan`, and an `autonomy` where the default does not suit. List them in each profile's `lead_order` (and in
   `lead_share` the ones that should take turns), map project paths to
   profiles under `projects`, and validate with
   `python3 ~/.local/share/balancewheel/metrics/log.py config`.
4. **Let Claude Code leads report quota** through the status line, in
   `~/.claude/settings.json` (leave out `BW_STATUSLINE_CHAIN` if you had no status line):

       "statusLine": {"type": "command",
         "command": "BW_STATUSLINE_CHAIN=\"<your previous command>\" ~/.local/bin/bw-statusline <plan>"}

5. **Verify what `bw` contains**, once per runtime version: `bw sandbox verify pi`
   for pi leads (`bw lead` refuses them without a pass),
   and `bw guard verify pi` for a guarded pi lead (without it, the lead starts with a note).
   Each run spends a little model quota. Changing `cockpit.port` changes the containment key
   (the attack probes every denied port), so verify again after it.
6. **Lead.** In a project's worktree, `bw status` shows plans, leads and guard lines; `bw
   start` updates and re-verifies, then opens the profile's lead (a Terminal tab or an Orca
   pane), or `bw lead` starts it in the terminal you are in. Quit the
   lead to end the session; `bw guard review` later shows what a guarded lead's guard
   logged.
7. **Seats.** You do not need `bw seat` in normal use: the panel runs the seats. `bw start`
   checks changed seats in the background after the lead opens. It prints `seats: checking in the
   background. Log: <path>`. `bw seat verify` does the same check by hand, and
   `bw seat list` shows the state of each seat. Some models decline the attack prompt. When a model
   declines twice on the same key, bw accepts its own probes: it ran each one in the seat's sandbox,
   and each one was denied. `bw seat list` then shows
   `verified=yes (bw's probes only; the model declined)`. The model's own tools were not tested, so
   this pass is weaker evidence than a full one. Codex and Claude Code seats can get it. For a pi or agy
   seat, a decline stays inconclusive. Each seat has its own login step:
   - **Claude seat.** The keychain login does not carry over to the seat's private home. Run
     `claude setup-token` once. Export `CLAUDE_CODE_OAUTH_TOKEN` in the shell that runs `bw`.
     Without it, the Claude seat is absent with a "no login" reason. Keep the token in the OS
     keychain, or in a file with mode 600 that your shell profile reads. Do not write the token
     into the shell profile itself, because many programs read that file. The Terminal tab that
     `bw start` opens does not get variables you exported only by hand.
   - **Codex seat.** It uses the real `~/.codex/auth.json`. The sandbox grants read and write
     on that one file only.
   - **agy seat.** It keeps the real home, because its login does not carry over. Only its own
     `~/.gemini/antigravity-cli/` folder is writable. Its memory dirs (`knowledge`, `brain`,
     `implicit`, `annotations`) are read-only. Residual risk: the seat can edit agy
     conversation files. When the lead is agy, the panel leaves the agy seat out.
   - **pi seat.** It needs `OPENROUTER_API_KEY` in the environment. OpenRouter is the only
     backend for now.

   A seat refuses a repo whose project files load code, unless the seat's own "ignore project
   config" flags cover those files. The seat attack proves each flag with a positive control.
