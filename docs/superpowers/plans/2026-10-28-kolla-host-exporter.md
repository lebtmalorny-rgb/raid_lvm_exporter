# Kolla host exporter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Deliver a tested source, Kolla image and Kolla-Ansible deployment kit for host diagnostics and the agreed monitoring categories.

**Architecture:** A local exporter publishes cached host inventory and bounded Prometheus metrics. Existing exporters retain OS, cloud and VM measurements. A native Kolla image and a revision-checked Kolla-Ansible patch deploy the service and connect monitoring.

**Tech Stack:** Python 3.9+, prometheus_client, PyYAML, pytest, Jinja2, Kolla/Kolla-Ansible stable/2025.1, Prometheus, Grafana.

**Spec:** `docs/superpowers/specs/2026-10-28-kolla-host-exporter-design.md`

## Global Constraints

- Image `prometheus-host-exporter`, container `prometheus_host_exporter`, metrics prefix `kolla_host_`.
- Native Kolla `prometheus-base`, `kolla_start`, `config_files`; no runtime installation.
- Source and dependency versions pinned; image templates Ubuntu 24.04/Debian 12/Rocky 9, x86_64/aarch64.
- Required collector system; processes/hardware/packages optional; containers explicit opt-in.
- Fast interval 30 s/deadline 5 s; slow interval 300 s; packages deadline 30 s; stale after two intervals.
- Inventory disabled by default; network inventory requires TLS and bearer token; bounded GET API.
- Port 9188; feature disabled by default; compute group by default; no privileged container.
- No changes to original ITkey artifacts, production cluster or remote registry.
- Runtime claims only for checks actually performed; Linux/cloud acceptance supplied separately.

## Review Focus

- PID reuse/comm parsing and changing processes must not corrupt CPU accounting (Task 1).
- Hung/partial collectors must not block HTTP or advance last-success (Task 2).
- Socket read-only bind does not restrict runtime API; enforce fixed GET operations and document privilege (Tasks 1, 4).
- Nonmatching inventory/Nova/OS names and IPv6 must not join unrelated metrics (Tasks 4, 5).
- Patch apply/reverse must reject wrong revisions and preserve unrelated changes (Task 4).

## File Structure

`src/kolla_host_exporter/{config,model,scheduler,metrics,http,cli}.py` owns configuration,
snapshot lifecycle, scheduling, exposition and HTTP. `collectors/{system,hardware,
packages,processes,containers}.py` are independent read-only data sources.
`tests/` exercises these public boundaries with temporary Linux trees and real HTTP.
`kolla/` contains image template and build config. `integration/kolla-ansible/` holds
patch, manifest and installer. `monitoring/` holds rules, dashboard, optional profiles
and versioned fixtures. `docs/` and `tools/` carry operator procedures and verification.

### Task 1: Collector contract and host data

**Files:** `pyproject.toml`, `src/kolla_host_exporter/{__init__,model,config}.py`,
`src/kolla_host_exporter/collectors/*.py`, `tests/test_collectors.py`, `tests/test_config.py`.

**Interfaces:** `collect(config: dict, previous: dict | None) -> Result` per collector;
Result has data, partial, skipped and supported. Config explicitly names root paths,
interval/deadline and enabled/required; no arbitrary commands or HTTP-selected paths.

- [ ] Write tests for host identity from fixture root, unavailable mandatory OS data,
  DMI/NUMA topology, dpkg installed-only multiarch, RPM epoch/release, comm containing
  spaces/parentheses, PID reuse, process grouping and stopped runtime containers.
- [ ] Run `pytest tests/test_collectors.py tests/test_config.py -q`; expect missing feature failure.
- [ ] Implement parsers and read-only collectors; enforce sizes, fixed subprocess argv,
  timeout, restricted GET routes and package allowlist. Invalid configuration fails early.
- [ ] Run the full suite; expect all implemented boundary tests pass.
- [ ] Commit collector/package/config unit.

### Task 2: Snapshot scheduling, metrics and HTTP service

**Files:** `src/kolla_host_exporter/{scheduler,metrics,http,cli}.py`,
`tests/test_service.py`, `tests/test_http.py`, `schemas/inventory-v1.schema.json`.

**Interfaces:** `SnapshotStore.update(name, result, now)` / `fail(name, code, now)`;
`SnapshotStore.view(now)` produces immutable snapshots. Metrics consume this view.
HTTP routes consume the same view. Scheduler independently runs bounded collectors.

- [ ] Write time-controlled tests: stale at two intervals, missing required readiness,
  optional failure, partial does not advance success, deadline termination and recovery.
