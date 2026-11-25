Проверки ниже относятся к baseline 0.1.0. Для 0.2.0 см. [сетевое расширение](network-validation.md). Для 0.3.0 см. [проверку дисковой диагностики](disk-diagnostics.md#проверка-030). Для 0.4.0 см. [испытание LVM thin pool в Linux](thin-pools.md#проверка-040). Испытания RAID1 приведены в [описании mdraid](mdraid.md#испытание-в-linux).

# Проверки поставки

Дата: 2026-10-29. Среда разработки: macOS/aarch64, Python 3.11, Docker Desktop.
Upstream revisions и версии — `versions.json`. Сервисный код проверяется Linux
fixtures; это не замер на compute и не приёмка облака.

Финальный прогон после независимого review: **58 passed in 33.63s**.
Wheel и sdist собраны; wheel установлен и CLI проверен в отдельном окружении.
Документированный bootstrap повторно выполнен успешно. Все 16 изменённых файлов
совпали с установленными data files Kolla-Ansible.

Выполнено:

- Python tests: collectors, PID reuse, package parsing, bounded results, isolated
  timeout/recovery, stale/partial semantics, Prometheus exposition, HTTP/TLS/token,
  inventory schema/pagination, response limit, read-only acceptance script.
- Native Kolla image discovery и template generation для Ubuntu/Debian/Rocky ×
  x86_64/aarch64.
- Настоящая сборка Ubuntu24.04/aarch64 через pinned Kolla. Image test tag:
  `kolla-host-exporter-test/prometheus-host-exporter:2025.1-0.1.0`.
  После исправлений review образ пересобран: image ID
  `sha256:e6ecbfc5a658ef79b8c7b84b67f7d85c7f8752c6d337e82d2ca015554ff0951e`.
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
Повторяемая основная проверка — `tools/verify.sh`. [Независимое review](review.md)
нашло два Important замечания; оба воспроизведены тестами и исправлены.
Build logs остаются локально
в `artifacts/`, не включаются в архив исходников.
