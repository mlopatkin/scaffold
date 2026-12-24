#!/bin/sh

# Fails unless core.autocrlf is false. Converting line endings breaks the hooks and the linter.

# "input" is a possible value too, so the option cannot be read as a boolean.
case "$(git config --get core.autocrlf | tr '[:upper:]' '[:lower:]')" in
    false|no|off|0) ;;
    *)
        echo "core.autocrlf must be false, run: git config core.autocrlf false" >&2
        exit 1
        ;;
esac
