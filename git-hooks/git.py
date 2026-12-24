"""
Git helpers shared by the hooks installer and the project kick-off script.
"""

import os
import subprocess
from pathlib import Path

# These would redirect git away from the requested repository, e.g. when called from a hook.
_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")


class Git:
    """Git in the repository with the given root."""

    def __init__(self, root):
        self.root = Path(root).resolve()

    @classmethod
    def containing(cls, directory):
        """Finds the repository that the directory belongs to."""
        return cls(cls(directory)("rev-parse", "--show-toplevel"))

    def __call__(self, *args):
        """Runs a git command and returns its output."""
        env = {k: v for k, v in os.environ.items() if k not in _LOCATION_VARS}
        output = subprocess.check_output(["git", "-C", str(self.root), *args], env=env)
        return os.fsdecode(output).rstrip("\r\n")

    def list_files(self, *pathspecs):
        """
        Lists the files that aren't gitignored, whether they are committed already or not. The paths
        are relative to the root.
        """
        listing = self("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                       *pathspecs)
        # A tracked file may be deleted locally.
        return sorted({Path(n) for n in listing.split("\0") if n and (self.root / n).is_file()})
