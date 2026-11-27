import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "integration/kolla-ansible/apply.py"


def run(*args, cwd=None):
    return subprocess.run([str(x) for x in args], cwd=cwd, capture_output=True, text=True)


@pytest.fixture
def checkout(tmp_path):
    assert INSTALLER.exists(), "Kolla-Ansible integration is not implemented"
    target = tmp_path / "kolla-ansible"
    p = run("git", "clone", "--no-hardlinks", ROOT / "vendor-references/kolla-ansible", target)
    assert p.returncode == 0, p.stderr
    return target


def install(checkout, action):
    return run(sys.executable, INSTALLER, action, checkout)


def test_patch_apply_idempotence_and_reverse_preserve_unrelated(checkout):
    assert install(checkout, "--check").returncode == 0
    unrelated = checkout / "operator-notes.txt"
    unrelated.write_text("keep me\n")
    first = install(checkout, "--apply")
    assert first.returncode == 0, first.stderr
    second = install(checkout, "--apply")
    assert second.returncode == 0 and json.loads(second.stdout)["state"] == "already_applied"
    template = checkout / "ansible/roles/prometheus/templates/prometheus-host-exporter.json.j2"
    assert template.exists()
    assert install(checkout, "--reverse").returncode == 0
    assert not template.exists()
    assert unrelated.read_text() == "keep me\n"
    assert run("git", "diff", "--exit-code", cwd=checkout).returncode == 0


def test_patch_rejects_wrong_revision_without_changes(checkout):
    p = run("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-m", "different revision", cwd=checkout)
    assert p.returncode == 0
    p = install(checkout, "--apply")
    assert p.returncode != 0 and "revision" in p.stderr.lower()
    assert run("git", "diff", "--exit-code", cwd=checkout).returncode == 0


def test_patch_conflict_does_not_apply_other_files(checkout):
    main = checkout / "ansible/roles/prometheus/defaults/main.yml"
    main.write_text("operator replaces service definitions\n")
    before = run("git", "diff", cwd=checkout).stdout
    assert install(checkout, "--apply").returncode != 0
    assert run("git", "diff", cwd=checkout).stdout == before


def render(checkout, name, variables):
    path = checkout / "ansible/roles/prometheus/templates" / name
    env = Environment(undefined=StrictUndefined)
    env.filters.update(to_json=json.dumps, to_nice_yaml=lambda value: yaml.safe_dump(value, sort_keys=False),
                       bool=bool)
    return env.from_string(path.read_text()).render(**variables)


@pytest.mark.parametrize("engine", ["docker", "podman"])
@pytest.mark.parametrize("address", ["192.0.2.10", "2001:db8::10"])
def test_config_json_and_source_mapping(checkout, engine, address):
    assert install(checkout, "--apply").returncode == 0
    c = {"http": {"listen": address, "port": 9188},
         "host": {"name": "inventory-a", "nova_name": "nova.example",
                  "node_instance": f"[{address}]:9100" if ":" in address else address + ":9100"},
         "collectors": {"containers": {"engine": engine, "enabled": False}}}
    variables = {"container_config_directory": "/var/lib/kolla/config_files",
                 "prometheus_host_exporter_effective_config": c}
    doc = json.loads(render(checkout, "prometheus-host-exporter.json.j2", variables))
    assert doc["command"] == "/opt/host-exporter/bin/kolla-host-exporter --config /etc/host-exporter/config.yml"
    assert doc["config_files"][0]["dest"] == "/etc/host-exporter/config.yml"
    assert doc["config_files"][0]["owner"] == "prometheus"
    actual = yaml.safe_load(render(checkout, "prometheus-host-exporter.yml.j2", variables))
    assert actual["host"]["name"] == "inventory-a"
    assert actual["host"]["nova_name"] == "nova.example"
    assert actual["http"]["listen"] == address


def test_secure_inventory_files_use_explicit_destinations(checkout):
    assert install(checkout, "--apply").returncode == 0
    c = {"http": {"tls_cert": "/etc/host-exporter/server.crt",
                  "tls_key": "/etc/host-exporter/server.key",
                  "inventory_token_file": "/etc/host-exporter/inventory.token",
                  "metrics_token_file": "/etc/host-exporter/metrics.token"}}
    result = json.loads(render(checkout, "prometheus-host-exporter.json.j2", {
        "container_config_directory": "/var/lib/kolla/config_files",
        "prometheus_host_exporter_effective_config": c}))
    paths = {x["dest"]: x for x in result["config_files"]}
    assert paths["/etc/host-exporter/server.key"]["perm"] == "0600"
    assert paths["/etc/host-exporter/inventory.token"]["perm"] == "0600"


