"""Pipeline records: the measured ISR stages from embodied-ai-workloads in the mission model.

Run from the repo root:  python3 -m unittest discover -s models
"""

import copy
import unittest

import mission as ms
import pipeline_records as pr
import power_curve as pc

JETSON, VENTUNO, EVK = "nvidia_jetson_orin_nano_8gb", "arduino_ventuno_q", "qualcomm_iq8275_evk"


def record(hw="hw", placement="cpu", by="energy", power=0.5, keeps=True, clocks=None):
    r = {"id": f"p/{hw}/composed/{placement}/{by}", "pipeline_id": "p", "hardware_id": hw,
         "placement": placement, "picked_by": by, "power_w": power, "keeps_rates": keeps,
         "stages": [{"key": "imu"}], "not_measured": ["detect"]}
    if clocks is not None:
        r["clocks"] = clocks
    return r


class Records(unittest.TestCase):
    """The copy of embodied-ai-workloads' ISR records."""

    def setUp(self):
        self.records = pr.load("isr_quadrotor")

    def test_the_copy_names_its_source_commit(self):
        src = pr.source("isr_quadrotor")
        self.assertEqual(src["path"], "results/pipelines/isr_quadrotor.json")
        self.assertRegex(src["commit"], r"^[0-9a-f]{40}$")

    def test_every_record_is_of_the_isr_pipeline_and_measures_imu_vio_tracking_and_control(self):
        for r in self.records:
            self.assertEqual(r["pipeline_id"], "isr_quadrotor")
            self.assertEqual([s["key"] for s in r["stages"]], ["imu", "vio", "track", "control"])
            self.assertEqual(r["not_measured"], ["detect", "map"])

    def test_a_board_runs_its_stages_on_the_least_power_placement_that_keeps_the_rates(self):
        for hw in (JETSON, VENTUNO):
            with self.subTest(hw):
                got = pr.stage_power(self.records, hw)
                kept = [r for r in self.records if r["hardware_id"] == hw and r.get("clocks") != "fixed"
                        and r["picked_by"] == "energy" and r["keeps_rates"]]
                self.assertEqual(got["power_w"], min(r["power_w"] for r in kept))
                self.assertEqual(got["placement"], "cpu")   # no device placement keeps 200 Hz
                self.assertEqual(got["stages"], ["imu", "vio", "track", "control"])
                self.assertIsNone(got["reason"])

    def test_a_board_without_a_power_reading_has_no_stage_power(self):
        got = pr.stage_power(self.records, EVK)
        self.assertIsNone(got["power_w"])
        self.assertEqual(got["reason"], "no power reading of the measured stages on this board")

    def test_a_board_without_records_is_named(self):
        self.assertEqual(pr.stage_power(self.records, "x")["reason"], "no pipeline record for x")

    def test_placements_that_miss_a_rate_never_fly(self):
        recs = [record(placement="device", power=0.1, keeps=False), record(power=0.7),
                record(placement="best_per_stage", power=0.4),
                record(by="latency", power=0.01)]          # latency picks are never used for power
        got = pr.stage_power(recs, "hw")
        self.assertEqual((got["power_w"], got["placement"]), (0.4, "best_per_stage"))
        none = pr.stage_power([record(keeps=False)], "hw")
        self.assertEqual(none["reason"], "no placement keeps the measured stages' rates")

    def test_a_board_uses_only_the_records_of_its_clock_setting(self):
        recs = [record(power=0.5, clocks="dvfs"), record(power=0.3, clocks="fixed"),
                record(power=0.4)]                         # no setting: the default scaling's
        self.assertEqual(pr.stage_power(recs, "hw", "fixed")["power_w"], 0.3)
        self.assertEqual(pr.stage_power(recs, "hw", "dvfs")["power_w"], 0.4)
        self.assertEqual(pr.stage_power(recs, "hw")["power_w"], 0.4)

    def test_a_board_at_fixed_clocks_without_fixed_records_is_named(self):
        got = pr.stage_power([record(clocks="dvfs")], "hw", "fixed")
        self.assertIsNone(got["power_w"])
        self.assertEqual(got["reason"], "no pipeline record for hw at fixed clocks")

    def test_an_unknown_clock_setting_is_refused(self):
        with self.assertRaises(ValueError):
            pr.stage_power([record()], "hw", "max")

    def test_a_record_of_another_pipeline_is_refused(self):
        bad = record()
        bad["pipeline_id"] = "scout"
        with self.assertRaises(ValueError):
            import json
            import tempfile
            from pathlib import Path
            d = Path(tempfile.mkdtemp())
            (d / "p.json").write_text(json.dumps([bad]))
            pr.load("p", d)