- [ ] Write real HTTP tests: concurrent metrics, no collector on scrape, pagination with
  snapshot ID, unsupported paths, absent/incorrect token, HTTP inventory config rejection,
  TLS accepted connection, response/request limits, safe errors.
- [ ] Run focused tests; expect missing scheduler/service behavior.
- [ ] Implement isolated timed collector execution, bounded HTTP workers, snapshot store,
  metrics via prometheus_client, CLI validation and graceful shutdown.
- [ ] Run the full suite and JSON schema/exposition validation; expect pass.
- [ ] Commit runtime unit.

### Task 3: Kolla image and reproducible build

**Files:** `kolla/docker/prometheus-host-exporter/Dockerfile.j2`,
`kolla/kolla-build.conf.example`, `tools/build-image.sh`, `tests/test_image.py`,
`versions.json`, `requirements*.txt`.

**Interfaces:** package installs `kolla-host-exporter`; source archive name matches image;
external template inherits prometheus-base; commands use pinned Kolla checkout/venv.

- [ ] Write rendering tests using real Kolla templates/macros to validate dependency graph,
  correct binary/config paths, package mapping and absence of runtime package installation.
- [ ] Run before template exists; expect failure.
- [ ] Implement template, pinned local/archive sources, wheelhouse build support and wrapper.
- [ ] Run Kolla list/dependency/template commands across three distros/two architectures;
  attempt a real Linux container build/run when Docker is available. Record exact limits.
- [ ] Commit image unit.

### Task 4: Native Kolla-Ansible integration

**Files:** `integration/kolla-ansible/{manifest.json,host-exporter.patch,apply.py}`,
`examples/{globals.yml,multinode,host-exporter.yml}`, `tests/test_integration.py`.

**Interfaces:** new prometheus service uses native common tasks and config_files;
upstream revisions in manifest; `apply.py --check|--apply|--reverse CHECKOUT`.

- [ ] Test installer against temporary git checkout: exact revision success, idempotence,
  wrong revision failure, reverse preserving unrelated edits and no partial application.
- [ ] Test generated configs for Docker/Podman, collectors off, inventory TLS/token,
  IPv6, host overrides, source maps, socket access, healthcheck and disabled service.
- [ ] Run focused suite before implementation; expect failure.
- [ ] Create patch extending prometheus service/defaults/group vars/inventory/config/prechecks/
  handlers/scrape and implement guarded apply/reverse. Use config overrides for collectors.
- [ ] Run patch replay and native Ansible syntax/genconfig using fixtures; full suite pass.
- [ ] Commit integration unit.

### Task 5: Monitoring profiles and visualisation

**Files:** `monitoring/{host-exporter.rules.yml,rules.test.yml,host-overview.json}`,
`monitoring/profiles/*`, `monitoring/fixtures/*`, `docs/metrics.md`, `tests/test_monitoring.py`.

**Interfaces:** own metric names and identity mapping are shared with Task 2/4. Stock
metric families refer to pinned exporters and have source-specific instance/host labels.

- [ ] Define catalogue (type/unit/labels/source/limits/check) before adding metric families.
- [ ] Write rules tests for collector failure/stale, down, unexpected restart and resource
  conditions, including no-data optional source. Test IPv6/different-name dashboard queries.
- [ ] Run checks before rules/dashboard exist; expect failure.
- [ ] Add Grafana dashboard, alert/recording rules, full/optional profiles including bounded
  runtime proxy, BMC, SMART/FC/multipath integration, exact upstream metric catalogue.
- [ ] Run promtool check config/rules and rule tests; validate dashboard JSON/selectors.
- [ ] Commit monitoring unit.

### Task 6: Operator delivery and acceptance

**Files:** `README.md`, `docs/{build,deploy,acceptance,validation}.md`,
`tools/{verify,acceptance}.sh`, release archive/checksum tooling.

**Interfaces:** use commands and artifacts implemented in Tasks 1–5, no unimplemented examples.

- [ ] Document build/install/registry/deploy/reconfigure/upgrade/rollback, offline prerequisites,
  socket/TLS permissions, support matrix and field troubleshooting in Russian.
- [ ] Supply a read-only runtime acceptance script; deployment changes remain explicit commands.
- [ ] Run full pytest, package build/install, template/replay/config/rules checks and HTTP smoke.
- [ ] Record passed versus unperformed checks and known limits; produce source release tarball.
- [ ] Commit final delivery and request one independent whole-project review; fix material
  findings with regression tests, run final verification and report exact deliverables.
