"""Run with the built image's interpreter and an isolated tmpfs."""
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

import yaml
from prometheus_client.parser import text_string_to_metric_families

assert os.getuid() != 0
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    block = root / 'sys/block'
    block.mkdir(parents=True)
    node = root / 'sys/devices/virtual/block/md0'
    md = node / 'md'
    md.mkdir(parents=True)
    link = block / 'md0'
    link.symlink_to(node)
    devices = root / 'sys/dev/block'
    devices.mkdir(parents=True)
    (devices / '9:0').symlink_to(node)
    (node / 'dev').write_text('9:0')
    (node / 'slaves').mkdir()
    (md / 'level').write_text('raid1')
    (md / 'array_state').write_text('clean')
    (md / 'degraded').write_text('0')
    (md / 'sync_action').write_text('idle')
    for device, devno in [('sda','8:0'), ('sdb','8:16')]:
        disk = root / ('sys/devices/pci0/block/' + device)
        (disk / 'slaves').mkdir(parents=True)
        (disk / 'dev').write_text(devno)
        (node / 'slaves' / device).symlink_to(disk)
        (md / ('dev-' + device)).mkdir()
        (md / ('dev-' + device) / 'state').write_text('in_sync')
    proc = root / 'proc/1'
    proc.mkdir(parents=True)
    (proc / 'mountinfo').write_text('10 1 9:0 / / rw - ext4 /dev/md0 rw\n')
    profile = {'host': {'name': 'image-lab'}, 'http': {'inventory_enabled': True},
               'paths': {'sys':str(root/'sys'), 'proc':str(root/'proc')},
               'disk': {'consumers':[{'name':'nova-instances','path':'/var/lib/nova/instances'}]},
               'collectors': {key:{'enabled':False,'required':False}
                              for key in ['system','processes','hardware','packages']}}
    profile['collectors'].update({key:{'enabled': True, 'interval':2, 'timeout':2}
                                  for key in ['mdraid','disk']})
    profile['collectors']['mdraid']['expected_arrays']=['md0']
    config=root/'config.yml'
    config.write_text(yaml.safe_dump(profile))
    exporter = subprocess.Popen(['/opt/host-exporter/bin/kolla-host-exporter','--config',str(config)])
    def fetch(path):
        with urlopen('http://127.0.0.1:9188'+path,timeout=2) as r:
            return r.read()
    def expect(source, present, degraded, action, ratio, expected_disks):
        last = None
        for _ in range(40):
            try:
                inventory=json.loads(fetch('/api/v1/inventory?section=mdraid'))['data']
                disk_rows=json.loads(fetch('/api/v1/inventory?section=disk'))['data']['items']
                samples=[s for f in text_string_to_metric_families(fetch('/metrics').decode()) for s in f.samples]
                def values(name):
                    return [s.value for s in samples if s.name=='kolla_host_mdraid_'+name]
                actions=[s.labels['action'] for s in samples if s.name=='kolla_host_mdraid_sync_action_info']
                links=[s.labels['array'] for s in samples if s.name=='kolla_host_disk_consumer_mdraid_info']
                last=(values('source_up'),values('present'),values('degraded_disks'),actions,
                      values('sync_completed_ratio'),[d['devices'] for d in disk_rows],links)
                expected=([float(source)],present,degraded,action,ratio,[expected_disks],
                          ['md0'] if expected_disks else [])
                if (last == expected and (inventory['source']=='ok')==bool(source)
                        and [i['degraded_disks'] for i in inventory['items']]==degraded):
                    print(last,flush=True)
                    return
            except (OSError, KeyError):
                pass
            time.sleep(0.3)
        raise AssertionError(last)
    try:
        expect(1,[1],[0],['idle'],[],['sda','sdb'])
        (md / 'dev-sdb/state').unlink()
        (md / 'dev-sdb').rmdir()
        (node / 'slaves/sdb').unlink()
        (md / 'degraded').write_text('1')
        expect(1,[1],[1],['idle'],[],['sda'])
        (md / 'sync_completed').write_text('13 / 50')
        (md / 'sync_action').write_text('recover')
        expect(1,[1],[1],['recover'],[0.26],['sda'])
        link.unlink()
        (proc / 'mountinfo').write_text('10 1 0:1 / / rw - tmpfs tmpfs rw\n')
        expect(1,[0],[],[],[],[])
        block.rename(root / 'sys/offline')
        expect(0,[],[],[],[],[])
    finally:
        exporter.terminate()
        exporter.wait(timeout=12)
