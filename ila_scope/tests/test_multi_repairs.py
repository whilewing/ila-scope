"""Parent-findings regressions: synthetic, no TCP or hardware required."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import yaml

from ila_scope.app import AppState, main
from ila_scope.averaging import AverageRequest
from ila_scope.tests.multi_support import fixture, profile, write_synthetic

class PublicationIdentityRepairs(unittest.TestCase):
    def replace_same_time(self,path,raw):
        old=path.stat()
        staged=path.with_name('atomic_SYNTHETIC.csv')
        staged.write_bytes(raw)
        os.utime(staged,ns=(old.st_atime_ns,old.st_mtime_ns))
        os.replace(staged,path)
        self.assertEqual(path.stat().st_mtime_ns,old.st_mtime_ns)
        self.assertNotEqual(path.stat().st_ino,old.st_ino)

    def test_single_same_bytes_atomic_replace_counts_once_even_with_equal_mtime(self):
        with fixture() as (_,s,_):
            st=s.legacy;path=Path(st.csv_path)
            # Use a whole-second timestamp explicitly, independently of mount precision.
            os.utime(path,ns=(1700000000000000000,1700000000000000000))
            avg=AverageRequest(True,5)
            a=st.analyze(average=avg)
            self.replace_same_time(path,path.read_bytes())
            b=st.analyze(average=avg)
            self.assertEqual(b._averaging['count'],2)
            self.assertNotEqual(a._source_frame_id,b._source_frame_id)
            for force in (False,True,False):
                r=st.analyze(force=force,average=avg)
                self.assertEqual(r._averaging['count'],2)
                self.assertEqual(r._source_frame_id,b._source_frame_id)

    def test_multi_same_bytes_atomic_replace_shared_frame_and_average_once(self):
        with fixture() as (_,s,_):
            p=deepcopy(s.project)
            for c in p['channels']:c['average']={'enabled':True,'window':5}
            s.apply(p)
            path=Path(s._source('source1')['csv_path'])
            os.utime(path,ns=(1700000000000000000,1700000000000000000))
            a=s.status('channel1');s.status('channel2')
            self.replace_same_time(path,path.read_bytes())
            b=s.status('channel1');c=s.status('channel2')
            self.assertNotEqual(a['source_frame_id'],b['source_frame_id'])
            self.assertEqual(b['source_frame_id'],c['source_frame_id'])
            self.assertEqual(b['averaging']['count'],2)
            self.assertEqual(c['averaging']['count'],2)
            for cid in ('channel1','channel2'):
                st=s.channels[cid]
                st.analyze(force=True,average=AverageRequest(True,5))
                self.assertEqual(s.status(cid)['averaging']['count'],2)

    def test_preserved_time_content_replacement_is_detected_in_both_modes(self):
        with fixture() as (root,s,_):
            st=s.legacy;path=Path(st.csv_path)
            os.utime(path,ns=(1700000000000000000,1700000000000000000))
            a=st.analyze();s.status('channel1')
            staged=root/'new_tone.csv';write_synthetic(staged,bins=(128,-128))
            self.replace_same_time(path,staged.read_bytes())
            b=st.analyze();m=s.status('channel1')
            self.assertNotEqual(a._source_frame_id,b._source_frame_id)
            self.assertEqual(b.main_freq_hz,128000)
            self.assertEqual(m['main_freq_hz'],128000)

class LegacyCliRepairs(unittest.TestCase):
    def test_legacy_flag_bypasses_multi_wrapper_only_at_startup(self):
        with fixture() as (root,s,_):
            path=root/'SYNTHETIC_cli.yaml';path.write_text(yaml.safe_dump(profile()))
            for legacy in (False,True):
                server=Mock()
                argv=['ila-scope','--profile',str(path),'--workdir',str(root/'cli'),'--no-browser']
                if legacy:argv.append('--legacy-ui')
                with patch.object(sys,'argv',argv), patch('ila_scope.app.bind_server',return_value=(server,19000)) as bind, patch('ila_scope.multi.MultiState',wraps=type(s)) as multi:
                    main()
                self.assertEqual(multi.call_count,0 if legacy else 1)
                handler=bind.call_args.args[2]
                self.assertEqual(handler.__name__,'Handler' if legacy else 'MultiHandler')

class StableReadRepairs(unittest.TestCase):
    def test_replacement_during_read_is_rejected_even_if_size_mtime_equal(self):
        from ila_scope.file_identity import read_stable_file
        with fixture() as (_,s,_):
            path=Path(s.legacy.csv_path);original=Path.read_bytes
            staged=path.with_name('replacement.csv');staged.write_bytes(original(path))
            st=path.stat();os.utime(staged,ns=(st.st_atime_ns,st.st_mtime_ns))
            def replace_after_read(p):
                raw=original(p)
                if p==path:os.replace(staged,path)
                return raw
            with patch.object(Path,'read_bytes',replace_after_read):
                with self.assertRaisesRegex(ValueError,'changed during read'):read_stable_file(path)

class FirstScanRepairs(unittest.TestCase):
    def test_real_multi_handler_scans_draft_exact_candidates_without_applying(self):
        import json
        from ila_scope.tests.multi_scan_support import install_scan_fixture
        from ila_scope.tests.multi_support import MemoryHTTP
        with fixture() as (root,s,_):
            ltx,scanner=install_scan_fixture(root,s)
            before=s.config()
            source=deepcopy(s.project['sources'][0]);source['ltx']=str(ltx)
            api=MemoryHTTP(s)
            code,raw,_=api.call('POST','/api/multi/scan',dict(source_id='source1',generation=s.generation,source=source))
            result=json.loads(raw)
            self.assertEqual(code,200,result)
            self.assertTrue(result['ok'])
            self.assertEqual(s.config(),before)
            self.assertEqual(result['request_source'],source)
            self.assertEqual(result['scan']['selected_device']['name'],'xc7z045_1')
            self.assertEqual(result['scan']['cores'][0]['iq_status'],'ambiguous')
            self.assertEqual([x['value'] for x in result['column_choices']['hw_ila_9']],
                             ['a_i[31:16]','a_q[31:16]','b_i[15:0]','b_q[15:0]','valid_a'])
            self.assertEqual(result['column_choices']['hw_ila_10'][0]['bits'],8)
            self.assertEqual(source['ila_sample_rate_hz'],4096000)
            self.assertTrue(result['scan']['warnings'])
            self.assertEqual(len(scanner.calls),1)

    def test_invalid_scan_draft_or_stale_generation_never_starts_runner(self):
        from ila_scope.tests.multi_scan_support import install_scan_fixture
        from ila_scope.tests.multi_support import MemoryHTTP
        with fixture() as (root,s,_):
            _,scanner=install_scan_fixture(root,s);api=MemoryHTTP(s)
            source=deepcopy(s.project['sources'][0]);source['output']='../escape.csv'
            code,_,_=api.call('POST','/api/multi/scan',dict(source_id='source1',generation=s.generation,source=source))
            self.assertEqual(code,400);self.assertFalse(scanner.calls)
            source.pop('output')
            code,_,_=api.call('POST','/api/multi/scan',dict(source_id='source1',generation=s.generation-1,source=source))
            self.assertEqual(code,400);self.assertFalse(scanner.calls)
