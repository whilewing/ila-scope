"""One owned Vivado process, serial attempts with independent group publications.

Only the default scope's common-target continuous multi-group path uses this.
Finite captures, legacy projects and single compatible groups keep Supervisor.
"""
from copy import deepcopy
from pathlib import Path
import re
from uuid import uuid4

from .capture_tcl import _capture_parts,_tcl_brace
from .supervisor import Supervisor,CAP_DONE_RE,classify_capture_error

COMMON_KEYS=('hw_url','jtag_serial','device','ltx','bitstream','jtag_freq_hz')
GROUP_RE=re.compile(r'^ILA_SCOPE GROUP=([A-Za-z][A-Za-z0-9_-]{0,47}) (.*)$')
ERROR_RE=re.compile(r'^ERROR failures=(\d+) retry_at_ms=(\d+) fused=([01]) detail=(.*)$')

def compatible(states):
    profiles=[s.profile for s in states]
    return len(profiles)>1 and all(
        tuple(p.get(k) for k in COMMON_KEYS)==tuple(profiles[0].get(k) for k in COMMON_KEYS)
        for p in profiles[1:])


def render_serial_tcl(groups,interval_ms=500,fuse_limit=5):
    """Reuse exactly the single-group configuration, full validation and publish body."""
    if len(groups)<2:raise ValueError('Persistent serial capture needs multiple groups')
    if not 50<=interval_ms or not 1<=fuse_limit:raise ValueError('Invalid interval/fuse')
    ids=[g['group_id'] for g in groups]
    if len(set(ids))!=len(ids) or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,47}',x) for x in ids):
        raise ValueError('Invalid/duplicate capture group identity')
    out=[];commands=[]
    for index,g in enumerate(groups):
        bootstrap,setup,helpers,attempt=_capture_parts(g,grouped=True)
        if not index:out += [bootstrap,helpers,'# Persistent serial groups: one connection, no parallel arms.\n']
        gid=g['group_id'];proc='capture_group_'+str(index)
        commands.append(proc)
        out.append(f'''set successes({gid}) 0
set attempts({gid}) 0
set failures({gid}) 0
set retry_at({gid}) 0
set fused({gid}) 0
proc {proc} {{}} {{
    upvar #0 successes({gid}) success_count attempts({gid}) cap_idx failures({gid}) consec_failures
    set ila_name {_tcl_brace(str(g['ila_name']))}
    set csv_file {_tcl_brace(str(g['csv_file']))}
    set csv_tmp "$csv_file.tmp"
    set publication_file {_tcl_brace(str(g['publication_file']))}
{setup}{attempt}}}
''')
    out.append('set groups [list '+' '.join(_tcl_brace(x) for x in ids)+']\n')
    out.append('set commands [list '+' '.join(commands)+']\n')
    out.append(f'''while {{1}} {{
    set active 0
    foreach gid $groups command $commands {{
        if {{$fused($gid)}} {{continue}}
        incr active
        if {{[clock milliseconds] < $retry_at($gid)}} {{continue}}
        incr attempts($gid)
        puts "ILA_SCOPE GROUP=$gid STARTED attempt=$attempts($gid)"
        flush stdout
        if {{[catch {{$command}} err]}} {{
            incr failures($gid)
            set fused($gid) [expr {{$failures($gid) >= {fuse_limit}}}]
            set retry_at($gid) [expr {{$fused($gid) ? 0 : [clock milliseconds] + min(30000,2000*(1 << min(4,$failures($gid)-1)))}}]
            set detail [string map [list "\\r" " " "\\n" " "] $err]
            puts "ILA_SCOPE GROUP=$gid ERROR failures=$failures($gid) retry_at_ms=$retry_at($gid) fused=$fused($gid) detail=$detail"
            flush stdout
        }} else {{
            set failures($gid) 0
            set retry_at($gid) 0
        }}
        after {interval_ms}
    }}
    if {{$active == 0}} {{exit 20}}
    after 50
}}
''')
    return ''.join(out)


