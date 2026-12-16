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

A board's power and latency are read from its Phase 2 results (data/boards.json
says how). Its mass isn't weighed yet, so every metric is a band over the
board's plausible mass range: a card shows the value at the high mass and at
the low mass.

    python3 models/capability.py           # print the cards
    python3 models/capability.py --page    # rewrite docs/benchmarks/capability.md
"""

import argparse
import json
from pathlib import Path

import mission as ms

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results"
PAGE = ROOT / "docs" / "benchmarks" / "capability.md"
# The full concurrent workload of a card, at each pipeline's mission rate [Hz]
# (bench/pipelines/<name>.py RATE_HZ).
PIPELINES = {"racing": 60.0, "scout": 30.0, "inspection": 30.0}
MAX_DROP = 0.01          # as bench/to_compute.py: above it, a pipeline doesn't keep its rate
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
    """Power [W] and latency [s] of a target running all its pipelines at once, from the
    newest result per pipeline whose run had all the others in the background, at its
    mission rate, and the pipelines that don't keep their rate. A result with only some of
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
    powers = [(r.get("power") or {}).get("run") for r in newest.values()]
    if any(p is None for p in powers):
        raise ValueError(f"{target}: a loaded result has no power reading")
    kept = {p: r for p, r in newest.items() if (r["drop_fraction"] or 0) <= MAX_DROP}
    if not kept:
        raise ValueError(f"{target}: no pipeline keeps its rate under load")
    return {
        "power_w": max(p["mean_w"] for p in powers),
        "latency_s": max(r["latency_s"]["p99"] for r in kept.values()),
        "not_kept": sorted(set(newest) - set(kept)),
        "sources": sorted(r["_path"] for r in newest.values()),
    }


def boards(results=RESULTS):
    out = {}
    for name, b in ms.load("boards").items():
        out[name] = dict(b, **board_inputs(b["target"], results))
    return out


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
    """One board on one airframe: the metrics with no compute, and at the board's high and
    low mass, each with the share compute costs."""
    base = metrics(airframe, 0.0, 0.0, board["latency_s"], profile)
    out = {"no_compute": base}
    for end, mass in zip(("high_mass", "low_mass"), sorted(board["mass_range_kg"], reverse=True)):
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

UNIT = {"speed": (1.0, "m/s", "%.1f"), "endurance": (1 / 60, "min", "%.1f"), "distance": (1e-3, "km", "%.1f")}


def _range(c, k):
    scale, _, fmt = UNIT[k]
    lo, hi = sorted((c["high_mass"][k] * scale, c["low_mass"][k] * scale))
    return (fmt % lo) if fmt % lo == fmt % hi else f"{fmt % lo}–{fmt % hi}"


def _share(c, k):
    lo, hi = sorted((100 * c["low_mass"]["share"][k], 100 * c["high_mass"]["share"][k]))
    a, b = (f"−{round(x)}%" if round(x) else "0%" for x in (lo, hi))
    return a if a == b else f"{a[:-1]} to {b}"


def _binding(c):
    names = sorted({c["high_mass"]["binding"], c["low_mass"]["binding"]})
    return " / ".join(f"`{n}`" for n in names)


