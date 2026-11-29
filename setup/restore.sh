#!/usr/bin/env bash
# setup/restore.sh — put the files from a setup/backup.sh backup back in place.
#
# Usage:
#   setup/restore.sh                restore the most recent backup
#   setup/restore.sh TIMESTAMP      restore that backup (see --list)
#   setup/restore.sh --list         show available backups and what each holds
#   setup/restore.sh --dry-run [T]  print what would be restored, change nothing
#
# A restore is itself reversible: before touching anything it takes a fresh backup of the
# current state with setup/backup.sh and prints where it went. When that safety backup fails,
# it prints why and exits 1 with nothing restored; a dry run tries the same step and reports
# the same failure. Only paths the manifest marks "present" are restored; a path that did not
# exist when the backup was taken is left as it is now and reported, so you can delete it by
# hand for a full rollback.
# Restoring a directory replaces the current directory wholesale.
# If the backup holds clone.txt, the restore also says which commit of the balancewheel
# clone the skills came from and prints the command that returns the clone to it. It never
# changes the checkout itself.
# The backup's own files live in .bw-backup/; a backup made before that directory existed
# keeps them at its top level, and is still read.
# Each restored path replaces what is at the target first (a file, a directory, or a symlink),
# so a link at the target is never written through. A dangling link in the backup is restored.
# Each manifest path is normalized first (repeated slashes collapse, trailing slashes go). A path that names the
# home directory or a folder that contains it, has a . or .. component, does not start with ~/ or /, or maps into
# .bw-backup/ stops the restore with exit 2 before any write.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="${BALANCEWHEEL_BACKUP_ROOT:-$HOME/.balancewheel/backups}"
dry_run=0; list=0; stamp=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --list)    list=1; shift ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    -*) echo "restore.sh: unknown option '$1'" >&2; exit 2 ;;
    *)  stamp="$1"; shift ;;
  esac
done

# The directory that holds a backup's manifest, paths list, clone record, and safety mark.
meta_of() { if [ -f "$1/.bw-backup/manifest.txt" ]; then printf '%s\n' "$1/.bw-backup"; else printf '%s\n' "$1"; fi; }

# '*T*Z*' not '*T*Z': backup.sh suffixes "-2", "-3" … when a stamp's second is already taken.
backups() { [ -d "$root" ] || return 0; find "$root" -mindepth 1 -maxdepth 1 -type d -name '*T*Z*' | sort; }

# A restore takes a safety backup of the CURRENT state first, which makes that safety copy
# the newest backup on disk. If "most recent" included it, the second bare restore in a row
# would restore the damage it had just captured — and report success while doing it. Safety
# copies are marked and skipped when picking a default; --list still shows them, and an
# explicit timestamp still restores one (that is how you undo a restore).
is_safety() { [ -e "$1/.bw-backup/safety" ] || [ -e "$1/.safety" ]; }
restorable() { backups | while IFS= read -r b; do [ -n "$b" ] || continue; is_safety "$b" || echo "$b"; done; }

if [ "$list" -eq 1 ]; then
  found=0
  while IFS= read -r b; do
    [ -n "$b" ] || continue; found=1
    m="$(meta_of "$b")"
    n=$( { grep -c '^present ' "$m/manifest.txt" 2>/dev/null || true; } | tr -d ' ')
    tag=""; is_safety "$b" && tag="  [safety copy taken by a restore — not chosen by default]"
    echo "$(basename "$b")  ${n:-0} path(s)$tag"
    { grep '^present ' "$m/manifest.txt" 2>/dev/null || true; } | sed 's/^present /    /'
  done < <(backups)
  [ "$found" -eq 1 ] || echo "no backups under $root"
  exit 0
fi

if [ -z "$stamp" ]; then
  stamp="$(restorable | tail -1)"; stamp="${stamp##*/}"
  if [ -z "$stamp" ]; then
    if [ -n "$(backups)" ]; then
      echo "restore.sh: the only backups under $root are safety copies taken by earlier restores." >&2
      echo "            Pick one explicitly if that is what you want (see --list)." >&2
    else
      echo "restore.sh: no backups under $root" >&2
    fi
    exit 1
  fi
