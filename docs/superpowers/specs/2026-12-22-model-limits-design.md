# Model limits, a judge with mandatory reasoning, and honest pi errors

Status: design, 2026-12-22.

## Why

An open model has two places: the company that made it, and the company that runs it. A user may limit either one. OpenRouter routes one model id to many hosts, so a model id alone says nothing about where the prompt goes. Today bw has no way to limit this. A user can only edit each seat.

## Goals

1. By default, no prompt that bw sends through OpenRouter goes to a host run by a company based in China.
2. One setting makes the limit stricter: models made in China, or only US-made models on US hosts.
3. A project can be stricter than the user's default.
4. A limit fails closed, with one line that names the key and the fix.

Non-goals: a proxy or a request filter; a promise about a data centre's location (a company's home country is what we can know); limits on vendors a user signs in to directly, beyond the maker check.

## Config (schema 3)

```json
"model_limits": {"hosts": "not-china", "makers": "any", "allow": [], "deny": []}
```

- `hosts`: `not-china` (the default, also when the key is absent), `us`, or `any`.
- `makers`: `any` (default), `not-china`, or `us`.
- `deny`: model id patterns (`*` only) that are refused in every case. `allow`: exact model ids that skip the maker check, for a model the table does not know. `deny` wins. `allow` never skips the host limit.
- `profiles.<name>.model_limits`: the same keys. It can only make a limit stricter. A looser value is a config error.

## The table

`metrics/model_origins.json`: `checked` (a date), `hosts` (OpenRouter provider slug to country), and `makers` (OpenRouter id prefix to country). Data, not code: a refresh is a data edit, and `tools`-free Python reads it.

OpenRouter's provider list names a headquarters. For several China-based groups that field is `SG`: `alibaba`, `z-ai`, `moonshotai`, `minimax`, `tencent`, `siliconflow`, `seed`, `antdigital`. The table records the parent company's country, so those are `CN`. Each such row has a short `note`. `seats`, `leads`, and judges on codex, claude-code, and agy have the vendor's own host.

An unknown maker fails a `makers` limit. The message says to add the id to `allow` or refresh the table.

## Enforcement

| Path | Hosts | Makers and `deny` |
|---|---|---|
| pi seat | bw writes `models.json` in the seat's own home before each run, with provider-level `compat.openRouterRouting` | config load |
| guard judge, triage | the same routing object in the request's `provider` | config load |
| pi lead | bw reads the user's `~/.pi/agent/models.json` at start, and refuses with the exact JSON to paste when the routing is weaker than the limit | config load |
| codex, claude-code, agy | not routed | config load |

- `not-china` becomes `{"ignore": [every CN slug]}`. `us` becomes `{"only": [every US slug]}`. OpenRouter enforces both. Tested on pi 1.10.0: a provider-level `only` with no matching host gives a 404, for a built-in and for a custom model id, and no host sees the prompt.
- Router ids that pick a model themselves (`openrouter/auto` and the other `openrouter/*` ids) are refused under any `makers` limit and with any `deny`. Under a hosts limit alone they are allowed, because the host list still holds.
- **One routing per seat.** The seat's routing is the strictest limit among the user default and each profile that uses the seat, so the seat key does not change from project to project. The judge and triage use the strictest limit of all profiles, for the same reason.
- `models.json` in the seat home is already in the seat key. A change to a limit or the table therefore resets the pi seat passes only.
- `bw seat list` and `bw start` print one line for the active limit.

## The judge

Some models refuse `reasoning: {"enabled": false}` with a 400 ("Reasoning is mandatory"). New key `guard.reasoning`: `off` (default) or `minimal`. `minimal` sends `{"effort": "minimal"}` and raises `max_tokens` from 200 to 600, because reasoning tokens count. The value is in the eval key and the evidence key only when it is not `off`, so existing marks stay for everyone else.

## pi errors

- `finish(True, …)` is reached when pi exits 0. pi exits 0 after an API error, so the row says `ok: true` with 0 tokens. The adapter's errors must decide first: an assistant message with `stopReason: "error"` as the last message, or an empty answer, is a failed run.
- `bw seat verify` reports such a run as `seat-refused`. It must say `run-failed: <the API error>`.

## Example config

`flash` moves to a model that is legal under the default and under `us`. The example shows `model_limits` with its defaults.

## Tests

Table shape (each slug and prefix has a country and the CN rows from the list above are CN); strictness order and the profile rule; each refusal line; the routing object for each value; the seat's `models.json` content and that a run rewrites a changed one; the pi lead check with no file, a weaker file, and a good file; judge body for both reasoning values; the eval key stays the same for `off`; a pi transcript with an API error and exit 0. Live: one seat run with `us`, one with an impossible host.
