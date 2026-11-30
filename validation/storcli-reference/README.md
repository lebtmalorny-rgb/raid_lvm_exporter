# Проверка на опубликованных ответах StorCLI

На согласованной паре файлов Scality разборщик вывел 12 виртуальных дисков с
состоянием `optimal` в исходном обозначении `Optl`. После замены подробного
отчёта версией без VD 228 разборщик вернул `partial` и 11 согласованных VD.
Сохранены [полный результат](verified-published.json) и [результат при расхождении](verified-different_snapshot.json).

Для повторения из корня этого репозитория выполните команды ниже. Исходные
файлы скачиваются по фиксированному коммиту [Scality raidmgmt](https://github.com/scality/raidmgmt/tree/be5cf294989525427c9f4e45de3014801750ff52/pkg/implementation/raidcontroller/megaraid/testdata).

```sh
cd validation/storcli-reference
base=https://raw.githubusercontent.com/scality/raidmgmt/be5cf294989525427c9f4e45de3014801750ff52/pkg/implementation/raidcontroller/megaraid/testdata
curl -fL "$base/controllers/c0.json" -o scality-controllers-c0.json
curl -fL "$base/logicalvolumes/show/all.json" -o scality-logicalvolumes-show-all.json
curl -fL "$base/logicalvolumes/show/all_NOv228.json" -o scality-logicalvolumes-show-all_NOv228.json
shasum -a 256 -c INPUT-SHA256SUMS && python3 replay.py ../../tools/acceptance.sh
```
