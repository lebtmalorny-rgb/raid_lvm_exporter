# Проверка сетевого расширения 0.2.0

Среда: macOS arm64, Docker Desktop Linux VM, Python 3.11 для development,
Ubuntu 24.04/aarch64 Kolla images. Проверки ниже локальные, не deployment в облако.

- Полный pytest: **100 passed** (50.40 s), включая реальные promtool 3.2.1
  evaluator fixtures, PromQL всех dashboard targets, конфигурацию и schema,
  Unix sockets, bounded RPC/deadlines и источники OVS.
- Kolla/Kolla-Ansible: pinned revision, apply/repeat/reverse, сохранение посторонних
  файлов, genconfig Docker/Podman и IPv4/IPv6, network enabled/disabled,
  sysfs при hardware=false, reader image/mounts/healthcheck. Условие удаления reader
  выполнено настоящим Ansible с подменой только внешней операции контейнерного движка.
- Kolla template matrix: exporter Ubuntu/Debian/Rocky × x86_64/aarch64; reader
  Ubuntu template. Это не фактическая сборка всех платформ.
- Оба Ubuntu/aarch64 образа действительно собраны штатным Kolla с локальным sdist:
  `kolla-host-exporter-test/prometheus-host-exporter:2025.1-0.2.0` и
  `kolla-host-exporter-test/prometheus-host-network-reader:2025.1-0.2.0`.
  Базовые Kolla base/prometheus-base переиспользованы из предыдущей локальной сборки.
- Через стандартный `kolla_start` запущены отдельные exporter и reader. Exporter
  UID/GID 42472, reader UID 0; Unix socket root:42472, mode 0660. Оба OVS source
  gauges равны 1, Linux bond0 и OVS uplink имеют local_forwarding_available=1.
  Источники — синтетические sysfs/OVS fixtures; реальный гипервизор не опрашивался.
- Остановка локального fixture reader: OVS source failure, подавление OVS forwarding
  verdict, Linux bond остаётся доступным. Контейнерный тест не менял сеть хоста.
- Wheel и sdist построены. В комплект входят fixtures, dashboard, rules, профиль,
  native templates и revision-checked integration patch.

Проверка на реальном Linux/Kolla, switch LAG, controlled link failure, Podman runtime,
целевые NIC драйверы, DPDK PMD/xstats и доставка alert notifications остаются
стендовой приёмкой из [network diagnostics](network-diagnostics.md).

Независимое code review и визуальная проверка Grafana фиксируются ниже после
завершения; на этом этапе их результат ещё не заявлен.
