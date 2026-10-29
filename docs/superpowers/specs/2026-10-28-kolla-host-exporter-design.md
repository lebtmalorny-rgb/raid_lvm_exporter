# Полный комплект host exporter для Kolla Build и Kolla-Ansible

Дата: 2026-10-28. Статус: согласовано пользователем 2026-10-28; реализация 0.1.0 подготовлена к стендовой приёмке.

## Задача и подтверждённые требования

Пользователь запросил exporter с учётом исследованных метрик хоста/гипервизора,
уточнил соответствие подходу Kolla Build и полный комплект для создания и деплоя.
Результат должен позволять собрать образ, развернуть его обычными средствами
Kolla-Ansible, подключить наблюдаемость и проверить установленную систему.

Подтверждены полнота комплекта и способ поставки. Язык, версия базовой Kolla,
граница между новым и существующими экспортерами и приведённые ниже значения
по умолчанию — предложения исполнителя, а не уже согласованные требования.

## Подходы и предлагаемое решение

1. **Новый сервис с образом Kolla и интеграцией в Kolla-Ansible.** Исходники
   exporter самостоятельны; образ наследует Kolla `prometheus-base`; сборка через
   `kolla-build`; запуск и конфигурация следуют соглашениям Kolla. Этот способ
   соответствует уточнению пользователя и принят за основу проекта.
2. **Обычный Dockerfile и отдельный playbook для запуска контейнера.** Возможен,
   но не выполняет уточнённое требование к способу сборки и жизненному циклу.
3. **Один агрегатор всех существующих экспортеров.** Сохраняет один HTTP endpoint,
   но связывает независимые источники, их таймауты и обновления. Предлагается
   использовать отдельные scrape targets и объединять их в Prometheus/Grafana.

Для собственного образа используется документированный `--docker-dir` Kolla.
Это штатный механизм внешних шаблонов, поэтому правка ядра сборщика не нужна.
Для deploy поставляется проверяемый patch set к Kolla-Ansible, добавляющий сервис
в существующую роль `prometheus`, а не параллельный менеджер контейнеров.

## Состав результата

Самостоятельный каталог `kolla-host-exporter/` в текущем workspace:

- исходники Python exporter, пакет установки, зафиксированные зависимости;
- тестовые данные Linux и unit/integration tests, каталог метрик и JSON schema;
- `kolla/docker/prometheus-host-exporter/Dockerfile.j2`;
- примеры `kolla-build.conf` для local sources и зафиксированного release archive;
- patch set Kolla-Ansible, manifest базовых revision и средство проверки/применения;
- inventory/globals/config overrides для Docker и Podman;
- конфигурация Prometheus, recording/alert rules и Grafana dashboard;
- инструкции build, registry, deploy, reconfigure, upgrade, rollback и проверки;
- сценарий приёмки на Linux-стенде и отчёт о реально выполненных проверках.

Имя образа: `prometheus-host-exporter`. Имя контейнера:
`prometheus_host_exporter`. Пространство собственных метрик: `kolla_host_*`.

## Граница полноты метрик

«Все метрики» означает покрытие согласованных категорий в комплекте мониторинга.
Каждая категория имеет явный источник. Существующие метрики сохраняют исходные
имена и единицы. Новый exporter не перепечатывает чужие `/metrics`.

| Категория | Источник и результат |
|---|---|
| CPU, load, RAM, swap, uptime, PSI | Node exporter; реальные показатели ОС |
| Диски, FS, IO, сеть, ошибки интерфейсов | Node exporter; счётчики и ёмкости |
| Nova capacity, allocation, state, ВМ на гипервизоре | OpenStack exporter; отдельно от фактической загрузки ОС |
| CPU/RAM/balloon, disk/network IO ВМ | Libvirt exporter; только доступные гипервизору данные |
| Ресурсы контейнеров | cAdvisor, отдельный контейнер и scrape target |
| Список и состояние контейнеров, image ID/tag | Новый collector Docker/Podman; включает остановленные контейнеры |
| Пакеты ОС, версия/архитектура | Новый collector dpkg/RPM; полный список в JSON, агрегаты и выбранные пакеты в метриках |
| Процессы | Новый collector `/proc`; агрегаты по заданным группам и ограниченный JSON snapshot |
| Hostname, OS/kernel, boot identity | Новый collector; сведения читаются с хоста, а не из контейнера |
| DMI/BIOS, CPU topology, NUMA | Новый inventory collector; доступные поля sysfs/proc, без обещания полного DIMM inventory |
| Systemd units | Опциональный штатный Node collector; конфигурация и панели в комплекте |
| BMC: температура, вентиляторы, PSU, питание | Опциональная интеграция IPMI/Redfish exporter с документированной моделью метрик |
| SMART, FC, multipath | Node FC и опциональные специализированные exporters; явные требования и состояние доступности |
| Логи и содержимое конфигурационных файлов | Вне `/metrics`; ссылки на существующий logging contour, exporter не читает содержимое секретов |

