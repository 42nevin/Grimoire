#!/usr/bin/env bash
# Read-only git worktree reclamation inventory and classifier.
#
# Classifies non-primary git worktrees by disk footprint, commit age, merge status
# against a base ref, tracked edits vs untracked scratch files, remote push status,
# and optional GitHub PR state (when `gh` and `jq` or `python3` are available).
# Never modifies, unlocks, fetches (unless --fetch is passed), or deletes any worktree.
#
# Usage: worktree_audit.sh [-b|--base <ref>] [--fetch] [repo-path]
#   -b, --base <ref>  Base ref for ancestor merge checks (default: origin/HEAD,
#                     origin/main, origin/master, main, or master).
#   --fetch           Fetch origin/<base> before evaluating merge status (opt-in;
#                     default is strictly offline/local read-only).
#   repo-path         Git checkout inside the repository to inspect (default: cwd).
set -euo pipefail

base=""
do_fetch=0
while [ $# -gt 0 ]; do
	case "$1" in
	-b|--base)
		[ $# -ge 2 ] || { echo "error: $1 requires a git ref" >&2; exit 2; }
		base="$2"
		shift 2
		;;
	--fetch)
		do_fetch=1
		shift
		;;
	-h|--help)
		sed -n '2,/^set -euo pipefail/p' "$0" | sed '$d; s/^# \{0,1\}//'
		exit 0
		;;
	-*)
		echo "error: unknown option: $1" >&2
		exit 2
		;;
	*)
		break
		;;
	esac
done

