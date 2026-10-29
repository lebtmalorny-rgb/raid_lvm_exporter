"""Read-only endpoint acceptance; never print credentials or inventory contents."""
import argparse
import ipaddress
import json
from pathlib import Path
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

from prometheus_client.parser import text_string_to_metric_families


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("--expected-host")
    parser.add_argument("--ca-file")
    parser.add_argument("--metrics-token-file")
    parser.add_argument("--inventory-token-file")
    args = parser.parse_args(argv)
    address = urllib.parse.urlsplit(args.base_url)
    if address.scheme not in ("http", "https") or not address.hostname or address.username or address.password or address.path not in ("", "/") or address.query or address.fragment:
        parser.error("Expected plain HTTP(S) origin without credentials")
    try:
        loopback = ipaddress.ip_address(address.hostname).is_loopback
    except ValueError:
        loopback = False
    if (args.metrics_token_file or args.inventory_token_file) and address.scheme != "https" and not loopback:
        parser.error("TLS is required for tokens outside loopback")
    context = ssl.create_default_context(cafile=args.ca_file)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context), NoRedirect())

    def get(path, token_file=None, expected=200):
        headers = {}
        if token_file:
            token = Path(token_file).read_bytes().strip()
            if not 1 <= len(token) <= 4096 or any(x < 33 or x > 126 for x in token):
                raise ValueError("Invalid token file")
            headers["Authorization"] = "Bearer " + token.decode("ascii")
        request = urllib.request.Request(args.base_url.rstrip("/") + path, headers=headers)
        try:
            response = opener.open(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            if response.status != expected:
                raise ValueError(f"{path}: HTTP {response.status}, expected {expected}")
            payload = response.read(8 * 1024 * 1024 + 1)
            if len(payload) > 8 * 1024 * 1024:
                raise ValueError("Response exceeds acceptance limit")
        return payload

    try:
        get("/healthz")
        ready = json.loads(get("/readyz"))
        if ready.get("ready") is not True:
            raise ValueError("Required collectors are not ready")
        families = list(text_string_to_metric_families(get("/metrics", args.metrics_token_file).decode()))
        info = [sample for family in families for sample in family.samples if sample.name == "kolla_host_info"]
        if len(info) != 1 or (args.expected_host and info[0].labels.get("host") != args.expected_host):
            raise ValueError("Expected host identity not found")
        if args.metrics_token_file:
            get("/metrics", expected=401)
        if args.inventory_token_file:
            get("/api/v1/inventory", expected=401)
            inventory = json.loads(get("/api/v1/inventory?section=system", args.inventory_token_file))
            if inventory.get("schema_version") != 1 or inventory.get("status") != "success":
                raise ValueError("Inventory system snapshot unavailable")
        else:
            get("/api/v1/inventory", expected=404)
        print("PASS: HTTP, readiness, metrics, identity and inventory access policy")
        return 0
    except Exception as error:
        # Network exception text can contain sensitive addresses; keep fixed output.
        print("FAIL: endpoint acceptance (" + type(error).__name__ + ")", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