class SerialSupervisor(Supervisor):
    """Root is the only tailer/owner. Member supervisors never launch or tail.

    All members share the retained Popen handle and the SAME process adapter;
    independent session counters/publication files/errors remain source-local.
    """
    def __init__(self,states):
        self.members={sid:st.supervisor for sid,st in states.items()}
        self.csv_paths={sid:st.csv_path for sid,st in states.items()}
        first=next(iter(self.members.values()))
        super().__init__(first.profile,first.workdir/'serial_session',
                         launcher=self._launch_members,vivado_bat=first.vivado_bat,
                         fuse_limit=first.fuse_limit,
                         stop_timeout_s=first.stop_timeout_s)
        self.vendor_launcher=first.launcher
        self.current_source=None
        self.groups=[]

    def _render_tcl(self,params):
        self.groups=[]
        for sid,sup in self.members.items():
            p=sup.profile
            publication=self.csv_paths[sid]
            group=dict(params,group_id=sid,csv_file=self.csv_paths[sid],publication_file=str(publication),
                       ila_name=p['ila_name'],points=p['points'],trigger=deepcopy(p.get('trigger',{})),
                       capture=deepcopy(p.get('capture',{})),probes=deepcopy(p['probes']),
                       probe_pairs=deepcopy(p['probe_pairs']),
                       force_now=bool(p.get('trigger',{}).get('force_now',False)))
            self.groups.append(group)
        return render_serial_tcl(self.groups,params['interval_ms'],self.fuse_limit)

    def _launch_members(self,cmd,log_path):
        for group in self.groups:
            sup=self.members[group['group_id']]
            with sup._lock:
                with sup.log_path.open('ab') as f:sup._log_start=f.tell()
                sup._session_id+=1
                sup.publication_path=Path(group['publication_file'])
                sup.frames_seen=sup.target_frames=sup.consec_failures=0
                sup._done_frames=None
                sup.last_error=sup.last_error_kind=sup.stop_reason=sup.release_error=sup.last_timing=None
                sup.capture_group=dict(mode='persistent_serial',retry_state='waiting_turn',next_retry_unix_ms=0,fused=False)
                sup.state='STARTING'
                sup.proc=None
                sup._group_owner=self
        proc=self.vendor_launcher(cmd,log_path)
        if proc is None:raise RuntimeError('Capture launcher returned no owned process')
        for sup in self.members.values():
            with sup._lock:sup.proc=proc;sup.state='OURS'
        return proc

    def _member_line(self,sup,line):
        # Preserve actual routed runtime diagnostics in each member's own log;
        # health has no reason to inspect another source's publication/errors.
        with sup.log_path.open('a',encoding='utf-8') as f:f.write(line+'\n')
        return sup.feed_log_line(line)

    def feed_log_line(self,line):
        with self._lock:
            line=line.rstrip('\r\n')
            if self.state not in ('OURS','COMPLETING'):return self.status()
            match=GROUP_RE.fullmatch(line)
            if match:
                sid,payload=match.groups()
                if sid not in self.members:
                    self.state='ERROR';self.last_error='Unknown group in capture protocol: '+sid;self.last_error_kind='protocol'
                    return self.status()
                sup=self.members[sid]
                with sup._lock:
                    if payload.startswith('STARTED attempt='):
                        self.current_source=sid
                        sup.capture_group.update(retry_state='running',next_retry_unix_ms=0)
                    elif ERROR_RE.fullmatch(payload):
                        error=ERROR_RE.fullmatch(payload)
                        sup.consec_failures=int(error[1])
                        sup.last_error='[ERROR] '+error[4]
                        if error[3]=='1':
                            sup.last_error+='; GROUP_FUSED 连续失败已熔断；核对错误后释放 JTAG 并重新开始采集'
                        sup.last_error_kind=classify_capture_error(sup.last_error)
                        sup.capture_group.update(retry_state='fused' if error[3]=='1' else 'retry_wait',
                            next_retry_unix_ms=int(error[2]),fused=error[3]=='1')
                        if error[3]=='1':sup.state='ERROR';sup.stop_reason='group_fuse_tripped'
                        with sup.log_path.open('a',encoding='utf-8') as f:f.write(sup.last_error+'\n'+line+'\n')
                    else:
                        before=sup.frames_seen
                        self._member_line(sup,'ILA_SCOPE '+payload)
                        if sup.frames_seen>before:
                            self.frames_seen+=1
                            sup.capture_group.update(retry_state='waiting_turn',next_retry_unix_ms=0,fused=False)
                return self.status()
            if line.startswith(('ERROR: ','[ERROR] ')):
                targets=([self.members[self.current_source]] if self.current_source else self.members.values())
                for sup in targets:self._member_line(sup,line)
                if self.current_source:
                    return self.status()
            elif line.startswith('RESULT:JTAG_FREQ='):
                for sup in self.members.values():self._member_line(sup,line)
            # Untagged publication/DONE is never proof of a member frame.
            if CAP_DONE_RE.fullmatch(line) or line.startswith('RESULT:DONE_FRAMES='):
                self.state='ERROR';self.last_error='Untagged frame/completion in persistent group protocol';self.last_error_kind='protocol'
                return self.status()
            return super().feed_log_line(line)
