# Диагностика портов и bond гипервизора: исследование

Дата: 2026-10-29. Проверен комплект на commit `c98b2a2`, Node exporter 1.8.2,
закреплённый Kolla/Kolla-Ansible 2025.1, Linux sources v6.8 и OVS schema v3.3.0.
Пользователь подтвердил необходимость Linux bonding **и** OVS bonding.
Это исследование состояния до реализации. Расширение 0.2.0 описано в [инструкции](network-diagnostics.md).

## Вывод

Сетевую диагностику нужно включить в exporter и dashboards отдельным разделом.
Для этого недостаточно общей скорости RX/TX: требуется связать физический порт,
его роль в сети OpenStack, членство в bond, состояние LACP и качество сбора.
Рекомендуется сохранить распределение источников текущего проекта:

- Node exporter: интерфейсные счётчики, carrier, speed, MTU, ethtool.
- Host exporter: topology, Linux bond details, ожидаемый состав/параметры,
  нормализованный OVS inventory и диагностические признаки.
- Ограниченный локальный OVS reader: доступ к OVSDB/unixctl без передачи
  управляющих sockets сетевому HTTP exporter.
- Prometheus/Grafana: скорости, окна flapping, сравнение с ожиданиями, история,
  alerts и переход от гипервизора к конкретному порту.

«Нет carrier», «нет резервирования», «LACP не согласован» и «не удалось прочитать
источник» должны быть разными состояниями. По локальным счётчикам нельзя доказать
исправность коммутатора, VLAN, MTU всего пути или доступность удалённой стороны.

## Что уже есть в комплекте и ITkey

Наш dashboard 0.1.0 показывает host RX/TX/errors и VM RX/TX; нет отдельных
таблиц портов, Linux/OVS bond, LACP и ожидаемой топологии. Host exporter не имеет
network/OVS collector. В роли Kolla host sysfs mount сейчас зависит от hardware
collector — для network потребуется самостоятельное условие доставки.

В извлечённом ITkey ks2026.2 обнаружены:

- `host-info-investigation/ks2026.2/installer/repo/project_k/keystack/master_configs/prometheus/prometheus-keystack-system.rules`:
  link down, сравнение `node_bonding_active` и `node_bonding_slaves`, RX/TX errors
  и drops, utilization, MTU, carrier flapping.
- В соседнем `prometheus-keystack-ovs.rules`: `ovs_interface_rx/tx_dropped` и
  `ovs_interface_rx/tx_errors`, прежде всего для `tap`.

Это наличие конфигурации в архиве, а не доказательство работы в облаке. Для нашего
расширения полезен набор сценариев, но есть ограничения формул:

| Найденное условие | Что учесть |
|---|---|
| MII-up members меньше configured members | Потеря доступных links, но не доказательство LACP forwarding |
| `(RX + TX) / speed` | Для full duplex считать направления раздельно; сумма может быть больше 100% без перегрузки одного направления |
| `rate(carrier_changes[2m]) > 1.6` | Это более 1.6 перехода в секунду, не «несколько переключений за две минуты» |
| Разбор `instance` через `([^:]+):.*` | Не подходит для IPv6; использовать существующий `kolla_host_target_info` |
| MTU join по общему имени устройства | Нужны host и доказанная связь VM/tap/uplink; разные VLAN/overlay могут иметь разные допустимые MTU |

## Возможности Node exporter 1.8.2

| Collector | Что даёт | Ограничение |
|---|---|---|
| `netdev` | RX/TX bytes/packets/errors/drops, подробные ошибки при выбранном detailed profile | Счётчики ядра не равны всем аппаратным counters NIC |
| `netclass` | `node_network_info`, carrier, up, speed, MTU, carrier transitions | `up` означает `operstate=up`, не admin-UP и не end-to-end connectivity |
| `bonding` | `node_bonding_slaves{master}`, `node_bonding_active{master}` | active здесь означает MII-up, не выбранный active-backup member |
| `ethtool` | driver/firmware/PCI info, link capabilities, driver-specific stats | По умолчанию выключен; состав и имена stats зависят от драйвера |

Первые три collectors зарегистрированы как default-enabled в этой версии.
`netclass` читает sysfs; speed публикуется в **bytes/s**, поэтому в панели Gbit/s
нужно умножать на 8. Неизвестную/неположительную speed нельзя использовать как
знаменатель utilization. Источники: [netclass](https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/netclass_linux.go),
[bonding](https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/bonding_linux.go).

Для ethtool следует ограничить и devices, и families. В 1.8.2 имена stats
нормализуются, `rx`/`tx` преобразуются в `received`/`transmitted`; нельзя заранее
обещать одинаковые CRC/FEC/queue counters для mlx5, i40e, ixgbe и virtio.
Driver info — `node_ethtool_info`. Описания/типы driver stats необходимо проверить
по реальному `/metrics` конкретной версии; не считать любую статистику монотонным
счётчиком. [Реализация ethtool collector](https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/ethtool_linux.go).

### Важная совместимость имён netdev

