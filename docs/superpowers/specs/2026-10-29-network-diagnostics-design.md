# Network diagnostics для Kolla host exporter

Дата: 2026-10-29. Статус: согласовано пользователем; реализация 0.2.0, проверка и ограничения описаны в эксплуатационной документации.
Подтверждено пользователем: Linux bonding и OVS bonding; диагностика должна попасть
в exporter и dashboards. Остальные решения ниже — предложения исполнителя.
Основание: [исследование и источники](../../network-diagnostics-research.md).

## Цель и критерий результата

Оператор выбирает гипервизор и видит, какой uplink/участник bond неисправен,
потеряна ли передача или только резервирование, есть ли проблема LACP и достаточно
ли данных для вывода. Физические порты, Linux bonds и OVS bonds имеют раздельные
признаки. Источники и ограничения видны в той же панели.

Покрытие первого расширения: Linux kernel NIC/bond; OVS kernel datapath,
active-backup/balance-slb/balance-tcp; inventory + доступные LACP runtime states.
Linux другие modes показываются с mode/link/member данными, без выдуманного
универсального алгоритма capacity/health. DPDK обнаруживается как отдельный type,
показывает доступные OVS поля, но PMD/xstats не входят в приёмку первой версии.
Настройки сети, failover, сброс counters и traffic generation exporter не выполняет.

## Подходы

1. Только Node exporter и готовые OVS exporters: меньше нового кода, но не закрывает
   ожидаемый состав/роль портов и единый Linux/OVS diagnostic contract без адаптеров.
2. Перенести весь netdev/ethtool сбор в наш exporter: единый процесс, но дублирование
   проверенных collectors и повышение объёма поддержки драйверов.
3. Сохранить принятую архитектуру: Node counters + наши network/OVS inventory
   collectors + ограниченный OVS reader. **Рекомендуется** как продолжение 0.1.0.

Отдельный reader нужен только для OVS: это новая часть поставки, а не незаметное
расширение прав HTTP-сервиса. Его реализация/тестирование входит в тот же комплект.

## Источники и доступ

### Collector `network`

Читает host sysfs/proc: links, master/lower relations, bonding attributes,
bonding_slave attributes, proc report как дополнение. Источники только фиксированные,
никаких произвольных путей из HTTP. Host network namespace обязателен для netlink;
в pinned Kolla Docker/Podman workers он уже используется, это нужно проверить
контейнерным тестом. Linux sysfs collector остаётся непривилегированным.

Данные: device name/ifindex, kind/role, admin/oper/carrier, speed/duplex/MTU,
bond mode/members, active/primary, miimon/arp_interval/min_links/hash policy,
member MII/active-backup state/failure counter, aggregator IDs, actor/partner flags.
PCI PF/VF/representor не определяются только по имени интерфейса; неоднозначный kind
остаётся unknown. Полные идентификаторы/сведения хранятся в защищённом JSON inventory.

`N/A`, отсутствующий optional атрибут, EINVAL при speed на down interface,
permission denied и исчезновение устройства во время чтения обрабатываются отдельно.
LACP sysfs используется до proc fallback. Не добавлять `CAP_NET_ADMIN` ради скрытых
полей proc report. Полнота данных для конкретного признака явно отмечается.

### Collector `ovs` и локальный reader

Collector `ovs` получает нормализованный JSON через Unix socket reader. Сам exporter
не получает OVSDB socket, unixctl socket или Docker/Podman API для exec.

Reader — отдельный Kolla service `prometheus-host-network-reader` из того же
versioned image с отдельной CLI-командой. Монтирует только `/run/openvswitch:ro`
и каталог своего Unix socket; работает UID, достаточным для OVS sockets
(предлагаемый baseline UID 0, без privileged, без добавления CAP_NET_ADMIN
и без Docker socket). `cap_drop` в pinned Kolla module не поддержан: baseline
не обещает удаления всех runtime capabilities без отдельного расширения модуля.
Это доверенная часть с административным доступом к OVS: `:ro` не ограничивает RPC.

