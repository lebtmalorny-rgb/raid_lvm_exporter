"""Summarize saved StorCLI JSON reports without consulting the current host."""

import argparse
import json
from pathlib import Path
import sys

from storcli_capture import CaptureError, read_report_file
from storcli_parser import parse_reports


def main(argv=None):
    parser = argparse.ArgumentParser(prog="acceptance.sh storcli-report", description=__doc__)
    parser.add_argument("controllers", metavar="CONTROLLERS", type=Path, help="JSON from /call show all J")
    parser.add_argument("volumes", metavar="VOLUMES", type=Path, help="JSON from /call/vall show all J")
    args = parser.parse_args(argv)
    try:
        report = parse_reports(read_report_file(args.controllers), read_report_file(args.volumes))
    except CaptureError as exc:
        report = {"status": "unavailable", "items": [], "errors": [{"reason": exc.code}]}
    for controller in report["items"]:
        for volume in controller["volumes"]:
            volume.pop("naa", None)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
