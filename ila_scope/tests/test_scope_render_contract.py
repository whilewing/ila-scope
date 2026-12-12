"""Run the actual JS pre-decode guard against real SYNTHETIC state/render APIs."""
from copy import deepcopy
import json
import subprocess
import unittest
from ila_scope.scope_js import SCOPE_JS
from ila_scope.tests.test_scope_profile import scope_fixture

class RenderContract(unittest.TestCase):
    def guard(self,status,view):
        # Execute shipped renderFrame until the real image-decode boundary. No
        # fake HTTP/browser success: DECODE only means the guard admitted data.
        start=SCOPE_JS.index('function averagingCoherent') if 'function averagingCoherent' in SCOPE_JS else SCOPE_JS.index('async function renderFrame')
        code=SCOPE_JS[start:SCOPE_JS.index('async function refreshCard')]
        script='const cfg={generation:2};const current=()=>true;const api=async()=>('+json.dumps(view)+');class Image {async decode(){throw Error("DECODE_BOUNDARY");}}\n'+code+'\nrenderFrame({cid:"channel1"},'+json.dumps(status)+',{}, {},0,0).catch(e=>console.log(e.message));'
        result=subprocess.run(['node','-e',script],text=True,capture_output=True,check=True)
        return result.stdout.strip()

    def test_disabled_average_real_frame_is_admitted(self):
        with scope_fixture(2) as (_,o,_):
            s=o.status('channel1');v=o.view('channel1',s['frame_token'],o.multi.generation,{})
            self.assertNotEqual(s['averaging'],v['metadata']['averaging'])
            self.assertEqual(self.guard(s,v),'DECODE_BOUNDARY')
            # Object order and diagnostics do not define the rendered spectrum.
            v['metadata']['averaging']=dict(reversed(list(v['metadata']['averaging'].items())))
            self.assertEqual(self.guard(s,v),'DECODE_BOUNDARY')
            self.reject_mismatches(s,v)

    def test_enabled_average_real_frame_and_contributors(self):
        with scope_fixture(2) as (_,o,_):
            o.channel('channel1',{'average':{'enabled':True,'window':5}},o.multi.generation)
            s=o.status('channel1');v=o.view('channel1',s['frame_token'],o.multi.generation,{})
            self.assertTrue(s['averaging']['enabled'])
            v['metadata']['averaging']=dict(reversed(list(v['metadata']['averaging'].items())))
            self.assertEqual(self.guard(s,v),'DECODE_BOUNDARY')
            self.reject_mismatches(s,v)
            bad=deepcopy(v);bad['metadata']['averaging']['source_frame_ids']=['OTHER_FRAME']
            self.assertNotEqual(self.guard(s,bad),'DECODE_BOUNDARY')

    def reject_mismatches(self,s,v):
        for key,value in [('enabled',not s['averaging']['enabled']),('window',999),('count',999),('method','WRONG')]:
            with self.subTest(key=key):
                bad=deepcopy(v);bad['metadata']['averaging'][key]=value
                self.assertNotEqual(self.guard(s,bad),'DECODE_BOUNDARY')
        for key in ('sample_count','analysis_fs_hz'):
            bad=deepcopy(v);bad['metadata']['frame'][key]+=1
            self.assertNotEqual(self.guard(s,bad),'DECODE_BOUNDARY')
        for key in ('channel_id','source_id','generation','config_id','source_frame_id','frame_token'):
            bad=deepcopy(v);bad[key]='OTHER'
            self.assertNotEqual(self.guard(s,bad),'DECODE_BOUNDARY')
