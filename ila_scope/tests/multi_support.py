"""Deterministic SYNTHETIC fixtures only; never Vivado/JTAG/hw_server."""
from contextlib import contextmanager
from copy import deepcopy
import csv
import math
from pathlib import Path
import tempfile
import threading
from http.server import ThreadingHTTPServer

from ila_scope.app import AppState, make_handler
from ila_scope.multi import MultiState, legacy_project, resize_project
from ila_scope.multi_http import make_multi_handler


def write_synthetic(path, *, rows=4096, pairs=('a','b'), bins=(64,-128), amps=(12000,6000)):
    with Path(path).open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f)
        w.writerow(['Sample in Buffer','Sample in Window','TRIGGER']+[x+'_'+iq for x in pairs for iq in ('i','q')])
        w.writerow(['UNSIGNED']*3+['HEX']*(2*len(pairs)))
        for n in range(rows):
            row=[n,n,1 if n==rows//2 else 0]
            for k,a in zip(bins,amps):
                z=2*math.pi*k*n/rows
                row += [f'{int(a*math.cos(z))&65535:04x}',f'{int(a*math.sin(z))&65535:04x}']
            w.writerow(row)


def profile():
    return dict(schema_version=2,name='SYNTHETIC software fixture',ltx='SYNTHETIC.ltx',
                ila_name='hw_ila_1',jtag_serial='SYNTHETIC',device='SYNTHETIC',
                hw_url='127.0.0.1:1',points=4096,ila_sample_rate_hz=4096000,decimation=1,
                probes={'i':{'column':'a_i','bits':16},'q':{'column':'a_q','bits':16}},
                trigger={'mode':'immediate'},capture={'mode':'continuous'})


def synthetic_project(root, count=3):
    root=Path(root)
    first,second=root/'SYNTHETIC_shared.csv',root/'SYNTHETIC_split.csv'
    write_synthetic(first)
    write_synthetic(second,pairs=('c',),bins=(256,),amps=(3000,))
    p=resize_project(legacy_project(profile(),str(first),offline=True),max(count,3))
    src=deepcopy(p['sources'][0]);src.update(id='source2',name='SYNTHETIC independent source',ila_name='hw_ila_2',csv_path=str(second))
    p['sources'].append(src)
    for i,(pair,sid) in enumerate((('a','source1'),('b','source1'),('c','source2'))):
        c=p['channels'][i];c.update(id='channel'+str(i+1),name='SYNTHETIC '+pair,source_id=sid,
            probes={'i':{'column':pair+'_i','bits':16},'q':{'column':pair+'_q','bits':16}})
    p['active_count']=count
    return p


@contextmanager
def fixture(*,count=3,server=False,live=False):
    with tempfile.TemporaryDirectory(prefix='ila_multi_SYNTHETIC_') as temp:
        root=Path(temp)
        p=synthetic_project(root,count)
        if live:
            for s in p['sources']:s['mode']='live'
        legacy=AppState(profile(),str(root/'untouched_legacy.yaml'),str(root/'SYNTHETIC_shared.csv'),
                        str(root/'work'),auto_ensure_hw=False,live_csv=live,
                        vivado_bat=r'D:\SYNTHETIC\bin\vivado.bat')
        legacy.profile_path=str(root/'untouched_legacy.yaml')
        Path(legacy.profile_path).write_text('DO NOT AUTO WRITE LEGACY',encoding='utf-8')
        state=MultiState(legacy,p)
        httpd=thread=None
        try:
            if server and server != 'memory':
                httpd=ThreadingHTTPServer(('127.0.0.1',0),make_multi_handler(make_handler(legacy),state))
                thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
            yield root,state,(MemoryHTTP(state) if server == 'memory' else ('http://127.0.0.1:'+str(httpd.server_port) if httpd else None))
        finally:
            state.shutdown()
            if httpd:
                httpd.shutdown();httpd.server_close();thread.join(5)
                assert not thread.is_alive()

class MemoryHTTP:
    """Run the real HTTP parser/handler on byte streams; no TCP/socket substitute.

    Pure handler coverage for sandboxed environments. This does NOT establish
    listener, browser, port-isolation or native network acceptance.
    """
    def __init__(self,state):
        self.handler=make_multi_handler(make_handler(state.legacy),state)
        self.handler.log_message=lambda *a:None

    def call(self,method,path,body=None,headers=None):
        import io,json
        from types import SimpleNamespace
        payload=b'' if body is None else json.dumps(body,allow_nan=False).encode()
        supplied={'Host':'127.0.0.1:12345','Connection':'close','Content-Length':str(len(payload)),
                  'Content-Type':'application/json',**(headers or {})}
        wire=(method+' '+path+' HTTP/1.1\r\n'+''.join(k+': '+v+'\r\n' for k,v in supplied.items())+'\r\n').encode()+payload
        class Connection:
            def __init__(self):self.input=io.BytesIO(wire);self.output=bytearray()
            def makefile(self,*a):return self.input
            def sendall(self,data):self.output.extend(data)
        conn=Connection()
        self.handler(conn,('127.0.0.1',12345),SimpleNamespace(server_address=('127.0.0.1',12345)))
        head,raw=bytes(conn.output).split(b'\r\n\r\n',1)
        lines=head.decode().split('\r\n')
        return int(lines[0].split()[1]),raw,dict(line.split(': ',1) for line in lines[1:])
