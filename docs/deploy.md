# Деплой через Kolla-Ansible

Команды ниже предназначены для deployment host существующего Epoxy-кластера.
Инвентарь, `globals.yml`, passwords.yml и registry уже должны быть настроены.
Здесь они не заменяются. Роль применяется к monitoring services; `--tags prometheus`
затрагивает всю роль Prometheus, не только новый exporter.

## Установка patch

```sh
.venv/bin/python integration/kolla-ansible/apply.py --check vendor-references/kolla-ansible
.venv/bin/python integration/kolla-ansible/apply.py --apply vendor-references/kolla-ansible
.venv/bin/python -m pip install --no-deps --no-build-isolation --force-reinstall ./vendor-references/kolla-ansible
```

Переустановка обязательна: CLI использует playbooks в `.venv/share/kolla-ansible`,
а изменения исходников не гарантируют обновление установленных data files.
Базовый HEAD должен быть `7222f0fb4b78ab668834a7d548661ea5c76bd099`.
Installer проверяет SHA256 patch, применимость и обратимость; повторный apply
безвреден. Другой HEAD/конфликт отклоняется без частичного применения.

```sh
export ANSIBLE_COLLECTIONS_PATH="$PWD/.cache/collections"
export ANSIBLE_LOCAL_TEMP="$PWD/.cache/ansible-tmp"
```

Добавьте в существующий inventory группу из `examples/multinode`; по умолчанию
это compute hosts. Перенесите выбранные переменные `examples/globals.yml` в
`/etc/kolla/globals.yml`. `enable_prometheus_host_exporter` в patch по умолчанию
выключен. Проверьте `docker_registry`, `docker_namespace`, image tag и адреса.

```sh
sudo install -d -m 0750 /etc/kolla/config/prometheus-host-exporter
sudo install -m 0640 examples/host-exporter.yml /etc/kolla/config/prometheus-host-exporter/config.yml
```

Приоритет: defaults роли → общий config.yml →
`/etc/kolla/config/prometheus-host-exporter/<inventory_hostname>/config.yml`.
Словари сливаются рекурсивно, списки заменяются. Изменять collectors следует в этих
override-файлах; целиком заменять `prometheus_host_exporter_config` не нужно.
Неизвестные ключи отклоняет exporter; после genconfig запускайте валидатор.

`host.name` — inventory identity. `host.nova_name` задайте равным Nova
hypervisor_hostname; при отличающихся именах/instance labels задайте явные
`node_instance`, `libvirt_instance`, `cadvisor_instance`.
Используйте уникальный target/instance для каждого compute, иначе join неоднозначен.

## Метрики и dashboard

Для узлов compute и control доступны [мониторинг одиночных SSD](disk-diagnostics.md), [LVM thin pool](thin-pools.md), [Linux RAID](mdraid.md) и [MegaRAID со StorCLI](megaraid.md).

```sh
sudo install -d /etc/kolla/config/prometheus/prometheus.yml.d
sudo install -d /etc/kolla/config/prometheus/extras/host-exporter
sudo install -d /etc/kolla/config/grafana/dashboards
sudo install -m 0644 monitoring/host-exporter.rules.yml /etc/kolla/config/prometheus/host-exporter.rules
sudo install -m 0644 monitoring/host-overview.json /etc/kolla/config/grafana/dashboards/host-overview.json
sudo install -m 0644 monitoring/profiles/optional-sources.yml /etc/kolla/config/prometheus/prometheus.yml.d/host-optional.yml
sudo install -m 0644 monitoring/profiles/optional-targets.json /etc/kolla/config/prometheus/extras/host-exporter/optional-targets.json
sudo install -m 0644 monitoring/profiles/ipmi-targets.json /etc/kolla/config/prometheus/extras/host-exporter/ipmi-targets.json
```

`.rules` — обязательное расширение для обнаружения штатной ролью. Включите
`enable_prometheus_alertmanager`: в базовой версии доставка rules связана с ним.
Alertmanager notification routing настраивается существующим механизмом Kolla.
Пустые optional targets не дают ложных нулей. Настройка источников описана
в [profile README](../monitoring/profiles/README.md).

