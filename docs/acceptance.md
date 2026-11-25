# Приёмка на Linux/OpenStack

## Инвентаризация дисков и контроллеров

Запускайте `tools/acceptance.sh storage-inventory` на самом Linux-узле, в пространстве монтирования хоста. Понадобятся распакованный комплект, Bash, Python 3.9 или новее и права на чтение `/sys`, `/proc/self/mountinfo` и указанных каталогов. Команда использует стандартную библиотеку Python и модули из каталога `src` комплекта. Отчёт печатается в stdout в формате JSON. Команда работает до установки экспортера и подключения Prometheus.

По умолчанию проверяется путь `/`. Для Nova или MariaDB передайте фактический каталог сервиса на хосте. Можно повторить `--consumer` несколько раз. Пример для compute с обычным размещением Docker volume:

```sh
tools/acceptance.sh storage-inventory \
  --consumer os=/ \
  --consumer nova-instances=/var/lib/docker/volumes/nova_compute/_data/instances \
  > compute-storage.json
```

На control с MariaDB пример выглядит так:

```sh
tools/acceptance.sh storage-inventory \
  --consumer mariadb=/var/lib/docker/volumes/mariadb/_data \
  > control-storage.json
```

| Раздел JSON | Что можно установить |
|---|---|
| `pci_controllers.items` | PCI-адрес и класс контроллера хранения, ID производителя и устройства, ID подсистемы и привязанный драйвер. `driver: null` означает, что привязка драйвера не обнаружена. |
| `block_devices.items` | Для каждого устройства Linux указаны имя, major:minor и непосредственные зависимости `backed_by`. У раздела это родительский диск, у MD и device-mapper — нижележащие устройства. `dm_name` показывает имя device-mapper. `pci_controller` заполняется при подтверждённой связи с ближайшей PCI-функцией хранения в sysfs. `rotational` передаёт значение очереди ядра, когда оно доступно. |
| `linux_md` | Обнаруженные ядром массивы MD, их участники, деградация и ход восстановления. Пустой список при `source: ok` означает, что при опросе ядро не показало массивов MD. |
| `consumers` | Для каждого пути указаны его точка монтирования, устройство файловой системы `block_device`, встреченные массивы MD и нижележащие устройства Linux в `devices`. Команда разрешает символические ссылки и сопоставляет номер устройства существующего пути с mountinfo. Для ext2/3/4 и XFS поддерживается привязка к устройствам. При недоступном пути, неоднозначном монтировании или неподдерживаемой файловой системе в `status` указывается причина. |

