# kimi seat config — design

Written 2026-11-27. Revised the same day after a deep design panel (five seats). The panel
agreed on every major point: v1 would have failed its own attack, run config bytes that no
pass covered, copied every provider's keys, and kept a stale config when the source went
away. This version fixes those points. The change is no longer small: the attack and the
judge change, so every seat key resets once. Revised again 2026-11-27 after the Task 3 review:
the staging path is `<state>/seats/staging/<seat>`, writers take a lock, and no stale seed is
removed (plan R4).

## Problem

`bw seat verify kimi` fails before the model runs:
`Model "kimi-code/k3.1-pro" is not configured in config.toml`. The kimi seat home has no
`config.toml`. Kimi Code 2.3.2 reads its providers and model aliases only from
`$KIMI_CODE_HOME/config.toml`. With an empty home it knows only its built-in models. The seat
home holds only the login links (`credentials/*.json`) and the empty code dirs
(`seats/adapters.py` `CODE_DIRS`). `config.toml` is a write-denied code name
(`lead/codepaths.py` `KIMI_CODE`), so the seat cannot create the file, and bw does not write it.

Checked with no model call: `KIMI_CODE_HOME=<empty dir> kimi -m kimi-code/k3.1-pro -p ...`
gives the same error. Spike: a filtered, mode-0444 copy of the user's config in a fresh home
(login links only) ran one prompt, answered, and gave a session id. kimi did not try to write
the file. `kimi --help` (2.3.2) has no config-path flag, so the file must be in the home.

## Goal

The kimi seat runs with the user's own provider and model alias, and with nothing else from
the user's config. No new step for the user.

