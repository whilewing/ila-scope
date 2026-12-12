"""Execute actual persistent Tcl against stateful vendor-only primitives."""
from pathlib import Path
import tempfile
import unittest
from ila_scope.serial_capture import render_serial_tcl
from ila_scope.tests.test_capture_stability import TclFixture

STUB=r'''
unset attempts
set connections 0
set virtual_now 1000000
set seen {}
rename clock original_clock
proc clock {args} {
    if {$args eq {milliseconds}} {return $::virtual_now}
    return [original_clock {*}$args]
}
proc after {ms} {
    incr ::virtual_now $ms
    if {[llength $::seen] >= $::stop_after} {error __TEST_STOP_AFTER_ROUNDS__}
}
proc connect_hw_server {args} {incr ::connections}
proc get_hw_targets {args} {return fake_target}
proc get_hw_devices {args} {return fake_device}
proc get_hw_ilas {args} {
    if {$args eq {-quiet}} {return {hw_ila_1 hw_ila_2}}
    return [lindex $args end]
}
proc get_hw_probes {args} {return {rx0_clk rx1_clk}}
proc list_property {object} {
    if {[string match hw_ila_* $object]} {return {CONTROL.CAPTURE_MODE CONTROL.CAPTURE_CONDITION CONTROL.DATA_DEPTH}}
    return {NAME CAPTURE_COMPARE_VALUE TRIGGER_COMPARE_VALUE}
}
proc get_property {property object} {
    if {[info exists ::capture_properties($object,$property)]} {return $::capture_properties($object,$property)}
    if {$property eq "PART"} {return xfixture}
    if {$property eq "NAME"} {return $object}
    if {$property in {CAPTURE_COMPARE_VALUE TRIGGER_COMPARE_VALUE}} {return {eq1'bX}}
    return ""
}
proc reset_hw_ila {ila} {
    set ::capture_properties($ila,CONTROL.CAPTURE_MODE) ALWAYS
    set ::capture_properties($ila,CONTROL.CAPTURE_CONDITION) AND
    set ::capture_properties($ila,CONTROL.DATA_DEPTH) 3
    foreach p {rx0_clk rx1_clk} {
        set ::capture_properties($p,CAPTURE_COMPARE_VALUE) {eq1'bX}
        set ::capture_properties($p,TRIGGER_COMPARE_VALUE) {eq1'bX}
    }
}
foreach core {hw_ila_1 hw_ila_2} {reset_hw_ila $core}
proc run_hw_ila {args} {
    set core [lindex $args end]
    if {$core ne $::expected_core($::gid)} {error WRONG_CORE}
    if {[get_property CONTROL.DATA_DEPTH $core] != $::expected_depth($::gid)} {error WRONG_DEPTH}
    foreach p {rx0_clk rx1_clk} {
        set expected {eq1'bX}
        if {$p eq $::expected_cap($::gid)} {set expected {eq1'bR}}
        if {![capture_equal CAPTURE_COMPARE_VALUE [get_property CAPTURE_COMPARE_VALUE $p] $expected]} {error WRONG_CAPTURE_COMPARATOR}
        set expected {eq1'bX}
        if {$::gid eq "groupA" && $p eq "rx0_clk"} {set expected {eq1'b1}}
        if {[get_property TRIGGER_COMPARE_VALUE $p] ne $expected} {error WRONG_TRIGGER_COMPARATOR}
    }
    lappend ::seen $::gid
    if {$::gid eq $::fail_group && ($::fail_forever || $::attempts($::gid)==2)} {error SYNTHETIC_TRANSFER_FAILURE}
}
proc write_hw_ila_data {args} {
    set idx [lsearch -exact $args -csv_file]
    file copy -force $::input_csv($::gid) [lindex $args [expr {$idx+1}]]
}
'''


