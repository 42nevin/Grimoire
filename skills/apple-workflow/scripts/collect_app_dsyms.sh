#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage: collect_app_dsyms.sh --app App.app --out-dir DIR [options]

Collect UUID-matched `.dSYM` bundles for an Apple `.app` bundle and its embedded frameworks.

Required:
  --app PATH                 Built .app bundle
  --out-dir DIR              Destination directory for matched .dSYM bundles

Optional:
  --search-root DIR          Directory to search for .dSYM bundles (repeatable)
  --extra-dsym DIR           Explicit .dSYM bundle candidate (repeatable)
  --require-framework NAME   Fail if an embedded framework lacks a UUID-matched .dSYM
  --require-all-frameworks   Fail if any embedded framework lacks a UUID-matched .dSYM

Example:
  collect_app_dsyms.sh --app build/Debug-iphonesimulator/MyApp.app \
    --out-dir /tmp/profile-dsyms \
    --search-root build
USAGE
}

require_value() {
  local flag="$1"
  local value="${2:-}"
  if [[ -z "$value" ]]; then
    echo "$flag requires a value" >&2
    usage
    exit 2
  fi
}

app_path=""
out_dir=""
require_all_frameworks=false
search_roots=()
extra_dsyms=()
required_frameworks=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)
      require_value "$1" "${2:-}"
      app_path="$2"
      shift 2
      ;;
    --out-dir)
      require_value "$1" "${2:-}"
      out_dir="$2"
      shift 2
      ;;
    --search-root)
      require_value "$1" "${2:-}"
      search_roots+=("$2")
      shift 2
      ;;
    --extra-dsym)
      require_value "$1" "${2:-}"
      extra_dsyms+=("$2")
      shift 2
      ;;
    --require-framework)
      require_value "$1" "${2:-}"
      required_frameworks+=("$2")
      shift 2
      ;;
    --require-all-frameworks)
      require_all_frameworks=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

if [[ -z "$app_path" || -z "$out_dir" ]]; then
  usage
  exit 2
fi

if [[ ! -d "$app_path" ]]; then
  echo "error: app bundle not found: $app_path" >&2
  exit 1
fi

if ! command -v dwarfdump >/dev/null 2>&1; then
  echo "error: required CLI 'dwarfdump' not found on PATH (install Xcode Command Line Tools)." >&2
  exit 1
fi

app_path="$(cd "$(dirname "$app_path")" && pwd -P)/$(basename "$app_path")"
mkdir -p "$out_dir"
out_dir="$(cd "$out_dir" && pwd -P)"
candidates_file="$out_dir/dsym-candidates.txt"
staging_dir="$(mktemp -d "${TMPDIR:-/tmp}/collect-app-dsyms.XXXXXX")"
cleanup_staging() {
  rm -rf "$staging_dir"
}
trap cleanup_staging EXIT

if [[ -f "$app_path/Info.plist" ]]; then
  executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app_path/Info.plist")"
elif [[ -f "$app_path/Contents/Info.plist" ]]; then
  executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app_path/Contents/Info.plist")"
else
  executable="$(basename "$app_path" .app)"
fi

if [[ -f "$app_path/$executable" ]]; then
  app_binary="$app_path/$executable"
elif [[ -f "$app_path/Contents/MacOS/$executable" ]]; then
  app_binary="$app_path/Contents/MacOS/$executable"
else
  echo "error: app executable not found for $executable inside $app_path" >&2
  exit 1
fi

default_roots=(
  "$(dirname "$app_path")"
  "$PWD"
  "$PWD/build"
  "$PWD/bazel-bin"
  "$PWD/bazel-out"
)

for root in "${default_roots[@]}"; do
  if [[ -d "$root" ]]; then
    search_roots+=("$root")
  fi
done

if [[ -n "${HOME:-}" && -d "$HOME/Library/Developer/Xcode/DerivedData" ]]; then
  search_roots+=("$HOME/Library/Developer/Xcode/DerivedData")
fi