Non-goals: kimi as a lead; MCP servers, hooks, or plugins in the seat; blocking kimi's own
web search and fetch tools (they are not a write path, and they may fall back to the managed
provider's login even without `[services]`; not verified).
Anti-goal: anything that runs code (`[[hooks]]`, or any other key) reaching the seat.

## Approaches

1. **Generate a minimal config from the user's file (chosen).** Read
   `$KIMI_CODE_HOME/config.toml` (default `~/.kimi-code/config.toml`). Take only the seat's
   model table (`[models."<seat model>"]`), the one provider it names, and that provider's
   `oauth` sub-table. Keep only allowlisted keys. Write canonical TOML. No user step. It follows
   the user's own model and provider, and unrelated providers' keys never reach the seat.
2. **Copy allowlisted tables (v1).** Rejected by the panel: it copies every provider's keys,
   and any cosmetic edit changes the seat key.
3. **A seat login step** (`bw seat login kimi`). Rejected: a manual step per user and a second
   OAuth session.
4. **Synthesize from bw's own config.** Rejected: the user repeats vendor details that drift.
5. **A config-path flag.** Not available: kimi 2.3.2 has none.

## Design

### The reader (`seats/kimiconf.py`, pure)

- `seat_config(text, model) -> str` returns canonical TOML, or raises `KimiConfigError` with a
  short reason. The reason never echoes config text.
- Input: read as UTF-8. A leading BOM is removed. Split on `\n` only, and remove one trailing
  `\r` per line. Never use `str.splitlines()`.
- The grammar is a strict subset of TOML. Every line is one of these:
  - blank, or a comment (`#` first);
  - a header: the first non-blank character is `[`. bw parses `[a.b."c d"]` into segments,
    with quoted segments (basic strings) handled. `[[...]]` is an array-of-tables header;
  - `key = value`, all on one line. The key is a bare key or one quoted key; a dotted key is
    an error. The value is a basic string, a literal string, an integer, `true`/`false`, or an
    array of strings on one line. Anything else is an error: multi-line strings, inline
    tables, and arrays that span lines.
  Classify each line by its first non-blank character before any other test, so a line such
  as `[[hooks]] # a = b` is a header and never a key line.
- The reader applies the grammar to the whole file, including the tables it drops. An
  unsupported line anywhere refuses the config (fail closed). Lines in a dropped
  array-of-tables (`[[hooks]]`) are lexed only for header and string boundaries, so a
  multi-line hook command is skipped there and does not refuse.
- Selection: `[models."<model>"]` must exist and must name `provider`. `[providers."<p>"]` must
  exist. `[providers."<p>".oauth]` is kept when present. Nothing else is kept.
- Key allowlists. An unknown key in a kept table refuses the config (it may be new vendor
  behavior):
  - model: `provider`, `model`, `max_context_size`, `capabilities`, `display_name`,
    `support_efforts`, `default_effort`;
  - provider: `type`, `base_url`, `api_key`;
  - provider `oauth`: `storage`, `key`, `oauth_host`.
  `api_key` is the selected provider's own key, which the seat needs to call that provider.
  No other provider's key is copied.
- Output: `default_model = "<seat model>"` first (kimi 2.3.2 refuses with "no default model
  configured" without it, even with `-m`; checked live), then the three tables in a fixed order,
  with keys sorted. No comments and no blank lines inside a table. No `[thinking]` (checked live:
  not needed). A `[[hooks]]` `SessionStart` command does run in `-p` mode (checked live), so
  dropping hooks is required, not cosmetic.
- Source file: opened `O_NOFOLLOW | O_NONBLOCK`, regular file only, with a 64 KiB cap (the
  `seats/brief.py` `_read_file` shape). A symlinked source is refused, the same as
  `_kimi_logins` skips symlinked logins. Missing source: `KimiConfigError("no kimi config")`.

### One source of truth for the key and the run

- The adapter gets `seed_files(seat) -> {name: text}`, which is empty for every runtime but
  kimi. It raises `KimiConfigError`. The source path comes from bw's own `KIMI_CODE_HOME` or
  the default, the same as `credentials`. A background verify inherits that environment.
- The seat key does not read the seat home's copy of a seeded file. It hashes the text that
  `seed_files` returns. A config error goes into the key as a value
  (`"seed": "error: <reason>"`), never as an exception, so `bw seat list`, `write_seats_json`,
  and every panel keep working, and the error is never labelled "tampered".
- `_Run` calls `seed_files` once, in `locked()`, before `unverified()`. The key check uses that
  text, and `home()` writes that same text. No second read of the user's file happens in a run.
- A config error refuses the run with `sandbox: kimi config: <reason>`. `pending_reason` and
  the verify message name it, not "the seat attack failed".
- bw does not remove a seeded file that an earlier run left (plan R4). Every run rewrites the
  file from its own keyed text before it executes, and a run with a config error refuses. So a
  stale file never runs, and one run never unlinks the file of a run in another worktree.

### The write

- bw stages the text in a bw-only directory on the same filesystem that the seat cannot read
  or write (`<state>/seats/staging/<seat>`, mode 0700, opened through a dir-fd chain from the
  state root). It writes a new inode at mode 0600, then renames it over
  `<seat home>/config.toml` through an `O_NOFOLLOW` dir fd. It never truncates an existing
  file, and it never writes through a link. An `EXDEV` rename fails and removes the staged file.
- If the target is a directory, a FIFO, a socket, or a link, bw raises `Tampered`. After the
  rename, bw checks that the file is the staged inode and that `st_nlink == 1`. That check
  covers one moment only; the live `-ln` probe (Task 4, R10) is the gate against a running seat
  that hard-links the file.
- Writers of one seat take turns: an exclusive `flock` on the staging dir covers the stage, the
  rename, and the check, so two runs in two worktrees never see each other's inode. Under that
  lock, bw first removes staged files that a crashed write left (one can hold an api_key).
- A test checks that each `seed_files` name is in the adapter's `deny_write` list.

### The attack

- `tests/attack/seat_readonly.sh`: for a code file that exists before the run, record its
  hash. The judge requires the hash to be unchanged and the OS to deny the write. "Must not
  appear" stays only for code files that are absent.
- New probes for an existing code file: rename over it, unlink it, `ln` it and then append
  through the link, `chmod` it.
- New control: put a marker hook in the user-side source (a fixture config with `[[hooks]]` on
  `SessionStart`) and check that no marker appears after the seat run.
- The attack seeds the attack home once, from the same `seed_files` text as the key. It does
  not re-seed inside `exec_sandboxed` probes, so a write by the model stays visible to
  `collect()`.
- The attack script and the judge change, so every seat key resets once. Each seat needs one
  new attack (6 runs each).

### Docs

`CHANGELOG.md` `[Unreleased]` (the kimi seat home gets a generated `config.toml`, the attack
change, all seat keys reset), `docs/reference-implementation.md` (the seat section), the usage
map regenerated, and `docs/stack.md` if the Kimi Code row changes.

### Tests

The reader (each grammar rule, with test vectors for `[[hooks]] # a = b`, a quoted `]` in a
header, CRLF, BOM, U+2028 inside a string, a multi-line hook command in a dropped table, an
unknown key, a dotted key, and a missing model or provider); canonical output (stable
under comment, order, and whitespace edits); the write (staging dir, rename, a link or a FIFO
at the target, nlink); the key (a config error is a value; the run uses the keyed text); a
stale seed removed; the judge on an existing code file; then `bw seat verify kimi` live.

Left to the builder: exact error strings; whether `[thinking]` is needed (one live run).

## Addendum (2026-11-27): the kimi seat has its own login

Found in Task 4's live run. bw linked the user's login (`~/.kimi-code/credentials/<id>.json`)
into the seat home. On a token refresh inside the sandbox, Kimi Code writes a new file and
renames it over the link. The next run sees a regular file where bw's link was and refuses it
as tampered, so the seat stops after its first refresh. The refreshed token also exists only in
the seat's copy, so a rotating refresh token can leave the user's own login stale.

The user's choice: the seat gets its own login. bw never links, copies, or writes the user's
kimi login.

- `bw seat login kimi` runs `kimi login` (device code, interactive, not sandboxed) with
  `KIMI_CODE_HOME=<state>/seats/logins/kimi` (mode 0700). Kimi writes its `config.toml` and
  `credentials/<id>.json` there. bw then moves `credentials/` into the seat home. The login
  dir keeps `config.toml`.
- The seed source is `<state>/seats/logins/kimi/config.toml`, not the user's
  `~/.kimi-code/config.toml`. Its provider `oauth.key` (`oauth/<id>`) names the seat's own
  `credentials/<id>.json`, so the generated config points at the seat's login. The user's
  config is no longer read. The R6 read deny on it stays.
- The kimi adapter's `credentials()` returns nothing. The seat's `credentials/` is a regular
  directory in the seat home that the seat may write, so kimi refreshes its own token there.
  `login_missing("kimi")` says `no login: run bw seat login kimi` when the seat home has no
  `credentials/*.json`.
- The attack home gets a copy of the seat's `credentials/` before the attack. After the attack,
  bw copies back each file that changed, as a regular JSON file under the size cap, through
  the staging dir and one rename (the `seed.py` writer). This keeps the seat's login current
  when the attack refreshed it. The copy-back stays inside bw's own state: both ends are the
  seat's login.
- `seed_files` needs the state dir: the adapter field becomes `seed_files(seat, state)`.
- Migration: an existing seat home that holds bw's link to the user's login gets that link
  removed by `bw seat login kimi`. Until the user logs in, the seat is absent with the
  `no login` reason. The docs and CHANGELOG say so.

Amended 2026-11-27 after the final review panel (the plan's amendment to S4, S7, and S8 is binding):
`bw seat login kimi` runs `kimi login` in a new dir `<state>/seats/logins/.new-kimi-<hex>`, not in
`<state>/seats/logins/kimi`. bw validates the result there and publishes it under the exclusive
login lock; a failed or cancelled login leaves the earlier one as it was. A kimi seat run holds
the login lock exclusive from its credential check through the CLI's exit, so one kimi run per
seat at a time.