def test_proxy_config_targets_only_local_runtime(checkout):
    assert install(checkout, "--apply").returncode == 0
    result = json.loads(render(checkout, "prometheus-runtime-proxy.json.j2", {
        "container_config_directory": "/var/lib/kolla/config_files"}))
    assert result["command"] == "/usr/sbin/haproxy -W -db -f /etc/haproxy/host-runtime.cfg"
    assert result["config_files"][0]["dest"] == "/etc/haproxy/host-runtime.cfg"


@pytest.mark.parametrize('evaluation_interval', [None, '30s'])
def test_full_prometheus_template_places_exporter_inside_scrape_configs(checkout, tmp_path, evaluation_interval):
    import re
    assert install(checkout, "--apply").returncode == 0
    source = (checkout / "ansible/roles/prometheus/templates/prometheus.yml.j2").read_text()
    variables = {key: False for key in re.findall(r'\benable_\w+', source)}
    variables.update(enable_prometheus_host_exporter=True, enable_prometheus_alertmanager=True,
        prometheus_scrape_interval="30s", prometheus_external_labels={}, prometheus_alert_rules={"files": []},
        prometheus_password="test-only", prometheus_port=9091, prometheus_host_exporter_port=9188,
        groups={"prometheus": [], "prometheus-host-exporter": ["inventory-a"], "prometheus-alertmanager": []},
        hostvars={"inventory-a": {"prometheus_host_exporter_scrape_options": {"scheme": "https",
            "authorization": {"credentials_file": "/token"}, "tls_config": {"ca_file": "/ca"}}}})
    env = Environment(undefined=StrictUndefined)
    env.filters.update(bool=bool, to_json=json.dumps, basename=os.path.basename,
        kolla_address=lambda *args, **kw: "2001:db8::10",
        put_address_in_context=lambda address, *args: "[" + address + "]")
    if evaluation_interval is not None:
        variables['prometheus_evaluation_interval'] = evaluation_interval
    rendered = env.from_string(source).render(**variables)
    config = yaml.safe_load(rendered)
    job = next(j for j in config["scrape_configs"] if j["job_name"] == "host-exporter-inventory-a")
    assert job["static_configs"][0]["targets"] == ["[2001:db8::10]:9188"]
    assert job["authorization"]["credentials_file"] == "/token"
    assert config["alerting"]["alertmanagers"] is not None
    config_path = tmp_path / "prometheus.yml"
    # Validate the delivered text: a YAML load/dump would erase duplicate keys.
    config_path.write_text(rendered)
    check = run(ROOT / "artifacts/promtool", "check", "config", "--syntax-only", config_path)
    assert check.returncode == 0, check.stdout + check.stderr
    assert config['global']['evaluation_interval'] == (evaluation_interval or '15s')


