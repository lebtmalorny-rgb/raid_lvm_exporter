# Дополнительные источники

`optional-sources.yml` — фрагмент Kolla Prometheus merge, а не замена prometheus.yml.
Исходные JSON files пусты; до настройки targets панели показывают No data.
В `optional-targets.json` укажите существующие endpoints и inventory-имя хоста:

```json
[
  {"targets": ["192.0.2.10:9633"], "labels": {"host": "compute-a", "source": "smartctl"}},
  {"targets": ["192.0.2.10:9911"], "labels": {"host": "compute-a", "source": "multipath"}}
]
```

Это только образец структуры с документальными IP: замените адреса/порты на реальные.
Экспортеры разворачиваются отдельно, их права не передаются host exporter.
SMART profile рассчитан на smartctl_exporter 0.12.0 и доступ к нужным block devices.
Для FC используется `--collector.fibrechannel` Node exporter 1.8.2 и host sysfs.

Для удалённого IPMI 1.10.1 используйте `ipmi-targets.json`:

```json
[
  {"targets": ["192.0.2.100"], "labels": {"host": "compute-a", "source": "ipmi", "exporter_address": "192.0.2.20:9290"}}
]
```

Адрес BMC идёт в параметр `target`, а запрос — в `exporter_address`. Учётные данные
хранятся в конфигурации IPMI exporter, не в discovery labels или этом комплекте.
`up` означает доступность HTTP endpoint; `ipmi_up` — успешность сбора датчиков.
Температура, RPM, питание и sensor state имеют отдельные панели.

Для Redfish и multipath комплект даёт подключение существующего `/metrics`, явный
label `source` и контроль доступности. Универсальная схема их метрик не задана:
производитель, реализация и версия различаются. Панели состояния путей/PSU Redfish
нужно дополнить по фактической схеме выбранного exporter. Доступность endpoint
не доказывает исправность SAN или BMC. Этот профиль не настраивает multipath/Cinder.

Если endpoint требует TLS/auth, создайте отдельный job с `scheme`, `tls_config`,
`authorization.credentials_file`; secrets доставляются через Prometheus extras.
Для [профиля SSD](../../docs/disk-diagnostics.md) удалите этот target из обычного
HTTP file_sd и сохраните метки `host=<inventory_hostname>`, `source=smartctl`.
В отдельном SMART job добавьте target relabeling, чтобы к нему применились общие правила:

```yaml
relabel_configs:
  - target_label: job
    replacement: host-optional
```

Не помещайте пароли в labels. Область допустимых targets ограничьте monitoring сетью.
