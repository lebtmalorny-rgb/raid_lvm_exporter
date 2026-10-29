# Сетевые порты и Linux/OVS bonds

Расширение 0.2.0 добавляет collectors `network` и `ovs`, отдельный Unix-only
OVS reader, dashboard **Kolla — Network ports and bonds** и recording/alert rules.
Оба collectors выключены по умолчанию. Kernel counters остаются в Node exporter.

## Сборка и установка

`tools/build-image.sh` собирает два нативных Kolla-образа:

- `prometheus-host-exporter:<tag>` — HTTP exporter под `prometheus`;
- `prometheus-host-network-reader:<tag>` — дочерний образ с тем же Python-кодом,
  `USER root`, только локальный Unix API.

Закреплённый `kolla_container` не поддерживает параметр runtime UID, поэтому reader
использует дочерний образ. Дополнительных Python/OVS CLI dependencies нет: reader
использует фиксированные JSON-RPC операции. Опубликуйте **оба** образа под одним
тегом выбранным pipeline. Команды сборки и базовая установка — в [build](build.md)
и [deploy](deploy.md).

Для обновления checkout, к которому уже применён patch 0.1.0: сохраните старый
комплект, выполните его `apply.py --reverse`, затем `apply.py --check/--apply`
из 0.2.0 и переустановите Kolla-Ansible. Оба patch рассчитаны на тот же pinned HEAD.
Не накладывайте новый полный patch поверх старого. Конфликты с локальными изменениями
нужно разрешить отдельно; installer не сбрасывает checkout. При откате сначала
выключите OVS collector через 0.2.0 и выполните reconfigure, чтобы убрать reader,
затем возвращайте старый patch/image/config.

## Профиль узла