@pytest.mark.parametrize("engine,family", [("docker", "ipv6"), ("podman", "ipv4")])
@pytest.mark.parametrize("enabled,network,disk,thin_pool,mdraid,megaraid", [
    (True, True, None, None, None, None), (True, False, None, None, None, None),
    (False, True, None, None, None, None), (False, False, None, None, None, None),
    (True, False, True, None, None, None), (True, False, False, None, None, None),
    pytest.param(True, False, False, True, None, None, id="thin-pool-only"),
    pytest.param(True, False, True, False, None, None, id="host-disables-thin-pool"),
    pytest.param(True, False, False, None, True, None, id="mdraid-only"),
    pytest.param(True, False, False, None, False, None, id="host-disables-mdraid"),
    pytest.param(True, False, False, None, None, True, id="megaraid-only"),
    pytest.param(True, False, True, None, None, False, id="host-disables-megaraid"),
])
def test_native_ansible_config_merge_and_mounts(checkout, tmp_path, engine, family, enabled, network,
                                             disk, thin_pool, mdraid, megaraid):
    assert install(checkout, "--apply").returncode == 0
    import getpass
    import grp
    custom = tmp_path / "overrides/prometheus-host-exporter"
    (custom / "compute-a").mkdir(parents=True)
    common_collectors = {"packages": {"allowlist": ["common"]}, "hardware": {"enabled": False}}
    if network:
        common_collectors.update(network={"enabled": True}, ovs={"enabled": True})
    host_collectors = {"packages": {"allowlist": ["host-only"], "enabled": False}}
    if thin_pool is not None:
        common_collectors["thin_pool"] = {"enabled": not thin_pool}
        host_collectors["thin_pool"] = {"enabled": thin_pool}
    if megaraid is not None:
        common_collectors["megaraid"] = {"enabled": not megaraid}
        host_collectors["megaraid"] = {"enabled": megaraid}
    if mdraid is not None:
        common_collectors["mdraid"] = {"enabled": not mdraid}
        host_collectors["mdraid"] = {"enabled": mdraid, "expected_arrays": ["md0"]}
    (custom / "config.yml").write_text(yaml.safe_dump({"collectors": common_collectors}))
    if disk is not None:
        host_collectors.update(system={"enabled": False, "required": False},
                               processes={"enabled": False}, disk={"enabled": disk})
    (custom / "compute-a/config.yml").write_text(yaml.safe_dump({
        "host": {"nova_name": "nova-different"}, "collectors": host_collectors}))
    disabled = ["server", "node_exporter", "mysqld_exporter", "memcached_exporter", "cadvisor",
                "alertmanager", "openstack_exporter", "elasticsearch_exporter", "blackbox_exporter", "libvirt_exporter"]
    variables = yaml.safe_load((checkout / "ansible/group_vars/all.yml").read_text())
    variables.update({"enable_prometheus_" + name: False for name in disabled})
    variables.update({
        "enable_prometheus_host_exporter": enabled, "prometheus_host_exporter_port": 9188,
        "prometheus_host_exporter_runtime_proxy_enabled": enabled and disk is None,
        "enable_haproxy": False, "enable_grafana": False, "enable_skyline": False,
        "api_interface": "eth0", "api_address_family": family,
        "fixture_facts": {"hostname": "os-different", "os_family": "Debian",
            "eth0": {"ipv4": {"address": "192.0.2.10"}, "ipv6": [{"address": "2001:db8::10", "scope": "global"}]}},
        "ansible_connection": "local", "ansible_python_interpreter": sys.executable,
        "ansible_become": False, "kolla_action": "config", "kolla_container_engine": engine,
        "docker_registry": "", "docker_namespace": "kolla", "docker_image_name_prefix": "",
        "openstack_tag": "test", "default_extra_volumes": [], "default_container_dimensions": {},
        "default_container_healthcheck_interval": 30, "default_container_healthcheck_timeout": 30,
        "default_container_healthcheck_retries": 3,
        "node_config_directory": str(tmp_path / "generated"),
        "node_custom_config": str(tmp_path / "overrides"),
        "container_config_directory": "/var/lib/kolla/config_files",
        "config_owner_user": getpass.getuser(), "config_owner_group": grp.getgrgid(os.getgid()).gr_name,
        "kolla_copy_ca_into_containers": False, "prometheus_node_exporter_port": "9100",
        "prometheus_libvirt_exporter_port": "9177", "prometheus_cadvisor_port": "18080",
        "kolla_internal_vip_address": "192.0.2.1", "kolla_external_vip_address": "192.0.2.1",
        "kolla_internal_fqdn": "internal.example", "kolla_external_fqdn": "external.example",
        "prometheus_password": "test-only", "prometheus_haproxy_password": "test-only",
        "prometheus_grafana_password": "test-only", "prometheus_alertmanager_password": "test-only",
    })
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(yaml.safe_dump({"all": {"children": {"prometheus-host-exporter": {
        "hosts": {"compute-a": variables}}}}}))
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([{"hosts": "all", "gather_facts": False,
        "pre_tasks": [{"set_fact": {"ansible_facts": "{{ fixture_facts }}"}}],
        "roles": ["prometheus"], "tasks": [
            {"copy": {"content": "{{ prometheus_services['prometheus-host-exporter'] | to_json }}",
                      "dest": str(tmp_path / "exporter-service.json")}},
            {"copy": {"content": "{{ prometheus_services.get('prometheus-host-network-reader', {}) | to_json }}",
                      "dest": str(tmp_path / "reader-service.json")}}]}]))
    env = os.environ.copy()
    for variable, directory in [("ROLES_PATH", "roles"), ("LIBRARY", "library"),
                                ("ACTION_PLUGINS", "action_plugins"), ("FILTER_PLUGINS", "filter_plugins"),
                                ("MODULE_UTILS", "module_utils")]:
        env["ANSIBLE_" + variable] = str(checkout / "ansible" / directory)
    env["ANSIBLE_LOCAL_TEMP"] = str(tmp_path / "ansible-local")
    env["ANSIBLE_REMOTE_TEMP"] = str(tmp_path / "ansible-remote")
    env["ANSIBLE_COLLECTIONS_PATH"] = str(ROOT / ".cache/collections")
    result = subprocess.run([str(Path(sys.executable).parent / "ansible-playbook"), "-i", str(inventory), "-e", "kolla_action=config", str(play)],
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]
    if not enabled:
        assert not (tmp_path / "generated/prometheus-host-exporter").exists()
        assert not (tmp_path / "generated/prometheus-host-network-reader").exists()
        return
    actual = yaml.safe_load((tmp_path / "generated/prometheus-host-exporter/config.yml").read_text())
    assert actual["collectors"]["packages"]["allowlist"] == ["host-only"]
    if thin_pool is not None:
        assert actual["collectors"]["thin_pool"]["enabled"] is thin_pool
    assert actual["host"]["nova_name"] == "nova-different"
    assert actual["http"]["listen"] == ("2001:db8::10" if family == "ipv6" else "192.0.2.10")
    service = json.loads((tmp_path / "exporter-service.json").read_text())
    volumes = service["volumes"]
    snapshot_volume = "/run/kolla-thin-pools:/run/kolla-thin-pools:ro"
    assert (snapshot_volume in volumes) == (thin_pool is True)
    megaraid_dir = "/run/kolla-megaraid:/run/kolla-megaraid:ro"
    assert (megaraid_dir in volumes) == (megaraid is True)
    if megaraid is not None:
        assert actual["collectors"]["megaraid"]["enabled"] is megaraid
    if disk is None:
        assert "/proc:/host/proc:ro" in volumes
        assert any("/sys:" in v for v in volumes) == network
    else:
        expected = [str(tmp_path / "generated/prometheus-host-exporter") + "/:/var/lib/kolla/config_files/:ro",
                    "kolla_logs:/var/log/kolla/"]
        if disk:
            expected.append("/proc:/host/proc:ro")
        if disk or mdraid:
            expected.append("/sys:/host/sys:ro")
        if mdraid is not None:
            assert actual["collectors"]["mdraid"]["enabled"] is mdraid
        if thin_pool:
            expected.append(snapshot_volume)
        if megaraid:
            expected.append(megaraid_dir)
        assert sorted(volumes) == sorted(expected)
        assert not service.get("privileged") and not service.get("cap_add") and not service.get("devices")
        assert actual["collectors"]["disk"]["enabled"] is disk
    from kolla_host_exporter.config import validate
    validate(actual)
    assert not any("/var/lib/dpkg:" in v for v in volumes)
    assert not any("docker.sock" in v or "podman.sock" in v for v in volumes)
    reader = tmp_path / "generated/prometheus-host-network-reader/config.json"
    assert reader.exists() == network
    if network:
        command = json.loads(reader.read_text())["command"]
        assert command.startswith('/opt/host-exporter/bin/kolla-host-network-reader')
        assert 'sudo' not in command
        assert 'prometheus_host_network_reader:/run/host-network-reader:ro' in volumes
        svc = json.loads((tmp_path / 'reader-service.json').read_text())
        assert '/run/openvswitch:/run/openvswitch:ro' in svc['volumes']
        assert svc['image'].endswith('prometheus-host-network-reader:test')
        assert not svc.get('privileged') and not svc.get('cap_add')
        assert not any('docker.sock' in v or 'podman.sock' in v for v in svc['volumes'])