class IsrMission(unittest.TestCase):
    """The ISR mission adds the measured stages to each board's baseline."""

    def setUp(self):
        self.missions, self.computes = ms.load("missions"), ms.load("compute")
        self.airframes = ms.load("airframes")
        self.isr = dict(self.missions["isr"], name="isr")
        self.af = self.airframes["isr-2kg"]

    def test_the_airframe_hovers_at_about_300_w(self):
        curve = pc.PowerCurve(self.af["m"], self.af["r"], self.af["n_rotors"], self.af["area_cm2"])
        self.assertAlmostEqual(float(pc.electrical_power(curve, 0.0)) / 300.0, 1.0, delta=0.02)

    def test_each_board_baseline_is_its_itemized_parts(self):
        for name, c in self.computes.items():
            if "baseline_w" in c:
                with self.subTest(name):
                    self.assertAlmostEqual(sum(c["baseline_w"].values()), c["p_compute"], places=9)

    def test_the_compute_power_is_the_baseline_plus_the_measured_stages(self):
        c = self.computes["jetson-orin-nano-isr"]
        cap = ms.capability(self.af, c, self.isr)
        stages = ms.measured_stages(c, self.isr)
        module = pr.stage_power(pr.load("isr_quadrotor"), JETSON, "dvfs")
        self.assertAlmostEqual(stages["module_power_w"], module["power_w"], places=12)
        self.assertAlmostEqual(cap["p_compute_w"], c["p_compute"] + stages["power_w"], places=9)
        self.assertEqual(cap["measured_stages"]["record"], stages["record"])
        base = ms.capability(self.af, c, self.isr, with_stages=False)
        self.assertAlmostEqual(base["p_compute_w"], c["p_compute"], places=9)

    def test_the_stages_cost_the_endurance_their_power_takes(self):
        c = self.computes["ventuno-q-isr"]
        cost = ms.stage_cost(self.af, c, self.isr)
        with_ = ms.mission_value(ms.capability(self.af, c, self.isr), self.isr)
        without = ms.mission_value(ms.capability(self.af, c, self.isr, with_stages=False), self.isr)
        self.assertGreater(cost, 0)
        self.assertAlmostEqual(cost, without - with_, places=9)

    def test_a_board_whose_stages_have_no_power_is_not_scored(self):
        cap = ms.capability(self.af, self.computes["iq8275-evk-isr"], self.isr)
        self.assertFalse(cap["feasible"])
        self.assertEqual(cap["binding"], "no power reading of the measured stages on this board")
        self.assertIsNone(ms.stage_cost(self.af, self.computes["iq8275-evk-isr"], self.isr))

    def test_an_option_without_a_hardware_id_cannot_fly_a_record(self):
        cap = ms.capability(self.af, self.computes["orin-nx-15w"], self.isr)
        self.assertFalse(cap["feasible"])
        self.assertEqual(cap["binding"], "the compute option names no hardware_id")

    def test_a_mission_without_a_record_is_unchanged(self):
        scout = self.missions["scout"]
        c = copy.deepcopy(self.computes["orin-nx-15w"])
        cap = ms.capability(self.airframes[scout["airframe"]], c, scout)
        self.assertNotIn("measured_stages", cap)
        self.assertEqual(cap["p_compute_w"], c["p_compute"])

    def test_the_estimator_pairs_isr_only_with_measured_boards_and_them_only_with_isr(self):
        for mname, m in self.missions.items():
            m = dict(m, name=mname)
            for cname, c in self.computes.items():
                with self.subTest(mission=mname, compute=cname):
                    isr_option = c.get("missions") == ["isr"]
                    if mname == "isr":
                        self.assertEqual(ms.applicable(m, c), "hardware_id" in c)
                    else:
                        self.assertEqual(ms.applicable(m, c), not isr_option)


if __name__ == "__main__":
    unittest.main()
