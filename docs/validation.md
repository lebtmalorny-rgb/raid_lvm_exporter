# Проверки поставки

Дата: 2026-10-29. Среда разработки: macOS/aarch64, Python 3.11, Docker Desktop.
Upstream revisions и версии — `versions.json`. Сервисный код проверяется Linux
fixtures; это не замер на compute и не приёмка облака.

Основной прогон до независимого review: **55 passed**. Wheel и sdist собраны.

Выполнено:

- Python tests: collectors, PID reuse, package parsing, bounded results, isolated
  timeout/recovery, stale/partial semantics, Prometheus exposition, HTTP/TLS/token,
  inventory schema/pagination, response limit, read-only acceptance script.
- Native Kolla image discovery и template generation для Ubuntu/Debian/Rocky ×
  x86_64/aarch64.
- Настоящая сборка Ubuntu24.04/aarch64 через pinned Kolla. Image test tag:
  `kolla-host-exporter-test/prometheus-host-exporter:2025.1-0.1.0`.
  Native `kolla_start`/`kolla_set_configs`, readyz, metrics и CLI healthcheck
  проверены на скопированных Linux fixtures. Docker Desktop bind-mount попытка
  зависла до старта; её контейнер удалён, smoke повторён через `docker cp`.
- Patch replay/check/apply twice/reverse, wrong revision, conflict without partial
  application и сохранение постороннего файла.
- Реальная роль Ansible config: Docker/Podman, IPv4/IPv6, enabled/disabled,
  common/host overrides, выключение источников и derived mounts. Конечный YAML
  проходит валидатор приложения. Полный template Prometheus проверен вместе
  с Alertmanager, TLS scrape options и promtool.
- Настоящий Kolla HAProxy image: разрешённый runtime GET и шесть запрещённых
  запросов; fake Unix backend получил только разрешённый запрос.
- Promtool 3.2.1: rules syntax + evaluator tests с IPv6, mapping имён, resource
  conditions, failed/stale/down/restart и отсутствующими optional sources;
  разбор всех PromQL expressions dashboard и optional scrape config.

Не выполнено:

- Linux host mounts и права на реальном гипервизоре; Rocky RPM DB runtime;
  Docker/Podman deploy/reconfigure/upgrade/rollback в облаке.
- Получение метрик от реальных Nova/libvirt/cAdvisor/BMC/SMART/SAN устройств;
  Redfish/multipath vendor schema; fault injection под рабочей нагрузкой.
- Визуальная проверка dashboard в Grafana и доставка alert notification.
- Полностью offline build; реальные образы Debian/Rocky и x86_64.

Это комплект для стендовой приёмки, а не заявление о production readiness.
Повторяемая основная проверка — `tools/verify.sh`; итоги финального прогона
фиксируются в release-отчёте и ответе поставки. Build logs остаются локально
в `artifacts/`, не включаются в архив исходников.