Для каждой строки каталог отмечает: имя/семейство метрики, тип, единицы, labels,
источник, включение, ограничения доступа и проверку. Поддержка optional source
означает поставляемую интеграцию и проверку доступности; отсутствие устройства
или источника отображается как отсутствие данных, а не успешное нулевое значение.
Набор метрик внешних exporters фиксируется относительно конкретных версий.

## Собственный exporter

Предложение по реализации: Python 3.9+, `prometheus_client`, конфигурация YAML с
безопасным разбором. Версии зависимостей выбираются и фиксируются при реализации
под базовые дистрибутивы. Один сервисный процесс обслуживает HTTP и collectors.

- `/metrics` — Prometheus exposition, без PID, container ID и полного списка
  пакетов в labels по умолчанию.
- `/healthz` — жив ли HTTP-процесс; `/readyz` — завершён ли первый цикл обязательных
  collectors и есть ли их свежие данные. Ошибка optional collector не рушит readiness.
- `/api/v1/inventory` — версионированный JSON: system, hardware, packages,
  processes, containers и состояние каждого collector. Поля отсутствующих
  источников не подменяются пустым успешным ответом.
- `/api/v1/inventory?section=packages&offset=0&limit=100` — ограниченная выдача
  со стабильной сортировкой и идентификатором snapshot; лимиты задаёт конфигурация.
- `/metrics` получает готовый snapshot. Медленные операции не запускаются
  синхронно на каждый scrape; один отказ не блокирует остальные collectors.

Периоды по умолчанию: containers/processes 30 s, system/hardware/packages 300 s;
индивидуальный deadline 5 s для быстрых источников и 30 s для packages.
Сбор запускается сразу после старта. Для процесса CPU используются ticks из
`sysconf`, monotonic time, PID вместе со starttime; учитываются исчезающие процессы
и скобки/пробелы в comm. Командные строки и environment процессов не собираются.
Чтение RPM выполняется только фиксированной командой query с timeout и без shell;
поддержка конкретных форматов RPM DB должна проверяться отдельно.

В стандартном профиле обязательным является только `system`: hostname, kernel,
OS и время снимка. Необязательные поля machine_id/DMI не влияют на readiness.
`processes`, `hardware`, `packages` включены как optional; `containers` включается
при настройке runtime API доступа и также optional. Оператор может явно изменить
набор required collectors. `/readyz` возвращает 503 до первого полного успешного
снимка каждого required collector и после его устаревания; иначе 200. Недоступный
optional источник не меняет HTTP readiness. Частично прочитанный `/proc` получает
`partial` и число пропущенных записей; исчезновение PID между чтениями — обычная
гонка, а permission/parse errors учитываются отдельно. Partial не приравнивается
к полному успеху и не обновляет last_success; доступные данные можно выдать со
статусом partial, но они не удовлетворяют требованию ready для required collector.

Для collector публикуются enabled, supported, success, duration, last_success
timestamp и snapshot age. После двух интервалов без успеха данные помечаются stale;
метрики значений устаревшего collector удаляются, служебные метрики остаются.
В JSON сохраняется последний успешный snapshot с явными stale/error/collected_at.
Ошибка не сбрасывает последнее успешное время. В Prometheus нет текстов исключений.

Собственные основные семьи: `kolla_host_info`, `kolla_host_boot_time_seconds`,
`kolla_host_packages_total`, `kolla_host_package_info` для allowlist,
`kolla_host_processes`, `kolla_host_process_group_*`, `kolla_host_containers`,
`kolla_host_container_state`, `kolla_host_collector_*`,
`kolla_host_exporter_build_info`. Точные имена/labels/типы фиксируются в каталоге
до написания collectors и проверяются тестами exposition.

## Образ Kolla Build

