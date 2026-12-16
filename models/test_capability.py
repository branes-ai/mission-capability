"""Capability cards: speed, endurance and distance per board on the reference airframes.

Run from the repo root:  python3 -m unittest discover -s models
"""

import json
import tempfile
import unittest
from pathlib import Path

import capability as cy
import mission as ms


def result(pipeline, background, p99, mean_w, drop=0.0, time="2026-11-10T00:00:00Z", rate=None):
    return {"target": "t", "pipeline": pipeline, "load": {"background": background, "stress": 0},
            "rate_hz": cy.PIPELINES[pipeline] if rate is None else rate,
            "time_utc": time, "drop_fraction": drop, "latency_s": {"n": 100, "p99": p99},
            "power": {"run": {"mean_w": mean_w}}}


def full(r, s, i, drop_s=0.0):
    """One result per pipeline with the other two in the background; None leaves one out."""
    out = []
    for name, v in (("racing", r), ("scout", s), ("inspection", i)):
        if v is not None:
            others = [p for p in ("racing", "scout", "inspection") if p != name]
            out.append(result(name, others, *v, drop=drop_s if name == "scout" else 0.0))
    return out


class BoardInputs(unittest.TestCase):

    def write(self, results):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "t").mkdir()
        for i, r in enumerate(results):
            (d / "t" / f"{i}.json").write_text(json.dumps(r))
        return d

    def test_a_board_is_its_three_pipelines_running_at_once(self):
        d = self.write([result("racing", [], 0.001, 1.0)] + full(r=(0.02, 9.0), s=(0.03, 8.0), i=(0.01, 7.0)))
        got = cy.board_inputs("t", d)
        self.assertEqual((got["power_w"], got["latency_s"], got["not_kept"]), (9.0, 0.03, []))

    def test_a_pipeline_that_drops_frames_is_named_and_its_latency_left_out(self):
        d = self.write(full(r=(0.02, 9.0), s=(0.5, 10.0), i=(0.01, 7.0), drop_s=0.4))
        got = cy.board_inputs("t", d)
        self.assertEqual((got["power_w"], got["latency_s"], got["not_kept"]), (10.0, 0.02, ["scout"]))

    def test_the_newest_full_load_result_of_a_pipeline_is_used(self):
        newer = result("racing", ["scout", "inspection"], 0.01, 6.5, time="2026-12-01T00:00:00Z")
        d = self.write(full(r=(0.02, 9.0), s=(0.03, 8.0), i=(0.01, 7.0)) + [newer])
        self.assertEqual(cy.board_inputs("t", d)["power_w"], 8.0)

    def test_a_partial_load_never_replaces_the_full_load(self):
        partial = result("racing", ["scout"], 0.001, 1.0, time="2026-12-01T00:00:00Z")
        d = self.write(full(r=(0.02, 9.0), s=(0.03, 8.0), i=(0.01, 7.0)) + [partial])
        got = cy.board_inputs("t", d)
        self.assertEqual((got["power_w"], got["latency_s"]), (9.0, 0.03))

    def test_a_run_at_another_rate_never_replaces_the_mission_rate(self):
        slow = result("scout", ["racing", "inspection"], 0.001, 1.0, time="2026-12-01T00:00:00Z", rate=1.0)
        d = self.write(full(r=(0.02, 9.0), s=(0.03, 8.0), i=(0.01, 7.0)) + [slow])
        got = cy.board_inputs("t", d)
        self.assertEqual((got["power_w"], got["latency_s"]), (9.0, 0.03))

    def test_a_run_that_processed_no_frame_is_never_used(self):
        empty = result("scout", ["racing", "inspection"], None, 1.0, drop=None, time="2026-12-01T00:00:00Z")
        empty["latency_s"] = {"n": 0}
        d = self.write(full(r=(0.02, 9.0), s=(0.03, 8.0), i=(0.01, 7.0)) + [empty])
        got = cy.board_inputs("t", d)
        self.assertEqual((got["power_w"], got["latency_s"], got["not_kept"]), (9.0, 0.03, []))

    def test_the_mission_rates_are_the_bench_pipelines(self):
        for name, rate in cy.PIPELINES.items():
            src = (cy.ROOT / "bench" / "pipelines" / f"{name}.py").read_text()
            self.assertRegex(src, rf"(?m)^RATE_HZ = {rate}$")

    def test_a_point_band_is_a_weighed_board(self):
        board = {"power_w": 10.0, "latency_s": 0.03, "mass_range_kg": [0.1, 0.1]}
        ref = cy.reference()
        c = cy.card(board, ref["airframes"][0]["data"], ref["profile"])
        self.assertEqual(c["low_mass"]["endurance"], c["high_mass"]["endurance"])

    def test_a_board_missing_a_pipeline_under_full_load_is_refused(self):
        d = self.write([result("racing", [], 0.01, 5.0), result("scout", ["racing"], 0.02, 6.0)]
                       + full(r=(0.02, 9.0), s=None, i=(0.01, 7.0)))
        with self.assertRaisesRegex(ValueError, "for scout$"):
            cy.board_inputs("t", d)

    def test_the_measured_boards_come_from_their_phase_2_results(self):
        bs = cy.boards()
        self.assertEqual(bs["ventuno-q-npu"]["not_kept"], ["scout"])   # CPU stereo, 12 Hz of 30
        for b in bs.values():
            self.assertTrue(b["sources"])
            lo, hi = b["mass_range_kg"]
            self.assertLessEqual(lo, hi)     # equal once the board is weighed


