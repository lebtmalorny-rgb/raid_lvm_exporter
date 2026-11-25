# Одиночный SSD на compute и control

В версии 0.3.0 коллектор `disk` сопоставляет настроенные пути на хосте с точками монтирования и локальными блочными устройствами. Prometheus сравнивает перечень ожидаемых SSD с ответами отдельного `smartctl_exporter`. Узел с одним SSD — штатная конфигурация. Профиль включается по узлам.

## Настройка

1. Включите выбранные узлы в группу `prometheus-host-exporter` инвентаря Kolla. Группа в базовом примере включает compute. Контроллер можно добавить индивидуально в `[prometheus-host-exporter]` или включить всю группу `control` в `[prometheus-host-exporter:children]`, если мониторинг нужен на каждом контроллере. Общие шаги описаны в [руководстве по развёртыванию](deploy.md).
2. Подключите SMART-экспортер узла по [инструкции профиля](../monitoring/profiles/README.md). Для одного хоста задайте одну цель с метками `job="host-optional", source="smartctl", host="<inventory_hostname>"`. В Prometheus запросите `smartctl_device{job="host-optional",source="smartctl"}` и сверьте накопитель с физической инвентаризацией. В поле `disk.expected` перенесите точные значения `model_name` и `serial_number`. Пустой серийный номер требует выяснения на стороне SMART. Обращение к сменному имени вроде `sda` служит только для сверки текущей топологии.
3. Объедините [пример для compute](../examples/disk-compute.yml) или [для control](../examples/disk-control.yml) с файлом `/etc/kolla/config/prometheus-host-exporter/<inventory_hostname>/config.yml`. Kolla подставляет `host.name` из inventory. При самостоятельном запуске задайте его явно. Списки заменяются целиком. При плановой замене SSD обновите идентификатор в конфигурации узла.
4. В `disk.consumers` укажите реально используемые канонические пути **на хосте**. Для тома контейнера проверьте `Source` и `Destination` в выводе `docker inspect --format '{{json .Mounts}}' <контейнер>` или соответствующей команде Podman. Для Nova найдите активный `instances_path` и монтирование, содержащее этот каталог. Добавьте к `Source` часть пути после `Destination`. Например, при монтировании тома `nova_compute` в `/var/lib/nova` и стандартном `instances_path` нужен каталог `instances` внутри этого тома. Это сопоставление относится к локальным файлам ВМ. На control проверьте том конкретного экземпляра MariaDB или RabbitMQ. Для проверки пользуйтесь `readlink -e <путь>`, `findmnt -T <путь>` и `lsblk -o NAME,TYPE,PKNAME,MAJ:MIN,MODEL,SERIAL,MOUNTPOINTS`.
   Если для сервиса предусмотрена определённая ФС, укажите её в необязательном поле `mountpoint`, например `{name: mariadb, path: /srv/db/mysql, mountpoint: /srv/db}`. При исчезновении монтирования появится `unexpected_mountpoint`, а связь с диском будет снята.
5. Добавьте правила из комплекта к уже подключённому основному набору. Обновите обзорный Grafana dashboard при его использовании.

```sh
sudo install -m 0644 monitoring/host-exporter.rules.yml /etc/kolla/config/prometheus/host-exporter.rules
sudo install -m 0644 monitoring/disk.rules.yml /etc/kolla/config/prometheus/host-disks.rules
sudo install -m 0644 monitoring/host-overview.json /etc/kolla/config/grafana/dashboards/host-overview.json
```

Для перехода с 0.2.0 используйте новый образ и полный Kolla-Ansible patch из 0.3.0. В checkout с уже установленным старым patch сначала выполните `--reverse` **старым** комплектом, затем `--check` и `--apply` новым и переустановите Kolla-Ansible. Доставка правил и reconfigure описаны в [руководстве](deploy.md).

## Что видит оператор

Опрос по TLS или с аутентификацией можно вынести в отдельный SMART job. Укажите те же метки `host`, `source` и итоговую метку `job=host-optional`, как в [примере target relabeling](../monitoring/profiles/README.md). В Prometheus запрос `up{job="host-optional",source="smartctl",host="<inventory_hostname>"}` должен вернуть одну серию.

