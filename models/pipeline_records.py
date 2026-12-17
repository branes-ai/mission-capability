"""Measured pipeline stages from embodied-ai-workloads' pipeline records.

embodied-ai-workloads composes a drone autonomy pipeline from its workloads'
results, stage by stage at the loop rates, and publishes every composed
placement per machine as an embodied-ai-schemas PipelineResult record
(results/pipelines/<id>.json there). A copy is kept in models/data/pipelines/,
with the commit it was taken from in <id>.source.json.

A mission that names a record (its 'pipeline_record') adds the measured stages'
power to the compute option's baseline: the option's p_compute covers the idle
board and the stages the record does not measure (image capture, the front end,
detection). The stages' power is above idle, so the two add.

For each board, the stages run on the placement of least power among those
that keep every stage's rate (each p99 within its deadline, no executor busy
more than 1000 ms a second): the records picked by energy, with keeps_rates
true. A board runs at one clock setting (embodied-ai-workloads' clocks: "fixed"
under jetson_clocks, "dvfs" under the default scaling), and only the records of
that setting are its own; a record that names no setting counts as the default
scaling's, as embodied-ai-workloads counts it. The records' derived fields (power_w, keeps_rates) are computed by
embodied-ai-schemas, so this module reads them rather than recomputing.
"""

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "pipelines"


def load(pipeline_id, data_dir=DATA):
    """The records of one pipeline, a list of PipelineResult dicts."""
    with open(Path(data_dir) / f"{pipeline_id}.json") as f:
        records = json.load(f)
    for r in records:
        if r.get("pipeline_id") != pipeline_id:
            raise ValueError(f"{r.get('id')}: pipeline {r.get('pipeline_id')!r}, not {pipeline_id!r}")
    return records


def source(pipeline_id, data_dir=DATA):
    """Where the copy came from: {'repository', 'path', 'commit'}."""
    with open(Path(data_dir) / f"{pipeline_id}.source.json") as f:
        return json.load(f)


def same_clocks(record, clocks):
    """Whether a record ran at the clock setting: "fixed" matches only fixed-clock records;
    "dvfs" or None matches the rest, including records that name no setting."""
    fixed = record.get("clocks") == "fixed"
    return fixed if clocks == "fixed" else not fixed


def stage_power(records, hardware_id, clocks=None):
    """The measured stages on one board at its clock setting ("fixed", "dvfs" or None for the
    default scaling): their least power at the mission rates.

    Returns a dict:
      power_w    the stages' power above idle [W], or None
      placement  cpu, device or best_per_stage, or None
      record     the record's id, or None
      stages     the stage keys measured, and not_measured the rest
      stage_power_w  each measured stage's power above idle [W], by key
      workloads  each measured stage's workload, by key
      reason     why power_w is None, else None
    """
    if clocks not in (None, "fixed", "dvfs"):
        raise ValueError(f"clocks {clocks!r}: not fixed or dvfs")
    mine = [r for r in records if r["hardware_id"] == hardware_id and same_clocks(r, clocks)]
    out = {"power_w": None, "placement": None, "record": None, "stages": [], "not_measured": [],
           "stage_power_w": {}, "workloads": {}, "reason": None}
    if not mine:
        out["reason"] = f"no pipeline record for {hardware_id}" + (" at fixed clocks" if clocks == "fixed" else "")
        return out
    by_energy = [r for r in mine if r["picked_by"] == "energy"]
    kept = [r for r in by_energy if r["keeps_rates"]]
    if not by_energy:
        out["reason"] = "no power reading of the measured stages on this board"
    elif not kept:
        out["reason"] = "no placement keeps the measured stages' rates"
    if out["reason"]:
        return out
    best = min(kept, key=lambda r: r["power_w"])
    out.update(power_w=best["power_w"], placement=best["placement"], record=best["id"],
               stages=[s["key"] for s in best["stages"]], not_measured=list(best["not_measured"]),
               stage_power_w={s["key"]: s.get("power_w") for s in best["stages"]},
               workloads={s["key"]: s.get("workload") for s in best["stages"]})
    return out
