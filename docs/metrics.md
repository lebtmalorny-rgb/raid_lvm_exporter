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
JSON schema и HTTP tests. Версии внешних sources зафиксированы в versions.json.

## Внешние источники

Общие labels Prometheus: `job`, `instance`. Идентичность связывается через
`kolla_host_target_info{host,source,target}`, а не сравнением случайно совпавших
hostname. `instance` может быть IPv6 endpoint или операторским instance label.
Если у вас переопределён `prometheus_target_address`, задайте соответствующие
`host.node_instance`, `libvirt_instance`, `cadvisor_instance` в host override.

| Источник | Семейства | Тип, единицы / основные labels |
|---|---|---|
| Node 1.8.2 | node_cpu_seconds_total; node_load1/5/15 | counter seconds / cpu,mode; gauge load |
| Node | node_memory_MemTotal_bytes, MemAvailable_bytes, SwapTotal_bytes, SwapFree_bytes | gauge bytes |
| Node | node_boot_time_seconds; node_pressure_cpu_waiting_seconds_total | gauge Unix seconds; counter seconds |
| Node | node_filesystem_size_bytes, avail_bytes | gauge bytes / device,mountpoint,fstype |
| Node | node_disk_read_bytes_total, written_bytes_total; reads_completed_total, writes_completed_total | counter bytes/operations / device |
| Node | node_network_receive_bytes_total, transmit_bytes_total, receive_errs_total, transmit_errs_total | counter bytes/errors / device |
| Node | node_systemd_unit_state | gauge 0/1 / name,state,type; optional collector |
| Node | node_fibrechannel_link_failure_total, loss_of_signal_total, invalid_crc_total | counter / fc_host; optional hardware |
| OpenStack 1.7.0 | openstack_nova_vcpus_available, vcpus_used; running_vms | gauge count / hostname,availability_zone,aggregates |
| OpenStack | openstack_nova_memory_available_bytes, memory_used_bytes, local_storage_available_bytes, local_storage_used_bytes, free_disk_bytes | gauge bytes / hostname,availability_zone,aggregates |
| OpenStack | openstack_nova_agent_state | gauge 0/1 / id,hostname,service,adminState,zone,disabledReason |
| Libvirt 2.2.0 | libvirt_domain_info_cpu_time_seconds_total; info_virtual_cpus | counter seconds; gauge vCPUs / domain |
| Libvirt | libvirt_domain_info_memory_usage_bytes, memory_stats_usable_bytes, memory_stats_current_balloon_bytes | gauge bytes / domain |
| Libvirt | libvirt_domain_info_state; domain_openstack_info | gauge state / domain,state_desc; info / domain,instance_id,instance_name,project_id,... |
| Libvirt | libvirt_domain_block_stats_read_bytes_total, write_bytes_total | counter bytes / domain,target_device |
| Libvirt | libvirt_domain_interface_stats_receive_bytes_total, transmit_bytes_total | counter bytes / domain,target_device |
| cAdvisor 0.49.2 | container_cpu_usage_seconds_total; container_memory_working_set_bytes | counter seconds / cpu,id,name; gauge bytes / id,name |
| cAdvisor | container_network_receive_bytes_total, transmit_bytes_total; container_fs_reads_bytes_total, writes_bytes_total | counter bytes / interface or device,id,name |
| IPMI 1.10.1 | ipmi_up; ipmi_temperature_celsius; ipmi_fan_speed_rpm; ipmi_dcmi_power_consumption_current_watts; ipmi_sensor_state | gauges: success / collector; Celsius,RPM,W,state / id,name where applicable |
| SMART 0.12.0 | smartctl_device_temperature; smartctl_device_smart_status; smartctl_device_smartctl_exit_status | gauges Celsius / device,temperature_type; bool / device; bitmask / device |
| Redfish/multipath | up{job="host-optional",source="redfish" or "multipath"} | gauge endpoint availability; device metric schema depends on selected implementation |

