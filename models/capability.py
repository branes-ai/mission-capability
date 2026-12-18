"""Capability cards: how fast, how long and how far a drone flies with each board.

Three metrics, in the units of the mission, for each board on each reference
airframe (data/reference.json):

- speed:     the highest safe speed of the reference profile, the smallest of
             v_stop, v_turn, v_agility and v_max (mission.capability with a
             'speed' objective), with the binding limit named [m/s]
- endurance: the flight time at the endurance-optimal speed v_e [s]
- distance:  the range at the range-optimal speed v_r [m]

Each metric also comes as the share compute costs: the loss against the same
airframe with no compute (power 0, mass 0, latency unchanged), which compares
from a 250 g airframe to a 6 kg one. The latency is left unchanged, so the
speed share is the cost of the board's mass, and the latency budget is
reported apart.

A board runs the ISR pipeline, composed as the ISR mission composes it
(models/data/compute.json's *-isr options):

- the stages embodied-ai-workloads measures (IMU propagation, VIO,
  multi-target tracking and control) come from its pipeline record
  (data/pipelines/<record>.json, pipeline_records.py): their power above idle,
  on the board's placement of least power that keeps every stage's rate;
- the stages it doesn't measure yet (capture, the front end, detection and
  mapping) come from the board's Phase 2 stand-in pipelines: the racing run
  with the scouting and inspection pipelines in the background, as its idle
  plus its power above idle. The stand-ins run their own estimator, VIO and
  controller too, so they overlap the measured stages slightly;
- the latency is the inspection stand-in's p99 in the same full-load run.

As embodied-ai-workloads measures more stages, the record's share grows and
the stand-in's shrinks. No board has a datasheet mass yet, so a card computes
each metric at the board's nominal mass, its component estimate (board_mass.py),
and shows the band over its plausible mass range around it: the value at the
high mass and at the low mass. The boards are built into their computers and
won't be weighed, so their masses are to come from datasheets. A board with a
datasheet mass has a range that is a point, and that point is its nominal mass.

    python3 models/capability.py           # print the cards
    python3 models/capability.py --page    # rewrite docs/benchmarks/capability.md
"""

import argparse
import json
from pathlib import Path

import board_mass as bm
import carrier_power as cp
import mission as ms
import pipeline_records as pr

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results"
PAGE = ROOT / "docs" / "benchmarks" / "capability.md"
# The full concurrent workload of a card, at each pipeline's mission rate [Hz]
# (bench/pipelines/<name>.py RATE_HZ).
PIPELINES = {"racing": 60.0, "scout": 30.0, "inspection": 30.0}
MAX_DROP = 0.01          # as bench/to_compute.py: above it, a pipeline doesn't keep its rate
FRONT_END = "racing"     # its full-load run's power stands in for the stages the record lacks
LATENCY = "inspection"   # the stand-in whose p99 is the card's latency
METRICS = ("speed", "endurance", "distance")


def reference():
    with open(ms.DATA / "reference.json") as f:
        ref = json.load(f)
    airframes = ms.load("airframes")
    ref["profile"] = dict(ref["profile"], objective="speed")
    for a in ref["airframes"]:
        a["data"] = airframes[a["airframe"]]
    return ref