| Событие | Условие |
|---|---|
| `KollaHostDiskSmartDataMissing` | SMART-цель доступна, но для ожидаемой пары «модель + серийный номер» нет достоверных данных о состоянии. Замена устройства под тем же именем Linux также обнаруживается. |
| `KollaHostDiskSmartHealthFailed` | SMART сообщает об отказе или NVMe выставляет критическое предупреждение. При текущей привязке доступны имя потребителя и точка монтирования. |
| `KollaHostOptionalSourceDown` | Prometheus видит настроенную цель SMART и не может её опросить. |
| `KollaHostDiskSmartTargetMissing` | Хост объявляет ожидаемые SSD, а цели SMART для этого хоста в Prometheus нет. |

В Grafana выберите узел в **Kolla host overview**. Панели показывают ожидаемые SSD, текущие алерты, потребителей, NVMe-ресурс и ошибки, среднюю задержку по диску, файловые системы read-only и долю свободных inode. Для ручной проверки запросите `kolla_host_disk_expected_info`, `kolla_host_disk_consumer_status` и `kolla_host_disk_consumer_info` с фильтром по `host`. Для NVMe один физический контроллер может обслуживать несколько пространств имён. Его SMART-событие может затронуть несколько путей. Значения `disk_consumer_info` описывают связи и не предназначены для подсчёта физических дисков.

Коллектор читает таблицу монтирования хоста и sysfs. Для ext2/3/4 и XFS он прослеживает разделы и зависимости device-mapper, включая обычный однодисковый LVM. Сетевые и неподдерживаемые ФС, неоднозначные наложенные монтирования и внешние журналы получают отдельный статус. Для заполнения данных и метаданных LVM thin pool включите [профиль thin pool](thin-pools.md). Путь потребителя задаётся оператором. Разрешение пути по таблице монтирования показывает его backing device, но существование самого каталога, конфигурацию сервиса и размещение каждой ВМ проверяют отдельно. При запрете чтения `/host/proc/1/mountinfo` или недоступном графе устройств в статусе потребителя видна причина. При ошибке или устаревании снимка предыдущая привязка исключается из метрик.

SMART exporter 0.12.0 кэширует результат на `--smartctl.interval` и не публикует время чтения устройства. Учитывайте этот интервал вместе с частотой опроса Prometheus при выборе времени ожидания. Эта версия для некоторых отсутствующих полей NVMe отдаёт ноль. У SATA частичный код 4 может означать сбой дополнительной команды при успешно прочитанном состоянии здоровья. Подтверждённое `passed=true` в таком случае учитывается. Отдельный ноль в поле NVMe не подтверждает наличие датчика или остаточный ресурс. Для SATA интерпретация атрибутов износа зависит от модели. [Чтение и кэширование SMART](https://github.com/prometheus-community/smartctl_exporter/blob/v0.12.0/readjson.go) · [Преобразование полей в метрики](https://github.com/prometheus-community/smartctl_exporter/blob/v0.12.0/smartctl.go).

## Проверка 0.3.0

Локально собраны Kolla-образы Ubuntu/aarch64 `prometheus-host-exporter` и `prometheus-host-network-reader` с тегом `2025.1-0.3.0`. В собранном экспортёре под пользователем `prometheus` через HTTP проверены `/metrics` и `/api/v1/inventory?section=disk` на двух Linux-фикстурах.

| Фикстура | Полученная привязка |
|---|---|
| Compute, каталог локальных ВМ под корневой ФС ext4 на разделе SATA SSD | `nova-instances → / → sda` |
| Control, каталог MariaDB на XFS поверх LVM и раздела NVMe | `mariadb → /var/lib/docker → nvme7n1`, контроллер `nvme3` |

Promtool 3.2.1 проверил правила на пропажу и замену SSD, потерю SMART-цели, подтверждённую неисправность и восстановление опроса. Физическая приёмка остаётся за целевыми узлами. Для неё сверьте SMART-идентификатор и `findmnt -T` для каждого потребителя с метриками экспортера, затем проверьте событие и восстановление на тестовом SMART-источнике.

Комплект 0.3.0-r2 включает [команду приёмки SSD на узле и воспроизводимую проверку без оборудования](acceptance.md#приёмка-ssd-на-compute-или-control). Она подходит для уже установленного экспортера 0.3.0.