def mass_decides(bs, cs, cl, k="endurance"):
    """Whether every board's mass band on airframe class cl is wider than the spread of the
    boards' values at a common end of their bands."""
    widths = [abs(cs[(b, cl)]["low_mass"][k] - cs[(b, cl)]["high_mass"][k]) for b in bs]
    spread = max(max(cs[(b, cl)][e][k] for b in bs) - min(cs[(b, cl)][e][k] for b in bs)
                 for e in ("high_mass", "low_mass"))
    return min(widths) > spread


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
- **The band:** no board is weighed yet, so each metric is a range over the board's plausible mass, from the high mass to the low mass (`models/data/boards.json`). Weighing a board narrows its band to a point.
- **The boards run all three stand-in pipelines at once** (racing, scouting and inspection): the power is the highest mean power of the three loaded runs, and the latency the highest p99 of the pipelines that keep their rate.
- **The reference airframes** span the drone family. Each board is scored on all four, so boards compare without picking a mission.
"""


def page(ref, bs, cs):
    p = ref["profile"]
    out = [HEAD.format(d=p["sensing_range_m"], R=p["turn_radius_m"], f=p["maneuver_fraction"])]
    afs = ref["airframes"]
    big = {a["class"]: a for a in afs}

    # Findings, computed so they cannot drift from the cards.
    small, heavy = afs[0], afs[-1]
    def span(cl, k):
        vals = [100 * cs[(b, cl)][e]["share"][k] for b in bs for e in ("high_mass", "low_mass")]
        return round(min(vals)), round(max(vals))
    sn, hn = span(small["class"], "endurance"), span(heavy["class"], "endurance")
    out.append("## What the cards say\n")
    out.append(f"1. **The airframe decides how much compute costs, more than the board does.** "
               f"On the {small['label'].lower().split(',')[0]} airframe, a board costs {sn[0]}–{sn[1]}% of the endurance; "
               f"on the {heavy['label'].lower().split(',')[0]} one, {hn[0]}–{hn[1]}%.")
    ds = span(small["class"], "distance")
    out.append(f"2. **Distance follows endurance.** On the {small['label'].lower().split(',')[0]} airframe the boards cost "
               f"{ds[0]}–{ds[1]}% of the range.")
    if mass_decides(bs, cs, small["class"]):
        out.append(f"3. **Mass is the unknown that matters.** On the {small['label'].lower().split(',')[0]} airframe, "
                   "each board's band from its high to its low mass is wider than the spread between the boards, "
                   "so weighing the boards comes before ranking them.")
    out.append("")

    out.append("## Figures\n")
    for name, alt, cap in (
        ("capability-boards",
         f"Speed, endurance and distance of each board on the {big[ref['compare_on']]['label']} reference airframe, each as a range over the board's plausible mass, with the no-compute value marked.",
         f"*Figure 1. Each board on the {big[ref['compare_on']]['label']} reference airframe: the bar spans the board's plausible mass, and the line marks the same airframe with no compute.*"),
        ("capability-share",
         "The share of speed, endurance and distance each board costs, against the reference airframe's mass, as a band over the board's plausible mass.",
         "*Figure 2. The share each board costs, from the nano to the heavy airframe. Each band spans the board's plausible mass.*")):
        out.append(f'<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="img/{name}-dark.png">\n'
                   f'  <img alt="{alt}" src="img/{name}-light.png">\n</picture>\n\n{cap}\n')

    out.append("## Compute's share of endurance\n")
    out.append("| Board | " + " | ".join(a["label"] for a in afs) + " |")
    out.append("|---|" + "---|" * len(afs))
    for b, board in bs.items():
        out.append(f"| {board['label']} | " + " | ".join(_share(cs[(b, a['class'])], "endurance") for a in afs) + " |")
    out.append("")

    out.append("## The cards\n")
    for b, board in bs.items():
        lo, hi = board["mass_range_kg"]
        out.append(f"### {board['label']}\n")
        out.append(f"{board['hardware']}. Phase 2 target [`{board['target']}`](results.md#{board['target']}).\n")
        out.append(f"- **Power:** {board['power_w']:.1f} W with all three pipelines running. **Latency:** "
                   f"{1e3 * board['latency_s']:.1f} ms p99. **Mass:** {1e3 * lo:.0f}–{1e3 * hi:.0f} g, not weighed.")
        if board["not_kept"]:
            out.append(f"- **Doesn't keep its rate under load:** {', '.join(board['not_kept'])}; "
                       f"its latency is left out of the card.")
        out.append("")
        out.append("| Airframe | Speed [m/s] | Speed limit | Endurance [min] | Distance [km] | Latency budget |")
        out.append("|---|---|---|---|---|---|")
        for a in afs:
            c = cs[(b, a["class"])]
            n = c["no_compute"]
            budget = c["low_mass"]["latency_budget_s"]
            out.append(f"| {a['label']}: no compute | {n['speed']:.1f} | `{n['binding']}` | {n['endurance'] / 60:.1f} | "
                       f"{n['distance'] / 1e3:.1f} | |")
            out.append(f"| with the board | {_range(c, 'speed')} ({_share(c, 'speed')}) | {_binding(c)} | "
                       f"{_range(c, 'endurance')} ({_share(c, 'endurance')}) | {_range(c, 'distance')} "
                       f"({_share(c, 'distance')}) | {'%.0f ms' % (1e3 * budget) if budget is not None else '—'} |")
        out.append("")

    out.append("""## Limits

The inputs are placeholders, tracked in [#8](https://github.com/branes-ai/mission-capability/issues/8), and the cards in [#15](https://github.com/branes-ai/mission-capability/issues/15):
- **The masses are ranges, not weighings.** On the nano airframe they decide the result.
- **The power scopes differ:** the Jetson's is the module (VDD_IN), the Ventuno's the whole board. The Jetson's numbers leave out its carrier.
- **The latency stops at the end of the last stage.** It excludes exposure, readout and transport to the flight controller.
- **The stand-in pipelines measure compute cost, not perception quality.**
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
              f"{board['mass_range_kg'][0]:.2f}-{board['mass_range_kg'][1]:.2f} kg")
        for a in ref["airframes"]:
            c = cs[(b, a["class"])]
            print(f"  {a['label']:18} speed {_range(c, 'speed'):>9} m/s ({_share(c, 'speed')}), "
                  f"endurance {_range(c, 'endurance'):>9} min ({_share(c, 'endurance')}), "
                  f"distance {_range(c, 'distance'):>9} km ({_share(c, 'distance')})")


if __name__ == "__main__":
    main()
