# Проверка сетевого расширения 0.2.0

Среда: macOS arm64, Docker Desktop Linux VM, Python 3.11 для development,
Ubuntu 24.04/aarch64 Kolla images. Проверки ниже локальные, не deployment в облако.

- Полный pytest: **105 passed** (51.80 s), включая реальные promtool 3.2.1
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
  Контекст reader, отрендеренный Kolla, дополнительно собран Docker CLI; этот
  эквивалентный образ использован при последнем smoke. SHA-256 установленного
  `collectors/ovs.py` совпал с рабочим исходником в обоих контейнерах.
  Финальные локальные image IDs:
  exporter `b086443b8e07647fa9e41cbc77311368bab11eef1f0298d1ed16adb27d824d2c`,
  reader `a151986c4205cf8168a81dcbd17b21ced90d4d60b37a8706e9175d35205c52ae`.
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

Независимое read-only review выявило два Important-дефекта; оба исправлены
через воспроизведение в тестах и повторный полный прогон:

- Prometheus template проверяется в исходном rendered виде, без YAML load/dump,
  который скрывал повторный `evaluation_interval`. Default сохранён 15s;
  отдельно проверен override 30s.
- OVS balance-tcp с LACP off не может выдавать local forwarding. Регрессия
  покрывает оба значения fallback flag, сохраняя настоящий active-backup fallback.
  Сценарий подтверждён и внутри пересобранного контейнера.

Дополнительная проверка границы inventory: отсутствующие expected OVS interfaces
учитываются в общем лимите items; превышение не создаёт snapshot вне JSON schema.
Проверены лимит 2 (отказ) и лимит 3 (два наблюдаемых плюс один отсутствующий).

Grafana 11.6.0 + Prometheus 3.2.1 запущены локально с синтетическим Node/OVS/sysfs.
Проверены таблицы, RX/TX, Linux и OVS runtime, LACP и timeline; у всех 45 правил
Prometheus health=ok. После остановки reader dashboard показывает OVS Unknown,
source=0 и красный Unavailable на timeline; Linux остаётся Local path ready.
Не относящиеся к строке текстовые labels показаны тире, отсутствующие численные
данные — Unknown/unavailable. Проверка браузером не является switch/LAG приёмкой.

Review не оценивал реальные NIC/DPDK/switch, не повторял image build/deploy и весь
pytest. Последние локальные build/test доказательства получены исполнителем;
hardware и реальный Kolla deployment оставлены отдельной приёмкой, без заявления
production readiness.
