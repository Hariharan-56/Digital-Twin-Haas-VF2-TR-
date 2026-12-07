#!/usr/bin/env python3
"""test_phase9.py - Phase 9 What-If & Process Optimization Engine Self-Test Suite.

Validates Feature A (--optimize-process):
  1. Feasible & Pareto Candidate Constraint Enforcement (power <= 22.4 kW, load <= 8.0%, Ra <= 1.6 um, chatter exclusion)
  2. Mathematical 3-Objective Pareto Non-Domination (cycle_time_min, cost_per_part, -tool_life_min)
  3. Baseline vs. Recommended Optimization Improvement Verification on demo_cut.nc (STEEL_4140)
  4. Digital Thread Optimization JSON Report Persistence and Schema Validation
"""

import os
import sys
import json
from typing import Dict, Any

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

try:
    from process_optimizer import ProcessOptimizer, LOGS_DIR
except ImportError:
    from simulator.process_optimizer import ProcessOptimizer, LOGS_DIR


def run_phase9_tests() -> bool:
    """Executes all Phase 9 verification tests and asserts complete physical and mathematical compliance."""
    print("\n" + "=" * 70)
    print("PHASE 9 WHAT-IF & PROCESS OPTIMIZATION ENGINE SELF-TEST")
    print("=" * 70)

    demo_path = os.path.join(_SIM_DIR, "demo_cut.nc")
    assert os.path.exists(demo_path), f"demo_cut.nc not found at {demo_path}"

    opt = ProcessOptimizer(demo_path, material="STEEL_4140", target_load_pct=8.0)
    report = opt.run_optimization()

    # -------------------------------------------------------------------------
    # 1. Feasible & Pareto Candidate Constraint Verification
    # -------------------------------------------------------------------------
    print("\n--- 1. Feasible & Pareto Candidate Constraint Satisfaction Verification ---")
    pareto_points = report["pareto_frontier"]
    assert len(pareto_points) > 0, "Pareto frontier must contain at least 1 optimal candidate."

    for idx, p in enumerate(pareto_points):
        # Spindle Power Constraint
        assert p["spindle_power_kw"] <= 22.4, (
            f"Candidate #{idx} power {p['spindle_power_kw']} kW exceeds limit 22.4 kW"
        )
        # Spindle Load Constraint
        assert p["spindle_load_pct"] <= 8.0, (
            f"Candidate #{idx} load {p['spindle_load_pct']}% exceeds target 8.0%"
        )
        # Surface Finish Constraint
        assert p["ra_um"] <= 1.6, (
            f"Candidate #{idx} Ra {p['ra_um']} um exceeds ISO N7 limit 1.6 um"
        )
        # Chatter Exclusion Band Constraint for STEEL_4140
        assert not (4800.0 <= p["rpm"] <= 6300.0), (
            f"Candidate #{idx} RPM {p['rpm']} lies within forbidden chatter band [4800, 6300]"
        )
        assert p["vibration_mm_s"] <= 4.5, (
            f"Candidate #{idx} vibration {p['vibration_mm_s']} mm/s exceeds limit 4.5 mm/s"
        )
        assert not p["chatter_active"], (
            f"Candidate #{idx} has active chatter in STEEL_4140"
        )
        assert p["feasible"], f"Candidate #{idx} marked not feasible."

    print(f"Verified {len(pareto_points)} Pareto candidates: power <= 22.4 kW, load <= 8.0%, Ra <= 1.6 um, chatter avoided.")
    print(">> Physical constraint bounds and chatter exclusion validation PASSED.")

    # -------------------------------------------------------------------------
    # 2. Mathematical 3-Objective Pareto Non-Domination Verification
    # -------------------------------------------------------------------------
    print("\n--- 2. Mathematical Pareto Non-Domination Verification ---")
    # Verify that no point on the Pareto frontier dominates another point on the Pareto frontier
    for i, p1 in enumerate(pareto_points):
        for j, p2 in enumerate(pareto_points):
            if i == j:
                continue
            # p2 dominates p1 if p2 has <= cycle_time, <= cost, >= tool_life and at least one strictly better
            dominates = (
                p2["cycle_time_min"] <= p1["cycle_time_min"] and
                p2["cost_per_part"] <= p1["cost_per_part"] and
                p2["tool_life_min"] >= p1["tool_life_min"] and
                (p2["cycle_time_min"] < p1["cycle_time_min"] or
                 p2["cost_per_part"] < p1["cost_per_part"] or
                 p2["tool_life_min"] > p1["tool_life_min"])
            )
            assert not dominates, (
                f"Pareto violation: point #{j} ({p2['rpm']} RPM, {p2['fz_mm']} fz) dominates point #{i} ({p1['rpm']} RPM, {p1['fz_mm']} fz)"
            )

    print(f"Verified mathematical non-domination across all {len(pareto_points)} Pareto frontier trade-offs.")
    print(">> 3-objective Pareto non-domination mathematical validation PASSED.")

    # -------------------------------------------------------------------------
    # 3. Baseline vs. Recommended Optimization Improvement Verification
    # -------------------------------------------------------------------------
    print("\n--- 3. Baseline vs. Recommended Optimization Improvement Verification (demo_cut.nc) ---")
    b = report["baseline"]
    r = report["recommended"]
    imp = r["improvements"]

    print(f"Default Baseline:   RPM={b['rpm']:.0f}, Feed={b['feed_mm_min']:.1f} mm/min, Time={b['cycle_time_min']:.3f} min, Cost=${b['cost_per_part']:.2f}, ToolLife={b['tool_life_min']:.1f} min, Load={b['spindle_load_pct']:.1f}%, Ra={b['ra_um']:.3f} um, Chatter={'YES' if b['chatter_active'] else 'NO'}, Feasible={b['feasible']}")
    print(f"Recommended Optimal: RPM={r['rpm']:.0f}, Feed={r['feed_mm_min']:.1f} mm/min, Time={r['cycle_time_min']:.3f} min, Cost=${r['cost_per_part']:.2f}, ToolLife={r['tool_life_min']:.1f} min, Load={r['spindle_load_pct']:.1f}%, Ra={r['ra_um']:.3f} um, Chatter={'YES' if r['chatter_active'] else 'NO'}, Feasible={r['feasible']}")
    print(f"Improvements:       Cost Savings: ${imp['cost_diff_usd']:.2f} ({imp['cost_savings_pct']:.1f}%), Time Savings: {imp['cycle_time_diff_min']:.3f} min ({imp['cycle_time_savings_pct']:.1f}%), Tool Life Gain: +{imp['tool_life_gain_pct']:.1f}%, Chatter Eliminated: {imp['chatter_eliminated']}")

    # Baseline has 4 constraint violations (chatter lobe, load > 8.0%, Ra > 1.6 um, vib > 4.5 mm/s)
    assert not b["feasible"], "Baseline demo_cut.nc in STEEL_4140 must have constraint violations."
    assert b["chatter_active"], "Baseline 5000 RPM in STEEL_4140 must trigger chatter lobe."
    assert b["spindle_load_pct"] > 8.0, "Baseline load must exceed 8.0% target load."

    # Recommended must be feasible and meet all constraints
    assert r["feasible"], "Recommended point must be 100% feasible."
    assert not r["chatter_active"], "Recommended point must have chatter eliminated."
    assert r["spindle_load_pct"] <= 8.0, f"Recommended load {r['spindle_load_pct']}% must be <= 8.0%."
    assert r["ra_um"] <= 1.6, f"Recommended Ra {r['ra_um']} um must be <= 1.6 um."
    assert r["cost_per_part"] < b["cost_per_part"], "Recommended cost must be strictly less than baseline."
    assert r["tool_life_min"] > b["tool_life_min"], "Recommended tool life must be strictly greater than baseline."
    print(">> Baseline vs. Recommended optimization gain and violation resolution PASSED.")

    # -------------------------------------------------------------------------
    # 4. Digital Thread Optimization JSON Report Persistence & Schema Verification
    # -------------------------------------------------------------------------
    print("\n--- 4. Digital Thread Optimization JSON Report Persistence & Schema Verification ---")
    json_path = os.path.join(LOGS_DIR, "optimize_demo_cut_STEEL_4140.json")
    assert os.path.exists(json_path), f"JSON report file not found at {json_path}"

    with open(json_path, "r", encoding="utf-8") as jf:
        doc = json.load(jf)

    assert doc.get("source") == "SIMULATED_DIGITAL_TWIN_MODEL", f"Invalid source tag: {doc.get('source')}"
    assert "disclaimer" in doc and "synthetic engineering approximations" in doc["disclaimer"]
    assert doc.get("program") == "demo_cut.nc"
    assert doc.get("material") == "STEEL_4140"
    assert "baseline" in doc and "recommended" in doc and "pareto_frontier" in doc
    assert len(doc["pareto_frontier"]) == len(pareto_points)
    assert doc["recommended"]["rpm"] == r["rpm"]
    assert doc["recommended"]["cost_per_part"] == r["cost_per_part"]
    print(f"Persisted JSON report verified at {json_path} ({os.path.getsize(json_path)} bytes, source=SIMULATED_DIGITAL_TWIN_MODEL).")
    print(">> JSON report persistence and schema validation PASSED.")

    print("\n" + "=" * 70)
    print("ALL PHASE 9 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70 + "\n")
    return True


if __name__ == "__main__":
    success = run_phase9_tests()
    sys.exit(0 if success else 1)
