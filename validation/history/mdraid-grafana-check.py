"""Check provisioned Grafana panels through a real Prometheus datasource on QEMU measurements."""
import contextlib
import functools
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from urllib.request import Request, urlopen
import yaml

root = Path.cwd()
scratch = Path('artifacts/mdraid-grafana-lab-path').read_text().strip()
lab = Path(scratch)
grafana = lab / 'grafana-v11.6.0'
records = {r['stage']:r for r in map(json.loads,(root/'tests/fixtures/mdraid/qemu-observations.jsonl').read_text().splitlines())}
current = 'healthy'
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data=('\n'.join(records[current]['metrics'])+'\n').encode()
        self.send_response(200)
        self.send_header('Content-Type','text/plain; version=0.0.4')
        self.end_headers()
        self.wfile.write(data)
    def log_message(self,*args): pass

def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]

def fetch(url, payload=None):
    req=Request(url, data=json.dumps(payload).encode() if payload else None,
                headers={'Content-Type':'application/json'})
    with urlopen(req, timeout=4) as response: return json.load(response)

with contextlib.ExitStack() as stack:
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    stack.callback(server.server_close)
    stack.callback(server.shutdown)
    host='127.0.0.1'
    pport,gport=port(),port()
    promurl=f'http://{host}:{pport}'
    gurl=f'http://{host}:{gport}'
    promcfg=lab/'prom.yml'
    promcfg.write_text(yaml.safe_dump({'global':{'scrape_interval':'1s','scrape_timeout':'1s'},'scrape_configs':[
        {'job_name':'mdraid','static_configs':[{'targets':[f'{host}:{server.server_port}']}]}]}))
    prov=lab/'provisioning'
    for d in ['datasources','dashboards','alerting','plugins','notifiers','access-control']:
        (prov/d).mkdir(parents=True,exist_ok=True)
    ds={'name':'QEMU Prometheus','uid':'lab-prom','type':'prometheus','access':'proxy','url':promurl,'isDefault':True}
    (prov/'datasources/qemu.yml').write_text(yaml.safe_dump({'apiVersion':1,'datasources':[ds]}))
    dashboards=lab/'dashboards'
    dashboards.mkdir(exist_ok=True)
    shutil.copyfile(root/'monitoring/host-overview.json',dashboards/'md.json')
    (prov/'dashboards/qemu.yml').write_text(yaml.safe_dump({'apiVersion':1,'providers':[{'name':'lab','type':'file','options':{'path':str(dashboards)}}]}))
    env={**os.environ,'GF_PATHS_DATA':str(lab/'data'),'GF_PATHS_PROVISIONING':str(prov),'GF_PATHS_LOGS':str(lab/'logs'),
         'GF_PATHS_PLUGINS':str(lab/'plugins'),'GF_SERVER_HTTP_ADDR':host,'GF_SERVER_HTTP_PORT':str(gport),
         'GF_AUTH_ANONYMOUS_ENABLED':'true','GF_ANALYTICS_REPORTING_ENABLED':'false','GF_ANALYTICS_CHECK_FOR_UPDATES':'false',
         'GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES':'false','GF_PLUGINS_PREINSTALL_DISABLED':'true',
         'GF_SECURITY_ADMIN_PASSWORD':os.urandom(30).hex()}
    def start(command, log):
        out=stack.enter_context((lab/log).open('w'))
        process=subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT,env=env)
        def close():
            process.terminate()
            try: process.wait(8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        stack.callback(close)
        return process
    prom=start([root/'artifacts/disk-acceptance-prometheus','--config.file='+str(promcfg),'--storage.tsdb.path='+str(lab/'promdata'),f'--web.listen-address={host}:{pport}'],'prom.log')
    g=start([grafana/'bin/grafana','server','--homepath',str(grafana)],'grafana.log')
    for _ in range(100):
        assert prom.poll() is None and g.poll() is None, 'service exited; see '+str(lab)
        try:
            dash=fetch(gurl+'/api/dashboards/uid/kolla-host-overview')['dashboard']
            break
        except OSError: time.sleep(.4)
    else: raise RuntimeError('dashboard not provisioned')
    panels={panel['id']:panel for panel in dash['panels'] if panel['id'] in range(66,75)}
    assert len(panels)==9
    def query(idx):
        target=dict(panels[idx]['targets'][0])
        target.update(expr=target['expr'].replace('$host','qemu-mdraid'),datasource={'uid':'lab-prom','type':'prometheus'},format='time_series',range=False,instant=True)
        response=fetch(gurl+'/api/ds/query',{'from':'now-1m','to':'now','queries':[target]})['results'][target['refId']]
        assert not response.get('error'),response
        return [(field.get('labels',{}),values[-1]) for frame in response['frames'] for field,values in zip(frame['schema']['fields'],frame['data']['values']) if field.get('type')=='number' and values]
    for stage in ('healthy','degraded','recovering','recovered','missing','standalone'):
        current=stage
        hasarray=stage not in ('standalone','missing')
        impacted=stage in ('degraded','recovering')
        for _ in range(20):
            observed={i:query(i) for i in (66,67,69,71,73,74)}
            if ([v for labels,v in observed[66]]==[1] and
                [v for labels,v in observed[67]]==([1] if hasarray else [0] if stage=='missing' else []) and
                [v for labels,v in observed[69]]==([int(impacted)] if hasarray else []) and
                bool(observed[71])==(stage=='recovering') and
                [labels.get('consumer') for labels,v in observed[73]]==(['volume'] if impacted else []) and
                [labels.get('array') for labels,v in observed[74]]==(['md0'] if hasarray else [])):
                print(stage,observed,flush=True)
                break
            time.sleep(.35)
        else: raise RuntimeError(f'{stage}: {observed}')
