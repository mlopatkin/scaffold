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

# Asking git handles worktrees (which share the main repository's hooks) and core.hooksPath.
hooks_dir=$(git rev-parse --git-path hooks)

# A hook consists of the script named after it and of the files in its ".d" directory.
# Calls the function $2 for every file of the hook $1, with the path relative to the hooks directory.
for_each_file() {
    "$2" "$1"
    for source in "$script_dir/$1.d"/*; do
        [ -f "$source" ] || continue
        "$2" "$1.d/${source##*/}"
    done
}

# Matching content alone isn't enough, the executability has to match too.
is_installed() {
    cmp -s -- "$script_dir/$1" "$hooks_dir/$1" || return 1
    if [ -x "$script_dir/$1" ]; then
        [ -x "$hooks_dir/$1" ]
    else
        [ ! -x "$hooks_dir/$1" ]
    fi
}

# -L also catches a dangling symlink, which -e reports as missing.
is_present() {
    [ -e "$1" ] || [ -L "$1" ]
}

conflicts=false
conflict() {
    if [ "$force" != true ]; then
        echo "$1 already exists" >&2
        conflicts=true
    fi
}

check_file() {
    target=$hooks_dir/$1
    if is_installed "$1"; then
        return
    fi
    if [ -d "$target" ] && [ ! -L "$target" ]; then
        die "$target is a directory"
    fi
    if is_present "$target"; then
        conflict "$target"
    fi
}

install_file() {
    target=$hooks_dir/$1
    if [ ! -x "$script_dir/$1" ]; then
        echo "warning: $1 is not executable, ${1%%.d/*} will not run it" >&2
    fi
    if is_installed "$1"; then
        echo "Already installed: $target"
        return
    fi
    # Remove first, so that cp doesn't write through a symlink.
    rm -f -- "$target"
    cp -- "$script_dir/$1" "$target"
    echo "Installed $target"
}

check_hook() {
    [ -f "$script_dir/$1" ] || die "no hook to install at $script_dir/$1"
    # Git ignores a hook that isn't executable.
    [ -x "$script_dir/$1" ] || die "$script_dir/$1 is not executable"
    target_d=$hooks_dir/$1.d
    if is_present "$target_d" && [ ! -d "$target_d" ]; then
        conflict "$target_d"
    fi
    for_each_file "$1" check_file
}

install_hook() {
    target_d=$hooks_dir/$1.d
    if [ ! -d "$target_d" ]; then
        rm -f -- "$target_d"
        mkdir -p -- "$target_d"
    fi
    for_each_file "$1" install_file
}

# Check everything before touching anything, to not leave a partial installation behind.
check_hook pre-commit
if [ "$conflicts" = true ] && [ "$force" != true ]; then
    die "nothing was installed, use --force to overwrite"
fi
install_hook pre-commit
