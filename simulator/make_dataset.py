#!/usr/bin/env python3
"""make_dataset.py - build a labeled training dataset from many simulated runs.

Each run: a random roughing program, a random material, and a random machine
health state (healthy, worn tool, bearing fault or coolant fault). The run is
cut into 2-second windows of cutting; each window becomes one row with
summary features (load, vibration, temperature, spindle speed, feed ...) and
labels (fault class, tool wear in mm, remaining tool life in minutes).

Usage:
  python make_dataset.py [--runs 300] [--seed 7] [--out dataset.csv]

Important: the data is SYNTHETIC, made by the simulator's own assumptions.
Models trained on it show that the pipeline works; they do not prove accuracy
on a real machine. Split train/test by run_id, never by row.
"""
import argparse
import csv
import math
import random
from collections import Counter

import numpy as np

from machine_sim import Config, Simulator
from signals import KC, Health, SignalConfig, SignalModel

WINDOW = 60        # samples (2 s at 30 Hz)
STEP = 30          # 50 % overlap
MIN_CUT_FRACTION = 0.9
MAX_WEAR_MM = 0.35     # a tool this worn would have been changed, drop those windows


def random_program(rng):
    rpm = rng.randrange(3000, 7001, 500)
    feed = rng.randrange(30, 91, 5)
    passes = rng.randint(3, 9)
    depth = rng.choice([10.1, 10.2, 10.3, 10.4, 10.5])
    lines = ["G20 G90", "M3 S%d" % rpm, "G0 X-3 Y-3 Z-8", "G0 Z-9.8", "G1 Z-%s F20" % depth]
    x_end = 3
    y = -3.0
    for k in range(passes):
        lines.append("G1 X%d F%d" % (x_end, feed))
        y += 0.8
        lines.append("G1 Y%.1f" % y)
        x_end = -3 if x_end == 3 else 3
    lines += ["G0 Z-8", "G0 X0 Y0 Z0", "M5", "M30"]
    return "\n".join(lines), rpm, feed


def random_health(rng, kind):
    if kind == "healthy":
        return Health(rng.uniform(0, 0.10), 0.0, rng.uniform(0.9, 1.0)), rng.uniform(1, 8)
    if kind == "worn_tool":
        return Health(rng.uniform(0.12, 0.29), 0.0, rng.uniform(0.9, 1.0)), rng.uniform(3, 25)
    if kind == "bearing_fault":
        return Health(rng.uniform(0, 0.10), rng.uniform(0.25, 1.0), rng.uniform(0.9, 1.0)), rng.uniform(1, 8)
    return Health(rng.uniform(0, 0.10), 0.0, rng.uniform(0.2, 0.55)), rng.uniform(3, 15)


def label_for(health, wear_end):
    if health.bearing_damage >= 0.25:
        return "bearing_fault"
    if health.coolant_eff <= 0.6:
        return "coolant_fault"
    if wear_end >= 0.2:
        return "worn_tool"
    return "healthy"


def windows(rows, run_id, material, health, scfg):
    t = np.array([r["t"] for r in rows])
    pos = np.array([[r["X"], r["Y"], r["Z"]] for r in rows])
    dt = np.diff(t, prepend=t[0])
    dt[dt == 0] = np.inf
    speed = np.r_[0, np.linalg.norm(np.diff(pos, axis=0), axis=1) * 10.0] / dt   # mm/s
    cut = np.array([r["state"] == "CUT" for r in rows])
    load = np.array([r["spindle_load_pct"] for r in rows])
    vib = np.array([r["vibration_mm_s"] for r in rows])
    temp = np.array([r["spindle_temp_c"] for r in rows])
    wear = np.array([r["tool_wear_mm"] for r in rows])
    rpm = np.array([r["spindle_rpm"] for r in rows])
    out = []
    for s in range(0, len(rows) - WINDOW, STEP):
        e = s + WINDOW
        if cut[s:e].mean() < MIN_CUT_FRACTION:
            continue
        feed = float(speed[s:e][cut[s:e]].mean())
        r_mean = float(rpm[s:e].mean())
        mrr = feed * scfg.radial_engagement_mm * scfg.axial_depth_mm
        w_end = float(wear[e - 1])
        if w_end > MAX_WEAR_MM:
            continue
        rate = scfg.wear_rate_mm_s * (r_mean / 5000.0) ** 1.5 * (KC[material] / 0.8) ** 0.5
        rul_min = max(0.0, (scfg.wear_limit_mm - w_end) / rate) / 60.0
        out.append({
            "run_id": run_id,
            "t_start": round(float(t[s]), 2),
            "material_steel": 1 if material == "steel" else 0,
            "rpm": round(r_mean, 1),
            "feed_mm_s": round(feed, 2),
            "mrr_mm3_s": round(mrr, 1),
            "load_mean": round(float(load[s:e].mean()), 3),
            "load_std": round(float(load[s:e].std()), 3),
            "load_max": round(float(load[s:e].max()), 3),
            "vib_mean": round(float(vib[s:e].mean()), 4),
            "vib_std": round(float(vib[s:e].std()), 4),
            "vib_max": round(float(vib[s:e].max()), 4),
            "temp_mean": round(float(temp[s:e].mean()), 3),
            "temp_slope_c_s": round(float((temp[e - 1] - temp[s]) / (t[e - 1] - t[s])), 5),
            "label": label_for(health, w_end),
            "wear_mm": round(w_end, 4),
            "bearing_damage": round(health.bearing_damage, 3),
            "coolant_eff": round(health.coolant_eff, 3),
            "rul_min": round(rul_min, 2),
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="dataset.csv")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    kinds = ["healthy", "worn_tool", "bearing_fault", "coolant_fault"]
    rows_out = []
    for i in range(a.runs):
        kind = kinds[i % 4]
        text, rpm, feed = random_program(rng)
        material = rng.choice(["aluminum", "steel"])
        health, accel = random_health(rng, kind)
        scfg = SignalConfig(material=material)
        sim_rows = Simulator(text, Config()).run()
        sig_rows = SignalModel(scfg, health, accel, seed=rng.randrange(10 ** 6)).process(sim_rows)
        rows_out += windows(sig_rows, i, material, health, scfg)
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)
    counts = Counter(r["label"] for r in rows_out)
    print("runs: %d   rows (2 s windows): %d" % (a.runs, len(rows_out)))
    print("rows per label:", dict(counts))
    print("written:", a.out)


if __name__ == "__main__":
    main()