Netlink в 1.8.2 включён по умолчанию, но **не он определяет публичные имена**.
Без `--collector.netdev.enable-detailed-metrics` вызывается `legacy()`:
публикуются `node_network_receive_errs_total`, `transmit_errs_total`,
`receive_drop_total`, `transmit_drop_total`. Текущая панель 0.1.0 корректна.

Detailed profile даёт `receive_errors_total`, `transmit_errors_total`,
`receive_dropped_total`, `receive_crc_errors_total`, `receive_missed_errors_total`
и другие отдельные counters. В legacy receive_drop объединяет dropped и missed;
их нельзя считать той же самой семантикой, что detailed dropped.
Переключать флаг нужно вместе с recording rules/dashboard. Для суммарных errors
возможен fallback `new or on(instance,device) old`; detailed-only families при
отсутствии остаются No data. [Общий код и legacy conversion](https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/netdev_common.go),
[netlink/proc readers](https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/netdev_linux.go).

## Linux bonding: чего не хватает штатному collector

Основные источники: `/sys/class/net/<bond>/bonding/*`,
`/sys/class/net/<member>/bonding_slave/*`, `/proc/net/bonding/<bond>`.
Нужны mode, configured members, active/primary member, miimon/ARP monitoring,
min_links, hash policy, link failure count, selected aggregator и LACP flags.
Пользователь без `CAP_NET_ADMIN` видит не все поля proc report: в v6.8 подробности
actor/partner PDU и active aggregator в proc защищены capability check.
Отсутствие этих строк не означает отсутствие LACP. [Linux proc report](https://github.com/torvalds/linux/blob/v6.8/drivers/net/bonding/bond_procfs.c).

Часть данных можно получать без повышения привилегий из sysfs:
`state`, `mii_status`, `link_failure_count`, `ad_aggregator_id`,
`ad_actor_oper_port_state`, `ad_partner_oper_port_state`; у master есть
`bonding/ad_aggregator`. `N/A`, пустой ответ, неизвестное поле и denied — отдельные
случаи, не число 0. [Member attributes](https://github.com/torvalds/linux/blob/v6.8/drivers/net/bonding/bond_sysfs_slave.c),
[master attributes](https://github.com/torvalds/linux/blob/v6.8/drivers/net/bonding/bond_sysfs.c).

Actor/partner state — bitmap: aggregation, synchronization, collecting,
distributing, defaulted, expired и другие биты нужно декодировать, а не сравнивать
весь bitmap с одним «здоровым» числом. [Linux UAPI](https://github.com/torvalds/linux/blob/v6.8/include/uapi/linux/if_bonding.h).

| Ситуация | Интерпретация |
|---|---|
| Active-backup: один active, второй backup, оба link-up | Нормальное состояние |
| Active-backup: active работает, backup потерял link | Трафик возможен, резервирование потеряно |
| 802.3ad: два carrier-up, один expired/detached | Физического линка недостаточно; проблема согласования/участия |
| Expected member исчез из состава bond | Drift конфигурации; configured count уже может уменьшиться и скрыть проблему |
| miimon=0 и arp_interval=0 | Нет этих механизмов link monitoring; проверить применимость к mode |
| min_links=0 | Для 802.3ad это не требование нуля рабочих links; нужен активный aggregator |

Не менять параметры bond из monitoring. Miimon проверяет локальный carrier,
а ARP monitoring — отдельный механизм контроля достижимости; режимы, таймеры и
ожидания берутся из фактической конфигурации. Новые параметры из latest kernel
документации нельзя автоматически считать доступными в v6.8.
[Bonding v6.8](https://github.com/torvalds/linux/blob/v6.8/Documentation/networking/bonding.rst).

## OVS bonding: отдельная модель

OVS bond — Port с несколькими Interface, а не обязательно Linux `bond0`.
Схему собираем через OVSDB: `Bridge.ports → Port.interfaces → Interface`.
Нужны Port mode/lacp, Interface type, admin/link state, speed/duplex, error,
LACP current и ограниченный набор statistics. `lacp_current=true` означает наличие
актуальной информации о партнёре, но не является достаточным признаком forwarding.
Пустой `lacp_current` при выключенном LACP — not_applicable. OVSDB counters
обновляются периодически; успешный select не доказывает обновление данных daemon.
Возраст чтения OVSDB и возраст последнего обновления её counters — разные величины.
Второй нельзя выводить из первого или из неизменности счётчика.
[Schema v3.3](https://github.com/openvswitch/ovs/blob/v3.3.0/vswitchd/vswitch.xml).

Runtime `bond/show` даёт enabled/disabled/active members и задержки переключения;
`lacp/show` — attached/detached, actor/partner state. Эти команды нужно получать
от локального `ovs-vswitchd`, сопоставляя результат с OVSDB по именам и UUID.
Не рассчитывать на JSON для всех unixctl-команд и версий: нужен versioned parser,
а неизвестный формат должен означать unsupported. [Runtime commands](https://www.openvswitch.org/support/dist-docs/ovs-vswitchd.8.html).

OVS использует active-backup, balance-slb и balance-tcp. Неравномерное распределение
трафика по ports может быть нормальным следствием hash policy и малого числа flows.
Удаление одного из двух Interface превращает Port в обычный port; поэтому нужен
ожидаемый состав из inventory. [Bonding OVS v3.3](https://github.com/openvswitch/ovs/blob/v3.3.0/Documentation/topics/bonding.rst).

Отдельный случай — `lacp-fallback-ab`: при отсутствии согласования LACP OVS может
работать как active-backup. Поэтому LACP degraded не равнозначен потере локальной
передачи; нужны фактический runtime state и операторская политика допустимости
fallback. Исправный standby также нельзя считать отказавшим только из-за отсутствия
трафика. [LACP fallback](https://github.com/openvswitch/ovs/blob/v3.3.0/vswitchd/vswitch.xml).

DPDK нельзя диагностировать только по Linux `/sys/class/net`: часть устройств
передана userspace driver. Базовый scope — Linux и OVS kernel datapath; DPDK type
определяем и показываем доступные OVS данные, полноценные PMD/queue/xstats требуют
отдельного профиля и испытаний. [DPDK physical ports](https://github.com/openvswitch/ovs/blob/v3.3.0/Documentation/topics/dpdk/phy.rst).

Готовые OVS exporters существуют. Например,
[digitalocean/openvswitch_exporter](https://github.com/digitalocean/openvswitch_exporter)
ориентирован на kernel datapath counters; это не замена bond/LACP inventory.
У [greenpau/ovs_exporter](https://github.com/greenpau/ovs_exporter) и
[vexxhost/ovs_exporter](https://github.com/vexxhost/ovs_exporter) следует отдельно
проверить конкретный release и exposition, прежде чем использовать его families.
Наличие Kolla image `prometheus-ovn-exporter` также не доказывает покрытие OVS bonds.

## Диагностическая матрица для dashboard

| Признак | Источник | Что делать оператору |
|---|---|---|
| admin-down | flags/OVS admin_state | Сверить planned state/maintenance |
| carrier-down при expected-up | netclass/OVS | Проверить NIC, cable, switch port; причина ещё не доказана |
| carrier flapping | increase(carrier_changes_total[10m]) | Сопоставить время с switch/driver logs |
| скорость ниже ожидаемой | negotiated speed + inventory | Проверить negotiation/module/cable/settings |
| CRC/frame растут | detailed netdev/ethtool/OVS | Проверить PHY/link, не объявлять автоматически неисправным cable |
| drops/missed/FIFO растут | kernel и driver counters отдельно | Проверить queue/rings, CPU/IRQ, bursts, drops на соседних уровнях |
| bond потерял резерв | membership + mode + link/runtime state | Локализовать конкретного участника |
| LACP не synchronised/collecting/distributing | Linux sysfs/OVS runtime | Сопоставить partner/key/aggregator и switch LAG |
| source denied/stale | collector diagnostics | Исправить сбор, не выдавать зелёный или красный link status |

SFP DOM/FEC, PCIe health, LLDP сосед, switch counters и активные path/MTU probes —
полезные дополнительные слои. Они зависят от driver/device/внешнего источника и
не должны маскироваться значением 0. Active probes выполняются отдельно от scrape
и только для явно заданных endpoints. Стандартные NIC/driver счётчики могут иметь
разный охват, особенно SR-IOV и hardware offload.
[Linux statistics](https://docs.kernel.org/networking/statistics.html),
[ethtool permissions](https://docs.kernel.org/networking/ethtool-netlink.html).

## Read-only проверка на реальном гипервизоре

Команды ниже — примеры для оператора, в этом исследовании на гипервизоре не запускались.
Заменить `bond0`, `eno1`, `uplink-bond` на реальные имена; выполнять по одной:

```sh
ip -j -d -s link show
```

```sh
cat /proc/net/bonding/bond0
```

```sh
cat /sys/class/net/eno1/bonding_slave/ad_actor_oper_port_state
```

```sh
ethtool eno1
```

```sh
ethtool -S eno1
```

Для стандартного Kolla OVS container (для Podman заменить CLI):

```sh
docker exec openvswitch_vswitchd ovs-vsctl --timeout=5 --format=json --columns=_uuid,name,ports list Bridge
```

```sh
docker exec openvswitch_vswitchd ovs-vsctl --timeout=5 --format=json --columns=_uuid,name,interfaces,bond_mode,lacp list Port
```

```sh
docker exec openvswitch_vswitchd ovs-vsctl --timeout=5 --format=json --columns=_uuid,name,type,admin_state,link_state,link_speed,duplex,lacp_current,error,statistics list Interface
```

```sh
docker exec openvswitch_vswitchd ovs-appctl -T 5 -t ovs-vswitchd bond/show uplink-bond
```

```sh
docker exec openvswitch_vswitchd ovs-appctl -T 5 -t ovs-vswitchd lacp/show uplink-bond
```

Приёмка требует сопоставления с реальными ports и switch LAG, включая controlled
member failure в согласованное окно. Исследование исходников этого не заменяет.

Конкретный состав следующего изменения: [проект расширения](superpowers/specs/2026-10-29-network-diagnostics-design.md).