fi
src="$root/$stamp"
meta="$(meta_of "$src")"
[ -f "$meta/manifest.txt" ] || { echo "restore.sh: no backup named '$stamp' under $root (see --list)" >&2; exit 1; }

# HOME in the normal form of a listed path, set once: a HOME of "/u/me/" or "/u//me" must still match "/u/me".
home="$HOME"; two="//"; one="/"
while [ "$home" != "${home//$two/$one}" ]; do home="${home//$two/$one}"; done
while [ "${#home}" -gt 1 ] && [ "$home" != "${home%/}" ]; do home="${home%/}"; done
# shellcheck disable=SC2088  # literal "~/" prefix match on the manifest text
expand() { case "$1" in "~/"*) printf '%s\n' "$home/${1#"~/"}" ;; *) printf '%s\n' "$1" ;; esac; }
relative() { case "$1" in "$home"/*) printf '%s\n' "${1#"$home"/}" ;; *) printf '%s\n' "${1#/}" ;; esac; }
# The same normal form as backup.sh's canon: a manifest written before backup.sh normalized its paths can hold
# "~/dir/", and `rm -rf -- ~/dir/` deletes through a link at ~/dir into its target.
canon() {
  local p="$1" lead="" body two="//" one="/"
  CANON=""; CANON_ERR=""
  # shellcheck disable=SC2088  # a literal "~" match on the manifest text
  case "$p" in
    "~") body="" ;;
    "~/"*) lead="~/"; body="${p#"~/"}" ;;
    /*) lead="/"; body="$p" ;;
    *) body="$p" ;;
  esac
  while [ "$body" != "${body//$two/$one}" ]; do body="${body//$two/$one}"; done
  body="${body#/}"; body="${body%/}"
  # The home directory, the root, or a folder that holds the home directory: a backup would copy the home into
  # itself, and a restore would run rm -rf on it.
  if [ -z "$body" ] || { [ "$lead" = "/" ] && { [ "/$body" = "$home" ] || [ "${home#"/$body"/}" != "$home" ]; }; }; then
    CANON_ERR="names the home directory or a folder that contains it"; return 1
  fi
  case "/$body/" in
    */./*|*/../*) CANON_ERR="a path with a . or .. component"; return 1 ;;
  esac
  # A relative path (also ~name/x, which expand never reads as a home) would resolve against the cwd.
  [ -n "$lead" ] || { CANON_ERR="a relative path"; return 1; }
  CANON="$lead$body"
}

# Check every manifest path before anything is written, the safety backup included.
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    "present "*|"absent "*)
      p="${line#* }"
      canon "$p" || { echo "restore.sh: refusing $p: $CANON_ERR; nothing restored" >&2; exit 2; }
      # The reserved name, as backup.sh checks it: a manifest line must never restore the backup's own files.
      case "$(relative "$(expand "$CANON")")" in
        ".bw-backup"|".bw-backup"/*)
          echo "restore.sh: refusing $p: it maps to .bw-backup/, which holds the backup's own files; nothing restored" >&2
          exit 2 ;;
      esac ;;
  esac
done < "$meta/manifest.txt"

# The safety backup. A dry run takes the same step as backup.sh --dry-run, so a list the safety backup would
# refuse shows before a real restore. On a failure nothing is restored: without the safety copy there is no undo.
safety_err="$(mktemp "${TMPDIR:-/tmp}/bw-safety.XXXXXX")"
trap 'rm -f "$safety_err"' EXIT
safety_failed() {
  if [ "$dry_run" -eq 1 ]; then
    echo "restore.sh: dry run: the safety backup of the current state would fail, so a restore would stop here and change nothing:" >&2
  else
    echo "restore.sh: the safety backup of the current state failed, so nothing was restored:" >&2
  fi
  sed 's/^/  /' "$safety_err" >&2
  exit 1
}
if [ "$dry_run" -eq 1 ]; then
  BALANCEWHEEL_BACKUP_ROOT="$root" "$here/backup.sh" --dry-run --paths "$meta/paths.txt" >/dev/null 2>"$safety_err" \
    || safety_failed
else
  safety="$(BALANCEWHEEL_BACKUP_ROOT="$root" "$here/backup.sh" --paths "$meta/paths.txt" 2>"$safety_err")" \
    || safety_failed
  [ -n "$safety" ] && [ -d "$safety/.bw-backup" ] || { echo "backup.sh printed no backup directory" > "$safety_err"; safety_failed; }
  # Mark it so a later bare restore skips it rather than restoring this damaged state back.
  : > "$safety/.bw-backup/safety"
  echo "safety backup of the current state: $safety" >&2
  # backup.sh suffixes a stamp whose second is already taken, so this can never land in
  # $src and overwrite the copy being restored. It used to: backup, damage and restore
  # inside one second destroyed the good copy and then restored the damage over itself.
fi

restored=0; skipped=0
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    "present "*)
      p="${line#present }"; canon "$p"; target="$(expand "$CANON")"; rel="$(relative "$target")"; from="$src/$rel"
      { [ -e "$from" ] || [ -L "$from" ]; } || { echo "restore.sh: $p is in the manifest but missing from the backup; skipped" >&2; skipped=$((skipped + 1)); continue; }
      if [ "$dry_run" -eq 1 ]; then
        echo "would restore  $from  ->  $target" >&2
      else
        mkdir -p "$(dirname "$target")"
        # Remove what is there first, whatever it is. cp onto a symlink would write through it, into the
        # file or directory it points at (a link into the clone would change the clone).
        # Known limit: only the target itself is checked. A symlink in a parent directory (~/.claude linked
        # elsewhere) is still followed, so the restore lands where that link points.
        if [ -e "$target" ] || [ -L "$target" ]; then rm -rf -- "$target"; fi
        cp -Rp "$from" "$target"
      fi
      restored=$((restored + 1)) ;;
    "absent "*)
      p="${line#absent }"; canon "$p"; target="$(expand "$CANON")"
      if [ -e "$target" ] || [ -L "$target" ]; then
        echo "note: $p did not exist when this backup was taken; it exists now and was left in place" >&2
      fi ;;
  esac
done < "$meta/manifest.txt"

if [ "$dry_run" -eq 1 ]; then
  echo "dry run: $restored path(s) would be restored from $stamp" >&2
else
  msg="restored $restored path(s) from $stamp"
  [ "$skipped" -gt 0 ] && msg="$msg ($skipped skipped)"
  echo "$msg" >&2
fi

# The clone record. Read it, compare with the clone's current commit, and print the command
# that would return the clone to the recorded commit. Nothing here changes the checkout, and
# no git call can fail the restore (this script runs under set -e).
if [ -f "$meta/clone.txt" ]; then
  c_root=""; c_commit=""; c_dirty=""
  while IFS= read -r l || [ -n "$l" ]; do
    case "$l" in
      "root "*)   c_root="${l#root }" ;;
      "commit "*) c_commit="${l#commit }" ;;
      "dirty "*)  c_dirty="${l#dirty }" ;;
    esac
  done < "$meta/clone.txt"
  now=""
  if [ -n "$c_root" ] && [ -d "$c_root" ] && [[ "$c_commit" =~ ^[0-9a-f]{40}$ ]] \
     && command -v git >/dev/null 2>&1; then
    now="$(git -C "$c_root" rev-parse HEAD 2>/dev/null || true)"
  fi
  if [[ ! "$now" =~ ^[0-9a-f]{40}$ ]]; then
    echo "skills: clone.txt cannot be read; ignored" >&2
  else
    pre="skills: "; [ "$dry_run" -eq 1 ] && pre="skills: dry run: "
    if [ "$now" != "$c_commit" ]; then
      echo "${pre}the clone was at $c_commit" >&2
      printf 'skills: to return the skills to that commit: git -C %q checkout %q\n' "$c_root" "$c_commit" >&2
    fi
    if [ "$c_dirty" = "yes" ]; then
      echo "${pre}the clone had uncommitted changes then; they are not in the backup." >&2
    fi
  fi
fi