Внешний интерфейс reader: только `GET /v1/ovs/snapshot` по Unix socket, без query,
body и пользовательских command/args/paths; socket group/permissions позволяют
читать его только exporter. Сеть listener не открывается. Клиент не выбирает
таблицу/команду/порт. Запрос инициирует один ограниченный read cycle; читатель
не возвращает прежний cache под видом нового наблюдения.

Reader выполняет фиксированные OVSDB `get_schema`/select и unixctl `version`,
`bond/show`, `lacp/show`; shell и mutating commands не используются. Реализация
JSON-RPC либо packaged CLI выбирается исполнителем после проверки фиксированных
версий; допустимы только фиксированные argv/operations. Размеры stdout/ответов
ограничиваются во время чтения, а не после неограниченного накопления.

OVSDB: одна bounded transaction для Bridge/Port/Interface плюс version/stats
interval; читаются только allowlisted columns. `external_ids`/`other_config`
целиком не экспортируются. Сохраняются UUID внутри snapshot для joins, имена —
в labels. Runtime read — отдельный subsource, поэтому OVSDB success не выдаётся
за подтверждение работы ovs-vswitchd или freshness его counters.

Состояния ovsdb/runtime независимы: если runtime denied/unavailable/unsupported,
топология OVSDB остаётся доступной, LACP/runtime-dependent conclusions — unknown.
`snapshot_age_seconds` означает возраст последнего успешного **наблюдения**
соответствующего subsource, а не возраст обновления значения внутри OVSDB.
При ошибке время успеха не обновляется. `stats-update-interval` — настройка периода,
не timestamp последнего обновления. Producer freshness остаётся unknown, если
версия источника не предоставляет проверяемого свидетельства; неподвижные counters
не доказывают stale. Успешный runtime запрос подтверждает ответ daemon, но не
доказывает своевременное обновление каждого поля OVSDB.

При доступной OVSDB и недоступном runtime показываются конфигурация и последние
наблюдения с явной отметкой качества. OVSDB operational fields/counters остаются
доступны как наблюдения базы, но dashboard не изображает их как текущую исправность
или достоверный нулевой трафик. Runtime-dependent health и OVS rate alerts
блокируются; самостоятельный source alert продолжает работать. Для rate-панелей
и правил пригодность обоих источников проверяется на всём расчётном окне, включая
достаточность samples после восстановления. При доступном runtime OVSDB rates
допустимы как наблюдаемые counters с указанной неопределённостью producer freshness;
по отсутствию их роста отдельный вывод «трафик не проходит» не делается.
Нераспознанный формат не разбирается эвристикой «похоже на up».
Исходная матрица fixtures: OVS 3.3.x; другие версии проверяются явно, а не по
совпадению первых строк вывода. Реальный patch-level/пакет стенда фиксируется
в validation evidence перед заявлением совместимости.

## Конфигурация и качество данных

Оба collectors optional, выключены по умолчанию; не меняют required system
readiness. Explicit network profile включает их и задаёт состав monitoring.
Network interval 15 s, OVS 15 s; exporter deadline 5 s; reader total deadline 4 s;
stale после двух интервалов. Для подробной диагностики profile задаёт scrape 15 s
для host и Node jobs и rule evaluation 15 s; это не требует менять defaults 0.1.0
для остальных профилей. Значения обсуждаются/настраиваются оператором.

Bounds: максимум 256 selected interfaces, 64 bonds и 4096 OVS Interface rows,
дополнительно существующие общие byte/record caps. Превышение означает incomplete,
а не здоровый обрезанный список. Tap/veth статистика не включается по умолчанию
в per-port series; topology хранится в ограниченном JSON, uplinks выбираются явно.

