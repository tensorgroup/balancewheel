# Model limits, and a judge with mandatory reasoning

Status: design, 2026-12-22, revised after a panel review (3 seats) and live tests.

## Why

An open model has two places: the company that made it, and the company that runs it. OpenRouter routes one model id to many hosts, so a model id says nothing about where a prompt goes. bw has no way to limit either one today.

## Goals

1. By default, no prompt that a bw seat, judge, or triage call sends through OpenRouter goes to a host run by a company based in China, or to a host bw does not know.
2. One setting makes the limit stricter: not made in China, or US-made on US hosts.
3. A project can be stricter than the user's default.
4. A limit fails closed, with one line that names the key and the fix.

Non-goals: a proxy; a promise about a data centre's location (bw knows a company's home country only); control of a model switch that the user makes inside a lead session.

## Config (schema 3)

```json
"model_limits": {"hosts": "not-china", "makers": "any", "allow": [], "deny": []}
```

- `hosts`: `not-china` (the default, also when the key is absent), `us`, or `any`.
- `makers`: `any` (the default), `not-china`, or `us`.
- `deny`: model id patterns (`*` only). `allow`: exact ids that skip the maker check, for a model the table does not know. `deny` wins. `allow` never skips the host limit.
- `profiles.<name>.model_limits` takes `hosts`, `makers`, and `deny` only. A looser `hosts` or `makers` is a config error. `deny` lists add together.
- Schema 1 and 2 files get the default. A user who wants no limit sets schema 3 and `"hosts": "any"`.

## The table

`metrics/model_origins.json`, data only: `checked` (a date), `hosts` (`cn`, `us`, `other`: lists of OpenRouter provider slugs), `makers` (the same three lists of OpenRouter id prefixes), and `notes` for each disputed row, with its source.

OpenRouter's provider list names a headquarters, and several China-based groups are listed under Singapore. The table records the parent company's country. An unknown host is excluded under both limits. An unknown maker is refused under both maker limits, and the line says to use `allow`.

## One module: `metrics/limits.py`

- `canonical(runtime, model)`: lower case, no `:variant`, no pi `openrouter/` provider prefix. It uses `_bare_model`.
- `maker(runtime, model)`: the id prefix; for codex, `openai`; for claude-code, `anthropic`; for agy, `anthropic` for a `claude-` id and `google` otherwise.
- `refusal(limits, runtime, model)`: one line, or None. A router id (`openrouter/*` or `@preset/*` after canonical form) is refused under a `makers` limit or any `deny`.
- `routing(limits)`: None for `any`, else `{"only": [sorted slugs]}`. Never an `ignore` list: a host that OpenRouter adds later must not pass.
- `merge(user, profile)` and `strictest(config)`.

## Enforcement

**Config load.** Each enabled seat, lead, judge, and triage model is checked against the user's limits. Each seat and lead that a profile can reach (checkpoints, `required`, fallbacks, reserved seats, `lead_order`) is checked against that profile's limits.

**Args.** While any limit is active, an arg that sets a model, provider, or settings file is refused in every seat and lead, as `--flag v`, `--flag=v`, and `-mv`. pi: `--model -m --models --provider`. codex: `--model -m --profile -p --oss --local-provider`, and `-c`/`--config` with a key that starts with `model` or `profile`. claude-code: `--model --fallback-model --settings`. agy: `--model -m --gemini_dir`.

**pi seats.** Under a hosts limit the model must start with `openrouter/`. bw writes `models.json` in the seat home, with provider-level `compat.openRouterRouting`, inside `verify.seat_home`, before the seat key reads it, and only when the bytes differ. A file that bw did not write is moved to `models.json.user` once, with a line that says so. The limit is the strictest `hosts` of the user and of all profiles: any seat can run in any project, and the key must not change between projects. `run.target()` also checks the seat's model against the resolved project's limits, for a seat run by hand.

**Judge and triage.** They use the active profile's limits. The routing merges into `{"zdr": true}`. The resolved judge config is built in one place and carried whole through `runner`, `JudgeRunner`, `evaluate`, and `broker`, which today keep only `model` and `key_env`. A 404 under a limit gets the reason `no host allowed by model_limits`.

**pi leads.** One function resolves pi's agent dir (`PI_CODING_AGENT_DIR`, else `~/.pi/agent`) and checks `models.json` before each launch and each attack: the provider routing is at least as strict; no per-model `compat` or `modelOverrides` routing is weaker; `openrouter` has no `baseUrl` override. With `model_limits` set in the config, a failed check stops the start and prints the JSON to paste. With the default only, bw prints one warning and goes on, so an update does not stop a working lead.

**codex, claude-code, and agy leads** use the user's own login and settings. bw checks the model id and the args. The docs say that a provider override in the user's own settings is outside the limit.

## Tested live (2026-12-22)

- pi 1.10.0: a provider-level `only` with no matching host gives a 404, for built-in and custom ids.
- pi 1.10.0: a per-model `modelOverrides` routing replaces the provider-level one. So the lead check reads both.
- `/api/alpha/decisions` (triage) enforces `only` the same way.

## The judge

`guard.reasoning`: `off` (default) or `minimal`. Some models refuse a request with reasoning off. `minimal` sends `{"effort": "minimal"}` and raises `max_tokens` to 600. It is in the eval key. It is in the evidence key only when it is `minimal`, so evidence stays for everyone else. The eval pass resets for everyone once, because `guard_version` hashes every guard file.

Latency, 12 calls each: Muse Ember 1.1 with `minimal` 0.51 to 1.09 s, inside the judge's budget; one reasoning-off model had 4 of 12 calls over it.

## Upgrade

Shared seat code changes, so every seat pass resets once. `lead/runtimes.py` stays unchanged if possible. A later change of limits resets pi seat passes only. The CHANGELOG says all this, and that a default-only pi lead is warned, not stopped.

## Example config

`flash` becomes `ember`, on `openrouter/meta/muse-ember-1.1`. `model_limits` shows its defaults. The usage map, README, and docs follow.

## Tests

Table shape and the disputed rows; each function in `limits.py`; each refusal line; args in each form and runtime; a profile that is looser; reach through fallbacks and reserved seats; `models.json` bytes, the backup, and one stable key over two runs; the pi lead check with no file, a weak file, a weak override, a `baseUrl`, and a good file, each with the key set and unset; the judge body and the call sites; the evidence key for `off`. Live: a seat with `us`, and a seat with an impossible host.
