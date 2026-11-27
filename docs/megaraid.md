# Мониторинг MegaRAID на compute и control

В версии 0.6.0 экспортер показывает состояние виртуальных дисков MegaRAID (VD), их физических участников и связь с данными Nova, MariaDB или другого сервиса. Профиль включается отдельно на каждом узле. Для обычного SSD используйте [профиль SMART](disk-diagnostics.md), для программного RAID Linux — [mdraid](mdraid.md).

## Подключение на хосте

Понадобятся Linux, Python 3.9+, systemd и установленная утилита StorCLI с доступом к контроллеру. Сначала проверьте путь к бинарному файлу и расположение данных сервиса. Команда для разовой сверки приведена в [инструкции по приёмке](acceptance.md#megaraid-и-storcli).

Из распакованного комплекта установите хостовый сборщик и его зависимости. Родительская директория и файлы должны принадлежать root, поскольку systemd запускает утилиту с правами на чтение контроллера.

```sh
kit=/usr/local/libexec/kolla-host-exporter
pkg="$kit/src/kolla_host_exporter"
sudo install -d -m 0755 "$kit/tools" "$pkg/collectors"
sudo install -m 0644 tools/megaraid_snapshot.py tools/storage_inventory.py \
  tools/storcli_capture.py tools/storcli_parser.py "$kit/tools/"
sudo install -m 0644 src/kolla_host_exporter/__init__.py src/kolla_host_exporter/model.py "$pkg/"
sudo install -m 0644 src/kolla_host_exporter/collectors/__init__.py \
  src/kolla_host_exporter/collectors/common.py src/kolla_host_exporter/collectors/disk.py \
  src/kolla_host_exporter/collectors/mdraid.py "$pkg/collectors/"
sudo install -m 0644 examples/systemd/kolla-megaraid-snapshot.service \
  examples/systemd/kolla-megaraid-snapshot.timer /etc/systemd/system/
```

В `/etc/default/kolla-megaraid-snapshot` укажите установленный StorCLI и фактические каталоги сервисов **на этом хосте**. Например, для control с MariaDB:

```ini
STORCLI=/opt/MegaRAID/storcli/storcli64
CONSUMERS="--consumer mariadb=/var/lib/docker/volumes/mariadb/_data"
```

Для compute пример значения — `CONSUMERS="--consumer nova-instances=/var/lib/docker/volumes/nova_compute/_data/instances"`. Для нескольких каталогов повторите `--consumer`. Если нужны только состояния VD и участников, опустите `CONSUMERS`. Файл окружения храните с владельцем root и правами записи только у root.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now kolla-megaraid-snapshot.timer
sudo systemctl start kolla-megaraid-snapshot.service
cat /run/kolla-megaraid/status.json
systemctl list-timers kolla-megaraid-snapshot.timer
```

Таймер запускает службу через 5 секунд после загрузки и через 60 секунд после завершения предыдущего опроса. Сборщик вызывает `/call show all J nolog` и `/call/vall show all J nolog`. На каждую команду отводится до 20 секунд. При ошибке или частичном результате служба публикует состояние источника и завершается с кодом 1. Время последнего полного опроса сохраняется в `/run` между запусками. После перезагрузки хоста его значение может быть равно 0 до первого полного опроса.

Связь каталога с VD появляется при подтверждении пути в Linux, драйвера `megaraid_sas`, PCI-адреса и уникального идентификатора SCSI NAA. В снимок попадают имя сервиса, номера VD и группы, состояние и наблюдаемые слоты. Исходный JSON StorCLI, полные пути и аппаратные идентификаторы остаются за пределами снимка. Для чтения хостовых устройств и каталогов unit запускается от root и ограничивает capabilities набором `CAP_DAC_OVERRIDE`, `CAP_DAC_READ_SEARCH`, `CAP_SYS_ADMIN` и `CAP_SYS_RAWIO`. Эти права относятся к короткоживущей службе на хосте. Экспортер в контейнере запускается от пользователя `prometheus`.

## Подключение к Kolla и Prometheus

1. Включите узел в группу `prometheus-host-exporter`. По умолчанию пример inventory включает compute. Для control добавьте выбранный хост в эту группу. Объедините [профиль](../examples/megaraid-host.yml) с `/etc/kolla/config/prometheus-host-exporter/<inventory_hostname>/config.yml` на deployment host. При отдельном запуске экспортера задайте `host.name`.
2. Используйте образ, integration patch и правила из комплекта 0.6.0. Для перехода с 0.5.0-r3 примените `--reverse` установщиком предыдущего комплекта к прежнему пропатченному checkout, затем `--check` и `--apply` новым установщиком. Переустановите Kolla-Ansible и укажите тег нового образа. После объединения конфигурации роль добавляет на выбранном узле каталог `/run/kolla-megaraid:/run/kolla-megaraid:ro`. Контейнер получает атомарно обновляемый файл. [Сборка образа](build.md) · [Обновление роли и образа](deploy.md).
3. Скопируйте правила на deployment host. Проверьте `enable_prometheus_alertmanager` для доставки правил штатной ролью. В согласованное окно выполните `pull` и `reconfigure --tags prometheus` по инструкции проекта.

   ```sh
   sudo install -D -m 0644 monitoring/megaraid.rules.yml \
     /etc/kolla/config/prometheus/host-megaraid.rules
   ```

## Метрики и оповещения

| Метрика | Как читать |
|---|---|
| `kolla_host_megaraid_source_up` | 1 для полного свежего опроса StorCLI, 0 при частичном опросе, ошибке чтения или просроченном снимке. |
| `kolla_host_megaraid_last_success_timestamp_seconds` | Unix-время последнего полного опроса, включая полные опросы с деградировавшим VD. Значение 0 означает, что время полного опроса неизвестно. |
| `kolla_host_megaraid_volume_state_info{controller,vd,dg,state}` | Текущее состояние подтверждённого VD. Метки различают `optimal`, `degraded`, `partially_degraded`, `offline`, `recovering` и `unknown`. |
| `kolla_host_megaraid_member_state_info{controller,vd,enclosure,slot,state}` | Сообщённый контроллером участник конкретного VD и его состояние. При пропаже участника номер освободившегося слота может отсутствовать в ответе. |
| `kolla_host_megaraid_consumer_volume_info{controller,vd,consumer}` | Подтверждённая в этом опросе связь сервиса с VD. Список потребителей задаётся в окружении хостовой службы. |

На свежем частичном опросе может быть известен статус `offline`, хотя контроллер перестал показывать участников, а Linux потерял устройство. В таком случае виден алерт по VD без имени сервиса. При полной потере источника или истечении срока снимка прежние значения VD и слотов исчезают. Доступность HTTP-экспортера проверяет базовый алерт по `up`.

Экспортер проверяет файл каждые 15 секунд. По умолчанию срок актуальности снимка — 180 секунд с момента опроса StorCLI. Правила Prometheus вычисляются каждые 30 секунд. Когда связь с сервисом подтверждена, алерт по VD содержит метку `consumer`. Если один том обслуживает несколько настроенных сервисов, каждый получает свой экземпляр алерта.

| Алерт | Условие | Срабатывание |
|---|---|---|
| `KollaHostMegaRAIDVolumeDegraded` | VD находится в состоянии `degraded` или `partially_degraded` | Через 1 минуту, `warning` |
| `KollaHostMegaRAIDVolumeOffline` | Контроллер подтвердил `offline` | При первой оценке, `critical` |
| `KollaHostMegaRAIDSourceUnavailable` | Для включённого коллектора отсутствует полный свежий опрос | Через 1 минуту, `warning` |

Для разбирательства проверьте `journalctl -u kolla-megaraid-snapshot.service`, время снимка и раздел `/api/v1/inventory?section=megaraid`, если защищённая инвентаризация включена. Срок доставки уведомления зависит от настроек Alertmanager и его получателя.

Проверить включённый узел в Prometheus можно запросами:

```promql
kolla_host_megaraid_source_up{host="control-a"}
kolla_host_megaraid_volume_state_info{host="control-a"}
kolla_host_megaraid_consumer_volume_info{host="control-a",consumer="mariadb"}
ALERTS{host="control-a",alertname=~"KollaHostMegaRAID.*",alertstate="firing"}
```

## Отключение

Установите `collectors.megaraid.enabled: false` в override узла и примените `reconfigure --tags prometheus`. Роль уберёт bind mount, а экспортер прекратит публиковать серии MegaRAID. На этом узле остановите таймер командой `sudo systemctl disable --now kolla-megaraid-snapshot.timer`. Дождитесь завершения уже начатого чтения через `systemctl status kolla-megaraid-snapshot.service`. Правила могут продолжать обслуживать остальные узлы. Для полного отката версии используйте прежние образ, patch и профиль по [инструкции по развёртыванию](deploy.md).

## Проверка 0.6.0

На опубликованных JSON для MegaRAID 9560-8i сборщик прочитал 12 VD и 12 физических участников. В QEMU с Debian Linux `6.1.0-56-arm64` каталог на ext4, диск `sda`, драйвер `megaraid_sas`, PCI-адрес и NAA предоставляло ядро. Для двух команд StorCLI использовалась подставная утилита. Выбранное тестовое имя каталога — `mariadb`. [Происхождение исходных отчётов](acceptance.md#megaraid-и-storcli).

| Испытание | Результат для дежурного после выдержки правил |
|---|---|
| Исправный RAID1 | VD в состоянии `optimal`, слоты 4 и 5, алерты отсутствуют |
| Деградация | `VolumeDegraded` для `mariadb`, в списке участников остался слот 4 |
| Подтверждённый Offline при неполной топологии | `VolumeOffline` по контроллеру 0 и VD 0, а также `SourceUnavailable`. Метка сервиса отсутствует |
| Утилита недоступна | Только `SourceUnavailable`, время последнего полного опроса сохранено |
| Возврат к исправному состоянию | Оба участника и привязка `mariadb` вернулись, алерты сняты |

Снимки гостевой ОС включены в комплект. Тест проводит их через коллектор и рендеринг `/metrics`, затем оценивает правила штатным `promtool`. Для повторения после bootstrap выполните `.venv/bin/python -m pytest -q tests/test_megaraid_replay.py tests/test_megaraid_rules.py`. [Снимки гостя](../tests/fixtures/megaraid/qemu-snapshots.jsonl).

Полный прогон дал 479 успешных тестов. Проверка `systemd-analyze verify` прошла для обоих unit-файлов. Kolla собрал локальные Ubuntu/arm64 образы экспортера и network reader с тегом `2025.1-0.6.0-offline`. Во время сборки зеркало Ubuntu было недоступно из Docker, поэтому использованы локальный слой с ранее установленными `python3` и `python3-venv` и заранее загруженные Python wheels. В контейнере экспортера под пользователем `prometheus` проверены HTTP-метрики и JSON-инвентаризация для пяти состояний из таблицы и отдельного случая просроченного снимка. Для воспроизведения свежие снимки в контейнерном тесте получили время текущего прогона.

На первом физическом compute или control сверьте слоты и состояния со штатной StorCLI, проверьте выполнение таймера с правами из unit-файла и получение уведомления через настроенный маршрут Alertmanager.