Systemd — отдельный opt-in profile `examples/node-systemd.yml`. Он добавляет
host `/run/dbus/system_bus_socket` по тому же пути в Node exporter; одного
`--path.rootfs=/host` для D-Bus недостаточно. Сохраните существующие node-specific
extra volumes и flags при объединении. Общие `prometheus_extra_volumes` профиль
сохраняет. На host должен работать system bus, доступный для UID пользователя
`prometheus` из образа; host D-Bus policy должна разрешать чтение systemd units.
`:ro` socket mount не запрещает D-Bus методы: права определяет bus policy.
Приёмка — `node_scrape_collector_success{collector="systemd"} == 1` и реальные
`node_systemd_unit_state` нужных units. Без этого systemd-панель не считается принятой.

## Linux и OVS bonds

Сетевой профиль и второй образ reader: [network diagnostics](network-diagnostics.md).
Он включает отдельные rules/dashboard и отключён по умолчанию. Для обновления
уже установленного patch 0.1.0 сначала выполните reverse старым комплектом.

## TLS и защищённый inventory

По умолчанию inventory выключен; metrics доступны в monitoring/API сети.
Ограничьте 9188 источниками Prometheus/оператора обычным firewall. Для inventory
объедините `examples/host-exporter-tls.yml` с override и установите в его каталог:
`server.crt`, `server.key`, `inventory.token`, при необходимости `metrics.token`.
Host-specific файлы имеют приоритет над общими. Secrets на deployment host:
владелец operator/root, mode 0600; private key и tokens не добавляются в Git.
Сертификат должен содержать SAN IP/DNS адреса scrape/healthcheck, а server.crt —
необходимую цепочку доверия для встроенного healthcheck. Token — случайная ASCII
строка, отдельная для inventory и metrics.

В host_vars настройте `prometheus_host_exporter_scrape_options` по
`examples/host-vars-tls.yml`. CA/token помещаются в Prometheus extras; конечный путь
`/etc/prometheus/extras/...`. Не отключайте проверку сертификата.
Весь listener переходит на HTTPS, включая healthz/readyz. Смена файлов требует
reconfigure/restart: credentials читаются при запуске.

## Lifecycle

```sh
.venv/bin/kolla-ansible -i /etc/kolla/multinode prechecks --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode genconfig --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode pull --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode deploy --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode reconfigure --tags grafana
```

Genconfig записывает конфигурацию на целевые узлы, но не запускает контейнер.
На каждом compute проверьте `/etc/kolla/prometheus-host-exporter/config.yml`
валидатором `kolla-host-exporter --config <file> --check-config` из venv/exporter
image. Затем после deploy выполните [приёмку](acceptance.md).

Контейнер использует host PID namespace для proc inventory, `USER prometheus`,
read-only выбранные host mounts. Он не privileged. DMI и часть proc могут быть
недоступны из-за прав/hidepid — это отражается статусом collector. Доступ к secrets,
cmdline/environ и чтение произвольных конфигов не предусмотрены.

Контейнерный inventory включается `prometheus_host_exporter_runtime_proxy_enabled`.
Proxy слушает только 127.0.0.1:9189 и допускает `GET /containers/json?all=1`.
Его socket bind `:ro` сам по себе не ограничивает API; запрет обеспечивает HAProxy.
Не монтируйте socket прямо в exporter. Для Podman требуется rootful
`podman.socket` на хосте; включение/права socket — задача подготовки узла.

Изменения config или image tag применяются так:

```sh
.venv/bin/kolla-ansible -i /etc/kolla/multinode pull --tags prometheus
.venv/bin/kolla-ansible -i /etc/kolla/multinode reconfigure --tags prometheus
```

Для отката верните предыдущий image tag и сохранённые override/rules/dashboard,
выполните pull/reconfigure и приёмку. Команду `upgrade --tags prometheus` используйте
только в процедуре обновления всего monitoring stack: upstream роль может менять
формат данных Prometheus.

Для удаления сначала штатно остановите/удалите только `prometheus_host_exporter`
и `prometheus_runtime_proxy` на выбранных compute в окно обслуживания, затем
выключите flag и reconfigure Prometheus для удаления scrape jobs. Простое
`enabled: false` не гарантирует удаления ранее созданного контейнера. Только после
этого можно `apply.py --reverse` и переустановить исходный Kolla-Ansible. Installer
patch не является средством удаления контейнеров или rollback данных Prometheus.
