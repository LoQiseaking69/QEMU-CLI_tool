"""Thin wrapper that locates and executes the bundled qemu-set.sh script."""

import os
import subprocess
import sys


def _script_path() -> str:
    """Return the absolute path to the bundled qemu-set.sh."""
    return os.path.join(os.path.dirname(__file__), "qemu-set.sh")


def main() -> None:
    """Launch qemu-set.sh, forwarding all CLI arguments and the exit code."""
    script = _script_path()
    result = subprocess.run(
        ["bash", script] + sys.argv[1:],
        stdin=sys.stdin,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    sys.exit(result.returncode)