def board_inputs(target, results=RESULTS, pipelines=PIPELINES):
    """The stand-in share of a target's ISR pipeline: the baseline power [W] (idle, and the
    stand-in pipelines above it, from the racing run) and the latency [s] (the
    inspection run's p99), from the newest result per pipeline whose run had all the
    others in the background, at its mission rate. Both runs must keep their rate. A result with only some of
    the others running, or at another rate (a diagnostic run's --rate), is not the full
    workload, and a run that processed no frame measured nothing: neither is ever used."""
    newest, results = {}, Path(results)
    for path in sorted((results / target).glob("*.json")):
        with open(path) as f:
            r = json.load(f)
        if r.get("target") != target or r["pipeline"] not in pipelines:
            continue
        if set(r["load"]["background"]) | {r["pipeline"]} != set(pipelines):
            continue
        if r["rate_hz"] != pipelines[r["pipeline"]]:
            continue
        if not r["latency_s"].get("n"):     # no frame processed: the run measured nothing
            continue
        if r["pipeline"] not in newest or r["time_utc"] > newest[r["pipeline"]]["time_utc"]:
            newest[r["pipeline"]] = dict(r, _path=path.relative_to(results).as_posix())
    missing = [p for p in pipelines if p not in newest]
    if missing:
        raise ValueError(f"{target}: no result with all {len(pipelines)} pipelines running for "
                         f"{', '.join(missing)}")
    for name in (FRONT_END, LATENCY):
        if (newest[name]["drop_fraction"] or 0) > MAX_DROP:
            raise ValueError(f"{target}: the {name} stand-in doesn't keep its rate under full load")
    power = (newest[FRONT_END].get("power") or {})
    if power.get("idle") is None or power.get("run") is None:
        raise ValueError(f"{target}: the {FRONT_END} result under full load has no idle and run power")
    idle = power["idle"]["mean_w"]
    return {
        "baseline_w": {"idle": idle, "stand_ins": power["run"]["mean_w"] - idle},
        "latency_s": newest[LATENCY]["latency_s"]["p99"],
        "sources": sorted(newest[p]["_path"] for p in (FRONT_END, LATENCY)),
    }


def stages(board, records):
    """The measured stages of the pipeline record on the board's hardware (pipeline_records.
    stage_power), at the board's clock setting; a board whose stages have no power is refused."""
    got = pr.stage_power(records, board["hardware_id"], board.get("clocks"))
    if got["power_w"] is None:
        raise ValueError(f"{board['label']}: {got['reason']}")
    return got


def estimated_mass(board, name, mass=None, est=None):
    """The component estimate [kg] (board_mass.py) of a board with no datasheet mass yet, or
    None: with one, mass_range_kg is a point and the datasheet mass replaces the estimate."""
    lo, hi = board["mass_range_kg"]
    return bm.nominal_kg(name, mass, est) if lo < hi else None


def nominal_mass(board):
    """The mass [kg] a card computes at: the datasheet mass of a board whose range is a point,
    else its component estimate. A board with a range and no estimate is refused."""
    lo, hi = board["mass_range_kg"]
    if lo == hi:
        return lo
    nominal = board.get("mass_nominal_kg")
    if nominal is None:
        raise ValueError(f"{board.get('label', 'a board')}: neither a datasheet mass nor an estimate")
    return nominal


def boards(results=RESULTS, record=None, records=None):
    """Each board's ISR pipeline: baseline_w and latency_s from its Phase 2 results, the
    measured stages from the pipeline record, and power_w, their sum, all at board scope:
    a board with a carrier estimate keeps its module readings in module_baseline_w and
    the stages' in their module_power_w."""
    if records is None:
        records = pr.load(record or reference()["pipeline_record"])
    out, mass, scope = {}, bm.load(), cp.load()
    est = bm.estimates(mass)
    for name, b in ms.load("boards").items():
        b = dict(b, **board_inputs(b["target"], results))
        b["mass_nominal_kg"] = estimated_mass(b, name, mass, est)
        b["stages"] = stages(b, records)
        if b.get("carrier"):    # a module reading, put at board scope (carrier_power.py)
            c = cp.carrier(b["carrier"], scope)
            b["module_baseline_w"] = b["baseline_w"]
            b["baseline_w"] = cp.baseline(b["baseline_w"], c)
            b["stages"] = cp.stages(b["stages"], c)
        b["power_w"] = sum(b["baseline_w"].values()) + b["stages"]["power_w"]
        out[name] = b
    return out


def power_range(board, data=None):
    """A board's power [W] at the board input at the low and high ends of its carrier estimate,
    or None for a board whose sensor reads its board input."""
    if not board.get("carrier"):
        return None
    c = cp.carrier(board["carrier"], data)
    return tuple(sum(cp.baseline(board["module_baseline_w"], c, end).values())
                 + cp.above_idle(board["stages"]["module_power_w"], c, end) for end in ("low", "high"))


def metrics(airframe, power_w, mass_kg, latency_s, profile):
    """Speed [m/s] with its binding limit, endurance [s] and distance [m] on one airframe."""
    cap = ms.capability(airframe, {"p_compute": power_w, "m_compute": mass_kg, "latency_s": latency_s},
                        profile)
    return {"speed": cap["v_mission"], "binding": cap["binding"], "endurance": cap["endurance_s"],
            "distance": cap["range_m"], "thrust_to_weight": cap["thrust_to_weight"],
            "latency_budget_s": ms.latency_budget(cap, profile)}


