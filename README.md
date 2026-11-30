# Kolla host exporter 0.6.0

Экспортер показывает, какие диски обслуживают каталог Nova, MariaDB или другого
сервиса на узле OpenStack. Профили для обычного SSD, Linux RAID, LVM thin pool
и MegaRAID можно включать по отдельности на compute и control.

| Что установлено на узле | Что видно в мониторинге | Документация |
|---|---|---|
| SSD без RAID | Привязка пути к диску и доступность SMART ожидаемого устройства | [Профиль SSD](docs/disk-diagnostics.md) |
| Linux mdraid | Состав массива, деградация, восстановление и затронутый путь сервиса | [Профиль mdraid](docs/mdraid.md) |
| LVM thin pool | Заполнение данных и метаданных, доступность записи и флаг проверки | [Профиль LVM](docs/thin-pools.md) |
| Аппаратный MegaRAID | Состояние VD и его участников, привязка к сервису, ошибки StorCLI | [Профиль MegaRAID](docs/megaraid.md) |

Для развёртывания доступны [комплект 0.6.0](packages/kolla-host-exporter-kit-0.6.0.tar.gz),
[контрольные суммы](packages/SHA256SUMS) и [предыдущие версии](packages/README.md).
Исходный [проект экспортера](docs/superpowers/specs/2026-10-28-kolla-host-exporter-design.md),
[результаты испытаний](validation/README.md) и [отчёт Kolla all-in-one](validation/proxmox-megaraid-vd/aio/REPORT.md)
описывают, что проверено. Обнаружение исчезнувшего ожидаемого VD после двух полных
опросов реализовано в [стендовом прототипе](validation/proxmox-megaraid-vd/prototype.yml).

Комплект исходников, сборки образа и интеграции с Kolla-Ansible Epoxy 2025.1.
Новый exporter собирает инвентаризацию ОС, пакетов, процессов, topology/NUMA/DMI
и, по выбору, список контейнеров. Node, OpenStack, Libvirt exporters и cAdvisor
сохраняют собственные метрики; общий Grafana dashboard связывает источники.

Образ `prometheus-host-exporter` наследует штатный `prometheus-base`, собирается
`kolla-build` и запускается через `kolla_start`/`config_files`. Patch расширяет
существующую роль `prometheus`; отдельного менеджера контейнеров нет.

1. [Сборка, зависимости и поддерживаемые платформы](docs/build.md).
2. [Деплой, конфигурация, TLS, обновление и откат](docs/deploy.md).
3. [Каталог метрик и границы источников](docs/metrics.md).
4. [Приёмка и диагностика](docs/acceptance.md).
5. [Что действительно проверено](docs/validation.md).

Сетевое расширение: [настройка Linux/OVS ports и bonds](docs/network-diagnostics.md),
[проверки 0.2.0](docs/network-validation.md),
[исследование источников](docs/network-diagnostics-research.md) и
[согласованный проект](docs/superpowers/specs/2026-10-29-network-diagnostics-design.md).
Collectors optional; комплект включает два Kolla-образа, network dashboard и rules.

Для одиночных SSD на compute и control доступен профиль дисковой диагностики.
Он связывает локальные диски с путями сервисов и обнаруживает потерю SMART по
ожидаемому SSD. В комплекте 0.3.0-r2 команда `tools/acceptance.sh disk` сверяет
реальный путь сервиса и диски Linux с данными Prometheus. [Настройка](docs/disk-diagnostics.md) · [Приёмка SSD](docs/acceptance.md#приёмка-ssd-на-compute-или-control).

Версия 0.4.0 показывает заполнение данных и метаданных активных LVM thin pool,
режим пула и флаг проверки метаданных. Профиль включается по узлам.
[Настройка thin pool](docs/thin-pools.md).

В 0.5.0 экспортер показывает состояние Linux RAID, состав массива и ход
восстановления. По пути данных Nova или MariaDB можно увидеть, какой массив
обслуживает этот каталог. [Настройка и проверка mdraid](docs/mdraid.md).

В комплекте **0.5.0-r2** команда `tools/acceptance.sh storage-inventory` собирает
PCI ID и драйверы контроллеров, дерево устройств Linux, состав MD и привязку
каталогов сервисов. Инвентаризацию можно запустить на узле до установки образов.
[Команды для compute и control](docs/acceptance.md#инвентаризация-дисков-и-контроллеров).

В комплекте **0.5.0-r3** можно дополнить этот отчёт данными MegaRAID. Для каталога
Nova или MariaDB команда показывает виртуальный диск RAID и занятые им слоты,
если PCI-адрес и идентификатор диска совпали с данными Linux. Сохранённые ответы
StorCLI можно разобрать на другой машине. Для одиночного SSD достаточно прежнего
профиля SMART. [Примеры команд и чтение отчёта](docs/acceptance.md#megaraid-и-storcli).

В **0.6.0** MegaRAID можно опрашивать постоянно на выбранных compute и control.
В Prometheus видны состояние виртуальных дисков и их участников, время последнего
полного опроса и имена сервисов, для которых подтверждён том. Отдельные алерты
сообщают о деградации, переходе тома в offline и потере данных StorCLI.
[Подключение MegaRAID и проверка алертов](docs/megaraid.md).

Начало работы на build/deploy машине с Python 3.10–3.12, Git и Docker:

```sh
PYTHON=python3.11 tools/bootstrap-dev.sh
tools/verify.sh
```

Bootstrap скачивает зависимости и pinned upstream sources; кластер не меняет.
`versions.json` и `integration/kolla-ansible/manifest.json` задают точные revisions.
Patch отклоняет другой HEAD. Переход на ITkey/PVS fork требует отдельного переноса.

`/metrics`, `/healthz`, `/readyz`; JSON `/api/v1/inventory` выключен по умолчанию.
Сетевой inventory требует TLS и отдельного bearer token. Сервис непривилегированный;
опциональный HAProxy ограничивает runtime API одним GET. Сам proxy имеет доступ
к привилегированному сокету runtime, поэтому его образ и конфиг — доверенная часть.

Локальные тесты и запуск на fixtures не заменяют Linux/OpenStack приёмку.
Redfish/multipath профили подключают существующие exporters и проверяют доступность;
vendor-specific метрики и настройка SAN в этот release не входят.
