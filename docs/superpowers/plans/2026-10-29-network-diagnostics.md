# Network Diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Deliver Linux/OVS bond diagnostics, Prometheus/Grafana monitoring and native Kolla deployment in one disabled-by-default kit.

**Architecture:** Node exporter retains kernel counters. Optional network/ovs collectors add bounded inventory and mode-aware policy. A separate Unix-only reader exposes a fixed OVS snapshot operation, using read-only JSON-RPC operations internally.

**Tech Stack:** Python 3.9+, existing PyYAML/prometheus-client, sysfs, OVS 3.3 JSON-RPC/unixctl, Prometheus, Grafana JSON, Kolla Jinja/Ansible.

**Spec:** [Approved design](../specs/2026-10-29-network-diagnostics-design.md). User approved 2026-10-29.

## Global Constraints

- network and ovs optional/disabled, interval 15 s, timeout 5 s; reader total deadline 4 s.
- At most 256 selected interfaces, 64 bonds, 4096 OVS rows plus global byte/record caps.
- No network modification, arbitrary commands, Docker API, shell invocation or CAP_NET_ADMIN addition.
- Missing/denied/unsupported/stale is unknown, never synthetic link-down or zero counter.
- OVSDB observation age does not prove producer freshness; runtime and database quality remain separate.
- First acceptance covers Linux active-backup/802.3ad and OVS kernel datapath; DPDK inventory only.
- Native Kolla lifecycle, pinned patch revision/checksum, preserve original archives and 0.1.0 kit.
- Implement in existing dedicated feature checkout; no external deployment or publication.

## Review Focus

- Hot-unplug or partial discovery must not fabricate absent expected interfaces (Task 1).
- Standby aggregator/fallback must not become false transport-down (Tasks 1/2).
- Trickled socket input and oversized OVS replies must obey absolute deadlines/caps (Task 2).
- Failed collection after prior success must suppress dependent health, including rate windows (Task 3).
- Enabling OVS without hardware must still mount sysfs, deliver reader and remove reader on disable (Task 4).

### Task 1: Linux topology, policy and configuration

**Files:** create `collectors/network.py`, `network_config.py`, `network_policy.py`, `tests/test_network.py`; modify `config.py`.

**Interfaces:** `collect(config, previous=None) -> Result` with data `{items, bonds, complete}`. Interface items contain name/kind/role/present/observed attributes/availability. Bonds contain backend/name/mode/members/counts/policy/optional local_forwarding_available. `evaluate_bond(bond, expected) -> dict` enriches a normalized bond; it never invents unknown values. `validate_network(config) -> None` validates lists, names, expectations and limits.

- [x] Write failing tests for healthy active-backup, failed spare, missing expected member, 802.3ad selected/standby, unknown fields, limits and invalid configuration. Literal expected counts: AB two up => eligible 2/local 1; one failed spare => eligible 1/local 1.
- [x] Run `.venv/bin/python -m pytest tests/test_network.py -q`; expect missing feature failures.
- [x] Implement bounded sysfs reads and mode-aware policy; only complete fresh enumeration establishes presence=0. Per-field availability records missing/denied/invalid/N/A; unavailable required member state suppresses exact count.
- [x] Run focused tests and config/service regression; expect PASS. Commit `feat: collect Linux ports and bond diagnostics`.

### Task 2: Fixed OVS reader and collector

**Files:** create `ovs_rpc.py`, `ovs_parser.py`, `network_reader.py`, `collectors/ovs.py`, `tests/test_ovs.py`, `tests/fixtures/ovs/`; modify `pyproject.toml`.

**Interfaces:** `snapshot(ovs_dir, deadline_seconds=4, max_bytes=4194304, max_rows=4096) -> dict` returns versioned normalized `{items,bonds,sources}`; source has success/reason/observed_at. `rpc(path, method, params, deadline, max_bytes)` is internal and only called with fixed operations. Reader serves only GET `/v1/ovs/snapshot`, no args/body, over Unix socket. `collect(config, previous=None) -> Result` applies expected policy and preserves per-source last-observation times in state.

- [x] Write failing tests using OVS 3.3 source-derived output and real temporary Unix servers: Bridge/Port/Interface joins, LACP bitmap/attachment, active-backup fallback, unknown versions, independent source failures, absent expected bond, strict GET and bounded/trickled replies.
- [x] Run `.venv/bin/python -m pytest tests/test_ovs.py -q`; expect missing modules/reader.
- [x] Implement direct JSON-RPC with total deadline and byte caps; no CLI dependency. Read fixed db.sock and daemon pid/control socket under configured trusted directory. Strict versioned runtime parsers; unrecognized output is unsupported.
- [x] Run focused and collector/service tests; expect PASS. Commit `feat: add constrained OVS snapshot reader and collector`.

### Task 3: Metrics, rules and dashboard

**Files:** create `network_metrics.py`, `monitoring/network.rules.yml`, `monitoring/network-rules.test.yml`, `monitoring/network-ports-bonds.json`, `tests/test_network_monitoring.py`; modify `metrics.py`, schema and host overview.

**Interfaces:** `emit_network_metrics(metric, config, entries, generated_at)` uses the existing metric callback and aggregates Linux/OVS into unique families. Source freshness and collection success gate derived values. Recording rules expose stable `kolla_host_net:*` series for dashboard and alerts, mapping Node instance to inventory host through target_info.

- [x] Write failing exposition/Promtool tests: no duplicate families, missing optional fields absent, retained stale snapshot cannot emit healthy policy, IPv6 joins, directional utilization, fallback warning separate from down, recovery inside rate window.
- [x] Run `.venv/bin/python -m pytest tests/test_network_monitoring.py -q`; expect missing implementation/artifacts.
- [x] Implement selected info/states/policy/counters, recording and alert rules. Dashboard has five rows, host/backend/bond/device/role filters, explicit unknown and separate RX/TX, links to overview. Add schema definitions for network/ovs items and source status without breaking v1 sections.
- [x] Run exposition tests, real promtool rule evaluation and parse all dashboard queries; expect PASS. Commit `feat: add network metrics alerts and Grafana dashboard`.

### Task 4: Native Kolla delivery, release and acceptance

**Files:** modify pinned integration patch/manifest, image as needed, release tooling/version/docs; create network example profile, operator guide and Linux acceptance steps; extend `test_integration.py`, `test_image.py` and acceptance tests.

**Interfaces:** Native service `prometheus-host-network-reader` uses a minimal child image of exporter with USER root (pinned kolla_container cannot set runtime UID) and fixed Unix socket; exporter remains prometheus. Network profile carries Node options and 15 s scrape/evaluation. Collector config determines reader lifecycle and conditional sysfs mount. Package release 0.2.0 retains previous release artifact.

- [x] Write failing integration tests applying patch to clean pinned checkout; render Docker/Podman enabled/disabled configurations and verify source mounts, reader command/user/socket permissions, no Docker socket and lifecycle stop on disable.
- [x] Run focused integration/image tests; expect absent reader/profile failures.
- [x] Implement Kolla templates/defaults/tasks, patch regeneration/checksum, safe upgrade from old patch documented, sample expected topology, metrics/operator docs and version bump. Include native pull/deploy/reconfigure/stop/rollback paths.
- [x] Run full suite, wheel build, Kolla template matrix and local image smoke where available; document hardware checks separately. Commit and build immutable 0.2.0 release archive/checksum.
- [x] Obtain one independent whole-change code review, fix important findings with regression tests, rerun affected/full checks. Report actual evidence and remaining Linux/hardware qualification.
