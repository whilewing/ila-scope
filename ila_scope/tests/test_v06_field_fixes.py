from copy import deepcopy
import unittest
from ila_scope.tests.test_scope_profile import scope_fixture

class FieldFixes(unittest.TestCase):
    def test_scan_can_enumerate_single_replacement_on_same_target(self):
        from ila_scope.tests.test_scan_workflow import run_tcl, TWO_FPGAS
        from ila_scope.scan import parse_scan_output, verify_request
        params=dict(device='xc7z045_0',ltx_file=__file__,allow_stale_device=True)
        out, _, _=run_tcl(params)
        result=parse_scan_output(out)
        self.assertTrue(result.done,out)
        verify_request(result,dict(device=params['device'],ltx=__file__),allow_stale_device=True)
        self.assertEqual(result.selected['how'],'stale_selector_single')
        self.assertFalse(result.issues,result.issues)
        out, _, calls=run_tcl(dict(params,device='old_device'),TWO_FPGAS)
        self.assertIn('SCAN|ERROR|device_not_found|',out)
        self.assertNotIn('PROBES.FILE',calls)

    def test_resize_then_save_ignores_unconfigured_hidden_capture(self):
        with scope_fixture(2) as (root, owner, http):
            doc=deepcopy(owner.document)
            original_active=doc['channels'][0]
            doc['channels'][1]['capture']={'mode':'conditional','probe':''}
            code,raw,_=http.call('POST','/api/scope/resize',dict(profile=doc,count=1,generation=owner.multi.generation))
            self.assertEqual(code,200,raw)
            self.assertEqual(owner.document['active_count'],1)
            self.assertEqual(owner.document['channels'][0],original_active)
            self.assertEqual(owner.document['channels'][1]['capture'],doc['channels'][1]['capture'])
            doc=deepcopy(owner.document)
            path=root/'profile.yaml'
            owner.file('save-as',owner.multi.generation,doc,str(path))
            doc['common']['ltx']=str(root/'new.ltx')
            owner.file('save',owner.multi.generation,doc)
            from ila_scope.profile import load_profile
            self.assertEqual(load_profile(path)['common']['ltx'],str(root/'new.ltx'))
            self.assertEqual(load_profile(path)['channels'][1]['capture'],doc['channels'][1]['capture'])
            with self.assertRaisesRegex(ValueError,'capture.probe'):
                owner.resize(doc,2,owner.multi.generation)
