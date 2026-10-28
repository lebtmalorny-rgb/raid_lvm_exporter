import os
import re
import time
from pathlib import Path

from .common import read, bounded


def parse_stat(text, ticks, page_size):
    left, right = text.index("("), text.rindex(")")
    pid = int(text[:left].strip())
    fields = text[right + 2:].split()
    if len(fields) < 22:
        raise ValueError("invalid_proc_stat")
    return {"pid": pid, "name": text[left + 1:right], "state": fields[0],
            "cpu_seconds": (int(fields[11]) + int(fields[12])) / ticks,
            "threads": int(fields[17]), "start_ticks": int(fields[19]),
            "virtual_bytes": int(fields[20]), "rss_bytes": int(fields[21]) * page_size}


def collect(config, previous=None):
    now = time.monotonic()
    previous = previous or {}
    elapsed = now - previous.get("sample_time", now)
    prior = previous.get("processes", {})
    root = Path(config["paths"]["proc"])
    ticks, pages = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")
    patterns = config.get("collectors", {}).get("processes", {}).get("groups", {})
    compiled = [(name, [re.compile(p) for p in values]) for name, values in patterns.items()]
    items, states, groups, skipped = [], {}, {}, 0
    maximum = config.get("limits", {}).get("max_records", 10000)
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.name.isdigit():
            continue
        if len(items) >= maximum:
            skipped += 1
            continue
        try:
            p = parse_stat(read(entry / "stat", config), ticks, pages)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, IndexError):
            skipped += 1
            continue
        key = f'{p["pid"]}:{p["start_ticks"]}'
        old = prior.get(key)
        p["cpu_ratio"] = max(0, (p["cpu_seconds"] - old) / elapsed) if old is not None and elapsed > 0 else 0.0
        group = next((name for name, regs in compiled if any(r.fullmatch(p["name"]) for r in regs)), "other")
        g = groups.setdefault(group, {"name": group, "processes": 0, "threads": 0,
                                      "rss_bytes": 0, "virtual_bytes": 0, "cpu_ratio": 0.0})
        g["processes"] += 1
        for k in ("threads", "rss_bytes", "virtual_bytes", "cpu_ratio"):
            g[k] += p[k]
        states[key] = p["cpu_seconds"]
        items.append(p)
    items.sort(key=lambda p: p["pid"])
    result = bounded(items, config, groups=sorted(groups.values(), key=lambda x: x["name"]))
    result.skipped += skipped
    result.partial = bool(result.skipped)
    result.state = {"sample_time": now, "processes": states}
    return result
