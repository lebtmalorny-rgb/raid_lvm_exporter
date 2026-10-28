import importlib
import pytest


def load(data):
    try:
        module = importlib.import_module("kolla_host_exporter.config")
    except ModuleNotFoundError:
        pytest.fail("configuration is not implemented")
    return module.validate(data)


def test_default_collectors_and_inventory_gate():
    c = load({})
    assert c["collectors"]["system"]["required"] is True
    assert c["collectors"]["packages"]["required"] is False
    assert c["collectors"]["containers"]["enabled"] is False
    assert c["http"]["inventory_enabled"] is False
    assert c["collectors"]["packages"]["timeout"] == 30


@pytest.mark.parametrize("data", [
    {"http": {"inventory_enabled": True, "listen": "0.0.0.0"}},
    {"http": {"port": -1}},
    {"collectors": {"system": {"required": True, "enabled": False}}},
    {"collectors": {"typo": {}}},
    {"collectors": {"processes": {"interval": 0}}},
    {"limits": {"max_records": 0}},
    {"http": {"listen": "example.com", "inventory_enabled": True}},
])
def test_rejects_unsafe_or_ambiguous_configuration(data):
    with pytest.raises(ValueError):
        load(data)


def test_network_inventory_requires_tls_and_token():
    c = load({"http": {"inventory_enabled": True, "listen": "::",
                       "tls_cert": "/cert", "tls_key": "/key", "inventory_token_file": "/token"}})
    assert c["http"]["inventory_enabled"]


def test_local_inventory_test_profile():
    assert load({"http": {"inventory_enabled": True, "listen": "127.0.0.1"}})["http"]["inventory_enabled"]
