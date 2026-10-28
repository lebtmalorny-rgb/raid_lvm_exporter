# Каталог метрик

Все собственные метрики имеют label `host`: имя inventory, а при его отсутствии
hostname из system collector. PID, cmdline, container ID и полный список пакетов
не попадают в labels. Диагностические списки доступны через JSON API.

| Семейство (prefix `kolla_host_`) | Тип / единицы | Дополнительные labels | Источник |
|---|---|---|---|
| exporter_build_info | gauge, 1 | version | пакет exporter |
| info | gauge, 1 | nodename, os_id, os_version, kernel | system |
| target_info | gauge, 1 | source, target | явное отображение имён/targets |
| boot_time_seconds | gauge, Unix seconds | — | host proc/stat |
| collector_enabled/required/supported/success/stale | gauge, 0/1 | collector | scheduler |
| collector_duration_seconds | gauge, seconds | collector | scheduler |
| collector_last_success_timestamp_seconds | gauge, Unix seconds | collector | scheduler |
| collector_snapshot_age_seconds | gauge, seconds | collector | monotonic clock |
| collector_skipped | gauge, records | collector | последний цикл |
| collector_runs_total/errors_total | counter, attempts | collector | scheduler; partial считается ошибкой |
| packages_total | gauge, packages | manager | dpkg/RPM snapshot |
| package_info | gauge, 1 | name, version, architecture | только package allowlist |
| processes | gauge, processes | — | proc |
| process_group_processes/threads | gauge, count | group | proc, заданные группы |
| process_group_rss_bytes/virtual_bytes | gauge, bytes | group | proc; RSS суммы могут повторно учитывать shared pages |
| process_group_cpu_ratio | gauge, CPU cores | group | delta ticks / monotonic seconds; может быть больше 1 |
| containers | gauge, count | state | runtime list(all=true) |
| container_state | gauge, 1 | name, state | runtime; текущие names, без container IDs |
| cpu_online | gauge, CPU count | — | sysfs |
| numa_cpus | gauge, CPU count | node | sysfs |
| dmi_info | gauge, 1 | vendor, product, bios_vendor, bios_version | sysfs; доступные поля |

Метрики значений удаляются после двух интервалов без полного успешного сбора.
Служебные метрики остаются. `success` отражает последний цикл, а возраст — последний
полный успешный снимок. Disabled/unsupported/pending не считаются успешным нулём.
Отсутствующее поле не порождает фиктивную метрику. `packages_total` — gauge несмотря
на суффикс: это размер установленного набора, который может уменьшаться.

Для проверки: exposition parser в tests/test_service.py, collector fixtures,
JSON schema и HTTP tests. Каталог внешних sources дополняется вместе с monitoring
profiles и привязывается к версиям в versions.json.