Ожидания задаются в конфиге по inventory host: `expected_interfaces` и
`expected_bonds` как списки типизированных записей. Поля: имя, backend linux/ovs,
role (management/storage/tenant/provider/custom), expected-admin-up, speed/MTU,
members, min-ready-members и maintenance. Не выводить ожидаемую норму только из
текущего состава bond: удалённый port иначе исчезнет и из наблюдаемой нормы.
Для members можно указать ожидаемую роль forwarding/standby/any; без отдельного
указания — any. `allow_lacp_fallback` задаёт допустимость fallback для monitoring,
а не меняет настройку OVS. По умолчанию fallback отмечается как degraded LACP,
но не как доказанная потеря транспорта. `min-ready-members` — операторская норма,
отдельная от Linux `min_links`; без заданной нормы её проверка отсутствует.

Роль задаётся оператором. Kolla interface variables и OVN bridge mappings можно
использовать как подсказку; они не всегда описывают полный L2 path. Изоляция tenant
namespaces, switch VLAN/ACL и overlay end-to-end probes — отдельная диагностика.

У каждой сущности есть present/status и feature availability. Поле, которое
источник не дал, не создаёт нулевую метрику. `present=0` допускается только для
expected entity после полного свежего discovery нужного backend; при ошибке
discovery состояние unknown. Для known-absent объекта можно оценивать отсутствие
объекта, но нельзя создавать фиктивные значения его speed/LACP/counters.

Существующий SnapshotStore может хранить прежний successful snapshot после partial.
Новые alerts и derived health обязаны проверять enabled/success/stale и полноту
нужного subsource, чтобы старый topology snapshot не считался текущим.

### Готовность участников и локальная доступность bond

Определения ниже — решение исполнителя по результатам проверки проекта.
`eligible` обозначает пригодность к использованию согласно текущему mode,
а не факт передачи пакетов или достижимость удалённой системы:

| Mode | Что входит в eligible | Что проверять отдельно |
|---|---|---|
| Linux/OVS active-backup | Рабочий active и готовые backup; для OVS также runtime enabled | Есть выбранный рабочий active; backup без трафика нормален |
| Linux 802.3ad | Link-up members выбранного aggregator с известными согласованными LACP states, допускающими collecting/distributing | Members других aggregators показываются как standby; само отсутствие выбора не создаёт LACP fault |
| OVS balance-slb без LACP | Link-up и runtime enabled members | Наличие хотя бы одного пригодного member; равномерность трафика не требуется |
| OVS с согласованным LACP, включая balance-tcp | Link-up, enabled, attached members с известными подходящими actor/partner states | Одна только lacp_current не подтверждает пригодность |
| OVS с наблюдаемым active-backup fallback | Рабочий active и готовые backup по effective mode | LACP degraded и возможная локальная передача сосуществуют; одна настройка fallback ещё не доказывает его работу |

Для standby не требуется фактическая передача трафика. Намеренно резервный Linux
aggregator не добавляется к eligible выбранного aggregator и не объявляется
неисправным только из-за отсутствия collecting/distributing. Ожидаемая роль
forwarding либо нарушение заданного min-ready позволяют обнаружить нежелательный
переход member в standby. Для OVS active-backup с включённым LACP дополнительно
учитывается фактический negotiation/fallback state; строка active-backup не
означает, что LACP можно игнорировать.

`min-ready` сравнивает эту mode-aware величину с операторской нормой. Если данных
для классификации хотя бы одного влияющего на результат member недостаточно,
точное eligible count и зависимая policy отсутствуют, качество — unknown.
Неизвестные поля не превращаются в нулевую готовность. Остальные Linux modes
сохраняют inventory/link диагностику без этого производного verdict.

`local_forwarding_available` — отдельный gauge 0/1 при достаточных свежих данных:
для active-backup требуется выбранный пригодный active; для распределяющих modes
— пригодный member и известные ограничения mode. Для Linux 802.3ad учитываются
состояние master carrier, выбранный aggregator и фактический `min_links`.
Значение 0 означает отсутствие пригодного локального пути bond по наблюдаемому
состоянию, а не результат проверки всей сети. Runtime failure, unsupported output
или неполная топология дают unknown, не 0. Нарушение операторского min-ready при
сохранении локального пути означает потерю требуемого резерва/ёмкости, не down.

## Предлагаемый контракт метрик

Имена ниже **новые проектируемые**, в 0.1.0 их нет. Общий label `host` — inventory
host; join с Node делается через source target mapping, без разрезания IP по `:`.