Сопоставьте реальные Linux и OVS имена командами из
[исследования](network-diagnostics-research.md#read-only-проверка-на-реальном-гипервизоре).
Объедините `examples/network-host.yml` с host-specific override:

```text
/etc/kolla/config/prometheus-host-exporter/<inventory_hostname>/config.yml
```

Это пример одновременно двух разных bonds; удалите неприменимые ожидания и замените
все имена/MTU/speed на фактические. Не включайте OVS на узле без OVS. `network` не
зависит от OVS. Списки override заменяются целиком, словари сливаются рекурсивно.

`network.interfaces` выбирает дополнительные interfaces. Linux автоматически
включает аппаратные ports и bonds/members; tap/veth по умолчанию не перечисляются
как выбранные порты. OVS включает bond members, явно выбранные interfaces и DPDK
inventory. Полный OVSDB read ограничен 4096 строками, выбранных interfaces максимум
256, bonds — 64. Превышение лимита не считается здоровым усечённым discovery.

`expected_interfaces`: name, backend linux/ovs, role, admin_up (по умолчанию true),
speed_bits, mtu, maintenance. `expected_bonds`: name, backend, role, members
с name и role any/forwarding/standby, min_ready_members, speed_bits, mtu,
allow_lacp_fallback, maintenance. Норма `min_ready_members` не изменяет Linux
`min_links`. При active-backup готовый spare считается eligible; при 802.3ad
считаются пригодные members выбранного aggregator. Намеренный standby aggregator
сам по себе не является ошибкой LACP. Без заданной нормы соответствующая policy
не публикуется. Роль портов задаётся явно в expected_interfaces.
OVS balance-tcp требует negotiated LACP: LACP off не является рабочим режимом,
даже если настроен fallback flag. Отдельно учитывается реально наблюдаемый
fallback в active-backup.

## Prometheus и Grafana

Объедините `examples/network-globals.yml` с globals, **сохранив существующие**
Node extras (FC/systemd и другие). Профиль задаёт host/Node scrape и rule evaluation
15 секунд, включает detailed netdev и ограниченный ethtool. Регулярные выражения
devices/stats в примере нужно адаптировать к вашим NIC. EtHTool stats фильтруются
по исходному sanitised имени; итоговое имя метрики может содержать received/transmitted.
Driver-specific names и доступность зависят от драйвера.

```sh
sudo install -m 0644 monitoring/network.rules.yml /etc/kolla/config/prometheus/network.rules
sudo install -m 0644 monitoring/network-ports-bonds.json /etc/kolla/config/grafana/dashboards/network-ports-bonds.json
sudo install -m 0644 monitoring/host-overview.json /etc/kolla/config/grafana/dashboards/host-overview.json
```

Требуется `enable_prometheus_alertmanager`: pinned роль доставляет rules при этом
флаге. Dashboard использует Prometheus datasource, выбор host/backend/bond/device/role
и ссылку из host overview. Для Node нужен корректный `host.node_instance`; IPv6
сопоставляется целиком через `kolla_host_target_info`. Никакого извлечения IP по `:`.

Скорости рассчитываются на окне 5 минут только после 20 пригодных наблюдений с
интервалом 15 секунд. После отказа источника rates временно отсутствуют, а не
становятся нулём. При другом интервале адаптируйте recording rules. Legacy
`receive_drop` включает missed errors; detailed `receive_dropped` имеет другой
состав, поэтому они показаны отдельно. Суммарные errors допускают legacy/detailed
fallback, detailed CRC/frame/FIFO/missed панели требуют соответствующих counters.

Правила покрывают missing/down, policy/reserve/capacity, LACP fast/slow, carrier
flapping, загрузку RX/TX и источник OVS. Порог errors/drops зависит от workload:
`monitoring/profiles/network-error-alerts.yml.example` — отключённый пример
совместной проверки абсолютной частоты и доли пакетов. После выбора значений
установите его как отдельный `.rules`. Аналогично задайте нужные TX/OVS условия.

## Доступ и lifecycle

```sh
.venv/bin/kolla-ansible -i /etc/kolla/multinode genconfig --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode pull --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode reconfigure --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode reconfigure --tags grafana
```

Reader включается автоматически по effective `collectors.ovs.enabled` на hosts
группы `prometheus-host-exporter`. Named volume `prometheus_host_network_reader`
содержит socket; каталог root:prometheus 0750, socket 0660. Exporter монтирует этот
volume read-only. Reader монтирует `/run/openvswitch:ro`, не имеет Docker API,
добавленных capabilities или privileged. Pinned Kolla не поддерживает cap_drop:
удаление всех стандартных runtime capabilities не заявляется.

**Socket mount `:ro` не ограничивает RPC.** Reader — доверенный процесс с
административным доступом к OVS sockets; ограничение реализовано его кодом:
только GET `/v1/ovs/snapshot`, без query/body/параметров, и фиксированные
get_schema/select/version/bond-show/lacp-show операции. Внешний listener отсутствует.
Общий RPC cycle ограничен 4 секундами и 4 MiB входящих данных; HTTP request headers
ограничены отдельно. Основной exporter имеет 5-секундный изолированный collector.

При `collectors.ovs.enabled: false` последующий deploy/reconfigure останавливает
и удаляет только reader. Это работает и при выключении всего host exporter;
сам старый exporter/runtime proxy удаляются согласно общей инструкции deploy.
Genconfig/pull не удаляют контейнеры. Повторный reconfigure должен быть идемпотентным.

## Состояния и ограничения

`*_health_state`: 0 down, 1 degraded, 2 local path ready, 3 unknown, 4 maintenance,
5 not applicable (для ports). Это enum локального наблюдения, не health score.
Carrier и LACP не доказывают end-to-end связность, VLAN/ACL или MTU всего пути.

`kolla_host_ovs_source_success{source="ovsdb|runtime"}` и
`kolla_host_ovs_snapshot_age_seconds` разделяют источники. Возраст относится к
чтению, не к моменту обновления counters daemon. Producer freshness остаётся
unknown. При отказе runtime topology и прочитанные counters OVSDB доступны как
наблюдения, но operational health/rate panels подавляются. `collector_success`
для ovs означает корректный ответ reader; качество его источников проверяйте отдельно.

Начальный runtime adapter принимает OVS 3.3.x; другой формат/версия дают unknown.
Синтетические fixtures взяты из структуры upstream v3.3.0 source, а не из вашего
облака. Linux основной источник — sysfs; скрытые proc LACP поля не требуют выдачи
CAP_NET_ADMIN. DPDK отображается через OVS inventory; PMD/queue/xstats, SR-IOV
offload, SFP DOM/FEC, LLDP и активные probes требуют отдельной квалификации.

## Приёмка на Linux

1. Сверить версии kernel/OVS/Node и реальные имена с inventory. Проверить отсутствие
   required sysfs fields/permission denied в защищённом JSON inventory.
2. Проверить users/mounts контейнеров, права socket, `/readyz`, source_success обоих
   OVS источников, `node_scrape_collector_success{collector="netdev|netclass|ethtool"}`.
   В PromQL для нескольких collectors используйте regex `collector=~"netdev|netclass|ethtool"`.
3. Сопоставить members, active/standby, aggregator, LACP actor/partner и switch LAG.
   Проверить MTU/speed policy, отсутствие повторного суммирования bond и members.
4. В согласованное окно выполнить controlled member failure/recovery, проверить
   отдельно потерю резерва, локального пути и LACP fallback. Monitoring сам сеть
   не меняет и нагрузку не генерирует.
5. Проверить недоступный reader/OVSDB/runtime и восстановление: unknown, отдельный
   source alert, отсутствие ложного zero traffic, восстановление rates после окна.
6. Проверить два reconfigure, disable/re-enable reader, Docker/Podman на целевых
   узлах и доставку Alertmanager notifications. Просмотреть все dashboard rows.

Локальные fixtures, image build и container smoke не заменяют эти испытания.
