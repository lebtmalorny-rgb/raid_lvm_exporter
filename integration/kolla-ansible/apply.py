#!/usr/bin/env python3
"""Apply one pinned integration patch, atomically and without resetting user files."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--reverse", action="store_true")
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args(argv)
    here = Path(__file__).resolve().parent
    manifest = json.loads((here / "manifest.json").read_text())
    patch = here / manifest["patch"]
    if hashlib.sha256(patch.read_bytes()).hexdigest() != manifest["patch_sha256"]:
        parser.exit(1, "Patch checksum mismatch\n")

    def git(*words):
        return subprocess.run(["git", "-C", str(args.checkout.resolve()), *words],
                              capture_output=True, text=True)

    head = git("rev-parse", "HEAD")
    if head.returncode or head.stdout.strip() != manifest["base_commit"]:
        parser.exit(1, "Wrong base revision; expected " + manifest["base_commit"] + "\n")
    forward = git("apply", "--check", str(patch))
    backward = git("apply", "--reverse", "--check", str(patch))
    if forward.returncode and backward.returncode:
        parser.exit(1, "Patch conflict or partial application; no files changed\n" + forward.stderr)
    applied = backward.returncode == 0
    if args.check:
        state = "already_applied" if applied else "applicable"
    elif args.apply and applied:
        state = "already_applied"
    elif args.reverse and not applied:
        state = "already_reversed"
    else:
        flags = ["--reverse"] if args.reverse else []
        result = git("apply", *flags, str(patch))
        if result.returncode:
            parser.exit(1, result.stderr)
        state = "reversed" if args.reverse else "applied"
    print(json.dumps({"state": state, "base_commit": manifest["base_commit"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
