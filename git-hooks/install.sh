#!/bin/sh

# A one-per-checkout installer for the git hooks.
# Git doesn't allow the repository to define its own hooks, so every checkout must be configured manually.

set -eu

usage() {
    echo "Usage: $0 [-f|--force]"
}

die() {
    echo "error: $*" >&2
    exit 1
}

force=false
for arg in "$@"; do
    case "$arg" in
        -f|--force) force=true ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "unknown argument: $arg" ;;
    esac
done

# Target the repository containing this script, not the one we're called from.
unset CDPATH GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
repo_root=$(git -C "$script_dir" rev-parse --show-toplevel)
# A relative hooks path is relative to the root of the working tree.
cd -- "$repo_root"

source_hook=$script_dir/pre-commit
[ -f "$source_hook" ] || die "no hook to install at $source_hook"

# Asking git handles worktrees (which share the main repository's hooks) and core.hooksPath.
hooks_dir=$(git rev-parse --git-path hooks)
target_hook=$hooks_dir/pre-commit

# Git ignores a hook that isn't executable, so matching content alone isn't enough.
if [ -x "$target_hook" ] && cmp -s -- "$source_hook" "$target_hook"; then
    echo "Already installed: $target_hook"
    exit 0
fi

# -L also catches a dangling symlink, which -e reports as missing.
if [ -e "$target_hook" ] || [ -L "$target_hook" ]; then
    [ "$force" = true ] || die "$target_hook already exists, use --force to overwrite it"
    # Remove first, so that cp doesn't write through a symlink.
    rm -f -- "$target_hook"
fi

mkdir -p -- "$hooks_dir"
cp -- "$source_hook" "$target_hook"
chmod +x -- "$target_hook"

echo "Installed $target_hook"
