from http.server import HTTPServer,BaseHTTPRequestHandler
import time
start=time.monotonic()
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  rows=['node_scrape_collector_success{collector="netdev"} 1','node_scrape_collector_success{collector="netclass"} 1','node_scrape_collector_success{collector="ethtool"} 1']
  for dev in ['eno1','eno2','bond0']:
   rows += ['node_ethtool_info{device="'+dev+'",driver="fixture",firmware_version="test",bus_info="0000:00:01.0"} 1']
   for direction in ['receive','transmit']:
    for stat,rate in [('bytes',1000000),('packets',1000),('errors',0),('dropped',0),('crc_errors',0),('frame_errors',0),('fifo_errors',0),('missed_errors',0)]:
     rows += ['node_network_'+direction+'_'+stat+'_total{device="'+dev+'"} '+str((time.monotonic()-start)*rate)]
   rows += ['node_network_carrier_changes_total{device="'+dev+'"} 0']
  body=('\n'.join(rows)+'\n').encode();self.send_response(200);self.send_header('Content-Type','text/plain');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def log_message(self,*a): pass
HTTPServer(('0.0.0.0',9100),Handler).serve_forever()
