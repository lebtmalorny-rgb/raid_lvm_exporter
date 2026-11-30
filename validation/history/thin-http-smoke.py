import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

root=Path.cwd()
image='kolla-host-exporter-test/prometheus-host-exporter:2025.1-0.4.0'
def cli(*args):
    return subprocess.check_output(['docker',*args], text=True).strip()
records = [json.loads(l) for l in (root/'tests/fixtures/thin-pool/reader-snapshots.txt').read_text().splitlines()]
query = """import json,urllib.request
def get(path):
 with urllib.request.urlopen('http://127.0.0.1:9188'+path,timeout=2) as r: return r.read()
print(json.dumps([json.loads(get('/api/v1/inventory?section=thin_pool')),get('/metrics').decode()]))"""
with tempfile.TemporaryDirectory(dir=root/'artifacts',prefix='live-thin-') as tmp:
    folder=Path(tmp)
    folder.chmod(0o755)
    config=folder/'config.yml'
    config.write_text("""host: {name: thin-lab}
http: {inventory_enabled: true}
collectors:
  system: {enabled: false, required: false}
  hardware: {enabled: false}
  packages: {enabled: false}
  processes: {enabled: false}
  thin_pool: {enabled: true, interval: 1, timeout: 1, max_age: 3600, required: true, expected_pools: [thinlab-pool-tpool]}
""")
    def publish(record):
        temp=folder/'new.json'
        temp.write_text(json.dumps(record))
        os.replace(temp,folder/'status.json')
    publish(records[0])
    container=cli('run','-d','--rm','--pull=never','--network','none','--cap-drop','ALL','--security-opt','no-new-privileges','--read-only',
                  '--mount',f'type=bind,src={folder},dst=/run/kolla-thin-pools,readonly',
                  '--entrypoint','/opt/host-exporter/bin/kolla-host-exporter',image,'--config','/run/kolla-thin-pools/config.yml')
    try:
        stages=[('before',records[0],'ok',0),('after',records[1],'ok',.30),
                ('expired',{**records[1],'observed_at':int(time.time())-3800},'stale',None),
                ('recovered',records[1],'ok',.30)]
        for label,record,state,ratio in stages:
            publish(record)
            for i in range(28):
                try:
                    entry,metrics=json.loads(cli('exec',container,'/opt/host-exporter/bin/python','-c',query))
                except subprocess.CalledProcessError:
                    time.sleep(.3);continue
                payload=entry['data']
                observed=[float(s.split()[-1]) for s in metrics.splitlines() if s.startswith('kolla_host_thin_pool_data_used_ratio{')]
                source=[float(s.split()[-1]) for s in metrics.splitlines() if s.startswith('kolla_host_thin_pool_source_up{')]
                expected=[ratio] if ratio is not None else []
                if payload.get('source')==state and observed==expected and source==[float(state=='ok')]:
                    assert (len(payload['items'])==1) == (state=='ok')
                    if ratio is not None:
                        metadata = [float(s.split()[-1]) for s in metrics.splitlines() if s.startswith('kolla_host_thin_pool_metadata_used_ratio{')]
                        assert metadata==[112/1024 if ratio==0 else 114/1024]
                    print(label, payload, 'source_up',source,'ratio',observed,flush=True)
                    break
                time.sleep(.3)
            else:
                raise RuntimeError('expected stage '+label)
    finally:
        cli('stop','-t','3',container)