if [ $# -gt 0 ]; then
	repo="$1"
else
	repo="$(git rev-parse --show-toplevel 2>/dev/null || true)"
fi
[ -n "$repo" ] || { echo "error: not inside a git repository; pass a repo path" >&2; exit 1; }
cd "$repo" || exit 1
git rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repository: $repo" >&2; exit 1; }

main_wt="$(git worktree list --porcelain | awk '/^worktree /{sub(/^worktree /, ""); print; exit}')"
[ -n "$main_wt" ] || { echo "error: git worktree list returned no entries" >&2; exit 1; }

if [ -z "$base" ]; then
	origin_head="$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null || true)"
	for cand in "$origin_head" origin/main origin/master main master; do
		if [ -n "$cand" ] && git rev-parse --verify --quiet "$cand^{commit}" >/dev/null 2>&1; then
			base="$cand"
			break
		fi
	done
	[ -n "$base" ] || { echo "error: no base ref resolved; pass -b <ref>" >&2; exit 1; }
fi

if [ "$do_fetch" -eq 1 ]; then
	case "$base" in
	origin/*)
		git fetch origin "+refs/heads/${base#origin/}:refs/remotes/$base" --quiet 2>/dev/null \
			|| echo "warn: could not fetch $base; evaluating local ref state" >&2
		;;
	esac
fi
git rev-parse --verify --quiet "$base^{commit}" >/dev/null 2>&1 \
	|| { echo "error: base ref not found: $base" >&2; exit 1; }

prs="$(mktemp)"
cleanup() { rm -f "$prs"; }
trap cleanup EXIT
echo "[]" > "$prs"

if command -v gh >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
	if raw="$(gh pr list --author "@me" --state all --limit 500 --json number,state,headRefName 2>/dev/null)" && [ -n "$raw" ]; then
		printf '%s' "$raw" > "$prs"
	fi
fi

lookup_pr() {
	local branch_name="$1"
	[ -n "$branch_name" ] || { echo "-"; return; }
	python3 - "$prs" "$branch_name" <<'PY' 2>/dev/null || echo "-"
import json, sys
path, target = sys.argv[1], sys.argv[2]
try:
    items = json.loads(open(path, encoding="utf-8").read())
except Exception:
    print("-")
    raise SystemExit(0)
for item in items if isinstance(items, list) else []:
    if item.get("headRefName") == target:
        num = item.get("number")
        state = str(item.get("state", "")).lower()
        if num and state:
            print(f"#{num}/{state}")
            raise SystemExit(0)
print("-")
PY
}

now="$(date +%s)"
echo "# base: $base (primary: $main_wt)"
printf "SIZE\tAGE\tMERGED\tDIRTY\tREMOTE\tPR\tLOCKED\tBUCKET\tBRANCH\tWORKTREE\n"

rows_tmp="$(mktemp)"
trap 'rm -f "$prs" "$rows_tmp"' EXIT

current_wt=""
current_locked="no"

emit_worktree() {
	local wt="$1"
	local locked="$2"
	[ -n "$wt" ] || return 0
	[ "$wt" = "$main_wt" ] && return 0

	if [ ! -d "$wt" ]; then
		printf "0B\t?\tno\tmissing\tprunable\t-\t%s\treview\t-\t%s\n" "$locked" "$wt" >> "$rows_tmp"
		return 0
	fi

	local size head head_ts age merged porcelain wip_count scratch_count dirty branch remote ahead pr bucket
	size="$(du -sh "$wt" 2>/dev/null | awk '{print $1}')"
	[ -n "$size" ] || size="?"
	head="$(git -C "$wt" rev-parse HEAD 2>/dev/null || true)"
	head_ts="$(git -C "$wt" log -1 --format='%ct' HEAD 2>/dev/null || echo 0)"
	if [ "${head_ts:-0}" -gt 0 ] 2>/dev/null; then
		age="$(( (now - head_ts) / 86400 ))d"
	else
		age="?"
	fi

	if [ -n "$head" ] && git merge-base --is-ancestor "$head" "$base" 2>/dev/null; then
		merged="YES"
	else
		merged="no"
	fi

	porcelain="$(git -C "$wt" status --porcelain 2>/dev/null || true)"
	if [ -z "$porcelain" ]; then
		dirty="clean"
	else
		wip_count="$(printf '%s\n' "$porcelain" | grep -cv '^??' || true)"
		scratch_count="$(printf '%s\n' "$porcelain" | grep -c '^??' || true)"
		if [ "$wip_count" -gt 0 ]; then
			dirty="wip:${wip_count}"
		else
			dirty="scratch:${scratch_count}"
		fi
	fi

	branch="$(git -C "$wt" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
	if [ -z "$branch" ]; then
		remote="detached"
		branch_disp="(detached)"
	else
		branch_disp="$branch"
		if git -C "$wt" show-ref --verify --quiet "refs/remotes/origin/$branch"; then
			if [ "$(git -C "$wt" rev-parse "origin/$branch" 2>/dev/null || true)" = "$head" ]; then
				remote="pushed"
			else
				ahead="$(git -C "$wt" rev-list --count "origin/$branch..HEAD" 2>/dev/null || echo '?')"
				remote="ahead:${ahead}"
			fi
		else
			remote="no-remote"
		fi
	fi

	pr="$(lookup_pr "$branch")"

	if [ "$locked" = "yes" ]; then
		bucket="keep-locked"
	else
		case "$dirty" in
		wip:*|scratch:*)
			bucket="hold-wip"
			;;
		*)
			case "$pr" in
			*/open|*/draft)
				bucket="hold-open-pr"
				;;
			*/merged)
				bucket="safe-squash-merged"
				;;
			*)
				if [ "$merged" = "YES" ]; then
					bucket="safe-merged"
				else
					bucket="needs-review"
				fi
				;;
			esac
			;;
		esac
	fi

	printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
		"$size" "$age" "$merged" "$dirty" "$remote" "$pr" "$locked" "$bucket" "$branch_disp" "$wt" >> "$rows_tmp"
}

while IFS= read -r line || [ -n "$line" ]; do
	case "$line" in
	"worktree "*)
		emit_worktree "$current_wt" "$current_locked"
		current_wt="${line#worktree }"
		current_locked="no"
		;;
	locked|locked\ *)
		current_locked="yes"
		;;
	"")
		emit_worktree "$current_wt" "$current_locked"
		current_wt=""
		current_locked="no"
		;;
	esac
done < <(git worktree list --porcelain; echo "")

if [ -s "$rows_tmp" ]; then
	if sort -h /dev/null >/dev/null 2>&1; then
		sort -t$'\t' -k1,1 -rh "$rows_tmp"
	else
		sort -t$'\t' -k1,1 -r "$rows_tmp"
	fi
else
	echo "# 0 linked secondary worktrees found"
fi
