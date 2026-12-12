"""Revision-02 local HTTP API; legacy mutations cannot bypass the shared owner."""
import json
from urllib.parse import urlparse,parse_qs
from .app import FrameUnavailable


def make_scope_handler(legacy_handler,owner):
    multi=owner.multi
    class MultiHandler(legacy_handler):
        def do_GET(self):
            parsed=urlparse(self.path)
            if parsed.path in ('/','/index.html'):
                from .scope_ui import SCOPE_HTML
                return self._send(200,SCOPE_HTML.encode(),'text/html; charset=utf-8')
            if not parsed.path.startswith('/api/scope/'):
                if parsed.path.startswith('/api/') and parsed.path not in ('/api/version','/api/instance'):
                    return self._json(dict(ok=False,error='Use the current Profile / scope API'),409)
                return super().do_GET()
            self.scope_request(parsed,None)

        def do_POST(self):
            parsed=urlparse(self.path)
            if not parsed.path.startswith('/api/scope/'):
                return self._json(dict(ok=False,error='Current Profile owns configuration, scan and capture'),409)
            origin=self.headers.get('Origin')
            if origin and urlparse(origin).netloc!=self.headers.get('Host'):
                return self._json(dict(ok=False,error='Cross-origin control forbidden'),403)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=16*1024*1024:raise ValueError('Request must be 1..16 MiB')
                data=json.loads(self.rfile.read(n).decode())
                if not isinstance(data,dict):raise ValueError('Request must be an object')
            except (ValueError,TypeError) as exc:return self._json(dict(ok=False,error=str(exc)),400)
            self.scope_request(parsed,data)

        def scope_request(self,parsed,data):
            try:
                route=parsed.path.removeprefix('/api/scope/')
                qs=parse_qs(parsed.query,keep_blank_values=True)
                def val(key):
                    if len(qs.get(key,[]))!=1 or not qs[key][0]:raise ValueError(key+' required exactly once')
                    return qs[key][0]
                if data is None:
                    if route=='profile':result=owner.config()
                    elif route=='owner':
                        result=multi.owner_status()
                        with multi.lock:
                            sid=result.get('current_source')
                            result['current_core']=multi._source(sid)['ila_name'] if sid else ''
                            result['current_channels']=[c['name'] for c in multi.project['channels'][:multi.project['active_count']] if c['source_id']==sid]
                    elif route=='status':result=owner.status(val('channel_id'))
                    elif route=='health':result=owner.health()
                    elif route=='view':
                        result=owner.view(val('channel_id'),val('frame_token'),int(val('generation')),
                            {k:v for k,v in qs.items() if k not in ('channel_id','frame_token','generation')})
                        result['png_url']=result['png_url'].replace('/api/multi/','/api/scope/')
                    elif route=='png':return self._send(200,owner.png(val('channel_id'),val('render_token'),int(val('generation'))),'image/png')
                    elif route=='evm/status':result=multi.evm_status(val('job_id'))
                    elif route=='evm/drain':
                        job=multi.jobs.status(val('job_id'));result=dict(ok=True,job_id=job['job_id'],state=job['state'])
                    else:return self._json(dict(ok=False,error='Unknown scope route'),404)
                else:
                    expected=data.get('generation')
                    if route!='capture/stop' and type(expected) is not int:raise ValueError('generation must be an integer')
                    if route=='profile/apply':result=owner.apply(data['profile'],expected)
                    elif route=='resize':result=owner.resize(data['profile'],data['count'],expected,allow_draft=data.get('allow_draft') is True)
                    elif route.startswith('profile/'):
                        action=route.removeprefix('profile/')
                        if action not in ('open','reload','save','save-as'):raise ValueError('Unknown Profile operation')
                        if type(data.get('dialog',False)) is not bool:raise ValueError('dialog must be boolean')
                        result=owner.file(action,expected,data.get('profile'),data.get('path'),data.get('dialog',False))
                    elif route=='channel':result=owner.channel(data['channel_id'],data['changes'],expected)
                    elif route=='select':result=owner.select(data['channel_id'],expected)
                    elif route=='scan':result=owner.scan(data['common'],expected)
                    elif route=='capture/start':
                        with multi.lock:
                            if expected!=multi.generation:raise ValueError('Profile changed')
                            result=multi.start(data.get('n',0))
                    elif route=='capture/stop':result=multi.stop()
                    elif route=='measurements':
                        with multi.lock:
                            query={k:[str(v)] for k,v in data.items() if k not in ('channel_id','generation')}
                            result=owner.measurements(data['channel_id'],data['frame_token'],expected,query)
                    elif route=='average/clear':
                        with multi.lock:
                            if expected!=multi.generation:raise ValueError('Profile changed')
                            multi._channel(data['channel_id']);multi.channels[data['channel_id']].clear_average();result=dict(ok=True)
                    elif route=='evm/start':result=multi.evm_start({k:[str(v)] for k,v in data.items()})
                    elif route=='evm/preferences':
                        with multi.lock:
                            if data.get('selection_generation')!=multi.selection_generation:raise ValueError('EVM selection changed')
                            doc=owner.config()['profile'];doc['evm']['settings']=data['settings']
                            from .scope_profile import normalize_scope
                            doc=normalize_scope(doc)
                            if expected!=multi.generation:raise ValueError('Profile changed')
                            owner.document=doc;result=owner.config()
                    else:return self._json(dict(ok=False,error='Unknown scope route'),404)
                return self._json(result,200 if result.get('ok',True) else 409)
            except FrameUnavailable as exc:return self._json(exc.payload(),409)
            except (ValueError,KeyError,TypeError,StopIteration) as exc:return self._json(dict(ok=False,error=str(exc)),400)
            except (RuntimeError,OSError) as exc:return self._json(dict(ok=False,error=str(exc)),409)
            except Exception as exc:return self._json(dict(ok=False,error=repr(exc)),500)
    return MultiHandler