- Базовая интеграционная линия: upstream Kolla/Kolla-Ansible `stable/2025.1`,
  конкретные commit SHA фиксируются в manifest перед реализацией.
- Образ наследует `{{ namespace }}/{{ image_prefix }}prometheus-base:{{ tag }}`.
- Используются `Dockerfile.j2`, macros, labels, header/install/footer blocks и
  стандартные механизмы source archive и package overrides.
- Внешняя source section называется точно `prometheus-host-exporter`.
- Нет загрузки исходников с плавающей ветки или установки пакетов при старте.
- Наследуются `kolla_start`, `kolla_set_configs` и механизм CA сертификатов.
  Команда запуска передаётся через `/var/lib/kolla/config_files/config.json`.
- Пользователь `prometheus`; зависимости и приложение устанавливаются при сборке.
- Целевые base distros: Ubuntu 24.04, Debian 12, Rocky 9; архитектуры x86_64/aarch64.
  Матрица template tests отличается от матрицы реально собранных/запущенных образов.
- Целевые хосты первой версии: Ubuntu 24.04, Debian 12, Rocky Linux 9. Приёмочная
  матрица использует совпадающие дистрибутив/major release хоста и образа. Для
  Ubuntu/Debian читается dpkg status; для Rocky — RPM DB инструментами совместимой
  версии из образа. Произвольные cross-distro пары и перенос между форматами RPM DB
  не входят в обещанную совместимость. Неподдерживаемый формат возвращает unsupported.
- SberLinux/ITkey допускается только как отдельный downstream adapter с собственной
  проверкой; совместимость с ним не выводится из совместимости upstream Kolla.
- Примеры offline build описывают local source, wheelhouse/зеркала и предварительно
  загруженные base images. Комплект не содержит зеркала всех OS-репозиториев.

## Kolla-Ansible и жизненный цикл

В patch set входят group vars, inventory group, service definition роли prometheus,
config templates/tasks, prechecks и scrape target. Проверяются common lifecycle
tasks и handlers целевой версии; добавляются отсутствующие необходимые связи.
Покрываются `pull`, `genconfig`, `prechecks`, `deploy`, `reconfigure`, `upgrade`,
`check`, `stop` и стандартный restart/recreate по изменению конфигурации/образа.

Новая inventory group `prometheus-host-exporter` по умолчанию содержит `compute`;
другие узлы добавляются явно. Feature flag по умолчанию выключен. Пример полного
профиля включает его и требуемые штатные exporters. BMC/storage profiles optional.

Настройки интеграции: enable, image/tag, address/port, dimensions, extra volumes,
healthcheck и container engine. Default port 9188, с проверкой конфликта перед
запуском. Адрес выбирается через штатные Kolla address filters, включая IPv6.
Поведение collectors настраивается через service config overrides, без отдельной
Ansible-переменной на каждую метрику. Порядок default → common → host documented.

Конфигурация передаётся через `config_files`/`kolla_set_configs`. Config management
не подменяется bind mount того же конечного файла. В комплекте есть точные команды
build, tag/push, deploy и reconfigure с ограничением по тегу роли и inventory.
Применение patch проверяет базовую revision/контекст и отказывается от неоднозначных
изменений; есть dry-run и rollback patch. Исследованные архивы ITkey не изменяются.

## Доступ к данным и ограничения

Host paths монтируются read-only и только для включённых collectors; нет
`privileged: true` по умолчанию. Полный host root и произвольный file browser не
требуются. Необходимость PID namespace, sysfs/proc и socket GID описывается отдельно.
Ограниченные permissions/hidepid означают partial collection с диагностикой.

Containers collector использует только GET/list/inspect без exec/mutation API.
Доступ к Docker/Podman socket подключается явно; `:ro` mount не объявляется
ограничением Docker API. Профиль с API proxy содержит allowlist необходимых GET
маршрутов; direct socket profile требует явно настроенного доступа.

Inventory API выключен по умолчанию. Для включения на сетевом адресе требуются
TLS и отдельный bearer token из файла; loopback test profile допускает HTTP.
Metrics endpoint может обслуживаться в принятом для Kolla monitoring network
режиме, TLS/auth настраиваются совместно с Prometheus. Токены не вшиваются в образ,
не отображаются в логах, проходят через secret config с ограниченными правами.
JSON pagination, максимальные размеры snapshot/ответа, deadlines и HTTP concurrency
ограничены. Arbitrary path/command/URL из HTTP-запроса не поддерживаются.

