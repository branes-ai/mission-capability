"""Board mass estimates: PCBs, SoC, memory, other components and heat sink.

Run from the repo root:  python3 -m unittest discover -s models
"""

import unittest

import board_mass as bm
import mission as ms

RHO = {"fr4": 1.85, "copper": 8.96, "aluminium": 2.70, "package": 2.0}


class Parts(unittest.TestCase):

    def test_a_pcb_is_its_laminate_plus_its_copper(self):
        p = {"mm": [100.0, 50.0], "thickness_mm": 1.6, "layers": 4, "copper_um": 35, "coverage": 0.5}
        # 50 cm2 x (0.16 cm x 1.85 + 4 x 0.0035 cm x 0.5 x 8.96)
        self.assertAlmostEqual(bm.pcb_g(p, RHO), 50 * (0.16 * 1.85 + 4 * 0.0035 * 0.5 * 8.96))

    def test_a_package_is_its_envelope_at_package_density(self):
        self.assertAlmostEqual(bm.package_g([25.0, 25.0], 2.0, RHO), 1.25 * 2.0)

    def test_a_heat_sink_is_its_filled_envelope_plus_its_fan(self):
        h = {"mm": [50.0, 40.0, 10.0], "fill": 0.5, "fan_g": 7.0}
        self.assertAlmostEqual(bm.heatsink_g(h, RHO), 20.0 * 0.5 * 2.70 + 7.0)

    def test_other_components_are_a_fraction_of_soc_and_memory(self):
        data = bm.load()
        for k, e in bm.estimates(data).items():
            with self.subTest(k):
                p = e["parts"]
                self.assertAlmostEqual(p["other"], data["other_fraction"] * (p["soc"] + p["memory"]))
                self.assertAlmostEqual(e["total"], sum(p.values()))
                self.assertAlmostEqual(e["total"], e["core"] + e["carrier"])


class Boards(unittest.TestCase):

    def test_every_card_board_has_one_estimate(self):
        named = [b for hw in bm.load()["hardware"].values() for b in hw["boards"]]
        self.assertEqual(sorted(named), sorted(ms.load("boards")))

    def test_the_estimate_stays_below_its_weighed_checks(self):
        """The formula leaves out the connectors, so a weighed reference is heavier."""
        data = bm.load()
        est = bm.estimates(data)
        for k, hw in data["hardware"].items():
            for c in hw["checks"]:
                with self.subTest(c["what"]):
                    ours = est[k]["total"] if c["compare"] == "total" else est[k]["module"]
                    self.assertLess(ours, c["g"])

    def test_the_page_is_up_to_date(self):
        self.assertEqual(bm.PAGE.read_text(), bm.page(),
                         "docs/benchmarks/board-mass.md is stale: run python3 models/board_mass.py --page")


if __name__ == "__main__":
    unittest.main()
