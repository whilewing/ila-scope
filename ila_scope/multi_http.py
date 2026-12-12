"""Multi HTTP adapter. Legacy POST routes cannot bypass the serial owner."""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from .app import FrameUnavailable
from .multi_ui import MULTI_HTML


def make_multi_handler(legacy_handler, multi):
    if hasattr(multi, "profile_owner"):
        from .scope_http import make_scope_handler
        return make_scope_handler(legacy_handler, multi.profile_owner)
    class MultiHandler(legacy_handler):
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path in ('/', '/index.html'):
                return self._send(200, MULTI_HTML.encode('utf-8'), 'text/html; charset=utf-8')
            if parsed.path == '/legacy':
                self.path = '/'
                return super().do_GET()
            if not parsed.path.startswith('/api/multi/'):
                return super().do_GET()
            try:
                qs = parse_qs(parsed.query, keep_blank_values=True)
                def value(k):
                    if len(qs.get(k, [])) != 1 or not qs[k][0]:
                        raise ValueError(k + ' is required exactly once')
                    return qs[k][0]
                route = parsed.path.removeprefix('/api/multi/')
                if route == 'config':
                    data = multi.config()
                elif route == 'owner':
                    data = multi.owner_status()
                elif route == 'status':
                    data = multi.status(value('channel_id'))
                elif route == 'view':
                    cid, token, gen = value('channel_id'), value('frame_token'), int(value('generation'))
                    options = {k:v for k,v in qs.items() if k not in ('channel_id','frame_token','generation')}
                    data = multi.view(cid, token, gen, options)
                elif route == 'png':
                    return self._send(200, multi.png(value('channel_id'), value('render_token'), int(value('generation'))), 'image/png')
                elif route == 'evm/status':
                    data = multi.evm_status(value('job_id'))
                elif route == 'export':
                    data = multi.config()['project']
                elif route == 'health':
                    cid = value('channel_id')
                    with multi.lock:
                        c = multi._channel(cid)
                        st = multi.channels[cid]
                        snap = multi._snapshot(c['source_id'])
                        from .health import HealthChecker
                        # Offline health must not contact hw_server. Live TCP is explicit here only.
                        from .health import hw_server_check, skipped
                        from .supervisor import parse_hw_url
                        src = multi._source(c['source_id'])
                        host, port = parse_hw_url(src.get('hw_url', 'localhost:3121'))
                        probe = (lambda: skipped('hw_server', '离线模式：未连接硬件')) if src['mode']=='offline' else (lambda: hw_server_check(host,port))
                        report = HealthChecker(st.profile, snap['path'], probes={'hw_server':probe},
                            result_provider=st.analyze,
                            capture_log=st.supervisor.log_path if src['mode']=='live' else None,
                            capture_log_start=st.supervisor._log_start if st.supervisor._session_id else None,
                            capture_error=st.supervisor.status().get('last_error') if src['mode']=='live' else None,
                            max_age_s=st.freshness_limit_s).run()
                        data = dict(ok=True, channel_id=cid, generation=multi.generation, report=report)
                elif route == 'log':
                    sid = value('source_id')
                    with multi.lock:
                        if sid not in multi.sources:
                            raise ValueError('Unknown source')
                        p = multi.sources[sid].supervisor.log_path
                        data = dict(ok=True, source_id=sid, text=p.read_text(errors='replace')[-16000:] if p.exists() else '尚无采集日志')
                else:
                    return self._json(dict(ok=False,error='Unknown multi route'),404)
                return self._json(data)
            except FrameUnavailable as exc:
                return self._json(exc.payload(),409)
            except (ValueError, KeyError, TypeError) as exc:
                return self._json(dict(ok=False,error=str(exc)),400)
            except (RuntimeError, FileNotFoundError) as exc:
                return self._json(dict(ok=False,error=str(exc)),409)
            except Exception as exc:
                return self._json(dict(ok=False,error=repr(exc)),500)

        def do_POST(self):
            parsed = urlparse(self.path)
            if not parsed.path.startswith('/api/multi/'):
                return self._json(dict(ok=False,error='Multi mode owns configuration, capture, scan and EVM; use /api/multi/*'),409)
            try:
                origin = self.headers.get('Origin')
                if origin and urlparse(origin).netloc != self.headers.get('Host'):
                    return self._json(dict(ok=False,error='Cross-origin control requests are forbidden'),403)
                length = int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 16*1024*1024:
                    raise ValueError('Request size must be 1..16 MiB')
                raw = self.rfile.read(length).decode('utf-8')
                data = json.loads(raw) if 'application/json' in self.headers.get('Content-Type','') else {k:v[0] for k,v in parse_qs(raw,keep_blank_values=True).items()}
                if not isinstance(data,dict):
                    raise ValueError('Request must be an object')
                route = parsed.path.removeprefix('/api/multi/')
                expected = data.get('generation')
                if route not in ('capture/stop','evm/start') and type(expected) is not int:
                    raise ValueError('generation must be an integer')
                if route == 'config':
                    result = multi.apply(data['project'], expected, preserve_sources=True)
                elif route == 'resize':
                    result = multi.resize(data['count'], expected)
                elif route == 'select':
                    result = multi.select(data['channel_id'], expected)
                elif route == 'capture/start':
                    with multi.lock:
                        if expected != multi.generation:
                            raise ValueError('Project changed')
                        result = multi.start(data.get('n',1))
                elif route == 'capture/stop':
                    result = multi.stop()
                elif route == 'scan':
                    result = multi.scan(data['source_id'], expected, data.get('source'))
                elif route == 'save':
                    result = multi.save(data['filename'], expected)
                elif route == 'open':
                    # Local file reading is explicit. Saving always uses our own projects directory.
                    p = Path(data['path']).expanduser()
                    with p.open('rb') as f:
                        contents = f.read(1024*1024+1)
                    if len(contents)>1024*1024:
                        raise ValueError('Project exceeds 1 MiB')
                    if p.suffix.lower() in ('.yaml','.yml'):
                        from .profile import parse_profile_text
                        from .multi import legacy_project
                        project = legacy_project(parse_profile_text(contents.decode('utf-8')))
                    else:
                        project = json.loads(contents)
                    result = multi.apply(project, expected)
                elif route == 'offline':
                    with multi.lock:
                        multi._released()
                        if expected != multi.generation:
                            raise ValueError('Project changed')
                        src = multi._source(data['source_id'])
                        folder = multi.workdir / 'offline'
                        folder.mkdir(exist_ok=True)
                        p = folder / ('manual_' + uuid4().hex + '.csv')
                        p.write_text(data['content'], encoding='utf-8')
                        candidate = multi.config()['project']
                        target = next(s for s in candidate['sources'] if s['id']==src['id'])
                        target.update(mode='offline',csv_path=str(p))
                        try:
                            from .multi import validate_source_csv
                            attached = [c for c in candidate['channels'][:candidate['active_count']] if c['source_id']==src['id']]
                            validate_source_csv(p.read_bytes(),target,attached)
                            result = multi.apply(candidate,expected)
                        except Exception:
                            p.unlink(missing_ok=True)
                            raise
                elif route == 'evm/start':
                    result = multi.evm_start({k:[str(v)] for k,v in data.items()})
                elif route == 'average/clear':
                    with multi.lock:
                        if expected != multi.generation:
                            raise ValueError('Project changed')
                        cid = data['channel_id']
                        multi._channel(cid)
                        result = dict(ok=True, generation=multi.channels[cid].clear_average())
                elif route == 'measurements':
                    with multi.lock:
                        cid = data['channel_id']
                        st, _, identity = multi._frame(cid,data['frame_token'],expected)
                        query = {k:[str(v)] for k,v in data.items() if k not in ('channel_id','generation')}
                        result = dict(st.measurements(query), **{k:v for k,v in identity.items() if k!='frame_token'})
                else:
                    return self._json(dict(ok=False,error='Unknown multi route'),404)
                return self._json(result,200 if result.get('ok',True) else 409)
            except (ValueError,KeyError,TypeError) as exc:
                return self._json(dict(ok=False,error=str(exc)),400)
            except (RuntimeError,OSError) as exc:
                return self._json(dict(ok=False,error=str(exc)),409)
            except Exception as exc:
                return self._json(dict(ok=False,error=repr(exc)),500)
    return MultiHandler