def test_native_reader_disable_only_removes_reader(checkout, tmp_path):
    assert install(checkout, '--apply').returncode == 0
    library = tmp_path / 'library'
    library.mkdir()
    # The external container engine boundary is replaced; Ansible evaluates the
    # real delivered task and conditions. No real containers are removed here.
    (library / 'kolla_container.py').write_text('''from ansible.module_utils.basic import AnsibleModule
import os,json
m=AnsibleModule(argument_spec=dict(action=dict(type='str'),common_options=dict(type='dict'),name=dict(type='str')))
with open(os.environ['KHE_CALL_LOG'],'a') as f: f.write(json.dumps(m.params)+'\\n')
m.exit_json(changed=True)
''')
    inventory = tmp_path / 'inventory.yml'
    inventory.write_text(yaml.safe_dump({'all': {'children': {'prometheus-host-exporter': {'hosts': {
        'disabled': {'prometheus_host_network_reader_enabled': False},
        'enabled': {'prometheus_host_network_reader_enabled': True}}}}}}))
    play = tmp_path / 'play.yml'
    play.write_text(yaml.safe_dump([{'hosts': 'all', 'gather_facts': False, 'vars': {
        'ansible_connection': 'local', 'ansible_become': False, 'ansible_python_interpreter': sys.executable,
        'docker_common_options': {}}, 'tasks': [{'include_tasks': str(checkout / 'ansible/roles/prometheus/tasks/host-network-reader-cleanup.yml')}]}]))
    log = tmp_path / 'calls.jsonl'
    env = dict(os.environ, ANSIBLE_LIBRARY=str(library), ANSIBLE_LOCAL_TEMP=str(tmp_path / 'local'),
               ANSIBLE_REMOTE_TEMP=str(tmp_path / 'remote'), KHE_CALL_LOG=str(log))
    result = subprocess.run([str(Path(sys.executable).parent / 'ansible-playbook'), '-i', str(inventory), str(play)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = [json.loads(x) for x in log.read_text().splitlines()]
    assert calls == [{'action': 'stop_and_remove_container', 'common_options': {}, 'name': 'prometheus_host_network_reader'}]