## Prometheus, Grafana и отображение

Поставляются scrape integration, alerts на недоступность, failed/stale collectors,
перезапуски и выбранные ресурсные условия, а также dashboard обзора одного хоста.
Используются единицы seconds/bytes/ratio с пояснениями; allocated Nova memory/vCPU
не называются фактически занятой RAM/CPU ОС.

Сопоставление inventory hostname, OS nodename, Nova hypervisor_hostname и адресов
targets задаётся явно в metadata/config. Нельзя предполагать совпадение строк или
одинаковый `instance` центрального OpenStack exporter и host exporters. Dashboard
использует эти отображения; тесты проверяют случай различных имён, IPv6 и несколько
ВМ/контейнеров. Отсутствующий optional source обозначается отдельно.

Grafana показывает метрики и выбранную инвентарную сводку. Полные пакеты/процессы
доступны через защищённый JSON API и документированные запросы. Новый аналог
AdminUI, log storage, Redis pipeline и просмотр содержимого конфигов не входят
в комплект. Существующие OpenSearch/лог-панели могут подключаться ссылками.

## Проверка и критерии готовности

1. Collector tests: обычные и повреждённые входы, permissions, исчезнувший PID,
   PID reuse, stopped containers, dpkg/RPM versions, отсутствие источников.
2. HTTP tests: параллельный scrape, кеш, deadlines, stale transitions, pagination,
   JSON schema, auth/TLS, ограничение размера/путей и отсутствие чувствительных полей.
3. Kolla: `--list-images`, dependency graph и `--template-only` на целевой матрице;
   затем реальная сборка и запуск минимум одного доступного Linux варианта.
4. Kolla-Ansible: применение patch на pinned upstream checkout, syntax/genconfig,
   валидность config.json, JSON/YAML, Docker/Podman mounts, включённые/выключенные
   collectors, IPv4/IPv6, override precedence и повторное применение patch.
5. Prometheus: `promtool check config/rules`, rule unit tests, проверка selectors
   dashboard на fixtures от закреплённых версий exporters.
6. Linux acceptance: deploy → metrics/API → повторный reconfigure без лишнего
   recreate → изменение config с одним нужным restart → upgrade/rollback;
   данные сверяются с ОС, runtime и Nova. Проверяется частичный отказ источника.

Готовность к эксплуатации объявляется только по фактически пройденной матрице.
Если доступен только template/test прогон, результат маркируется соответственно.
Сборка образа, публикация в registry и deploy в реальное облако фиксируются отдельно.
Текущая задача разрешает подготовку полного комплекта; целевой production cluster
и registry пользователь не указал, поэтому удалённый deploy/push не выполняются.

## Решения, оставленные исполнителю

Внутренняя разбивка модулей, test framework, точные dependency pins и организация
fixtures выбираются при реализации в рамках этих интерфейсов. Конкретные версии
optional BMC/storage exporters выбираются по совместимости с целевой Kolla, а их
интеграции и ограничения должны быть явно перечислены в поставке.

Независимая проверка проекта выполнена 2026-10-28. Два замечания о required
collectors/readiness и матрице host OS/image OS разрешены явными предложениями
исполнителя выше. Эти значения согласованы вместе с проектом.

## Проверенные первичные источники

- [Kolla: adding a new image](https://docs.openstack.org/kolla/latest/contributor/adding-a-new-image.html)
- [Kolla 2025.1: custom docker templates и sources](https://docs.openstack.org/kolla/2025.1/admin/image-building.html#custom-docker-templates)
- [Kolla design philosophy](https://docs.openstack.org/kolla/latest/contributor/kolla-design-philosophy.html)
- [prometheus-base Dockerfile, stable/2025.1](https://github.com/openstack/kolla/blob/stable/2025.1/docker/prometheus/prometheus-base/Dockerfile.j2)
- [Kolla start.sh, stable/2025.1](https://github.com/openstack/kolla/blob/stable/2025.1/docker/base/start.sh)
- [Kolla-Ansible prometheus role, stable/2025.1](https://github.com/openstack/kolla-ansible/tree/stable/2025.1/ansible/roles/prometheus)
- Локальные исследованные источники ITkey: `host-info-investigation/sources/ks2026.2/`.
