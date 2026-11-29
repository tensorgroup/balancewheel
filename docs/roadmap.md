# Roadmap — from private tooling to shareable project

## Standing goal

Working with balancewheel gets easier, faster, and better the more it is used, for everyone working
together. Every change should either reduce what the user has to do or make the next improvement
easier to see. `bw improve` is the loop: what happened, the pattern, the change it points to.
Letting bw apply a low-risk suggestion by itself waits on evidence that its suggestions are right.

## Now (dogfooding)

The reference implementation runs as private tooling (shell wrappers, Claude Code
commands, launchd sync, local dashboard). Goals of this phase:

- Accumulate real panel records on actual work (target: ≥10 logged disputes, ≥20
  panels) so the scoreboard means something.
- Let the seat-policy design settle (the substance bar and role scoping changed on
  day two — extraction before stability means maintaining an API for unfinished
  decisions).
- Watch vendor-CLI churn (Codex profile format, the OpenCode→pi runtime swap, a
  subscription route that exists only from a given pi version) to learn where the
  abstraction seams actually are.

Codex seat: a reviewed repo's `.agents/skills` can load into a Codex seat (2026-11-27).
Codex reads `.agents/skills` in a repo. `CODEX_PROJECT_CODE` in `seats/adapters.py` does not list
that path, so a repo that has it is not refused. The fix adds `.agents/skills` to
`CODEX_PROJECT_CODE`, or covers it with an ignore flag. Either way the fix changes every Codex seat
key. It needs a fresh `bw seat verify` and an attack proof on a fresh session and on a resumed
session. Maintainer skills in this repo stay in `.claude/skills/` until this is done.

User-level skills reach blind seats too (2026-11-28). Codex and pi seats run with the real HOME.
`bw setup skills` fills `~/.agents/skills` with the user skills, so those skills can load into a
blind Codex seat. A pi seat passes `--no-skills`. The attack proof must still show that a pi seat
loads neither `~/.agents/skills` nor a repo's `.agents/skills`, because `PI_PROJECT_CODE` in
`seats/adapters.py` does not list `.agents/skills` either. The fix for both runtimes changes their
seat keys, so it needs the same fresh verification as the Codex fix above.

Signed tags (deferred, 2026-11-27). Balancewheel publishes no binaries, and users install by
`git clone`. When the repo tags releases, sign each tag with an SSH key. The `bw-setup` skill then
runs `git verify-tag` before it links `bw`. The source is "What does not apply, and why" in the
[skill-first setup spec](superpowers/specs/2026-11-27-skill-first-setup-design.md#what-does-not-apply-and-why).

## Extraction criteria (all must hold before code lands here)

1. Design unchanged for ~a month of real use.
2. The primary stealth model has graduated or been replaced — no interface may
   reference a preview model id. *(Met 2026-09-02: the stealth seat model was retired
   by the provider and re-pinned to its graduated catalog id in one line per component.
   See reference-implementation.md.)*
3. Clean-room rewrite: no personal paths, secrets layout, private sources, or
   employer/project references. Migration of existing files is forbidden (privacy
   firewall).
4. A second user (not the author) has run the setup from the README and the skills alone.

## Planned shape

As of 2026-11-27 every directory below has landed (see the amendments). The list stays as the
record of what each one owns.

- `seats/` — a Python runner behind `bw seat`: headless argv per runtime, the brief,
  per-directory sessions, caps and stand-ins, the OS sandbox for every seat, usage records,
  and attack-based verification.
- `panel/` — templates **plus** the mechanics code behind `bw panel`. The templates cover the
  moderator rules, the substance bar, and the logging schema. The moderator stays whatever
  primary agent the user already runs.
- `metrics/` — JSONL schema, validator, dashboard generator.
- `setup/` — *(landed 2026-09-16, ahead of the gate: it is install hygiene, not the
  seat implementation)* the list of home-directory paths a setup touches, and the
  backup/restore scripts around it.
- `packs/` — the export of the catalog entries marked `"owner": "bw"` in esc's `model-seats` pack (the governance
  hand-off: balancewheel generates and justifies policy; esc distributes it). The first
  pack, `model-seats`, shipped in esc's `examples/packs/` on 2026-09-16, written by hand
  from this repo's seat policy: duties per seat, the substance bar, wall-clock
  caps, mandatory logging, and a re-promotion criterion for any seat demoted on evidence, with the models behind
  the seats a dated catalog roster (the 2026-08-25 draft that named stealth ids was
  superseded). `packs/` is the export of the bw-owned catalog entries (`bw pack export`, landed 2026-11-22); the
  changelog bullet is printed for the user to paste, because esc owns its changelog. A pack that also carries the
  panel protocol as a skill makes the user-level copy redundant in governed repos; esc
  already reports that overlap as an informational duplicate.
- Knowledge layer stays out of scope for v1 — it's separable, and the panel is the
  novel part.

## Amendment (2026-10-24): `lead/` and `bin/bw` land before criterion 4

Leads and rotation (build-order step 2 of the 2026-10-24 design) are built here, clean-room,
before a second user has run the setup. Reason: they are what a second user needs most, and
the author's own setup becoming `bw`'s first consumer is the dogfood. The privacy firewall is
unchanged.

## Amendment (2026-11-22): `seats/`, `panel/`, and `packs/` land before criterion 4

The seat runner, the panel mechanics and templates, and the pack export are built here, clean-room,
before a second user has run the setup. Reason: they make the setup usable without the author's
private wrappers, so a second user can only run it once they exist. The author's own setup becomes
their first consumer, as it did for `lead/` and `bin/bw`. The privacy firewall is unchanged: no
wrapper, instruction file, or log record is copied from the private implementation, and every fixture
is synthetic. Criterion 4 still gates the first tagged release that calls the extraction complete.

The "Planned shape" bullets above changed in the same commit. `seats/` is a Python runner behind
`bw seat`, not a wrapper generator. `panel/` is templates plus the mechanics code. `packs/` is the
export of the bw-owned catalog entries.

## Non-goals

- Not a router/proxy: no request interception, no prompt translation.
- Not a harness replacement: the user works in a vendor's own agent; `bw lead` picks which
  one and never sits between the user and it. Driver mode
  (running a peer vendor's CLI, or the primary vendor's cheaper tier, as the working
  agent when the moderator's budget is exhausted) is failover, not promotion — see
  "Seat mode and driver mode" in `architecture.md`.
- Not a hosted service: everything local, everything inspectable.
