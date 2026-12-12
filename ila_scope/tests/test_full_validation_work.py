"""Keep full checks while avoiding redundant integer conversions."""
import unittest
from ila_scope.capture_tcl import _CSV_VALIDATION_TCL
from ila_scope.tests.test_capture_stability import TclFixture


class FullValidationWorkTests(unittest.TestCase):
    def test_nibble_aligned_hex_needs_no_numeric_conversion(self):
        tcl = TclFixture()
        try:
            self.assertEqual(tcl.eval(_CSV_VALIDATION_TCL)[0], 0)
            self.assertEqual(tcl.eval('''
set conversions 0
rename scan original_scan
proc scan {args} {incr ::conversions; uplevel 1 [list original_scan {*}$args]}
''')[0], 0)
            for bits in (4, 8, 12, 16, 32):
                value = format((1 << bits)-1, 'x')
                rows = ['Sample in Buffer,Sample in Window,TRIGGER,I,Q']
                rows += [f'{i},{i},{int(i == 64)},0x{value},{value.upper()}' for i in range(128)]
                tcl.csv.write_text('\n'.join(rows)+'\n')
                rc, msg = tcl.eval(f'validate_csv {{{tcl.csv}}} 128 [list I {bits} Q {bits}] 1')
                self.assertEqual(rc, 0, msg)
            self.assertEqual(int(tcl.value('conversions')), 0,
                'strict hex alphabet + digit count already prove nibble-aligned bit bounds')
        finally:
            tcl.close()


if __name__ == '__main__':
    unittest.main()
