#!/usr/bin/env bash
# setup/backup.sh — copy the files a balancewheel setup will touch into a timestamped
# backup directory, before anything edits them. Never deletes, never moves.
#
# Usage:
#   setup/backup.sh                 back up every existing path in setup/paths.txt
#   setup/backup.sh --dry-run       print what would be copied, copy nothing
#   setup/backup.sh --paths FILE    use a different path list
#
# Backups land in $BALANCEWHEEL_BACKUP_ROOT (default ~/.balancewheel/backups) under a
# UTC timestamp, preserving each path's layout relative to $HOME, plus, in the reserved
# directory .bw-backup/ (a listed path that maps into it is refused):
#   manifest.txt   one line per listed path: "present <path>" or "absent <path>"
#   paths.txt      the list that was used, so restore.sh needs nothing from the repo
#   clone.txt      the commit of the balancewheel clone this script ran from
#                  (root, commit, dirty); written only for a balancewheel clone with git
# A symlink is a present path, also when its target is gone: it is copied as a link.
# Prints the backup directory on stdout. Exit 0 even if nothing existed (the manifest
# records that), 2 on a listed path that maps into .bw-backup/, has a . or .. component, does not start with ~/ or /,
# names the home directory or a folder that contains it, or is inside another listed path, non-zero on a copy failure. Each listed path is normalized first: repeated slashes
# collapse and trailing slashes go, so ~/dir/ and ~//dir name the same path as ~/dir.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
paths_file="$here/paths.txt"
dry_run=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --paths)   paths_file="${2:?--paths needs a file}"; shift 2 ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) echo "backup.sh: unknown argument '$1'" >&2; exit 2 ;;
  esac
done
[ -f "$paths_file" ] || { echo "backup.sh: no such path list: $paths_file" >&2; exit 2; }

# The static list cannot name two things, so they are resolved at run time and appended:
#
#   1. The metrics log. It is the one file a setup PRODUCES that cannot be regenerated —
#      the append-only record the whole scoreboard rests on — and its location is a config
#      setting, so no fixed path covers everyone. The rest of the state dir is deliberately
#      still excluded: dashboards and caches rebuild, and seat agent dirs hold credentials.
#   2. ~/.config/balancewheel/paths.local.txt, a user's own additions. A setup that predates
#      the config loader, or one that keeps state somewhere unusual, needs a way to be backed
#      up without editing a tracked file.
#
# Resolution never fails the backup: no config, no python3, no local list — just fewer paths.
effective="$(mktemp "${TMPDIR:-/tmp}/bw-paths.XXXXXX")"
trap 'rm -f "$effective"' EXIT
cat "$paths_file" > "$effective"

add_path() {  # append unless the list already names it
  local p="$1" existing
  [ -n "$p" ] || return 0
  existing="$(sed 's/#.*//; s/^[[:space:]]*//; s/[[:space:]]*$//' "$effective")"
  case $'\n'"$existing"$'\n' in *$'\n'"$p"$'\n'*) return 0 ;; esac
  printf '%s\n' "$p" >> "$effective"
}

if command -v python3 >/dev/null 2>&1 && [ -f "$here/../metrics/log.py" ]; then
  add_path "$( { python3 "$here/../metrics/log.py" config --json 2>/dev/null || true; } \
    | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("metrics_log", "") or "")
except Exception: pass' 2>/dev/null || true)"
fi