def share(value, base):
    """The share of the no-compute value that compute costs (0 = none, 1 = all of it)."""
    return 1.0 - value / base if base > 0 else 0.0


def card(board, airframe, profile):
    """One board on one airframe: the metrics with no compute, and at the board's nominal,
    high and low mass, each with the share compute costs."""
    base = metrics(airframe, 0.0, 0.0, board["latency_s"], profile)
    out = {"no_compute": base}
    ends = [("nominal", nominal_mass(board))]
    ends += zip(("high_mass", "low_mass"), sorted(board["mass_range_kg"], reverse=True))
    for end, mass in ends:
        m = metrics(airframe, board["power_w"], mass, board["latency_s"], profile)
        m["share"] = {k: share(m[k], base[k]) for k in METRICS}
        m["mass_kg"] = mass
        out[end] = m
    return out


def cards(results=RESULTS):
    ref, bs = reference(), boards(results)
    return ref, bs, {(b, a["class"]): card(bs[b], a["data"], ref["profile"])
                     for b in bs for a in ref["airframes"]}


# --- the page ---------------------------------------------------------------

STAGE = {"imu": "IMU propagation", "vio": "VIO", "track": "tracking", "detect": "detection",
         "map": "mapping", "control": "control"}
PLACEMENT = {"cpu": "CPU", "device": "accelerator", "best_per_stage": "best unit per stage"}
UNIT = {"speed": (1.0, "m/s", "%.1f"), "endurance": (1 / 60, "min", "%.1f"), "distance": (1e-3, "km", "%.1f")}


def _range(c, k):
    scale, _, fmt = UNIT[k]
    lo, hi = sorted((c["high_mass"][k] * scale, c["low_mass"][k] * scale))
    return (fmt % lo) if fmt % lo == fmt % hi else f"{fmt % lo}–{fmt % hi}"


def _pct(x):
    return f"−{round(x)}%" if round(x) else "0%"


def _share(c, k):
    lo, hi = sorted((100 * c["low_mass"]["share"][k], 100 * c["high_mass"]["share"][k]))
    a, b = _pct(lo), _pct(hi)
    return a if a == b else f"{a[:-1]} to {b}"


def _nominal(c, k):
    """The value at the nominal mass, with its share."""
    scale, _, fmt = UNIT[k]
    return f"{fmt % (c['nominal'][k] * scale)} ({_pct(100 * c['nominal']['share'][k])})"


def _cell(c, k):
    """The nominal value and its share, then the band when it is not a point."""
    band = _range(c, k)
    return _nominal(c, k) if "–" not in band else f"**{_nominal(c, k)}**, {band}"


def _binding(c):
    names = [c["nominal"]["binding"]]
    names += sorted({c["high_mass"]["binding"], c["low_mass"]["binding"]} - set(names))
    return " / ".join(f"`{n}`" for n in names)


def mass_decides(bs, cs, cl, k="endurance"):
    """Whether every board's mass band on airframe class cl is wider than the spread of the
    boards' values at a common end of their bands."""
    widths = [abs(cs[(b, cl)]["low_mass"][k] - cs[(b, cl)]["high_mass"][k]) for b in bs]
    spread = max(max(cs[(b, cl)][e][k] for b in bs) - min(cs[(b, cl)][e][k] for b in bs)
                 for e in ("high_mass", "low_mass"))
    return min(widths) > spread


def least_cost(bs, cs, classes, k="endurance"):
    """The board whose nominal share of k is the smallest on every airframe class, or None."""
    leads = {min(bs, key=lambda b: cs[(b, cl)]["nominal"]["share"][k]) for cl in classes}
    return leads.pop() if len(leads) == 1 else None


