"""Path feedback through the real scope handler; no Vivado or JTAG."""
from copy import deepcopy
import json
import unittest
from ila_scope.tests.test_scope_profile import scope_fixture
from ila_scope.tests.multi_scan_support import install_scan_fixture


class PathFeedbackTests(unittest.TestCase):
    def test_invalid_ltx_is_rejected_before_vendor_and_preserves_profile(self):
        with scope_fixture(1) as (root, owner, http):
            _, scanner = install_scan_fixture(root, owner.multi)
            before = owner.config()
            directory = root/'directory.ltx'
            directory.mkdir()
            for path, message in ((root/'not_here.ltx', 'LTX 文件不存在'),
                                  (directory, 'LTX 路径指向文件夹')):
                with self.subTest(path=str(path)):
                    common = deepcopy(owner.document['common'])
                    common['ltx'] = str(path)
                    code, raw, _ = http.call('POST', '/api/scope/scan',
                        dict(common=common, generation=owner.multi.generation))
                    result = json.loads(raw)
                    self.assertEqual(code, 400, result)
                    self.assertIn(message, result['error'])
                    self.assertIn(str(path), result['error'])
                    self.assertEqual(scanner.calls, [])
                    self.assertEqual(owner.config(), before)
                    self.assertFalse(owner.multi.scanning)
            # Fixing the draft works without a restart; bit reference stays optional.
            ltx, scanner = install_scan_fixture(root, owner.multi)
            common = deepcopy(owner.document['common'])
            common.update(ltx=str(ltx), bitstream='', jtag_serial='', device='')
            code, raw, _ = http.call('POST', '/api/scope/scan',
                dict(common=common, generation=owner.multi.generation))
            self.assertEqual(code, 200, raw)
            self.assertEqual(len(scanner.calls), 1)


    def test_unreadable_ltx_is_rejected_without_starting_vendor(self):
        from unittest.mock import patch
        with scope_fixture(1) as (root, owner, http):
            ltx, scanner = install_scan_fixture(root, owner.multi)
            common = deepcopy(owner.document['common']);common['ltx']=str(ltx)
            before=owner.config()
            with patch('pathlib.Path.open',side_effect=PermissionError('SYNTHETIC access denied')):
                code,raw,_=http.call('POST','/api/scope/scan',dict(common=common,generation=owner.multi.generation))
            self.assertEqual(code,400,raw)
            self.assertIn('LTX 文件无法读取',json.loads(raw)['error'])
            self.assertEqual(scanner.calls,[])
            self.assertEqual(owner.config(),before)
            self.assertFalse(owner.multi.scanning)


if __name__ == '__main__':
    unittest.main()