class Cards(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.ref, cls.boards, cls.cards = cy.cards()

    def test_every_board_is_scored_on_the_four_reference_airframes(self):
        self.assertEqual([a["class"] for a in self.ref["airframes"]], ["nano", "5-inch", "isr", "heavy"])
        self.assertEqual(len(self.cards), 4 * len(self.boards))

    def test_no_compute_costs_nothing(self):
        af = self.ref["airframes"][0]["data"]
        base = cy.metrics(af, 0.0, 0.0, 0.03, self.ref["profile"])
        for k in cy.METRICS:
            self.assertEqual(cy.share(base[k], base[k]), 0.0)

    def test_more_power_or_more_mass_costs_more(self):
        p = self.ref["profile"]
        for a in self.ref["airframes"]:
            af = a["data"]
            with self.subTest(a["class"]):
                m0, mp, mm = (cy.metrics(af, w, m, 0.03, p) for w, m in ((5, 0.1), (15, 0.1), (5, 0.3)))
                for k in ("endurance", "distance"):
                    self.assertLess(mp[k], m0[k])
                    self.assertLess(mm[k], m0[k])
                self.assertLessEqual(mm["speed"], m0["speed"])
                self.assertEqual(mp["speed"], m0["speed"])     # power doesn't limit a speed profile

    def test_the_band_runs_from_the_high_mass_to_the_low_mass(self):
        for key, c in self.cards.items():
            with self.subTest(key):
                for k in cy.METRICS:
                    self.assertLessEqual(c["high_mass"][k], c["low_mass"][k])
                    self.assertLessEqual(c["low_mass"][k], c["no_compute"][k])
                    self.assertGreaterEqual(c["low_mass"]["share"][k], 0.0)

    def test_compute_costs_a_small_airframe_more_than_a_large_one(self):
        for b in self.boards:
            shares = [self.cards[(b, a["class"])]["high_mass"]["share"]["endurance"] for a in self.ref["airframes"]]
            self.assertEqual(shares, sorted(shares, reverse=True))

    def test_the_cards_use_the_mission_model_unchanged(self):
        b, a = next(iter(self.boards.values())), self.ref["airframes"][2]
        cap = ms.capability(a["data"], {"p_compute": b["power_w"], "m_compute": b["mass_range_kg"][0],
                                        "latency_s": b["latency_s"]}, self.ref["profile"])
        self.assertEqual(cap["v_mission"], self.cards[(next(iter(self.boards)), "isr")]["low_mass"]["speed"])

    def test_mass_decides_the_ranking_on_the_nano_airframe(self):
        self.assertTrue(cy.mass_decides(self.boards, self.cards, "nano"))

    def test_the_page_is_up_to_date(self):
        self.assertEqual(cy.PAGE.read_text(), cy.page(self.ref, self.boards, self.cards),
                         "docs/benchmarks/capability.md is stale: run python3 models/capability.py --page")


if __name__ == "__main__":
    unittest.main()