HEAD = """# Capability cards

How fast, how long and how far a drone flies with each flight computer. A datasheet gives TOPS and watts; these cards give what those cost a drone, in the units of the mission, from the boards' Phase 2 measurements.

This page is generated by `python3 models/capability.py --page`; don't edit it by hand. The model tests fail when it is out of date. The model is `models/capability.py`, and the plan it belongs to is [Phase 3 of the optimal-speed plan](optimal-speed.md#phase-3-capability-cards).

## The metrics

| Metric | What it is | Unit |
|---|---|---|
| **Speed** | The highest safe speed: stop within {d:g} m of sensing range after the board's latency, and hold a {R:g} m turn at {f:g} of the airframe's horizontal acceleration, below its top speed. The limit that sets it is named. | m/s |
| **Endurance** | The flight time at the endurance-optimal speed | min |
| **Distance** | The range at the range-optimal speed | km |

- **The share compute costs** is each metric's loss against the same airframe with no compute: power 0 and mass 0. The latency stays the board's, so the speed share is what the board's mass costs. Latency costs speed only above the latency budget, given on each card.
- **The nominal mass:** no board has a datasheet mass yet, so each metric is computed at the board's [component estimate](board-mass.md) (PCB, SoC, memory, other parts and heat sink), shown in bold with its share. The band after it is the range over the board's plausible mass, from the high mass to the low mass (`models/data/boards.json`). The boards are built into their computers and won't be weighed, so their masses are to come from datasheets: a datasheet mass narrows a board's band to a point and replaces the estimate.
- **Every board runs the ISR pipeline,** composed as the [ISR mission](optimal-speed.md#the-isr-mission-with-measured-estimation-tracking-and-control-stages) composes it:
  - **the measured stages** (IMU propagation, VIO, multi-target tracking and control) come from embodied-ai-workloads' pipeline record `{record}` (at [`{commit}`]({repo}/blob/{sha}/{path})): their power above idle, on the board's placement of least power that keeps every stage's rate;
  - **the stages not measured yet** (capture, the front end, {not_measured}) are stood in for by the board's Phase 2 stand-in pipelines, all three running at once: the racing run's idle and its power above idle. The stand-ins run their own estimator, VIO and controller, so they overlap the measured stages slightly;
  - **the latency** is the inspection stand-in's p99 in the same full-load run. As embodied-ai-workloads measures more stages, the record's share of the power grows and the stand-in's shrinks.
- **The reference airframes** span the drone family. Each board is scored on all four, so boards compare without picking a mission.
"""