canonical_roots=()
if [[ ${#search_roots[@]} -gt 0 ]]; then
  for root in "${search_roots[@]}"; do
    if [[ -d "$root" ]]; then
      canonical_roots+=("$(cd "$root" && pwd -P)")
    fi
  done
fi

raw_candidates_file="$staging_dir/raw-candidates.txt"
: > "$raw_candidates_file"
if [[ ${#canonical_roots[@]} -gt 0 ]]; then
  find -L "${canonical_roots[@]}" -path "$out_dir" -prune -o -type d -name "*.dSYM" -prune -print 2>/dev/null >> "$raw_candidates_file" || true
fi

if [[ ${#extra_dsyms[@]} -gt 0 ]]; then
  for dsym in "${extra_dsyms[@]}"; do
    if [[ -d "$dsym" ]]; then
      printf '%s\n' "$(cd "$dsym" && pwd -P)" >> "$raw_candidates_file"
    fi
  done
fi

: > "$candidates_file"
while IFS= read -r cand; do
  [[ -n "$cand" ]] || continue
  if [[ -d "$cand" ]]; then
    cand_real="$(cd "$cand" && pwd -P)"
  else
    continue
  fi
  if [[ "$cand_real" == "$out_dir" || "$cand_real" == "$out_dir/"* ]]; then
    continue
  fi
  printf '%s\n' "$cand_real" >> "$candidates_file"
done < "$raw_candidates_file"

awk '!seen[$0]++' "$candidates_file" > "$candidates_file.tmp"
mv "$candidates_file.tmp" "$candidates_file"

if [[ ! -s "$candidates_file" ]]; then
  echo "error: no dSYM candidates found. Pass --search-root pointing at build output or DerivedData." >&2
  exit 1
fi

contains_required_framework() {
  local framework_name="$1"
  if [[ ${#required_frameworks[@]} -eq 0 ]]; then
    return 1
  fi
  for required in "${required_frameworks[@]}"; do
    if [[ "$required" == "$framework_name" || "$required" == "${framework_name%.framework}" ]]; then
      return 0
    fi
  done
  return 1
}

# Track claims per invocation as `<base_name>\t<source_sig>\t<dest_path>` so identical
# (basename, S) sources are reused while distinct sources never alias or overwrite each other.
claimed_entries_file="$staging_dir/claimed-entries.tsv"
: > "$claimed_entries_file"

dsym_sorted_uuids() {
  local dsym_dir="$1"
  local raw_out=""
  if ! raw_out="$(dwarfdump --uuid "$dsym_dir" 2>/dev/null)"; then
    return 1
  fi
  printf '%s\n' "$raw_out" | awk 'NF >= 2 { print $2 }' | LC_ALL=C sort -u
}

source_sig_from_uuids() {
  local sorted_uuids="$1"
  printf '%s' "$sorted_uuids" | tr '\n' ',' | sed 's/,$//'
}

source_tag_from_uuids() {
  local sorted_uuids="$1"
  local count
  count="$(printf '%s\n' "$sorted_uuids" | awk 'NF { c++ } END { print c+0 }')"
  local first_clean
  first_clean="$(printf '%s\n' "$sorted_uuids" | head -n 1 | tr -cd 'A-Za-z0-9_-')"
  [[ -n "$first_clean" ]] || first_clean="collision"
  if [[ "$count" -le 1 ]]; then
    printf '%s' "$first_clean"
  else
    local digest
    digest="$(printf '%s' "$sorted_uuids" | cksum | awk '{ print $1 }')"
    printf '%s-multi-%s' "$first_clean" "$digest"
  fi
}

lookup_claimed_dest_for_source() {
  local target_base="$1"
  local target_sig="$2"
  local c_base c_sig c_dest
  while IFS=$'\t' read -r c_base c_sig c_dest; do
    if [[ "$c_base" == "$target_base" && "$c_sig" == "$target_sig" ]]; then
      printf '%s' "$c_dest"
      return 0
    fi
  done < "$claimed_entries_file"
  return 1
}

dest_is_claimed() {
  local candidate_dest="$1"
  local c_base c_sig c_dest
  while IFS=$'\t' read -r c_base c_sig c_dest; do
    if [[ "$c_dest" == "$candidate_dest" ]]; then
      return 0
    fi
  done < "$claimed_entries_file"
  return 1
}

find_existing_dest_with_exact_uuids() {
  local target_base="$1"
  local target_sorted="$2"
  local cand
  local cand_uuids

  # Check base slot first, then all existing collision subdirs on disk (sorted) so
  # reversed order or suffix gaps reuse an existing exact match instead of growing.
  cand="$out_dir/$target_base"
  if [[ -d "$cand" ]] && ! dest_is_claimed "$cand"; then
    if cand_uuids="$(dsym_sorted_uuids "$cand")" && [[ -n "$cand_uuids" && "$cand_uuids" == "$target_sorted" ]]; then
      printf '%s' "$cand"
      return 0
    fi
  fi

  local sub_cand
  for sub_cand in "$out_dir"/*/"$target_base"; do
    [[ -d "$sub_cand" ]] || continue
    if dest_is_claimed "$sub_cand"; then
      continue
    fi
    if cand_uuids="$(dsym_sorted_uuids "$sub_cand")" && [[ -n "$cand_uuids" && "$cand_uuids" == "$target_sorted" ]]; then
      printf '%s' "$sub_cand"
      return 0
    fi
  done
  return 1
}

copy_matching_dsym() {
  local binary="$1"
  local label="$2"
  local required="$3"

  if [[ ! -f "$binary" ]]; then
    return 0
  fi

  local binary_raw=""
  local binary_uuids=()
  if binary_raw="$(dwarfdump --uuid "$binary" 2>/dev/null)"; then
    while IFS= read -r uuid; do
      [[ -n "$uuid" ]] && binary_uuids+=("$uuid")
    done < <(printf '%s\n' "$binary_raw" | awk 'NF >= 2 { print $2 }')
  fi

  if [[ ${#binary_uuids[@]} -eq 0 ]]; then
    if [[ "$required" == "required" ]]; then
      echo "error: could not read UUID for required $label: $binary" >&2
      return 1
    fi
    echo "warning: could not read UUID for $label: $binary" >&2
    return 0
  fi

  local match=""
  local matched_source_uuids=""
  local candidate_uuids=""
  local has_all_uuids=""
  while IFS= read -r candidate; do
    if ! candidate_uuids="$(dsym_sorted_uuids "$candidate")" || [[ -z "$candidate_uuids" ]]; then
      continue
    fi
    has_all_uuids=true
    for uuid in "${binary_uuids[@]}"; do
      if ! grep -Fxq "$uuid" <<< "$candidate_uuids"; then
        has_all_uuids=false
        break
      fi
    done
    if [[ "$has_all_uuids" == "true" ]]; then
      match="$candidate"
      matched_source_uuids="$candidate_uuids"
      break
    fi
  done < "$candidates_file"

  if [[ -z "$match" ]]; then
    if [[ "$required" == "required" ]]; then
      echo "error: missing required dSYM for $label UUIDs ${binary_uuids[*]}" >&2
      return 1
    fi
    echo "warning: missing dSYM for $label UUIDs ${binary_uuids[*]}" >&2
    return 0
  fi

  local base_name
  base_name="$(basename "$match")"
  local source_sig
  source_sig="$(source_sig_from_uuids "$matched_source_uuids")"
  local source_tag
  source_tag="$(source_tag_from_uuids "$matched_source_uuids")"

  # 1. Reuse if this exact (basename, S) was already claimed during this invocation.
  local existing_dest=""
  if existing_dest="$(lookup_claimed_dest_for_source "$base_name" "$source_sig")" && [[ -n "$existing_dest" ]]; then
    printf 'matched %s UUIDs %s -> %s\n' "$label" "${binary_uuids[*]}" "$existing_dest"
    return 0
  fi

  # 2. Reuse an existing readable destination slot on disk iff its full UUID set D == S.
  if existing_dest="$(find_existing_dest_with_exact_uuids "$base_name" "$matched_source_uuids")" && [[ -n "$existing_dest" ]]; then
    printf '%s\t%s\t%s\n' "$base_name" "$source_sig" "$existing_dest" >> "$claimed_entries_file"
    printf 'matched %s UUIDs %s -> %s\n' "$label" "${binary_uuids[*]}" "$existing_dest"
    return 0
  fi

  # 3. Allocate the first completely free slot (never overwriting a different UUID set).
  local dest="$out_dir/$base_name"
  if [[ -e "$dest" ]] || dest_is_claimed "$dest"; then
    local collision_dir="$out_dir/$source_tag"
    dest="$collision_dir/$base_name"
    local suffix=1
    while [[ -e "$dest" ]] || dest_is_claimed "$dest"; do
      collision_dir="$out_dir/${source_tag}-${suffix}"
      dest="$collision_dir/$base_name"
      suffix=$((suffix + 1))
    done
    mkdir -p "$collision_dir"
  fi

  local staged_copy="$staging_dir/copy-${source_tag}-${RANDOM}"
  rm -rf "$staged_copy"
  cp -R "$match" "$staged_copy"
  mv "$staged_copy" "$dest"
  printf '%s\t%s\t%s\n' "$base_name" "$source_sig" "$dest" >> "$claimed_entries_file"
  printf 'matched %s UUIDs %s -> %s\n' "$label" "${binary_uuids[*]}" "$dest"
}

copy_matching_dsym "$app_binary" "$executable.app" required

frameworks_dir=""
if [[ -d "$app_path/Frameworks" ]]; then
  frameworks_dir="$app_path/Frameworks"
elif [[ -d "$app_path/Contents/Frameworks" ]]; then
  frameworks_dir="$app_path/Contents/Frameworks"
fi

if [[ -n "$frameworks_dir" ]]; then
  for framework in "$frameworks_dir"/*.framework; do
    [[ -d "$framework" ]] || continue
    framework_name="$(basename "$framework")"
    framework_binary="$framework/${framework_name%.framework}"
    if [[ ! -f "$framework_binary" && -f "$framework/Versions/Current/${framework_name%.framework}" ]]; then
      framework_binary="$framework/Versions/Current/${framework_name%.framework}"
    fi
    req_mode="optional"
    if [[ "$require_all_frameworks" == "true" ]] || contains_required_framework "$framework_name"; then
      req_mode="required"
    fi
    copy_matching_dsym "$framework_binary" "$framework_name" "$req_mode"
  done
fi

cat <<EOF
DSYMS=$out_dir

Use:
  ettrace --simulator --launch --dsyms "$out_dir"
EOF
