"""Carrier power estimates: every board at board scope.

Run from the repo root:  python3 -m unittest discover -s models
"""

import unittest

import carrier_power as cp
import mission as ms

DEVKIT = "p3768-devkit"


class Estimate(unittest.TestCase):

    def setUp(self):
        self.data = cp.load()
        self.c = cp.carrier(DEVKIT, self.data)

    def test_the_ends_bracket_the_nominal(self):
        for c in self.data["carriers"].values():
            e = c["efficiency"]
            self.assertTrue(0 < e["low"] <= e["nominal"] <= e["high"] <= 1)
            for part in c["loads_w"]:
                with self.subTest(part["name"]):
                    self.assertTrue(0 <= part["low"] <= part["nominal"] <= part["high"])
            self.assertLess(cp.board_w(5.0, c, "low"), cp.board_w(5.0, c))
            self.assertLess(cp.board_w(5.0, c), cp.board_w(5.0, c, "high"))

    def test_the_carrier_base_is_what_the_check_leaves(self):
        base = next(p for p in self.c["loads_w"] if p["name"] == "carrier base")
        self.assertAlmostEqual(base["nominal"], cp.check_base_w(self.c), delta=0.005)

    def test_idle_goes_through_the_converter_and_the_loads_add(self):
        e, loads = self.c["efficiency"]["nominal"], cp.loads_w(self.c)
        self.assertAlmostEqual(cp.board_w(5.0, self.c), 5.0 / e + loads)
        got = cp.baseline({"idle": 5.0, "stand_ins": 2.0}, self.c)
        self.assertEqual(set(got), {"idle", "carrier", "stand_ins"})
        self.assertAlmostEqual(sum(got.values()), cp.board_w(5.0, self.c) + 2.0 / e)

    def test_the_stages_go_through_the_converter(self):
        got = cp.stages({"power_w": 0.3, "stage_power_w": {"imu": 0.1, "vio": 0.2, "x": None}}, self.c)
        e = self.c["efficiency"]["nominal"]
        self.assertAlmostEqual(got["power_w"], 0.3 / e)
        self.assertEqual(got["module_power_w"], 0.3)
        self.assertAlmostEqual(got["stage_power_w"]["vio"], 0.2 / e)
        self.assertIsNone(got["stage_power_w"]["x"])
        none = {"power_w": None, "reason": "r"}
        self.assertIs(cp.stages(none, self.c), none)

    def test_an_unknown_carrier_is_refused(self):
        with self.assertRaises(ValueError):
            cp.carrier("nope", self.data)

    def test_the_page_is_up_to_date(self):
        self.assertEqual(cp.PAGE.read_text(), cp.page(self.data),
                         f"{cp.PAGE.relative_to(cp.ROOT)} is stale: run python3 models/carrier_power.py --page")


class Scope(unittest.TestCase):
    """Every measured board and compute option is at board scope."""

    def test_each_carrier_named_exists(self):
        names = set(cp.load()["carriers"])
        for kind in ("boards", "compute"):
            for name, b in ms.load(kind).items():
                if "carrier" in b:
                    with self.subTest(name):
                        self.assertIn(b["carrier"], names)

    def test_a_board_read_at_its_module_names_its_carrier(self):
        for kind in ("boards", "compute"):
            for name, b in ms.load(kind).items():
                if b.get("hardware_id") == "nvidia_jetson_orin_nano_8gb":
                    with self.subTest(name):
                        self.assertEqual(b.get("carrier"), DEVKIT)

    def test_the_pages_example_idle_is_the_jetson_options(self):
        self.assertEqual(cp.EXAMPLE_IDLE_W, ms.load("compute")["jetson-orin-nano-isr"]["module_baseline_w"]["idle"])

    def test_the_isr_options_baseline_is_its_module_readings_at_board_scope(self):
        for name, c in ms.load("compute").items():
            if "module_baseline_w" in c:
                with self.subTest(name):
                    want = cp.baseline(c["module_baseline_w"], cp.carrier(c["carrier"]))
                    self.assertEqual(set(c["baseline_w"]), set(want))
                    for k, w in want.items():
                        self.assertAlmostEqual(c["baseline_w"][k], w, delta=1e-4)


if __name__ == "__main__":
    unittest.main()