Например, у MariaDB может получиться цепочка `/var/lib/mysql → dm-0 → md0 → sda1, sdb1 → sda, sdb`. На сервере с аппаратным RAID Linux может показывать один диск `sda`. Если PCI-класс функции равен RAID (0104) либо драйвер входит в список `megaraid_sas`, `aacraid`, `hpsa`, `smartpqi`, поле `physical_membership: "unknown"` означает **«состав физических дисков неизвестен»**. Один контроллер может работать в разных режимах. Для подтверждения логических дисков, их состава, слотов и состояния нужен отдельный вывод утилиты конкретного контроллера. У других контроллеров отсутствие поля также не подтверждает отсутствие RAID. [Атрибуты PCI в sysfs](https://docs.kernel.org/PCI/sysfs-pci.html).

Код завершения `0` означает, что опрошены источники и сопоставлены запрошенные пути. Его можно получить и при деградировавшем MD, и при неизвестном составе аппаратного RAID. Код `1` на Linux означает частичный отчёт. Уже прочитанные сведения остаются в JSON, причину указывает соответствующий раздел. Код `2` означает ошибку аргументов. Команда снимает показания последовательно. Если во время опроса менялся состав устройств или монтирования, повторите сбор после завершения операции.

### Проверка комплекта 0.5.0-r2

В гостевой Debian Linux с ядром `6.1.0-56-arm64` команда проверена на виртуальном SSD, исправном и деградировавшем RAID1, а также с эмулированным PCI-контроллером MegaSAS. После удаления участника из RAID1 путь сервиса остался связан с `md0`, число недостающих участников стало равно 1. В отдельном запуске контроллер `1000:0079` с драйвером `megaraid_sas` показывал Linux один диск `sda`. В отчёте диск был привязан к PCI-адресу контроллера, а состав физических дисков имел значение `unknown`. Во всех четырёх сценариях команда работала с UID/GID 65534 и без эффективных Linux capabilities. Проверка слотов на физическом контроллере требует данных с выбранного узла. [Полный пример JSON из QEMU](../examples/storage-inventory-megasas.json).

## Приёмка SSD на compute или control

Запустите команду в пространстве монтирования самого Linux-узла. Нужны Python 3, `lsblk`, `findmnt` и доступ на чтение к HTTP API Prometheus. Используйте имя узла из Kolla inventory, имя потребителя из `disk.consumers` и его существующий канонический каталог **на хосте**. Каталог внутри контейнера можно сопоставить с хостом по [инструкции для SSD](disk-diagnostics.md).

```sh
tools/acceptance.sh disk https://prometheus.example.org:9090 \
  --host compute-a \
  --consumer nova-instances=/var/lib/docker/volumes/nova_compute/_data/instances
```

Для control пример с токеном и внутренним центром сертификации выглядит так:

```sh
python3 tools/disk_acceptance.py https://prometheus.example.org:9090 \
  --host control-a \
  --consumer mariadb=/var/lib/docker/volumes/mariadb/_data \
  --ca-file /etc/monitoring/ca.crt --token-file /etc/monitoring/prometheus.token
```

Можно перенести на узел только [disk_acceptance.py](../tools/disk_acceptance.py). Скрипту достаточно стандартной библиотеки Python. Команда вызывает `lsblk` и `findmnt`, затем читает `/api/v1/rules` и `/api/v1/query`. Параметр `--consumer` можно повторить, чтобы проверить несколько сервисов.

| Что проверяется | Условие успеха |
|---|---|
| Правила и цели | Prometheus успешно вычислил все восемь правил группы `kolla-host-disk`. Для указанного хоста доступны ровно одна цель host exporter и одна цель SMART. |
| Идентификация и здоровье | Для каждой ожидаемой пары «модель + серийный номер» есть текущая серия SMART-устройства и результат чтения, критические состояния отсутствуют. |
| Путь сервиса | Точка монтирования из `findmnt` и все диски из дерева `lsblk` совпадают с метриками экспортера. Серийный номер каждого диска выбранного пути сопоставлен с его SMART-данными. |

При успехе команда печатает по строке на потребителя, например `PASS mariadb → /srv/db → nvme7n1 (SMART)`, и завершается с кодом 0. Ошибка проверки даёт `FAIL` и код 1. Для однодискового NVMe допустимо чтение SMART по имени контроллера. Для пути через несколько дисков требуются однозначные SMART-имена устройств. Недоступный в Linux серийный номер, неоднозначное сопоставление или неподдерживаемая топология требуют отдельной проверки. Показания SMART соответствуют последнему опросу и вычислению правил.

### Проверка без физического узла

В проекте есть [локальный сценарий](../tests/test_disk_acceptance_live.py) для разработчика. Он запускает Prometheus и HTTP-сервис экспортера на loopback и проверяет переход «SMART доступен → данные диска исчезли → данные вернулись». Используются настоящие правила комплекта, тестовое устройство NVMe и заданные ответы Linux-утилит. Для запуска укажите путь к распакованному бинарнику Prometheus 3.2.1:

```sh
PROMETHEUS_BINARY=/path/to/prometheus .venv/bin/python -m pytest -q tests/test_disk_acceptance_live.py
```

## Проверка HTTP и инвентаризации экспортера

Скрипт делает только GET и не меняет кластер. Сначала подтвердите конфигурацию
образа и host mounts, затем HTTP и данные. Пример для выключенного inventory:

```sh
tools/acceptance.sh http://192.0.2.10:9188 --expected-host compute-a
```

Для защищённого inventory и metrics:

```sh
tools/acceptance.sh https://192.0.2.10:9188 --expected-host compute-a --ca-file /secure/monitoring-ca.crt --metrics-token-file /secure/compute-a.metrics.token --inventory-token-file /secure/compute-a.inventory.token
```

IP/пути в примерах заменяются операторскими. Скрипт проверяет HTTP/readiness,
Prometheus exposition, host label, отказ без токена и доступ по токену. Он не
выводит inventory или секреты. Redirects отключены; отправка tokens по plaintext
за пределы loopback отклоняется. Без inventory token ожидается выключенный API (404).

Проверки на compute (Docker; для Podman замените CLI):

```sh
docker exec prometheus_host_exporter /opt/host-exporter/bin/kolla-host-exporter --config /etc/host-exporter/config.yml --check-config
docker exec prometheus_host_exporter /opt/host-exporter/bin/kolla-host-exporter --config /etc/host-exporter/config.yml --healthcheck
docker exec prometheus_host_exporter kolla_set_configs --check
docker inspect --format '{{json .State.Health}}' prometheus_host_exporter
docker inspect --format '{{json .Mounts}}' prometheus_host_exporter
docker inspect --format '{{.Config.User}} {{.HostConfig.Privileged}} {{.HostConfig.PidMode}}' prometheus_host_exporter
```

Ожидается непривилегированный сервис, host PID namespace, read-only источники,
отсутствие прямого runtime socket в mounts exporter. `kolla_set_configs --check`
проверяет доставку файлов, но не доказывает работоспособность источников.

Последовательность стендовой приёмки:

1. Сверьте hostname/kernel/os-release, версии нескольких пакетов и CPU/NUMA с
   хостом. Для RPM проверьте реальную SQLite DB и query read-only под UID exporter.
2. Сверьте процессы по `comm` (не cmdline), CPU delta после двух циклов, RSS/threads
   заданных групп; учитывайте shared RSS и недоступность чужих proc при hidepid.
3. Сравните runtime список с `docker ps -a`/`podman ps -a`, включая остановленный
   тестовый контейнер; подтвердите отказ proxy на POST/DELETE и чужие GET routes.
4. В Prometheus Targets убедитесь в `UP`. Проверьте явные source mappings, Nova
   capacity и VM identities; счётчики гостевой RAM доступны только при balloon stats.
5. Импортируйте/provision dashboard, выберите datasource и compute. Проверьте
   живые панели, несовпадающие inventory/Nova/OS names и IPv6. Отсутствующие
   optional devices должны давать No data, а не «здоровый ноль».
   Для systemd profile отдельно проверьте
   `node_scrape_collector_success{collector="systemd"} == 1` и сопоставьте unit
   state с `systemctl show <unit> --property=ActiveState` на host.
6. На тестовом узле имитируйте недоступный optional source; убедитесь, что другие
   collectors и HTTP живы, появляются failed/stale, прежний snapshot не считается
   новым. После восстановления данные должны обновиться. Эта проверка требует
   отдельного согласованного окна изменения, скрипт её не выполняет.
7. Выполните два последовательных reconfigure, сравните container ID/start time и
   конфиги. Второй запуск без изменений не должен перезапускать сервис. Проверьте
   upgrade image tag и возврат прежнего; проверьте остановку и удаление отдельно.
8. Под рабочей нагрузкой измерьте длительность каждого collector, CPU/RSS самого
   exporter, latency и объём `/metrics`, inventory pagination и cardinality.

Default limits: 10 000 records; source file 16 MiB; результат worker 8 MiB;
HTTP response 4 MiB; страница 500 records; 16 HTTP workers; абсолютный request
deadline 5 s, включая TLS handshake и чтение headers.
Предел snapshot применяется к каждому collector вместе с его state. Данные
больше лимита дают ошибку/partial, а не молчаливое подтверждение полного inventory.
Для 413 запросите `?section=packages&offset=0&limit=100`; передавайте snapshot_id
на следующих страницах. При 409 начните чтение заново: snapshot успел измениться.

## Диагностика

| Симптом | Проверка |
|---|---|
| readyz 503 | required system collector, доступ к /host/etc и /host/proc, ошибки startup |
| collector supported=0 | формат RPM DB, доступность runtime API/инструмента/источника |
| success=0, stale=0 | последний цикл неудачен, но прежний полный снимок ещё свежий |
| stale=1 | с полного успешного снимка прошло два интервала либо его ещё нет |
| metrics 401 | отдельный metrics.token и credentials_file Prometheus |
| inventory 404/401 | выключен API / требуется inventory token |
| TLS healthcheck failed | SAN, срок сертификата, полная цепочка доверия, реальный listen IP |
| контейнеры не видны | proxy включён, rootful socket существует, права proxy, ACL route |
| пустые VM/Nova панели | конкретные metric families и labels, API microversion, source target mapping |

Подробный JSON inventory содержит чувствительные сведения об инфраструктуре.
Храните дампы как диагностические данные с ограниченным доступом, не прикладывайте
их целиком к публичным issue. Логи/конфиги приложений exporter не собирает.