def page(ref, bs, cs):
    p = ref["profile"]
    src = pr.source(ref["pipeline_record"])
    nm = sorted({k for b in bs.values() for k in b["stages"]["not_measured"]},
                key=lambda k: list(STAGE).index(k) if k in STAGE else len(STAGE))
    out = [HEAD.format(d=p["sensing_range_m"], R=p["turn_radius_m"], f=p["maneuver_fraction"],
                       record=ref["pipeline_record"], commit=src["commit"][:7], sha=src["commit"], repo=src["repository"],
                       path=src["path"], not_measured=", ".join(STAGE.get(k, k) for k in nm))]
    afs = ref["airframes"]
    big = {a["class"]: a for a in afs}

    # Findings, computed so they cannot drift from the cards.
    small, heavy = afs[0], afs[-1]
    def span(cl, k, ends=("nominal",)):
        vals = [100 * cs[(b, cl)][e]["share"][k] for b in bs for e in ends]
        lo, hi = round(min(vals)), round(max(vals))
        return f"{lo}%" if lo == hi else f"{lo}–{hi}%"
    band = ("high_mass", "low_mass")
    sl, hl = small["label"].lower().split(",")[0], heavy["label"].lower().split(",")[0]
    out.append("## What the cards say\n")
    out.append(f"1. **The airframe decides how much compute costs, more than the board does.** "
               f"At their estimated masses, the boards cost {span(small['class'], 'endurance')} of the endurance "
               f"on the {sl} airframe and {span(heavy['class'], 'endurance')} on the {hl} one "
               f"({span(small['class'], 'endurance', band)} and {span(heavy['class'], 'endurance', band)} "
               f"over their mass bands).")
    out.append(f"2. **Distance follows endurance.** On the {sl} airframe the boards cost "
               f"{span(small['class'], 'distance')} of the range at their estimated masses "
               f"({span(small['class'], 'distance', band)} over their mass bands).")
    lead = least_cost(bs, cs, [a["class"] for a in afs])
    if mass_decides(bs, cs, small["class"]):
        out.append(f"3. **Mass is the unknown that matters.** "
                   + (f"At the estimated masses the {bs[lead]['label']} costs the least endurance on every airframe, "
                      f"but on the {sl} airframe " if lead else f"On the {sl} airframe ")
                   + "each board's band from its high to its low mass is wider than the spread between the boards, "
                   "so the boards' datasheet masses come before ranking them.")
    estimated = [(b, power_range(board)) for b, board in bs.items() if power_range(board)]
    if estimated:
        n = 4 if mass_decides(bs, cs, small["class"]) else 3
        parts = []
        for b, (lo, hi) in estimated:
            within = [o["label"] for k, o in bs.items() if not o.get("carrier") and lo <= o["power_w"] <= hi]
            parts.append(f"the {bs[b]['label']} is {lo:.1f}–{hi:.1f} W at the board input ({bs[b]['power_w']:.1f} W nominal)"
                         + (f", a range that holds the {' and the '.join(within)}'s measured "
                            + ", ".join(f"{o['power_w']:.1f} W" for o in bs.values() if o['label'] in within)
                            if within else ""))
        out.append(f"{n}. **The carrier is an unknown too.** Over the [carrier estimate](carrier-power.md)'s range, "
                   + "; ".join(parts) + ". A meter on the board input comes before ranking the boards on power.")
    out.append("")

    out.append("## Figures\n")
    for name, alt, cap in (
        ("capability-boards",
         f"Speed, endurance and distance of each board on the {big[ref['compare_on']]['label']} reference airframe, each at the board's estimated mass and as a range over its plausible mass, with the no-compute value marked.",
         f"*Figure 1. Each board on the {big[ref['compare_on']]['label']} reference airframe: the dot is the board's estimated mass, the bar spans its plausible mass, and the line marks the same airframe with no compute.*"),
        ("capability-share",
         "The share of speed, endurance and distance each board costs, against the reference airframe's mass, at the board's estimated mass and as a band over its plausible mass.",
         "*Figure 2. The share each board costs, from the nano to the heavy airframe. The dot is the board's estimated mass; the band spans its plausible mass.*")):
        out.append(f'<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="img/{name}-dark.png">\n'
                   f'  <img alt="{alt}" src="img/{name}-light.png">\n</picture>\n\n{cap}\n')

    out.append("## Compute's share of endurance\n")
    out.append("At each board's estimated mass, in bold, and over its mass band, in brackets.\n")
    out.append("| Board | " + " | ".join(a["label"] for a in afs) + " |")
    out.append("|---|" + "---|" * len(afs))
    for b, board in bs.items():
        out.append(f"| {board['label']} | " + " | ".join(
            f"**{_pct(100 * cs[(b, a['class'])]['nominal']['share']['endurance'])}** "
            f"({_share(cs[(b, a['class'])], 'endurance')})" for a in afs) + " |")
    out.append("")

    out.append("## The cards\n")
    for b, board in bs.items():
        lo, hi = board["mass_range_kg"]
        out.append(f"### {board['label']}\n")
        out.append(f"{board['hardware']}. Phase 2 target [`{board['target']}`](results.md#{board['target']}).\n")
        st, bl = board["stages"], board["baseline_w"]
        carrier = (f", the carrier {bl['carrier']:.2f} W ([estimated](carrier-power.md))"
                   if "carrier" in bl else "")
        module = (f" The module reads {sum(board['module_baseline_w'].values()) + st['module_power_w']:.2f} W "
                  f"(VDD_IN)." if "module_baseline_w" in board else "")
        out.append(f"- **Power,** at the board input: {board['power_w']:.2f} W: idle {bl['idle']:.2f} W{carrier}, "
                   f"the stand-in pipelines {bl['stand_ins']:.2f} W, and the measured stages {st['power_w']:.2f} W."
                   f"{module} "
                   f"**Latency:** {1e3 * board['latency_s']:.1f} ms p99. "
                   + (f"**Mass:** {1e3 * lo:.0f} g, from the datasheets." if lo == hi else
                      f"**Mass:** {1e3 * nominal_mass(board):.0f} g estimated ([estimate](board-mass.md)), "
                      f"within a plausible {1e3 * lo:.0f}–{1e3 * hi:.0f} g; no datasheet mass yet."))
        out.append(f"- **Measured stages,** on the {PLACEMENT.get(st['placement'], st['placement'])}: "
                   + ", ".join(f"{STAGE.get(k, k)} ({st['workloads'][k].upper()}) {st['stage_power_w'][k]:.3f} W"
                               for k in st["stages"])
                   + f". Not measured yet: {', '.join(STAGE.get(k, k) for k in st['not_measured'])}.")
        out.append("")
        out.append("| Airframe | Speed [m/s] | Speed limit | Endurance [min] | Distance [km] | Latency budget |")
        out.append("|---|---|---|---|---|---|")
        for a in afs:
            c = cs[(b, a["class"])]
            n = c["no_compute"]
            budget = c["nominal"]["latency_budget_s"]
            out.append(f"| {a['label']}: no compute | {n['speed']:.1f} | `{n['binding']}` | {n['endurance'] / 60:.1f} | "
                       f"{n['distance'] / 1e3:.1f} | |")
            out.append(f"| with the board | {_cell(c, 'speed')} | {_binding(c)} | {_cell(c, 'endurance')} | "
                       f"{_cell(c, 'distance')} | {'%.0f ms' % (1e3 * budget) if budget is not None else '—'} |")
        out.append("")

    out.append("""## Limits

The inputs are placeholders, tracked in [#8](https://github.com/branes-ai/mission-capability/issues/8), and the cards in [#15](https://github.com/branes-ai/mission-capability/issues/15):
- **The nominal masses are estimates, not datasheet masses.** The boards are built into their computers and won't be weighed, so their masses are to come from datasheets. The [component estimate](board-mass.md) leaves out the connectors and mechanical parts: it is 1.7–1.8× below the published weights it can be checked against, so the nominal values are optimistic: the boards are likely heavier. On the nano airframe the mass decides the result.
- **The Jetson's board power is an estimate.** Its sensor reads the module (VDD_IN), so the [carrier estimate](carrier-power.md) adds the converter's loss and the carrier's own parts; most of those are assumed. The Ventuno's sensor reads its board input.
- **The latency stops at the end of the last stage.** It excludes exposure, readout and transport to the flight controller.
- **An NPU runs detection only.** The state-estimation, tracking and control stages need floating point: the ESKF and the MSCKF fail even in fp16 and bf16, tracking and the MPC step hold in 16 bits only in some forms, and the NPU runtimes have no factorizations ([number formats](https://github.com/branes-ai/embodied-ai-workloads/blob/main/docs/getting-started/running.md#number-formats)). On the Ventuno Q, NPU card, those stages run on the CPU.
- **The stand-in pipelines measure compute cost, not perception quality,** and they stand in for the ISR front end, detection and mapping with a racing detector, a scouting map and an inspection controller.
- **The idle is the full-load racing run's own.** The ISR mission's options in `models/data/compute.json` take embodied-ai-workloads' median idle instead, so a card's power can differ from the ISR mission's by about 0.1 W.
- **The measured stages are composed from stand-alone runs** (the record's `method` is `composed`): they did not run at once, or alongside the stand-ins.
- **The reference airframes and the profile are assumed.** The nano airframe's model endurance is above what such drones are specified for, and the heavy airframe's top speed comes from a fitted drag that is only trusted up to the range-optimal speed, so its speed is low.
""")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--page", action="store_true", help=f"rewrite {PAGE.relative_to(ROOT)}")
    args = ap.parse_args(argv)
    ref, bs, cs = cards()
    if args.page:
        PAGE.write_text(page(ref, bs, cs))
        print("wrote", PAGE.relative_to(ROOT))
        return
    for b, board in bs.items():
        print(f"{board['label']}: {board['power_w']:.1f} W, {1e3 * board['latency_s']:.1f} ms, "
              f"{nominal_mass(board):.3f} kg ({board['mass_range_kg'][0]:.2f}-{board['mass_range_kg'][1]:.2f} kg)")
        for a in ref["airframes"]:
            c = cs[(b, a["class"])]
            print(f"  {a['label']:18} speed {_nominal(c, 'speed'):>11} m/s [{_range(c, 'speed')}], "
                  f"endurance {_nominal(c, 'endurance'):>11} min [{_range(c, 'endurance')}], "
                  f"distance {_nominal(c, 'distance'):>11} km [{_range(c, 'distance')}]")


if __name__ == "__main__":
    main()