В строках таблицы сокращённые имена наследуют prefix первого имени, например
`memory_used_bytes` в OpenStack — `openstack_nova_memory_used_bytes`.

Nova capacity не является фактической загрузкой Linux. `memory_available_bytes`
этого exporter — полная ёмкость из Nova, не `MemAvailable`. Для legacy hypervisor
fields используется compute microversion 2.87: начиная с 2.88 поля удалены из API.
Проверьте доступность 2.87 в облаке; его отсутствие требует другой схемы capacity.
Nova service host и hypervisor_hostname могут различаться: `host.nova_name` должен
совпадать с label capacity series; service state проверяется отдельно в Explore.
Guest usable RAM требует balloon stats; отсутствие метрики не означает нулевую RAM.
`rate(cpu_seconds_total)` — занятые ядра, не проценты без нормировки по vCPU.

Node требует host proc/sys/FS mounts штатной роли. Libvirt — read-only socket и
разрешения libvirt. cAdvisor поставляется штатной ролью для Docker; Podman resource
metrics этим комплектом не подтверждены. SMART требует доступа к устройствам,
IPMI — доступа к BMC. Подробнее: [optional profiles](../monitoring/profiles/README.md).

Проверка: PromQL dashboard parsing, реальные promtool rule fixtures с несовпадающими
именами и IPv6; на стенде дополнительно сверить `/metrics` именно этих версий.
Fixtures синтетические, не выгрузка с реального облака.

Первичные описания: [Node](https://github.com/prometheus/node_exporter/tree/v1.8.2/collector),
[Nova exporter](https://github.com/openstack-exporter/openstack-exporter/blob/v1.7.0/exporters/nova.go),
[Libvirt](https://github.com/inovex/prometheus-libvirt-exporter/tree/v2.2.0),
[cAdvisor](https://github.com/google/cadvisor/blob/v0.49.2/docs/storage/prometheus.md),
[IPMI](https://github.com/prometheus-community/ipmi_exporter/blob/v1.10.1/docs/metrics.md),
[SMART](https://github.com/prometheus-community/smartctl_exporter/blob/v0.12.0/metrics.go).

## Дисковая диагностика 0.3.0

Для метрик заполнения и режима пулов device-mapper см. [профиль LVM thin pool версии 0.4.0](thin-pools.md).

| Метрика host exporter | Метки помимо `host` | Значение |
|---|---|---|
| `kolla_host_disk_expected_info` | `model_name, serial_number` | 1 для каждого ожидаемого SSD из конфигурации узла, включая периоды недоступности Linux-топологии |
| `kolla_host_disk_consumer_info` | `consumer, mountpoint, device` | 1 для актуальной связи с локальным устройством. Для NVMe дополнительно публикуется имя контроллера для сопоставления со SMART |
| `kolla_host_disk_consumer_status` | `consumer, status` | 1 для текущего результата поиска. `mapped` означает успешную привязку, `unavailable` — отсутствие актуального снимка |

Источники SMART и Node сохраняют свои исходные метрики. [Профиль SSD и правила оповещения](disk-diagnostics.md).

## Network extension 0.2.0

`kolla_host_network_*` — выбранные interfaces, intent, source quality и состояние.
`kolla_host_bond_*` — Linux/OVS topology, members, policy, LACP и local forwarding.
`kolla_host_ovs_*` — OVS topology, allowlisted counters и независимые source statuses.
Общие labels host/backend предотвращают смешивание Linux и OVS сущностей.
Recording families `kolla_host_net:*` связывают Node target с host и блокируют
rates при неполном окне качества. Полный контракт и эксплуатация: [network](network-diagnostics.md).

Состояния и состав Linux RAID, ход восстановления и привязка к путям сервисов описаны в [профиле mdraid](mdraid.md).

Состояния виртуальных дисков и слотов аппаратного RAID, доступность StorCLI, время последнего успешного опроса и метки сервисов описаны в [профиле MegaRAID](megaraid.md).
