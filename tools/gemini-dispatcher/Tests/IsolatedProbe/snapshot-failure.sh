#!/bin/bash
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Captured from the approved owner runbook. This fixture launches no app.
run_snapshot() (
  set -euo pipefail
  local fault="$1" phase=pre
  RH="$tmp/mock-home"; RCFG="$RH/.config/intent-bridge/config.json"
  RST="$RH/Library/Application Support/gemini-dispatcher"
  T="$tmp/$fault"
  mkdir -p "$T" "${RCFG%/*}" "$RST"
  printf 'policy\n' > "$RCFG"
  printf 'unchanged\n' > "$RST/state.json"
  die() { printf 'ABORT: %s\n' "$1" >&2; exit 1; }
  find() {
    if [ "$fault" = "$phase" ]; then
      printf '%s\n' "$1"
      return 77
    fi
    command find "$@"
  }
  snap_one() {
    local p="$1" out="$2" m="" f="" tmp="$T/s.t" err="$T/s.e"
    if [ -L "$p" ]; then m=$(readlink "$p") && [ -n "$m" ] && printf 'L:%s\n' "$m" >"$tmp" || return 1
    elif [ -f "$p" ]; then [ -r "$p" ] && shasum -a 256 "$p" >"$tmp" || return 1
    elif [ -d "$p" ]; then
      [ -r "$p" ] && [ -x "$p" ] && find "$p" -print >"$T/p.r" 2>"$err" && [ ! -s "$err" ] && LC_ALL=C sort "$T/p.r" >"$T/p.s" && : >"$T/f.s" || return 1
      while IFS= read -r f; do
        if [ -L "$f" ]; then m=$(readlink "$f") && printf 'L:%s>%s\n' "$f" "$m" >>"$T/f.s" || return 1
        elif [ -f "$f" ]; then [ -r "$f" ] && shasum -a 256 "$f" >>"$T/f.s" || return 1
        elif [ -d "$f" ]; then [ -r "$f" ] && [ -x "$f" ] && stat -f 'D:%HT:%p:%N' "$f" >>"$T/f.s" || return 1
        else stat -f 'O:%HT:%z:%m:%N' "$f" >>"$T/f.s" || return 1; fi
      done <"$T/p.s"
      shasum -a 256 "$T/p.s" "$T/f.s" >"$tmp" || return 1
    elif [ -e "$p" ]; then stat -f 'S:%HT:%z:%m' "$p" >"$tmp" || return 1
    else printf 'ABSENT\n' >"$tmp" || return 1; fi
    command mv -f "$tmp" "$out" || return 1
  }
  chk_snap() {
    local d
    for d in "$RH/.config" "$RH/.config/intent-bridge" "$RH/Library" "$RH/Library/Application Support"; do
      [ ! -d "$d" ] || { [ -r "$d" ] && [ -x "$d" ]; } || die "ancestor unreadable"
    done
    snap_one "$RCFG" "$T/${1}_c" && snap_one "$RST" "$T/${1}_s" || die "$1 snap failed"
  }
  chk_snap pre
  phase=post
  chk_snap post; cmp -s "$T/pre_c" "$T/post_c" && cmp -s "$T/pre_s" "$T/post_s" || die "real HOME mutated"
  printf 'REAL_HOME_INVARIANT=OK\n'
)

if [ "$#" -gt 0 ]; then
  run_snapshot "$1"
  exit
fi

bash "$0" control >"$tmp/positive" 2>&1
grep -Fxq 'REAL_HOME_INVARIANT=OK' "$tmp/positive"
for phase in pre post; do
  if bash "$0" "$phase" >"$tmp/$phase.log" 2>&1; then
    printf 'snapshot failure was accepted: %s\n' "$phase" >&2
    exit 1
  fi
  grep -Fxq "ABORT: $phase snap failed" "$tmp/$phase.log"
  if grep -Fq 'REAL_HOME_INVARIANT=OK' "$tmp/$phase.log"; then
    printf 'failed %s snapshot certified invariant\n' "$phase" >&2
    exit 1
  fi
done
printf 'Owner snapshot fixture: stable control passed; pre/post partial find failures did not certify invariance.\n'
