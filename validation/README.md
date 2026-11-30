# Исследования и испытания

| Проверка | Где посмотреть результат |
|---|---|
| Исходная архитектура host exporter, выбор источников, интеграция с Kolla | [Согласованный проект](../docs/superpowers/specs/2026-10-28-kolla-host-exporter-design.md), [первоначальный проект](research/initial-design.md), [сверка исходников с извлечёнными компонентами KeyStack](research/source-verification.json) |
| Отдельный SSD, здоровый и деградированный RAID1, виртуальный MegaSAS | [Отчёт QEMU с четырьмя конфигурациями](storage-inventory-lab/REPORT.md) |
| LVM thin pool | [Описание опыта](../docs/thin-pools.md), [протокол гостя](history/thin-lab-guest-final.log), [сценарий](thin-lab/) |
| Linux mdraid | [Испытание, воспроизведение и ограничения](../docs/mdraid.md), [снимки по этапам](history/mdraid-lab-observations.jsonl), [результаты запросов Grafana](history/mdraid-grafana-results.log) |
| StorCLI, полные и несогласованные отчёты | [Проверка опубликованных примеров Scality](storcli-reference/README.md), [инвентаризация MegaSAS в QEMU](storcli-inventory-lab/acceptance-megasas.log) |
| MegaRAID, периодические снимки и отдача метрик | [Протокол QEMU](megaraid-runtime-lab/acceptance-megasas.log), [проверка HTTP](megaraid-runtime-lab/metrics-http.log), [поставка и подключение](../docs/megaraid.md) |
| Исчезновение и возврат ожидаемого VD на control | [Отчёт Proxmox](proxmox-megaraid-vd/REPORT.md), [17 наблюдений Prometheus](proxmox-megaraid-vd/result.json) |
| Тот же сценарий на Kolla all-in-one и живые пути Nova, MariaDB, Cinder | [Отчёт AIO](proxmox-megaraid-vd/aio/REPORT.md), [топология дисков](proxmox-megaraid-vd/aio/run-20261127T205417595911Z/live-storage.json) |
| Сеть, OVS, Kolla и сборка | [Исследование](../docs/network-diagnostics-research.md), [проверки сети](../docs/network-validation.md), [другие протоколы сборок и испытаний](history/) |
| Полный прогон при публикации 30 ноября 2026 года | [479 тестов прошли, в том числе с локальным Prometheus](history/pytest-0.6.0-publication.log) |

В двух опытах Proxmox экспортер 0.6.0 и Prometheus работали в гостевых ВМ. Ошибку
MegaRAID моделировали ответами StorCLI. На all-in-one дополнительно прочитали
настоящие точки монтирования и топологию устройств гостевой ОС. Проверка SMART
физического диска требует доступа к устройству на соответствующем сервере.

Имена узлов, адреса управления, номера и UUID гостевых ВМ и локальные пути
оператора в публичной копии заменены примерами. Метрики, последовательность
переходов, времена и состояния тревог сохранены. Для повторения задайте свои
SSH-алиасы с закреплёнными ключами и UUID выделенных тестовых ВМ.
