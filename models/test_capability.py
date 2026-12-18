"""Capability cards: speed, endurance and distance per board on the reference airframes.

Run from the repo root:  python3 -m unittest discover -s models
"""

import json
import tempfile
import unittest
from pathlib import Path

import capability as cy
import mission as ms


def result(pipeline, background, p99, mean_w, drop=0.0, time="2026-11-10T00:00:00Z", rate=None, idle_w=5.0):
    return {"target": "t", "pipeline": pipeline, "load": {"background": background, "stress": 0},
            "rate_hz": cy.PIPELINES[pipeline] if rate is None else rate,
            "time_utc": time, "drop_fraction": drop, "latency_s": {"n": 100, "p99": p99},
            "power": {"idle": {"mean_w": idle_w}, "run": {"mean_w": mean_w}}}


def full(r, s, i, drop=None):
    """One result per pipeline with the other two in the background; None leaves one out.
    drop maps a pipeline to its drop fraction."""
    out = []
    for name, v in (("racing", r), ("scout", s), ("inspection", i)):
        if v is not None:
            others = [p for p in ("racing", "scout", "inspection") if p != name]
            out.append(result(name, others, *v, drop=(drop or {}).get(name, 0.0)))
    return out


def inputs(got):
    return (got["baseline_w"]["idle"], got["baseline_w"]["stand_ins"], got["latency_s"])


def record(hw, placement, picked_by, keeps, stages, power_w=None, clocks=None):
    """A PipelineResult with the fields pipeline_records.stage_power reads."""
    st = [{"key": k, "workload": wl, "power_w": w} for k, wl, w in stages]
    return {"id": f"p/{hw}/composed/{placement}/{picked_by}", "pipeline_id": "p", "hardware_id": hw,
            "placement": placement, "picked_by": picked_by, "keeps_rates": keeps,
            "power_w": sum(w for _, _, w in stages) if power_w is None else power_w,
            "stages": st, "not_measured": ["detect", "map", "control"], "clocks": clocks}


class BoardInputs(unittest.TestCase):

    def write(self, results):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "t").mkdir()
        for i, r in enumerate(results):
            (d / "t" / f"{i}.json").write_text(json.dumps(r))
        return d

    def test_the_front_end_is_the_racing_run_and_the_latency_the_inspection_run(self):
        d = self.write([result("racing", [], 0.001, 1.0)] + full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0)))
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 4.0, 0.03))

    def test_scouting_may_drop_frames_but_racing_and_inspection_must_not(self):
        d = self.write(full(r=(0.02, 9.0), s=(0.5, 10.0), i=(0.03, 7.0), drop={"scout": 0.4}))
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 4.0, 0.03))
        for name in ("racing", "inspection"):
            with self.subTest(name):
                d = self.write(full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0), drop={name: 0.4}))
                with self.assertRaisesRegex(ValueError, f"the {name} stand-in doesn't keep its rate"):
                    cy.board_inputs("t", d)

    def test_the_newest_full_load_result_of_a_pipeline_is_used(self):
        newer = result("racing", ["scout", "inspection"], 0.01, 6.5, time="2026-12-01T00:00:00Z")
        d = self.write(full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0)) + [newer])
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 1.5, 0.03))

    def test_a_partial_load_never_replaces_the_full_load(self):
        partial = result("racing", ["scout"], 0.001, 1.0, time="2026-12-01T00:00:00Z")
        d = self.write(full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0)) + [partial])
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 4.0, 0.03))

    def test_a_run_at_another_rate_never_replaces_the_mission_rate(self):
        slow = result("inspection", ["racing", "scout"], 0.001, 1.0, time="2026-12-01T00:00:00Z", rate=1.0)
        d = self.write(full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0)) + [slow])
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 4.0, 0.03))

    def test_a_run_that_processed_no_frame_is_never_used(self):
        empty = result("inspection", ["racing", "scout"], None, 1.0, drop=None, time="2026-12-01T00:00:00Z")
        empty["latency_s"] = {"n": 0}
        d = self.write(full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0)) + [empty])
        self.assertEqual(inputs(cy.board_inputs("t", d)), (5.0, 4.0, 0.03))

    def test_a_front_end_run_without_an_idle_reading_is_refused(self):
        rs = full(r=(0.02, 9.0), s=(0.05, 8.0), i=(0.03, 7.0))
        del rs[0]["power"]["idle"]
        with self.assertRaisesRegex(ValueError, "no idle and run power"):
            cy.board_inputs("t", self.write(rs))

    def test_the_mission_rates_are_the_bench_pipelines(self):
        for name, rate in cy.PIPELINES.items():
            src = (cy.ROOT / "bench" / "pipelines" / f"{name}.py").read_text()
            self.assertRegex(src, rf"(?m)^RATE_HZ = {rate}$")

    def test_a_point_band_is_a_board_with_a_datasheet_mass(self):
        board = {"power_w": 10.0, "latency_s": 0.03, "mass_range_kg": [0.1, 0.1]}
        ref = cy.reference()
        c = cy.card(board, ref["airframes"][0]["data"], ref["profile"])
        self.assertEqual(c["low_mass"]["endurance"], c["high_mass"]["endurance"])
        self.assertEqual(c["nominal"]["endurance"], c["low_mass"]["endurance"])

    def test_a_board_with_a_datasheet_mass_computes_at_it(self):
        self.assertEqual(cy.nominal_mass({"mass_range_kg": [0.18, 0.18], "mass_nominal_kg": None}), 0.18)
        self.assertEqual(cy.nominal_mass({"mass_range_kg": [0.04, 0.2], "mass_nominal_kg": 0.12}), 0.12)

    def test_a_board_with_neither_a_datasheet_mass_nor_an_estimate_is_refused(self):
        board = {"label": "b", "power_w": 10.0, "latency_s": 0.03, "mass_range_kg": [0.04, 0.2]}
        ref = cy.reference()
        with self.assertRaisesRegex(ValueError, "neither a datasheet mass nor an estimate"):
            cy.card(board, ref["airframes"][0]["data"], ref["profile"])

    def test_a_board_missing_a_pipeline_under_full_load_is_refused(self):
        d = self.write([result("racing", [], 0.01, 5.0), result("scout", ["racing"], 0.02, 6.0)]
                       + full(r=(0.02, 9.0), s=None, i=(0.03, 7.0)))
        with self.assertRaisesRegex(ValueError, "for scout$"):
            cy.board_inputs("t", d)


