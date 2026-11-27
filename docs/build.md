# Сборка

Рабочая директория команд — корень распакованного комплекта. Development/build
Python: 3.10–3.12; runtime: Python 3.9+. Нужны Git, Docker daemon, доступ к PyPI,
GitHub, Ansible Galaxy и пакетным зеркалам базового дистрибутива.

```sh
PYTHON=python3.11 tools/bootstrap-dev.sh
tools/verify.sh
```

Bootstrap создаёт `.venv`, скачивает точные revisions в `vendor-references`, ставит
проверяемые версии collections в `.cache/collections`, скачивает promtool 3.2.1
с SHA256-проверкой. Существующий checkout с другим HEAD не перезаписывается.
Ключевые версии зафиксированы; транзитивные Python dependencies, базовые OCI tags
и apt/dnf repositories не являются полным воспроизводимым lock всех байтов образа.

Для собственного registry задайте реальные значения вместо образца:

```sh
mkdir -p artifacts/build
PYTHON=.venv/bin/python KOLLA_BUILD=.venv/bin/kolla-build tools/build-image.sh --base ubuntu --namespace registry.example.org/kolla --tag 2025.1-host-exporter-0.6.0 --threads 1 --logs-dir artifacts/build
docker push registry.example.org/kolla/prometheus-host-exporter:2025.1-host-exporter-0.6.0
```

Также опубликуйте `prometheus-host-network-reader` с тем же тегом. Wrapper строит
оба образа; второй наследует первый и запускает локальный reader под root.
Публикацию выполняют только после настройки своего registry. Wrapper создаёт
sdist и временный source config; штатный Kolla строит родителей `base` и
`prometheus-base`. Авторизация registry — обычными средствами Docker, секреты
не передаются в Dockerfile. Для Docker Desktop при необходимости задайте
`DOCKER_HOST=unix:///Users/<user>/.docker/run/docker.sock`.

Штатные Node/OpenStack/Libvirt/cAdvisor и HAProxy берутся из того же Kolla release.
Если они ещё не собраны, пример команды (тег равен `openstack_tag` вашего deploy):

```sh
.venv/bin/kolla-build --base ubuntu --namespace registry.example.org/kolla --tag 2025.1 --threads 1 '^(haproxy|prometheus-node-exporter|prometheus-openstack-exporter|prometheus-libvirt-exporter|prometheus-cadvisor)$'
```

Опубликуйте эти образы обычным pipeline. HAProxy runtime proxy использует
`prometheus_host_exporter_runtime_proxy_image_full`, по умолчанию тег
`prometheus_tag`, а не отдельный тег host exporter.

Матрица:

| Base | x86_64 | aarch64 |
|---|---|---|
| Ubuntu 24.04 | native template проверен | image build + fixture runtime проверены |
| Debian 12 | native template проверен | native template проверен |
| Rocky 9 | native template проверен | native template проверен |

Только Ubuntu/aarch64 образ реально собирался в этой работе. Rocky RPM SQLite DB
и реальные права host mounts требуют приёмки на целевом Linux. Возможный symlink
`/var/lib/rpm` на `/usr/lib/sysimage/rpm` задаётся через
`prometheus_host_exporter_rpm_database` как фактический source directory.

## Сборка без внешней сети

Предварительно зеркалируйте base images, apt/dnf repositories, pinned upstream
checkouts и Ansible collections. Для Python добавьте wheelhouse совместимого
target Python/architecture: `prometheus-client`, PyYAML, setuptools, wheel ровно
версий из requirements/pyproject. Разместите файлы в каталоге с именем
`wheelhouse`: Kolla упакует его как `additions/wheelhouse/*.whl`.

Пример дополнительного Kolla config `offline.conf`:

```ini
[prometheus-host-exporter-additions-wheelhouse]
type = local
location = /srv/kolla-offline/wheelhouse
```

```sh
PYTHON=.venv/bin/python KOLLA_BUILD=.venv/bin/kolla-build tools/build-image.sh --config-file offline.conf --template-override kolla/offline-overrides.j2 --base ubuntu --namespace registry.example.org/kolla --tag 2025.1-host-exporter-0.6.0
```

Python install использует `--no-index`. Для установки системных пакетов требуются
репозитории целевого дистрибутива или подготовленный слой с зависимостями.
Для 0.6.0 проверена [сборка с локальным слоем Ubuntu и wheelhouse](megaraid.md#проверка-060).

## Пакет поставки

`tools/release.sh` создаёт архив только из committed файлов и SHA256 sidecar.
Он требует чистый Git checkout. Обычный Python sdist и wheel:

```sh
.venv/bin/python -m build --no-isolation
tools/release.sh
```

Механизм custom templates: [официальная Kolla документация](https://docs.openstack.org/kolla/2025.1/admin/image-building.html#custom-docker-templates).
