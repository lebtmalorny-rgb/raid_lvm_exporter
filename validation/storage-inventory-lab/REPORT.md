# Приёмка команды storage-inventory в Linux QEMU

25 ноября 2026 года штатная команда `tools/acceptance.sh storage-inventory --consumer lab=/srv/data/volumes` отработала в двух Linux-ВМ с четырьмя состояниями дисков. Все четыре запуска вернули код 0 и полный JSON со статусом `ok`. В каждом случае UID/GID процесса составляли 65534, список дополнительных групп был пуст, а `CapEff` равнялся 0. Для подготовки временных ext4 и RAID1 использовались права root внутри ВМ.

| Состояние | Что увидел потребитель | JSON |
|---|---|---|
| Отдельный виртуальный SSD | Путь смонтирован на `sdc`, `rotational=0`, Linux MD пуст | [standalone.json](standalone.json) |
| Собранный Linux RAID1 | `md0` из `sda` и `sdb`, оба `in_sync`, `degraded_disks=0` | [healthy.json](healthy.json) |
| Деградированный Linux RAID1 | После отказа и удаления `sdb` потребитель по-прежнему использует `md0`. В массиве и в цепочке остался `sda`, `degraded_disks=1`. Ядро по-прежнему видит отдельный `sdb` | [degraded.json](degraded.json) |
| Эмулированный MegaSAS с одним томом | `sda` связан с PCI `0000:00:03.0`, класс `0x010400`, ID `1000:0079`, подсистема `1000:9261`, драйвер `megaraid_sas`. Отчёт содержит `physical_membership=unknown`, Linux MD пуст | [megasas.json](megasas.json) |

Проверка воспроизводится из корня рабочего дерева с локальным образом `kolla-host-exporter-test/mdraid-lab:bookworm` (ID `sha256:994ff401eb9bbdf36ed0888d86bd5961ebbd51199a95255903c070dd11024328`).

```bash
validation/storage-inventory-lab/launch.sh acceptance md
validation/storage-inventory-lab/launch.sh acceptance megasas
```

Внутри контейнера QEMU 7.2.22 запускает Debian 6.1.0-56-arm64 с TCG. Диски по 64 МиБ создаются в tmpfs контейнера, сеть отключена, корень контейнера доступен только для чтения, Docker получает `--cap-drop=ALL --security-opt=no-new-privileges`. В режиме MegaSAS используются `-device megasas-gen2,id=raid,addr=3,romfile=,use_jbod=off`, один `scsi-hd`, гостевые драйверы `megaraid_sas` и `sd_mod`. Эмуляция подтверждает цепочку до доступного гостю блочного устройства. Топология накопителей за контроллером физического сервера требует данных с этого сервера.

Версия ядра, SHA-256 файлов команды из загруженного комплекта, права процесса, полный JSON и результаты проверок записаны в [протоколе Linux MD](acceptance-md.log) и [протоколе MegaSAS](acceptance-megasas.log).
