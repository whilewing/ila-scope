"""Column spelling must come from actual LTX bits, never from a width guess."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from ila_scope.probe_columns import column_choices


def document(indices):
    nets = [{"name": n, "isBus": True, "subnets": [{"name": f"{n}[{i}]"} for i in indices]}
            for n in ("bus_i", "bus_q")]
    return {"ltx_root": {"ltx_data": [{"debug_cores": [{"type": "ILA_V3", "name": "design_cell",
            "pins": [{"nets": [net]} for net in nets]}]}]}}


def scan():
    return {"ok": True, "selected_device": {"name": "x_device"},
            "ltx_applied": [{"device": "x_device", "status": "ok"}],
            "cores": [{"name": "hw_ila_9", "probes": [{"name": "bus_i", "width": 16},
                                                        {"name": "bus_q", "width": 16}]}]}


class ProbeColumnTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "design.ltx"
        self.write(document(range(31, 15, -1)))

    def write(self, data):
        self.path.write_text(json.dumps(data))

    def choices(self, s=None, columns=None):
        return column_choices(s or scan(), str(self.path), columns or [])[0]

    def test_nonzero_bus_endpoints_are_read_from_ltx_before_csv(self):
        rows = self.choices()["hw_ila_9"]
        self.assertEqual([x["value"] for x in rows], ["bus_i[31:16]", "bus_q[31:16]"])
        self.assertTrue(all(x["source"] == "ltx" and not x["in_csv_header"] for x in rows))

    def test_ascending_order_is_preserved(self):
        self.write(document(range(16, 32)))
        self.assertEqual(self.choices()["hw_ila_9"][0]["value"], "bus_i[16:31]")

    def test_discontinuous_or_duplicate_bit_names_are_not_invented(self):
        for indices in ([31, 29] + list(range(28, 14, -1)), [31] * 16):
            self.write(document(indices))
            self.assertEqual(self.choices()["hw_ila_9"], [])

    def test_full_core_signature_must_match_and_ltx_must_be_applied(self):
        changed = scan()
        changed["cores"][0]["probes"][0]["width"] = 8
        self.assertEqual(self.choices(changed)["hw_ila_9"], [])
        changed = scan()
        changed["ltx_applied"] = []
        self.assertEqual(self.choices(changed)["hw_ila_9"], [])

    def test_duplicate_ltx_core_signatures_are_ambiguous(self):
        d = document(range(31, 15, -1))
        cores = d["ltx_root"]["ltx_data"][0]["debug_cores"]
        cores.append(copy.deepcopy(cores[0]))
        self.write(d)
        choices, notes = column_choices(scan(), str(self.path), [])
        self.assertEqual(choices["hw_ila_9"], [])
        self.assertTrue(notes)

    def test_stale_csv_does_not_rewrite_ltx_bit_indices(self):
        rows = self.choices(columns=["bus_i[15:0]", "bus_q[15:0]"])["hw_ila_9"]
        self.assertEqual(rows[0]["value"], "bus_i[31:16]")
        self.assertFalse(rows[0]["in_csv_header"])

    def test_missing_ltx_requires_unique_exact_width_csv_reference(self):
        self.path.unlink()
        rows = self.choices(columns=["bus_i[31:16]", "bus_q[7:0]"])["hw_ila_9"]
        self.assertEqual([x["value"] for x in rows], ["bus_i[31:16]"])
        self.assertEqual(rows[0]["source"], "csv_reference")
        self.assertEqual(self.choices(columns=["bus_i", "bus_i[31:16]"])["hw_ila_9"], [])

    def test_failed_scan_and_unsupported_ltx_do_not_offer_guessed_names(self):
        s = scan()
        s["ok"] = False
        self.assertEqual(column_choices(s, str(self.path), ["bus_i[31:16]"]), ({}, []))
        self.path.write_text('<unsupported/>')
        choices, notes = column_choices(scan(), str(self.path), [])
        self.assertEqual(choices["hw_ila_9"], [])
        self.assertTrue(notes)
