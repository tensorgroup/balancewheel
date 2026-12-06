---
paths:
  - "bin/**"
  - "lead/**"
  - "metrics/**"
  - "cockpit/**"
  - "seats/**"
  - "panel/**"
  - "packs/**"
  - "balancewheel.example.json"
  - "setup/paths.txt"
  - "docs/usage-map/**"
---
# Usage map

Regenerate the usage map in the same commit as any change to a `bw` command, a module (`lead/`,
`lead/guard/`, `metrics/`, `cockpit/`, `seats/`, `panel/`, `packs/`), a runtime adapter,
`balancewheel.example.json`, the config keys, or `setup/paths.txt`. Run
`python3 docs/usage-map/generate.py` and commit `docs/usage-map/data.generated.js`.

Update `docs/usage-map/infra.js` by hand in the same commit when a journey or a planned item changes
or ships. The generator does not write that file.

The map is public (GitHub Pages), so a stale map tells a new user something false.
The `bw-regen-docs` skill runs these steps.
