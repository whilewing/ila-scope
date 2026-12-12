"""One schema-4 YAML Profile; acquisition groups are derived, never user files."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .multi import (MultiState, SOURCE_FIELDS, CHANNEL_FIELDS, normalize_project,
                    channel_profile, legacy_project)
from .profile import _check_profile_tree

COMMON = ('ltx','bitstream','hw_url','jtag_serial','device','jtag_freq_hz',
          'expect_ila','expect_vio','setup_required')
ACQUISITION = ('ila_name','points','ila_sample_rate_hz','trigger','capture')
EXTRA = ('mode','csv_path','view','measurement')


def scope_document(profile, csv_path='', offline=False):
    if profile.get('schema_version') == 4:
        return normalize_scope(profile)
    p=legacy_project(profile,csv_path,offline=offline)
    src,c=p['sources'][0],p['channels'][0]
    ch={k:deepcopy(src[k]) for k in ACQUISITION if k in src}
    ch.update({k:deepcopy(c[k]) for k in CHANNEL_FIELDS if k in c})
    ch.update(id='channel1',name=p['name'],mode=src['mode'],csv_path=src['csv_path'],average=c['average'])
    return normalize_scope(dict(schema_version=4,name=p['name'],common={k:deepcopy(src[k]) for k in COMMON if k in src},
        active_count=1,channels=[ch],evm=dict(selected_channel='channel1',settings={})))


def normalize_scope(profile):
    _check_profile_tree(profile)
    p=json.loads(json.dumps(profile,allow_nan=False))
    if set(p)-{'schema_version','name','common','active_count','channels','evm'} or type(p.get('schema_version')) is not int or p.get('schema_version')!=4:
        raise ValueError('Profile schema_version must be 4; unknown Profile fields')
    common=p.get('common')
    if not isinstance(common,dict) or set(common)-set(COMMON):raise ValueError('Invalid common Profile settings')
    if not isinstance(p.get('channels'),list) or not 1<=len(p['channels'])<=16:raise ValueError('Profile requires 1..16 channels')
    if type(p.get('active_count')) is not int or not 1<=p['active_count']<=len(p['channels']):raise ValueError('active_count must be 1..number of defined channels')
    for c in p['channels']:
        if not isinstance(c,dict) or set(c)-set(ACQUISITION+CHANNEL_FIELDS+EXTRA+('id','name','average')):
            raise ValueError('Invalid channel Profile fields')
        c.setdefault('mode','live');c.setdefault('csv_path','')
        c.setdefault('trigger',{'mode':'immediate'});c.setdefault('capture',{'mode':'continuous'})
        c.setdefault('decimation','auto');c.setdefault('num_spurs',3)
        c.setdefault('average',dict(enabled=False,window=5))
        from .app import view_options
        view=c.setdefault('view',{})
        if not isinstance(view,dict) or set(view)-{'time_start_us','time_end_us','waveform_y_min','waveform_y_max'}:
            raise ValueError('Invalid channel view')
        if any(type(v) not in (int,float) for v in view.values()):raise ValueError('View bounds must be numbers')
        view_options(dict(display=c.get('display',{})),{k:[str(v)] for k,v in view.items()},strict=True)
        m=c.setdefault('measurement',dict(kind='normal',a_mhz=0,b_mhz=0.1))
        if not isinstance(m,dict) or set(m)!={'kind','a_mhz','b_mhz'} or m['kind'] not in ('normal','delta','noise') or any(type(m[k]) not in (int,float) for k in ('a_mhz','b_mhz')):
            raise ValueError('Invalid Marker/Noise preferences')
    evm=p.setdefault('evm',dict(selected_channel=p['channels'][0]['id'],settings={}))
    if not isinstance(evm,dict) or set(evm)!={'selected_channel','settings'} or evm['selected_channel'] not in [c['id'] for c in p['channels'][:p['active_count']]]:
        raise ValueError('Invalid active EVM channel')
    settings=evm['settings']
    if not isinstance(settings,dict) or set(settings)-{'modulation','rate_mode','rate_hz','alpha','eq_taps','remove_dc','remove_image','update_mode'}:
        raise ValueError('Invalid EVM preferences')
    if settings:
        from .evm import parse_settings
        values={k:[str(int(v)) if type(v) is bool else str(v)] for k,v in settings.items() if k!='update_mode'}
        parse_settings(dict(values,frame_token=['preferences']))
        if settings.get('update_mode','manual') not in ('auto','manual'):raise ValueError('Invalid EVM update mode')
    ids=[c.get('id') for c in p['channels']]
    if any(not isinstance(k,str) or not k for k in ids) or len(set(ids))!=len(ids):
        raise ValueError('Channel IDs must be distinct non-empty strings')
    derive_project(p)  # Hidden acquisition drafts are retained, not admitted.
    return p


def derive_project(p):
    sources=[];channels=[];groups={}
    for c in p['channels'][:p['active_count']]:
        src={k:deepcopy(p['common'][k]) for k in COMMON if k in p['common']}
        src.update({k:deepcopy(c[k]) for k in ACQUISITION if k in c})
        src.update(mode=c.get('mode','live'),csv_path=c.get('csv_path',''))
        ch={k:deepcopy(c[k]) for k in CHANNEL_FIELDS+('id','name','average') if k in c}
        # Validate all fields of the active channels before canonicalization.
        normalize_project(dict(schema_version=3,name=p['name'],active_count=1,
            sources=[dict(src,id='validation',name=c.get('name',''))],
            channels=[dict(ch,source_id='validation')]))
        trigger=src.get('trigger',{})
        mode=trigger.get('mode','immediate').strip().lower()
        src['trigger']=(dict(mode=mode,force_now=trigger.get('force_now',False)) if mode=='immediate'
            else dict(mode=mode,probe=trigger.get('probe','').strip(),value=trigger.get('value',"eq1'b1").strip()))
        capture=src.get('capture',{})
        mode=capture.get('mode','continuous').strip().lower()
        src['capture']=(dict(mode=mode) if mode=='continuous' else dict(mode=mode,
            probe=capture.get('probe','').strip(),value=capture.get('value',"eq1'bR").strip(),
            condition=capture.get('condition','AND').strip().upper() or 'AND'))
        if 'data_rate_hz' in capture:src['capture']['data_rate_hz']=capture['data_rate_hz']
        # Equal numeric values must have equal signatures (4e6 == 4000000),
        # without rounding distinct large integers through float().
        for container,key in ((src,'ila_sample_rate_hz'),(src['capture'],'data_rate_hz')):
            value=container.get(key)
            if type(value) is float and value.is_integer():container[key]=int(value)
        src['ila_name']=src['ila_name'].strip()
        src['csv_path']=str(Path(src['csv_path']).expanduser().resolve()) if src['mode']=='offline' else ''
        # Different settings on one core are independent serial acquisitions,
        # not a reason to overwrite another channel or reject the Profile.
        # Only exactly compatible configurations may reuse a raw observation.
        core=src['ila_name']
        key=json.dumps(src,sort_keys=True)
        if key not in groups:
            sid='group'+hashlib.sha256(key.encode()).hexdigest()[:16]
            groups[key]=sid;sources.append(dict(src,id=sid,name=str(core)))
        ch={k:deepcopy(c[k]) for k in CHANNEL_FIELDS+('id','name','average') if k in c}
        channels.append(dict(ch,source_id=groups[key]))
    return normalize_project(dict(schema_version=3,name=p['name'],active_count=p['active_count'],sources=sources,channels=channels,serial_acquisition=True))


def configuration_issues(document):
    """Configuration-only checks; no hardware or sampling-clock claim."""
    issues=[]
    active=document['channels'][:document['active_count']]
    if any(c['mode']=='live' for c in active):
        ltx=document['common'].get('ltx','').strip().replace('\\','/').lower()
        if ltx in ('','d:/path/to/matching_design.ltx'):
            issues.append('公共配置：请填写与当前 bit 配套的 LTX 路径')
    for index,c in enumerate(active,1):
        for iq in ('i','q'):
            if not c['probes'][iq]['column'].strip():
                issues.append(f'通道 {index}（{c["name"]}）：请选择 {iq.upper()} 列完整名称')
    return issues


def bootstrap_profile(document):
    p=derive_project(scope_document(document));return channel_profile(p['sources'][0],p['channels'][0])


class ProfileOwner:
    """Facade over the proven serial MultiState, with ONE authoritative Profile."""
    def __init__(self,multi,document):
        self.multi=multi;self.document=normalize_scope(document)
        from collections import OrderedDict
        self.displayed={};self.display_renders=OrderedDict()
        self.path=str(Path(multi.legacy.profile_path).expanduser().absolute())
        self._select_saved()

    def _select_saved(self):
        self.multi.selected=self.document['evm']['selected_channel']

    def config(self):
        with self.multi.lock:
            return dict(ok=True,profile=deepcopy(self.document),profile_path=self.path,
                        setup_issues=configuration_issues(self.document),
                        generation=self.multi.generation,selected_channel=self.multi.selected,
                        selection_generation=self.multi.selection_generation)

    def apply(self,profile,expected,*,confirm=True):
        doc=normalize_scope(profile)
        if confirm or configuration_issues(doc):doc['common']['setup_required']=bool(configuration_issues(doc))
        with self.multi.lock:
            self.multi.apply(derive_project(doc),expected,preserve_sources=True)
            self.document=doc;self.displayed.clear();self.display_renders.clear();self._select_saved()
            return self.config()

    def resize(self,profile,count,expected,*,allow_draft=False):
        if type(count) is not int or not 1<=count<=16:raise ValueError('Signal count must be 1..16')
        doc=deepcopy(profile)
        while len(doc['channels'])<count:
            c=deepcopy(doc['channels'][0]);c.update(id='channel'+uuid4().hex[:12],name='信号 '+str(len(doc['channels'])+1))
            c['probes']['i']['column']=c['probes']['q']['column']='';doc['channels'].append(c)
        doc['active_count']=count
        if doc['evm']['selected_channel'] not in [c['id'] for c in doc['channels'][:count]]:
            doc['evm']['selected_channel']=doc['channels'][0]['id']
        if allow_draft:
            try:normalize_scope(doc)
            except ValueError as exc:
                with self.multi.lock:
                    if expected!=self.multi.generation:raise ValueError('Profile changed') from exc
                    return dict(ok=True,draft_only=True)
        return self.apply(doc,expected,confirm=False)

    def file(self,action,expected,profile=None,path=None,dialog=False):
        from .profile import load_profile
        from .profile_io import save_profile_file,remember_profile
        with self.multi.lock:
            self.multi._released()
            if expected!=self.multi.generation:raise ValueError('Profile changed')
            if dialog:
                path=self.multi.legacy.ask_open_path() if action=='open' else self.multi.legacy.ask_save_path()
                if not path:return dict(self.config(),cancelled=True)
            if action in ('open','reload'):
                target=path if action=='open' else self.path
                doc=scope_document(load_profile(target))
            else:
                target=self.path if action=='save' else path
                if not isinstance(target,str) or not target.strip():raise ValueError('Profile path is required')
                doc=normalize_scope(profile)
                doc['common']['setup_required']=bool(configuration_issues(doc))
            # Preflight everything, including admission, before a disk save.
            project=derive_project(doc)
            self.multi._released()
            # Prepare the complete runtime before publishing the disk file. If the
            # atomic writer fails, restore the exact prior caches/generation, not
            # a re-created approximation. The shared lock excludes all observers.
            fields=('project','sources','channels','snapshots','serial_retained','generation','selection_generation','selected','owner_error','project_path')
            previous={k:getattr(self.multi,k) for k in fields}
            previous_profiles={sid:st.profile for sid,st in self.multi.sources.items()}
            try:
                self.multi.apply(project,expected,preserve_sources=action in ('save','save-as'))
                if action not in ('open','reload'):
                    target=save_profile_file(doc,target,overwrite=action=='save' or dialog)
            except Exception:
                for key,value in previous.items():setattr(self.multi,key,value)
                for sid,profile in previous_profiles.items():
                    self.multi.sources[sid].profile=profile;self.multi.sources[sid].supervisor.profile=profile
                raise
            self.document=doc;self.displayed.clear();self.display_renders.clear();self.path=str(Path(target).expanduser().absolute());self._select_saved()
            self.multi.legacy.profile_path=self.path
            for st in [*self.multi.sources.values(),*self.multi.channels.values()]:st.profile_path=self.path
            result=self.config()
            try:remember_profile(self.path,self.multi.legacy.remember_file)
            except (OSError,ValueError) as exc:result['warning']='已载入，但记住路径失败：'+str(exc)
            return result

    def channel(self,cid,changes,expected):
        allowed={'decimation','num_spurs','average','display','view','measurement'}
        if not isinstance(changes,dict) or set(changes)-allowed:raise ValueError('Invalid per-channel analysis settings')
        with self.multi.lock:
            if expected!=self.multi.generation:raise ValueError('Profile changed')
            doc=deepcopy(self.document);c=next(c for c in doc['channels'] if c['id']==cid);c.update(changes)
            doc=normalize_scope(doc);compiled=derive_project(doc)
            old=next(c for c in self.multi.project['channels'] if c['id']==cid)
            new=next(c for c in compiled['channels'] if c['id']==cid)
            st=self.multi.channels[cid]
            analysis_changed=any(old.get(k)!=new.get(k) for k in ('decimation','num_spurs','average'))
            if analysis_changed:
                self.displayed.pop(cid,None)
                for token,entry in list(self.display_renders.items()):
                    if entry[0]==cid:self.display_renders.pop(token)
                st.last_result=st.last_key=None;st.frame_cache.clear();st.render_cache.clear();st.render_index.clear();st.averager.reset('channel settings changed');st.profile_generation+=1
                if cid==self.multi.selected:self.multi.selection_generation+=1
            st.profile=channel_profile(self.multi._source(old['source_id']),new)
            old.update(new);self.document=doc
            return self.config()

    def select(self,cid,expected):
        with self.multi.lock:
            self.multi.select(cid,expected);self.document['evm']['selected_channel']=cid
            return self.config()

    def scan(self,common,expected):
        from .scan import run_scan
        from .probe_columns import column_choices
        if not isinstance(common,dict) or set(common)-set(COMMON):raise ValueError('Invalid common settings')
        candidate=deepcopy(self.document);candidate['common']=common;normalize_scope(candidate)
        # Validate the scan draft, never rewrite or silently fall back to Profile paths.
        ltx=common.get('ltx','')
        if ltx:
            path=Path(ltx).expanduser()
            try:
                if not path.exists():raise ValueError('LTX 文件不存在：'+ltx+'；请核对完整路径，尚未启动硬件扫描。')
                if path.is_dir():raise ValueError('LTX 路径指向文件夹：'+ltx+'；请选择 .ltx 文件。')
                if not path.is_file():raise ValueError('LTX 不是普通文件：'+ltx)
                with path.open('rb') as stream:stream.read(1)
            except OSError as exc:
                raise ValueError('LTX 文件无法读取：'+ltx+'；'+str(exc)) from exc
        with self.multi.lock:
            self.multi._released()
            if expected!=self.multi.generation:raise ValueError('Profile changed')
            if not self.multi.legacy.vivado_bat:raise ValueError('Vivado path is not configured')
            self.multi.scanning=True;self.multi.scan_cancel.clear();self.multi.scan_done.clear()
        try:
            scan=run_scan(self.multi.legacy.vivado_bat,common.get('hw_url','localhost:3121'),common.get('ltx',''),
                self.multi.workdir/'common_scan',jtag_serial=common.get('jtag_serial',''),device=common.get('device',''),
                runner=self.multi.legacy.scan_runner,cancel_event=self.multi.scan_cancel,allow_stale_device=True)
            with self.multi.lock:
                if scan.exit_unconfirmed:self.multi.scan_unconfirmed=scan.exit_check
                payload=scan.to_dict();choices,notes=column_choices(payload,common.get('ltx',''),[])
                return dict(ok=scan.ok,scan=payload,column_choices=choices,column_notes=notes,
                            generation=expected,common=deepcopy(common))
        finally:
            with self.multi.lock:self.multi.scanning=False;self.multi.scan_done.set()

    def health(self):
        from .health import HealthChecker,HW_LAYERS,skipped,hw_server_check
        from .supervisor import parse_hw_url
        rows=[];bindings=[]
        with self.multi.lock:
            active=self.multi.project['channels'][:self.multi.project['active_count']]
            live=any(self.multi._source(c['source_id'])['mode']=='live' for c in active)
            common=self.document['common'];host,port=parse_hw_url(common.get('hw_url','localhost:3121'))
            rows.append(hw_server_check(host,port) if live else skipped('hw_server','离线模式；未连接硬件'))
            seen=set();common_hw=set()
            for c in active:
                sid=c['source_id'];src=self.multi._source(sid);st=self.multi.channels[c['id']]
                label=c['name']+' / '+src['ila_name']
                try:
                    snap=self.multi._snapshot(sid);status=self.multi.status(c['id']);bindings.append(status)
                    report=HealthChecker(st.profile,snap['path'],probes={k:(lambda k=k:skipped(k,'未接入硬件检测')) for k in HW_LAYERS},
                        result_provider=st.analyze,capture_log=st.supervisor.log_path if src['mode']=='live' else None,
                        capture_error=st.supervisor.status().get('last_error') if src['mode']=='live' else None,
                        capture_log_start=st.supervisor._log_start if st.supervisor._session_id else None,
                        max_age_s=st.freshness_limit_s).run()
                    for row in report['layers']:
                        if row['id']=='hw_server':continue
                        if row['id'] in HW_LAYERS and row['id']!='ila_trigger':
                            if row['id'] in common_hw:continue
                            common_hw.add(row['id']);prefix='公共'
                        elif row['id']=='ila_trigger' or row['id'] in ('csv_fresh','capture_log'):
                            if sid in seen:continue
                            prefix=src['ila_name']
                        else:prefix=label
                        rows.append(dict(row,name=prefix+' · '+row['name'],channel_id=c['id'],source_id=sid))
                except Exception as exc:
                    rows.append(dict(id='channel_data',name=label,ok=False,message=str(exc),fix='核对当前通道映射 / CSV / 当前采集会话',channel_id=c['id'],source_id=sid))
                seen.add(sid)
            overall='fail' if any(r['ok'] is False for r in rows) else 'warn' if any(r.get('warnings') or r['ok'] is None for r in rows) else 'ok'
            return dict(ok=True,overall=overall,layers=rows,generation=self.multi.generation,
                        frames=[{k:s[k] for k in ('channel_id','source_id','source_frame_id','frame_token','capture_session_id','config_id')} for s in bindings])

    def status(self,cid):
        """Retain bounded read-only displayed snapshots across serial cycles.

        This never makes a former session eligible as NEW live data. Only the
        status path can admit a frame through the normal publication gate.
        Views/measurements explicitly name a previously displayed immutable token.
        """
        from collections import OrderedDict
        with self.multi.lock:
            result=self.multi.status(cid)
            if not hasattr(self,'displayed'):self.displayed={};self.display_renders=OrderedDict()
            entries=self.displayed.setdefault(cid,OrderedDict())
            entries[result['frame_token']]=(self.multi.channels[cid].get_frame(result['frame_token']),
                self.multi.channels[cid].profile_generation,deepcopy(result))
            while len(entries)>8:entries.popitem(last=False)
            return result

    def displayed_frame(self,cid,token,generation):
        if generation!=self.multi.generation:raise ValueError('Profile generation expired')
        self.multi._channel(cid)
        entry=getattr(self,'displayed',{}).get(cid,{}).get(token)
        if not entry:
            # Compatibility callers may have used MultiState.status directly.
            # Admit only through its unchanged current-frame/session gate.
            st,result,identity=self.multi._frame(cid,token,generation)
            entry=(result,st.profile_generation,identity)
        result,profile_generation,identity=entry
        st=self.multi.channels[cid]
        if profile_generation!=st.profile_generation or identity['generation']!=generation:
            raise ValueError('Displayed frame configuration expired')
        return st,result,identity

    def view(self,cid,token,generation,query):
        from .app import view_options
        with self.multi.lock:
            st,result,identity=self.displayed_frame(cid,token,generation)
            art=st.render(result,view_options(st.profile,query,strict=True))
            self.display_renders[art.render_token]=(cid,generation,st.profile_generation,art)
            while len(self.display_renders)>64:self.display_renders.popitem(last=False)
            keys=('channel_id','source_id','config_id','source_frame_id','frame_token','generation','capture_session_id')
            return dict(ok=True,**{k:identity[k] for k in keys},metadata=art.metadata,render_token=art.render_token,
                        png_url=f'/api/scope/png?channel_id={cid}&generation={generation}&render_token={art.render_token}')

    def png(self,cid,token,generation):
        with self.multi.lock:
            self.multi._channel(cid)
            entry=getattr(self,'display_renders',{}).get(token)
            if not entry or entry[:2]!=(cid,generation) or generation!=self.multi.generation or entry[2]!=self.multi.channels[cid].profile_generation:
                raise ValueError('Rendered frame expired')
            return entry[3].png

    def measurements(self,cid,token,generation,query):
        from types import SimpleNamespace
        from .app import AppState
        with self.multi.lock:
            _,result,identity=self.displayed_frame(cid,token,generation)
            # Reuse the exact numerical service against the immutable displayed
            # result, even if a subsequent serial cycle has cleared live caches.
            reader=SimpleNamespace(profile_lock=self.multi.lock,get_frame=lambda requested:result if requested==token else None)
            response=AppState.measurements(reader,query)
            return dict(response,**{k:identity[k] for k in ('channel_id','source_id','config_id','source_frame_id','generation','capture_session_id')})
