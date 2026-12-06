---
name: bw-privacy-check
description: Run the privacy check on the files a branch changes and fix each hit. Use when you are about to commit, when a change adds text or fixtures, or when the privacy check fails.
---

# Check privacy

This repo is public. The check keeps private text out of it. It stores private terms only as digests.

## 0. Install the hook once

Run `python3 tests/hooks/install.py` from a checkout you have reviewed. It installs a pre-commit hook and a copy of the checker into the git dir. The hook checks the index, so a commit with a hit stops. It prints `ok` when the copy is current. Run it again after `tests/privacy_check.py` or `tests/hooks/pre-commit` changes; the hook warns when they differ.

## 1. Scan the branch

Run `python3 tests/privacy_check.py --files <paths>`. Take the changed paths from `git diff --name-only main`. Take the new files from `git ls-files --others --exclude-standard`. Both commands cover edits that are not committed yet.

An exit of 2 with a `privacy_check: <file>:<line>:` message means a bad line in the terms file or the allow file. Fix that line. Then run the scan again.

## 2. Fix each hit

A hit has the form `<path>:<line>: <rule> (line hash <hash>)`. Fix the hit by its rule.

- `home-path` or `temp-path`: use `~/...` or a placeholder such as `<name>`.
- `email`: use an address at `example.com`.
- `log-shape`: remove the line. You may replace it with synthetic data that you generate yourself. Never derive it from a real record. Never move flagged data into tests/fixtures/.
- `private-term`: remove the term. Never write a private term in plain text. To add a term to the list, use `python3 tests/privacy_check.py --hash <term>` and add the digest.
- `unused allow entry`: delete that entry from the allow file.

## 3. Allow a false positive

Use an allow entry only when the line is safe and cannot change. An allow entry needs the human's yes. Show the human the line and the reason. Wait for the human's yes. Then add one line to `tests/privacy_allow.txt` as `<path>  <rule>  <line hash>  # reason`.

## 4. Finish

Run `python3 tests/privacy_check.py` on the whole tree. It must print no hit. On a hit, show the output to the human. Then stop.
