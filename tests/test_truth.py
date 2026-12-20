"""Tests for truth.py on small inline samples (no downloaded files needed)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from truth import all_point_names, is_enum_unit, sunspec_facts, victron_facts  # noqa: E402

MODEL = {
    "id": 999,
    "group": {
        "name": "sample",
        "type": "group",
        "points": [
            {"name": "ID", "type": "uint16", "size": 1, "value": 999},
            {"name": "L", "type": "uint16", "size": 1},
            {"name": "A", "type": "uint16", "size": 1, "sf": "A_SF", "units": "A",
             "label": "Amps"},
            {"name": "A_SF", "type": "sunssf", "size": 1},
            {"name": "Pad", "type": "pad", "size": 1},
            {"name": "Wh", "type": "acc32", "size": 2, "units": "Wh", "access": "RW"},
        ],
        "groups": [
            {"name": "fixed", "points": [
                {"name": "V", "type": "int16", "size": 1, "units": "V"}]},
            {"name": "rep", "count": "N", "points": [
                {"name": "X", "type": "uint16", "size": 1}]},
            {"name": "after", "points": [
                {"name": "Y", "type": "uint16", "size": 1}]},
        ],
    },
}

CSV = (
    "com.victronenergy.battery,/Dc/0/Voltage,d,V DC,259,uint16,100,R\n"
    "com.victronenergy.vebus,RESERVED,u,,999,reserved[2],,R\n"
    "com.victronenergy.vebus,/Hub4/L1/AcPowerSetpoint,d,W,37,int16,1,W\n"
    "com.victronenergy.system,/Serial,s,,800,string[6],,R\n"
    "com.victronenergy.gps,/Position/Latitude,d,Decimal degrees,2800,int32,10000000,R\n"
    'com.victronenergy.battery,/Alarms/LowVoltage,u,"0=Ok;1=Warning;2=Alarm",268,uint16,1,R\n'
)


class SunSpecTest(unittest.TestCase):
    def setUp(self):
        self.facts = {f.point: f for f in sunspec_facts(MODEL, "m.json")}

    def test_skips_id_length_and_pad(self):
        self.assertNotIn("ID", self.facts)
        self.assertNotIn("L", self.facts)
        self.assertNotIn("Pad", self.facts)

    def test_offsets_count_from_model_start(self):
        self.assertEqual(self.facts["A"].address, 2)
        self.assertEqual(self.facts["A_SF"].address, 3)
        self.assertEqual(self.facts["Wh"].address, 5)  # after the 1-register pad
        self.assertEqual(self.facts["fixed.V"].address, 7)

    def test_fields(self):
        a = self.facts["A"]
        self.assertEqual((a.device, a.type, a.scale, a.unit, a.label, a.access),
                         ("999", "uint16", "A_SF", "A", "Amps", "R"))
        self.assertEqual(self.facts["Wh"].access, "RW")
        self.assertEqual(self.facts["Wh"].size, 2)

    def test_all_point_names_include_repeating_groups(self):
        self.assertEqual(all_point_names(MODEL["group"]),
                         {"ID", "L", "A", "A_SF", "Pad", "Wh", "V", "X", "Y"})

    def test_stops_at_repeating_group(self):
        self.assertNotIn("rep.X", self.facts)
        self.assertNotIn("after.Y", self.facts)


class VictronTest(unittest.TestCase):
    def setUp(self):
        self.facts = victron_facts(CSV, "a.csv")

    def test_skips_reserved(self):
        self.assertEqual(len(self.facts), 5)

    def test_fields(self):
        f = self.facts[0]
        self.assertEqual((f.device, f.point, f.address, f.type, f.scale, f.unit, f.access),
                         ("com.victronenergy.battery", "/Dc/0/Voltage", 259, "uint16",
                          "100", "V DC", "R"))
        self.assertEqual(f.ref, "a.csv:1")

    def test_sizes_and_access(self):
        by_path = {f.point: f for f in self.facts}
        self.assertEqual(by_path["/Serial"].size, 6)
        self.assertEqual(by_path["/Position/Latitude"].size, 2)
        self.assertEqual(by_path["/Hub4/L1/AcPowerSetpoint"].access, "RW")

    def test_enum_unit(self):
        self.assertTrue(is_enum_unit(self.facts[-1].unit))
        self.assertFalse(is_enum_unit("V DC"))

    def test_bad_row_raises(self):
        with self.assertRaises(ValueError):
            victron_facts("a,b,c\n", "x.csv")


if __name__ == "__main__":
    unittest.main()
