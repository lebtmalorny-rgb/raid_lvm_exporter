# Комплекты поставки

[Комплект 0.6.0](kolla-host-exporter-kit-0.6.0.tar.gz) содержит исходники,
шаблоны сборки Kolla, патч Kolla-Ansible, правила Prometheus, панели Grafana,
примеры конфигурации и документацию. Python-пакет той же версии доступен как
[wheel](kolla_host_exporter-0.6.0-py3-none-any.whl) и [sdist](kolla_host_exporter-0.6.0.tar.gz).

| Версия комплекта | Изменение |
|---|---|
| [0.1.0](kolla-host-exporter-kit-0.1.0.tar.gz) | Инвентаризация узла и базовая интеграция Kolla |
| [0.2.0](kolla-host-exporter-kit-0.2.0.tar.gz) | Сетевые порты, bonds и OVS |
| [0.3.0](kolla-host-exporter-kit-0.3.0.tar.gz), [0.3.0-r2](kolla-host-exporter-kit-0.3.0-r2.tar.gz) | Одиночные SSD и приёмка по данным Linux и Prometheus |
| [0.4.0](kolla-host-exporter-kit-0.4.0.tar.gz) | Мониторинг LVM thin pool |
| [0.5.0](kolla-host-exporter-kit-0.5.0.tar.gz), [0.5.0-r2](kolla-host-exporter-kit-0.5.0-r2.tar.gz), [0.5.0-r3](kolla-host-exporter-kit-0.5.0-r3.tar.gz) | Linux mdraid, инвентаризация PCI и дисков, разбор StorCLI |
| [0.6.0](kolla-host-exporter-kit-0.6.0.tar.gz) | Периодические снимки MegaRAID, метрики и правила |

Архивы сохранены с исходными контрольными суммами. Для проверки всех 21 файлов
поставки выполните из корня клона `(cd packages && shasum -a 256 -c SHA256SUMS)`.
Порядок установки и отката приведён в [руководстве](../docs/deploy.md).
