---
name: bw-test
description: Run the balancewheel tests, replay a CI fuzz failure, and add a regression test for it. Use when you change code in this repo, when CI fails, or when a fuzz test prints a seed.
---

# Run the tests

The suite uses only the Python standard library. Run every command from the repo root.

## 1. Run the suite

Run `python3 -m unittest discover -s tests -v`. To replay CI, run `BW_FUZZ_SEED=20261127 python3 -m unittest discover -s tests`. CI pins that seed on pull requests.

## 2. Run longer

Run `BW_FUZZ_ITERATIONS=5000 python3 -m unittest tests.test_fuzz_store -v`. Use the same form for each `tests/test_fuzz_*.py` file. The default is 300 iterations.

## 3. Replay a failure

A fuzz failure prints `seed=<n>`. Replay it with `BW_FUZZ_SEED=<seed> python3 -m unittest tests.test_fuzz_store -v`. Use the test module that failed.

Make the failing input small. Add a fixed regression test with the input as a literal. Put it in the `tests/test_*.py` file of the module under test. Fix the code. Run the whole suite from step 1 again.

## 4. Attack scripts

The attack scripts spend model quota. Run them only with the human's yes. Ask once for all three: `tests/attack/seat_readonly.sh`, `tests/attack/guard_attack.sh`, `tests/attack/lead_containment.sh`. Show the human each script's output. Never run them in CI.