| Семейство | Тип / labels | Назначение |
|---|---|---|
| `kolla_host_network_interface_info` | info / device,kind,role | Классификация выбранных ports |
| `kolla_host_network_interface_present` | gauge 0/1 / device | Expected/observed presence при полном discovery |
| `kolla_host_network_feature_available` | gauge 0/1 / backend,entity,feature | Достаточность данных; ограниченный enum feature |
| `kolla_host_network_expected_speed_bits` | gauge bit/s / device | Операторская норма, если задана |
| `kolla_host_bond_info` | info / backend,bond,mode | Различение Linux/OVS modes |
| `kolla_host_bond_member_info` | info / backend,bond,device | Membership; expected members сохраняются отдельно в policy |
| `kolla_host_bond_members` | gauge / backend,bond,state | state: configured,link_up,eligible,expected; не смешивать определения |
| `kolla_host_bond_member_link_up` | gauge 0/1 / backend,bond,device | Источник link status, если известен |
| `kolla_host_bond_member_selected` | gauge 0/1 / backend,bond,device | Выбор роли/aggregator с учётом mode, не факт доставки пакета |
| `kolla_host_bond_member_lacp_state` | gauge 0/1 / backend,bond,device,side,flag | actor/partner bitmap, только известные flags |
| `kolla_host_bond_local_forwarding_available` | gauge 0/1 / backend,bond | Пригодный локальный путь по mode; absent при недостаточных данных |
| `kolla_host_bond_lacp_fallback_active` | gauge 0/1 / backend,bond | Наблюдаемый OVS fallback, только если effective state известен |
| `kolla_host_bond_link_failures_total` | counter / bond,device | Linux source counter; допускает reset |
| `kolla_host_bond_policy_satisfied` | gauge 0/1 / backend,bond,check | expected-members/min-ready/speed/MTU; absent без нужной нормы/данных |
| `kolla_host_ovs_interface_info` | info / bridge,port,interface,type | Имена объектов OVS; UUID в JSON |
| `kolla_host_ovs_interface_link_up`, `...lacp_current` | gauge / bridge,port,interface | Только известные применимые поля |
| `kolla_host_ovs_interface_receive_bytes_total`, `...transmit_bytes_total`, `...receive_dropped_total`, `...transmit_dropped_total`, `...receive_errors_total`, `...transmit_errors_total` | counter / bridge,port,interface | Allowlisted counters OVS для выбранных uplinks |
| `kolla_host_ovs_source_success`, `...snapshot_age_seconds` | gauges / source=ovsdb,runtime | Успех и возраст наблюдения; не timestamp обновления OVSDB producer |

Для JSON добавляются `network` и `ovs` sections с собственными items, ограничениями
и source status; существующие sections v1 сохраняются. IP, MAC, PCI и partner
подробности не размножаются в labels high-frequency counters. Arbitrary OVS error
text — bounded inventory, в метриках только fixed reason enum.

Kernel counters не перепечатываются как `kolla_host_*`; Node profile управляет
detailed netdev/ethtool и documented allowlists. Recording rules нормализуют
total errors между legacy/detailed, detailed-only errors показывают No data
в legacy. Drops разных семантик получают разные записи, без неверного fallback.

## Dashboard и alerts

Отдельный dashboard `Kolla — Network ports and bonds`, связанный с host overview.
Пять групп панелей, фильтры host/backend/bond/device/role:

1. Общая сводка: expected ports, missing/down/degraded, source freshness.
2. Ports: role/admin/oper/carrier/speed/duplex/MTU/driver, RX и TX по отдельности,
   errors/drops и carrier transitions; подробные NIC stats только при наличии.
3. Linux bonds: mode, expected/configured/link-up/eligible members, primary/active,
   monitoring timers, selected aggregator, actor/partner LACP flags.
4. OVS: bridge → port → interface, mode, enabled/active/attached, LACP current
   и actor/partner flags, selected uplink counters, раздельный статус ovsdb/runtime.
