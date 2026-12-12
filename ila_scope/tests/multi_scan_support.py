"""First-configuration scan fixture: reviewed FixtureScan + exact synthetic LTX."""
from copy import deepcopy
import json
from ila_scope.multi import legacy_project
from ila_scope.tests.multi_support import profile
from ila_scope.tests.browser_fixture import FixtureScan

def install_scan_fixture(root,state):
    def bus(name,hi,lo):
        step=1 if lo>hi else -1
        return dict(name=name,isBus=True,subnets=[{'name':f'{name}[{i}]'} for i in range(hi,lo+step,step)])
    def core(name,nets):
        return dict(type='ILA_V3',name=name,pins=[{'nets':[n]} for n in nets])
    nets_a=[bus('a_i',31,16),bus('a_q',31,16),bus('b_i',15,0),bus('b_q',15,0),{'name':'valid_a'}]
    nets_b=[bus('alt_i',7,0),bus('alt_q',7,0),{'name':'valid_b'}]
    ltx=root/'SYNTHETIC_exact_endpoints.ltx'
    ltx.write_text(json.dumps({'ltx_root':{'ltx_data':[{'debug_cores':[core('cell_a',nets_a),core('cell_b',nets_b)]}]}}))
    p=legacy_project(profile())
    p['sources'][0].update(ltx=str(root/'UNCONFIGURED.ltx'),jtag_serial='',device='',
                           ila_name='not_selected',setup_required=True)
    p['channels'][0]['probes']['i']['column']=''
    p['channels'][0]['probes']['q']['column']=''
    state.apply(p)
    text=(
        'SCAN|TARGETS|127.0.0.1:1/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n'
        'SCAN|TARGET|127.0.0.1:1/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n'
        'SCAN|DEVICE|xc7z045_1|xc7z045\n'
        'SCAN|SELECTED|xc7z045_1|xc7z045|single\n'
        'SCAN|LTX|xc7z045_1|ok|\n'
        'SCAN|ILA|hw_ila_9|4096|xc7z045_1\n'
        'SCAN|PROBE|hw_ila_9|a_i|16\nSCAN|PROBE|hw_ila_9|a_q|16\n'
        'SCAN|PROBE|hw_ila_9|b_i|16\nSCAN|PROBE|hw_ila_9|b_q|16\n'
        'SCAN|PROBE|hw_ila_9|valid_a|1\n'
        'SCAN|ILA|hw_ila_10|2048|xc7z045_1\n'
        'SCAN|PROBE|hw_ila_10|alt_i|8\nSCAN|PROBE|hw_ila_10|alt_q|8\n'
        'SCAN|PROBE|hw_ila_10|valid_b|1\n'
        'SCAN|DONE|ilas=2|probes=8\n')
    scanner=FixtureScan()
    scanner.queue=[dict(stdout=text,stderr='WARNING: SYNTHETIC diagnostic note\n',returncode=0) for _ in range(12)]
    state.legacy.scan_runner=scanner
    return ltx,scanner