def exercise(fail_group='',fail_forever=False,stop_after=9,corrupt=False):
    tcl=TclFixture()
    try:
        groups=[]
        pre=[]
        for gid,core,cap,rows in [('groupA','hw_ila_1','rx0_clk',3),('groupB','hw_ila_1','rx1_clk',4),('groupC','hw_ila_2','',5)]:
            path=tcl.work/(gid+'_input.csv')
            contents='Sample in Buffer,Sample in Window,TRIGGER,I,Q\n'
            contents+=''.join(f'{i},{i},{int(i==1)},01,02\n' for i in range(rows))
            if corrupt and gid=='groupA':contents=contents.replace('2,2,0,01,02','2,2,0,not_hex,02')
            path.write_text(contents)
            pre += [f'set expected_core({gid}) {core}',f'set expected_depth({gid}) {rows}',
                    f'set expected_cap({gid}) {{{cap}}}',f'set input_csv({gid}) {{{path.as_posix()}}}']
            groups.append(dict(group_id=gid,hw_url='offline.invalid:1',ltx_file='FIXTURE.ltx',
                csv_file=str(tcl.work/(gid+'.csv')),publication_file=str(tcl.work/(gid+'_private.csv')),
                ila_name=core,points=rows,trigger=(dict(mode='value',probe='rx0_clk',value="eq1'b1") if gid=='groupA' else dict(mode='immediate')),
                capture=(dict(mode='conditional',probe=cap,value="eq1'bR",condition='AND') if cap else dict(mode='continuous')),
                probe_pairs=[dict(i=dict(column='I',bits=8),q=dict(column='Q',bits=8))],max_frames=0))
        setup='\n'.join(pre)+f'\nset stop_after {stop_after}\nset fail_group {{{fail_group}}}\nset fail_forever {int(fail_forever)}\n'
        rc,text=tcl.eval(STUB+'\n'+setup+'\n'+render_serial_tcl(groups))
        assert rc and text=='__TEST_STOP_AFTER_ROUNDS__',(rc,text,tcl.stdout)
        return dict(lines=tcl.stdout,connections=int(tcl.value('connections')),seen=tcl.value('seen').split(),
                    private={g['group_id']:Path(g['publication_file']).read_bytes() if Path(g['publication_file']).exists() else None for g in groups})
    finally:tcl.close()


class SerialTclTests(unittest.TestCase):
    def test_real_tcl_rotates_three_configurations_without_reconnecting(self):
        out=exercise()
        self.assertEqual(out['connections'],1)
        self.assertEqual(out['seen'],['groupA','groupB','groupC']*3)
        self.assertFalse(any(' ERROR ' in x for x in out['lines']),out['lines'])
        for gid in ('groupA','groupB','groupC'):
            self.assertEqual(len([x for x in out['lines'] if x.startswith('ILA_SCOPE GROUP='+gid+' EVENT=FRAME_PUBLISHED')]),3)
            self.assertIsNotNone(out['private'][gid])

    def test_transient_failure_is_retried_and_healthy_groups_keep_publishing(self):
        out=exercise(fail_group='groupA',stop_after=18)
        lines=out['lines']
        errors=[x for x in lines if x.startswith('ILA_SCOPE GROUP=groupA ERROR')]
        self.assertEqual(len(errors),1,lines)
        self.assertIn('SYNTHETIC_TRANSFER_FAILURE',errors[0])
        self.assertIn('fused=0',errors[0])
        tail=lines[lines.index(errors[0])+1:]
        for gid in ('groupA','groupB','groupC'):
            self.assertTrue(any(x.startswith('ILA_SCOPE GROUP='+gid+' EVENT=FRAME_PUBLISHED') for x in tail),tail)
        self.assertEqual(out['connections'],1)

    def test_full_validation_rejects_bad_iq_before_publication_and_visible_fuse_is_bounded(self):
        out=exercise(stop_after=100,corrupt=True)
        lines=out['lines']
        self.assertEqual(out['seen'].count('groupA'),5)
        self.assertEqual(len([x for x in lines if x.startswith('ILA_SCOPE GROUP=groupA ERROR')]),5)
        self.assertTrue(any('GROUP=groupA ERROR failures=5 retry_at_ms=0 fused=1' in x for x in lines))
        self.assertFalse(any(x.startswith('ILA_SCOPE GROUP=groupA EVENT=FRAME_PUBLISHED') for x in lines))
        self.assertIsNone(out['private']['groupA'])
        self.assertIsNotNone(out['private']['groupB'])
        self.assertIsNotNone(out['private']['groupC'])
        self.assertEqual(out['connections'],1)

if __name__=='__main__':unittest.main()