class Stages(unittest.TestCase):

    BOARD = {"label": "B", "hardware_id": "hw"}

    def test_the_stages_are_the_least_power_placement_that_keeps_the_rates(self):
        rs = [record("hw", "cpu", "energy", True, [("imu", "eskf", 0.1), ("vio", "msckf", 0.2)]),
              record("hw", "device", "energy", False, [("imu", "eskf", 0.01), ("vio", "msckf", 0.02)]),
              record("hw", "cpu", "latency", True, [("imu", "eskf", 0.05), ("vio", "msckf", 0.05)]),
              record("other", "cpu", "energy", True, [("imu", "eskf", 0.001), ("vio", "msckf", 0.001)])]
        got = cy.stages(self.BOARD, rs)
        self.assertEqual((got["placement"], got["stage_power_w"], got["workloads"]),
                         ("cpu", {"imu": 0.1, "vio": 0.2}, {"imu": "eskf", "vio": "msckf"}))
        self.assertAlmostEqual(got["power_w"], 0.3)

    def test_a_board_whose_stages_have_no_power_is_refused(self):
        for rs, why in (([], "no pipeline record for hw"),
                        ([record("hw", "cpu", "latency", True, [("imu", "eskf", 0.1)])], "no power reading"),
                        ([record("hw", "cpu", "energy", False, [("imu", "eskf", 0.1)])], "keeps the measured")):
            with self.subTest(why):
                with self.assertRaisesRegex(ValueError, why):
                    cy.stages(self.BOARD, rs)

    def test_a_board_runs_the_stages_measured_at_its_clock_setting(self):
        rs = [record("hw", "cpu", "energy", True, [("imu", "eskf", 0.2)], clocks="dvfs"),
              record("hw", "cpu", "energy", True, [("imu", "eskf", 0.1)], clocks="fixed")]
        self.assertAlmostEqual(cy.stages(dict(self.BOARD, clocks="fixed"), rs)["power_w"], 0.1)
        self.assertAlmostEqual(cy.stages(dict(self.BOARD, clocks="dvfs"), rs)["power_w"], 0.2)
        with self.assertRaisesRegex(ValueError, "at fixed clocks"):
            cy.stages(dict(self.BOARD, clocks="fixed"), rs[:1])

    def test_each_jetson_board_takes_the_record_of_its_clock_setting(self):
        bs = cy.boards()
        self.assertEqual(bs["orin-nano-gpu"]["stages"]["record"],
                         "isr_quadrotor/nvidia_jetson_orin_nano_8gb/composed/cpu/energy")
        self.assertEqual(bs["orin-nano-gpu-maxclk"]["stages"]["record"],
                         "isr_quadrotor/nvidia_jetson_orin_nano_8gb/fixed-clocks/composed/cpu/energy")

    def test_a_board_with_a_datasheet_mass_shows_no_estimate(self):
        self.assertIsNone(cy.estimated_mass({"mass_range_kg": [0.18, 0.18]}, "ventuno-q-npu"))
        self.assertAlmostEqual(cy.estimated_mass({"mass_range_kg": [0.04, 0.2]}, "ventuno-q-npu"),
                               cy.bm.nominal_kg("ventuno-q-npu"))

    def test_a_board_is_its_baseline_plus_its_measured_stages(self):
        rs = [record(b["hardware_id"], "cpu", "energy", True, [("imu", "eskf", 0.25), ("vio", "msckf", 0.5)],
                     clocks=b.get("clocks")) for b in ms.load("boards").values()]
        for name, b in cy.boards(records=rs).items():
            with self.subTest(name):
                stages = 0.75 / cy.cp.carrier(b["carrier"])["efficiency"]["nominal"] if b.get("carrier") else 0.75
                self.assertAlmostEqual(b["stages"]["power_w"], stages)
                self.assertAlmostEqual(b["power_w"], sum(b["baseline_w"].values()) + stages)

    def test_a_board_read_at_its_module_is_put_at_board_scope(self):
        bs = cy.boards()
        for name in ("orin-nano-gpu", "orin-nano-gpu-maxclk"):
            with self.subTest(name):
                b, c = bs[name], cy.cp.carrier(bs[name]["carrier"])
                self.assertEqual(b["baseline_w"], cy.cp.baseline(b["module_baseline_w"], c))
                self.assertAlmostEqual(b["stages"]["power_w"], b["stages"]["module_power_w"] / c["efficiency"]["nominal"])
        self.assertNotIn("module_baseline_w", bs["ventuno-q-npu"])     # its sensor reads the board input

    def test_the_carrier_range_brackets_the_nominal_power(self):
        bs = cy.boards()
        for name, b in bs.items():
            with self.subTest(name):
                got = cy.power_range(b)
                if b.get("carrier"):
                    self.assertLess(got[0], b["power_w"])
                    self.assertLess(b["power_w"], got[1])
                else:
                    self.assertIsNone(got)

    def test_the_measured_boards_come_from_their_phase_2_results_and_the_record(self):
        bs = cy.boards()
        for name, b in bs.items():
            with self.subTest(name):
                self.assertEqual(len(b["sources"]), 2)
                self.assertEqual(b["stages"]["stages"], ["imu", "vio", "track", "control"])
                self.assertEqual(b["stages"]["placement"], "cpu")    # the accelerator misses the rates
                self.assertGreater(b["stages"]["power_w"], 0.0)
                lo, hi = b["mass_range_kg"]
                self.assertLessEqual(lo, hi)     # equal once the board is weighed
                if b["mass_nominal_kg"] is not None:
                    self.assertTrue(lo <= b["mass_nominal_kg"] <= hi, "the component estimate is outside the range")

    def test_the_jetson_card_and_the_isr_mission_compose_the_same_power(self):
        """Both are idle + the stand-in front end + the record's stages, on the same runs."""
        jetson = cy.boards()["orin-nano-gpu"]
        option = ms.load("compute")["jetson-orin-nano-isr"]
        self.assertAlmostEqual(sum(jetson["baseline_w"].values()), sum(option["baseline_w"].values()), places=2)
        self.assertAlmostEqual(jetson["latency_s"], option["latency_s"], places=3)
        mission = ms.load("missions")["isr"]
        total = option["p_compute"] + ms.measured_stages(option, mission)["power_w"]
        self.assertAlmostEqual(jetson["power_w"], total, places=2)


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

    def test_the_cards_compute_at_the_estimated_mass(self):
        for (b, cl), c in self.cards.items():
            board = self.boards[b]
            lo, hi = board["mass_range_kg"]
            with self.subTest((b, cl)):
                if lo == hi:        # a datasheet mass: the card computes at it, with no estimate
                    self.assertIsNone(board["mass_nominal_kg"])
                    self.assertEqual(c["nominal"]["mass_kg"], lo)
                else:
                    self.assertIsNotNone(board["mass_nominal_kg"])
                    self.assertEqual(c["nominal"]["mass_kg"], board["mass_nominal_kg"])
                for k in cy.METRICS:
                    self.assertLessEqual(c["high_mass"][k], c["nominal"][k])
                    self.assertLessEqual(c["nominal"][k], c["low_mass"][k])

    def test_the_page_leads_with_the_estimated_mass(self):
        text = cy.page(self.ref, self.boards, self.cards)
        for b, board in self.boards.items():
            c = self.cards[(b, "isr")]
            lo, hi = board["mass_range_kg"]
            with self.subTest(b):
                if lo == hi:
                    self.assertIn(f"**Mass:** {1e3 * lo:.0f} g, from the datasheets.", text)
                else:
                    self.assertIn(f"**{cy._nominal(c, 'endurance')}**, {cy._range(c, 'endurance')}", text)
                    self.assertIn(f"**Mass:** {1e3 * board['mass_nominal_kg']:.0f} g estimated", text)

    def test_compute_costs_a_small_airframe_more_than_a_large_one(self):
        for b in self.boards:
            for end in ("nominal", "high_mass"):
                shares = [self.cards[(b, a["class"])][end]["share"]["endurance"] for a in self.ref["airframes"]]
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
