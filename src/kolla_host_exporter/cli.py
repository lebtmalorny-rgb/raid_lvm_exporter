import argparse
import json
import signal
import ssl
import sys
import threading
import urllib.request

from . import __version__
from .config import load
from .http import make_server
from .scheduler import Scheduler, SnapshotStore


def main(argv=None):
    parser = argparse.ArgumentParser(description="Kolla host inventory exporter")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", default="/etc/host-exporter/config.yml")
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = load(args.config)
        if args.check_config:
            print("Configuration valid")
            return 0
        if args.healthcheck:
            http = config["http"]
            host = http["listen"]
            if host == "0.0.0.0":
                host = "127.0.0.1"
            elif host == "::":
                host = "::1"
            host = "[" + host + "]" if ":" in host else host
            context = ssl.create_default_context(cafile=http["tls_cert"]) if http["tls_cert"] else None
            url = ("https" if context else "http") + "://" + host + ":" + str(http["port"]) + "/readyz"
            with urllib.request.urlopen(url, context=context, timeout=3) as response:
                return 0 if response.status == 200 else 1
        store = SnapshotStore(config)
        scheduler = Scheduler(config, store)
        server = make_server(config, store)
    except Exception as error:
        print(json.dumps({"error": "startup_failed", "type": type(error).__name__}), file=sys.stderr)
        return 1

    def shutdown(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, shutdown)
    scheduler.start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        scheduler.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