5. Timeline: link transitions/counter resets, observations смены active member,
   policy violations и интервалы потери данных. Между poll cycles возможны
   непрочитанные transitions: polling не объявляется полным журналом событий.

Видимые состояния: healthy / degraded / down / unknown / not_applicable /
maintenance; не единый «health score». Link-up не называется end-to-end healthy.
В overview добавляются network summary и переход к dashboard без дублирования
всех таблиц. Из layout не следует обязательность flow graph/plugin: обычные
Grafana tables/time series/state timeline достаточны для первой версии.

Начальные настраиваемые правила:

- expected port missing/admin-up but carrier-down: 60 s, только при свежем discovery;
- redundancy/capacity below policy: min-ready/expected membership нарушены,
  локальный путь ещё доступен, warning 60 s; bond local forwarding unavailable:
  critical 30 s при достоверных источниках, не end-to-end connectivity verdict;
- LACP participation issue: 60 s для fast, 180 s для slow/unknown, отдельно
  standby/maintenance/not_applicable; наличие carrier или lacp_current не заменяет flags;
- flapping: `increase(carrier_changes_total[10m]) >= 4`, без обещания видеть все
  переходы при отсутствии kernel counter;
- directional utilization >90% 10 min только при известной speed>0;
- errors/drops: абсолютная частота и доля packets с минимальным трафиком,
  thresholds operator-specific; counter resets обработаны rate/increase;
- source failed/stale: самостоятельный alert, блокирует dependent выводы о link.

Одинаковые rates суммировать между bond и его members нельзя: это повторный учёт
трафика. Для capacity учитывается mode; один flow LACP не получает сумму bandwidth
всех members. MTU проверяется по policy конкретной связи, не «все MTU одинаковы».

## Изменения поставки и проверки

Нужны network/ovs collectors, reader CLI, строгая config validation и schema,
метрики, dashboard, rules, Node network profile. Kolla: conditional proc/sys mounts
независимо от hardware, reader service/socket volume/permissions/healthcheck,
image build/deploy/reconfigure/disable/rollback и revision-checked patch.
Отключение OVS profile не открывает reader и не влияет на Linux collector.

Acceptance fixtures: active-backup healthy/degraded/down; 802.3ad carrier-up без
negotiation, выбранный и намеренно резервный aggregators, missing expected member, unknown speed, absent
permissions, hot-unplug, partial/stale, counter reset; OVSDB UUID/set/map, port с
одним Interface, работающий/недоказанный LACP fallback, OVSDB доступна при missing
runtime source, неизменные counters при живом daemon, восстановление источника
внутри rate window, malformed/unrecognised unixctl output,
DPDK без sysfs netdev, IPv6 и несовпадающие inventory/Nova/OS names.

Reader tests обязаны отвергать query/body/чужие команды/JSON-RPC writes, bounding
должен действовать при чтении и при trickled/зависшем ответе. Negative tests — не
попытки выполнять изменения на реальной сети. Promtool должен проверять смысл
правил на fixtures, а не только синтаксис. Grafana — ручная визуальная проверка
таблиц/No data/цветов на стенде.

Финальные Linux испытания: host namespaces, права непривилегированного sysfs
сбора и root reader, Docker/Podman genconfig+runtime, реальные OVS 3.3.x outputs,
сопоставление с switch LAG, controlled member failure/recovery и два reconfigure.
Реализация не считается подтверждённой на оборудовании до этой приёмки.

## Проверка проекта

Независимая статическая проверка выявила два вопроса: freshness OVS и семантика
eligible/min-ready для standby/fallback. Они разрешены выше как предложения
исполнителя. Проект согласован; код, dashboard и rules реализованы в 0.2.0.
Локальные проверки и граница стендовой приёмки описаны в network-validation.md.

## Уточнение реализации

Pinned kolla_container не поддерживает runtime UID. Reader поставлен минимальным
дочерним Kolla-образом prometheus-host-network-reader с USER root, наследующим
весь код exporter. HTTP exporter сохраняет USER prometheus; sudo для reader не добавлен.
