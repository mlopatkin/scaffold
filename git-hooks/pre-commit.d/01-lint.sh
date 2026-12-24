#!/bin/sh

# Runs lint.py on the staged text files. Git runs hooks from the root of the working tree.
# HOOKS_SOURCE_DIR is set by the pre-commit script.

# "python3" may be missing or be a non-working stub on Windows.
python=python3
"$python" -c '' >/dev/null 2>&1 || python=python

# git grep -I narrows the staged files down to the non-binary ones. Without the check for "$#" it
# would list the whole repository when nothing is staged.
git diff --cached --diff-filter=ACMR --name-only -z |
    xargs -0 sh -c '[ "$#" -eq 0 ] || git --literal-pathspecs grep --cached -I -z --name-only -e "" -- "$@" || true' sh |
    xargs -0 "$python" "${HOOKS_SOURCE_DIR:?}/lint/lint.py" --ignored-files-list .nolint --files