local_list="${BALANCEWHEEL_LOCAL_PATHS:-$HOME/.config/balancewheel/paths.local.txt}"
if [ -f "$local_list" ]; then
  while IFS= read -r l || [ -n "$l" ]; do
    l="${l%%#*}"; l="${l#"${l%%[![:space:]]*}"}"; l="${l%"${l##*[![:space:]]}"}"
    add_path "$l"
  done < "$local_list"
fi
paths_file="$effective"

root="${BALANCEWHEEL_BACKUP_ROOT:-$HOME/.balancewheel/backups}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
# Never reuse an existing directory. The stamp has one-second resolution, and a restore takes
# a safety backup of the current state before it writes: run backup → damage → restore inside
# the same second and that safety copy would land in the SAME directory as the backup being
# restored, overwriting the good copy with the damaged state. The restore then "succeeds" and
# puts the damage back, with the only good copy gone. Suffix instead of colliding.
if [ -e "$root/$stamp" ]; then
  n=2; while [ -e "$root/$stamp-$n" ]; do n=$((n + 1)); done
  stamp="$stamp-$n"
fi
dest="$root/$stamp"

# HOME in the normal form of a listed path, set once: a HOME of "/u/me/" or "/u//me" must still match "/u/me".
home="$HOME"; two="//"; one="/"
while [ "$home" != "${home//$two/$one}" ]; do home="${home//$two/$one}"; done
while [ "${#home}" -gt 1 ] && [ "$home" != "${home%/}" ]; do home="${home%/}"; done
# Expand a leading "~/" to $HOME; anything else is used as written. (The quoted tilde is
# a literal pattern match on the list's text, not a failed expansion.)
# shellcheck disable=SC2088
expand() { case "$1" in "~/"*) printf '%s\n' "$home/${1#"~/"}" ;; *) printf '%s\n' "$1" ;; esac; }
# The path relative to $HOME, or the absolute path minus its leading "/" if outside it.
relative() { case "$1" in "$home"/*) printf '%s\n' "${1#"$home"/}" ;; *) printf '%s\n' "${1#/}" ;; esac; }
meta=".bw-backup"  # the reserved name for this script's own files; see the header
# The normal form of a listed path, in CANON; restore.sh has the same function. Repeated slashes collapse and
# trailing slashes go: "~/dir/" would make restore.sh run `rm -rf -- ~/dir/`, which deletes through a link at
# ~/dir into its target, and "~//.bw-backup" would pass the reserved-name check below. A path that names the
# home directory or a folder that contains it, or has a `.` or `..` component, sets CANON_ERR and returns 1.
canon() {
  local p="$1" lead="" body two="//" one="/"
  CANON=""; CANON_ERR=""
  # shellcheck disable=SC2088  # a literal "~" match on the list's text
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
    */./*|*/../*) CANON_ERR="a path with a . or .. component; list the path itself"; return 1 ;;
  esac
  # A relative path (also ~name/x, which expand never reads as a home) would resolve against the cwd.
  [ -n "$lead" ] || { CANON_ERR="a relative path; list it from ~/ or /"; return 1; }
  CANON="$lead$body"
}

# Refuse, before anything is copied, a listed path whose copy would land in the reserved directory and
# overwrite or forge the manifest, the path list, or the clone record. Also refuse two listed paths that are
# different files but map to one backup path (for example /foo and ~/foo): the second copy would land on the first.
# Two lines that name the same file (~/foo and the same path written in full) are fine; the copy pass copies once.
# Also refuse two listed paths where one is inside the other (~/foo and ~/foo/bar).
# Each record is "rel US expanded path US listed line", one per line (macOS bash 3.2 has no associative arrays).
us=$'\037'
rels=$'\n'
while IFS= read -r line || [ -n "$line" ]; do
  line="${line%%#*}"; line="${line#"${line%%[![:space:]]*}"}"; line="${line%"${line##*[![:space:]]}"}"
  [ -n "$line" ] || continue
  # A `.` or `..` component would let an entry such as ~/x/../.bw-backup reach the reserved directory after the
  # shell resolves it, and no listed path needs one. canon refuses it, and normalizes the path for the check below.
  canon "$line" || { echo "backup.sh: refusing $line: $CANON_ERR" >&2; exit 2; }
  rel="$(relative "$(expand "$CANON")")"
  case "$rel" in
    "$meta"|"$meta"/*) echo "backup.sh: refusing $line: it maps to $meta/, which holds the backup's own files" >&2; exit 2 ;;
  esac
  full="$(expand "$CANON")"
  while IFS="$us" read -r r_rel r_full r_line; do
    if [ "$r_rel" = "$rel" ] && [ "$r_full" != "$full" ]; then
      echo "backup.sh: refusing $line: it and $r_line map to the same backup path $rel" >&2; exit 2
    fi
    # Nesting, by whole path component: a copy of ~/foo already holds ~/foo/bar, and a second copy would land
    # inside the first (or a restore of one would replace the other). Checked on the real paths and on the
    # backup paths, since /foo and ~/foo/bar nest only in the backup.
    if [ -n "$r_full" ] && [ "$r_full" != "$full" ]; then
      case "$full/" in "$r_full"/*) nest=1 ;; *) case "$r_full/" in "$full"/*) nest=1 ;; *) nest=0 ;; esac ;; esac
      case "$rel/" in "$r_rel"/*) nest=1 ;; esac
      case "$r_rel/" in "$rel"/*) nest=1 ;; esac
      if [ "$nest" -eq 1 ]; then
        echo "backup.sh: refusing $line: it and $r_line nest (one is inside the other)" >&2; exit 2
      fi
    fi
  done <<< "$rels"
  rels="$rels$rel$us$full$us$line"$'\n'
done < "$paths_file"

present=0; absent=0
manifest=""
seen=$'\n'
while IFS= read -r line || [ -n "$line" ]; do
  # Strip comments and blank lines. (grep is avoided on purpose: under pipefail a grep
  # that selects nothing exits 1 and would kill the script silently.)
  line="${line%%#*}"; line="${line#"${line%%[![:space:]]*}"}"; line="${line%"${line##*[![:space:]]}"}"
  [ -n "$line" ] || continue
  canon "$line"; line="$CANON"  # the check pass above refused every path canon refuses
  src="$(expand "$line")"
  rel="$(relative "$src")"
  # Once only: a second cp -Rp of a directory onto its own copy would nest it (dir/dir). The key is the backup
  # path, so ~/foo and the same file written in full count as one. The check pass refused different files with one.
  case "$seen" in *$'\n'"$rel"$'\n'*) continue ;; esac
  seen="$seen$rel"$'\n'
  if [ -e "$src" ] || [ -L "$src" ]; then
    present=$((present + 1))
    manifest="$manifest""present $line"$'\n'
    if [ "$dry_run" -eq 1 ]; then
      echo "would copy  $src  ->  $dest/$rel" >&2
    else
      mkdir -p "$dest/$(dirname "$rel")"
      # -R copies directories recursively and keeps symlinks as symlinks; -p keeps modes.
      cp -Rp "$src" "$dest/$rel"
    fi
  else
    absent=$((absent + 1))
    manifest="$manifest""absent $line"$'\n'
  fi
done < "$paths_file"

if [ "$dry_run" -eq 1 ]; then
  echo "dry run: $present path(s) would be backed up, $absent listed path(s) do not exist" >&2
  exit 0
fi

mkdir -p "$dest/$meta"
printf '%s' "$manifest" > "$dest/$meta/manifest.txt"
cp "$paths_file" "$dest/$meta/paths.txt"

# Record which commit of the clone these skills came from, so a restore can say how to
# return to it. Only for a real balancewheel clone: git must name this very directory as
# its top level (a setup/ nested in another repo does not count) and origin must name
# balancewheel. Every git call sits in an `if` or ends in `|| true`: no git, no repo, or
# a git error means no clone.txt, never a failed backup.
clone_root="$(cd "$here/.." && pwd -P)"
if command -v git >/dev/null 2>&1; then
  top="$(git -C "$clone_root" rev-parse --show-toplevel 2>/dev/null || true)"
  [ -z "$top" ] || top="$(cd "$top" 2>/dev/null && pwd -P || true)"
  origin="$(git -C "$clone_root" remote get-url origin 2>/dev/null || true)"
  head="$(git -C "$clone_root" rev-parse HEAD 2>/dev/null || true)"
  if [ -n "$top" ] && [ "$top" = "$clone_root" ] && [ -n "$head" ] \
     && [[ "$origin" =~ [/:]balancewheel(\.git)?/?$ ]]; then
    dirty=no
    if [ -n "$(git -C "$clone_root" status --porcelain 2>/dev/null || true)" ]; then dirty=yes; fi
    printf 'root %s\ncommit %s\ndirty %s\n' "$clone_root" "$head" "$dirty" > "$dest/$meta/clone.txt" || true
  fi
fi
echo "backed up $present path(s) to $dest ($absent listed path(s) did not exist)" >&2
echo "$dest"
