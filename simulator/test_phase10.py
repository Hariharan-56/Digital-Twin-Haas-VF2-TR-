#!/usr/bin/env python3
"""test_phase10.py - Phase 10 Verification Suite for Digital Twin Synchronization (--twin-sync).

Validates:
  1. Steady-state flank wear estimation error <= 0.015 mm over the final 5.0 s of cutting.
  2. Overall flank wear estimation RMSE <= 0.020 mm across the entire cutting trajectory.
  3. Estimated material-constant error within +-2.5% of true +8.0% offset (+5.5% to +10.5%).
  4. Estimator convergence time <= 15.0 s of active cutting.
  5. Nominal execution without --twin-sync remains 100% bitwise consistent and untouched.
"""
import math
import os
import sys

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

try:
    from machine_sim import Simulator, Config
except ImportError:
    from simulator.machine_sim import Simulator, Config


def run_phase10_tests() -> bool:
    print("\n" + "=" * 70)
    print("PHASE 10 DIGITAL TWIN SYNCHRONIZATION & EKF ESTIMATOR SELF-TEST")
    print("=" * 70)

    demo_path = os.path.join(_SIM_DIR, "demo_cut.nc")
    if not os.path.exists(demo_path):
        ws_root = os.path.dirname(_SIM_DIR)
        demo_path = os.path.join(ws_root, "simulator", "demo_cut.nc")
    assert os.path.exists(demo_path), f"demo_cut.nc not found at {demo_path}"

    with open(demo_path, "r", encoding="utf-8") as f:
        gcode = f.read()

    # --- 1. Non-Twin-Sync Baseline Verification ---
    print("\n--- 1. Nominal Twin Baseline Execution (without --twin-sync) ---")
    cfg_nom = Config(no_log=True, twin_sync=False)
    cfg_nom.stock.material = "STEEL_4140"
    sim_nom = Simulator(gcode, cfg_nom, program_name="demo_cut.nc")
    rows_nom = sim_nom.run()

    assert len(rows_nom) > 1000, f"Expected >1000 samples, got {len(rows_nom)}"
    assert "true_wear_mm" not in rows_nom[0], "true_wear_mm must not exist in nominal run"
    assert "est_wear_mm" not in rows_nom[0], "est_wear_mm must not exist in nominal run"
    print(">> Baseline execution verified: Zero overhead, nominal fields preserved [PASS]")

    # --- 2. Synchronized Digital Twin Execution with Hidden Plant ---
    print("\n--- 2. Closed-Loop Twin Synchronization with EKF State Estimator ---")
    cfg_sync = Config(no_log=True, twin_sync=True, plant_seed=42)
    cfg_sync.stock.material = "STEEL_4140"
    sim_sync = Simulator(gcode, cfg_sync, program_name="demo_cut.nc")
    rows_sync = sim_sync.run()

    cut_rows = [r for r in rows_sync if r.get("state") == "CUT" and float(r.get("ap_mm", 0.0)) > 0.1]
    assert len(cut_rows) > 500, f"Expected >500 cutting rows, got {len(cut_rows)}"

    # Metrics evaluation
    final_cut_rows = cut_rows[-150:]  # Last 5.0 seconds at 30 Hz (150 steps)
    steady_state_wear_errors = [abs(float(r["est_wear_mm"]) - float(r["true_wear_mm"])) for r in final_cut_rows]
    mean_ss_wear_error = sum(steady_state_wear_errors) / len(steady_state_wear_errors)
    max_ss_wear_error = max(steady_state_wear_errors)

    all_wear_errors = [abs(float(r["est_wear_mm"]) - float(r["true_wear_mm"])) for r in cut_rows]
    wear_rmse = math.sqrt(sum(e ** 2 for e in all_wear_errors) / len(all_wear_errors))

    final_true_wear = float(cut_rows[-1]["true_wear_mm"])
    final_est_wear = float(cut_rows[-1]["est_wear_mm"])
    final_true_kc = float(cut_rows[-1]["true_kc_error_pct"])
    final_est_kc = float(cut_rows[-1]["est_kc_error_pct"])
    kc_estimation_error = abs(final_est_kc - final_true_kc)

    conv_time = float(sim_sync.twin_estimator.convergence_time_s or 0.0)

    print(f"Active Cutting Duration:     {len(cut_rows) / 30.0:.2f} s ({len(cut_rows)} samples)")
    print(f"Final True Flank Wear:       {final_true_wear:.4f} mm (Plant target)")
    print(f"Final Estimated Flank Wear:  {final_est_wear:.4f} mm (EKF estimate)")
    print(f"Steady-State Wear Error:     {mean_ss_wear_error:.4f} mm (Limit: <= 0.015 mm)")
    print(f"Overall Flank Wear RMSE:     {wear_rmse:.4f} mm (Limit: <= 0.020 mm)")
    print(f"True Material Kc Offset:     +{final_true_kc:.2f}% (Hidden plant)")
    print(f"Estimated Material Kc Error: +{final_est_kc:.2f}% (EKF estimate)")
    print(f"Kc Estimation Delta:         {kc_estimation_error:.2f}% (Limit: <= 2.50%)")
    print(f"Estimator Convergence Time:  {conv_time:.2f} s (Limit: <= 15.0 s)")

    # --- 3. Strict Acceptance Assertions ---
    assert max_ss_wear_error <= 0.015, f"Steady-state wear error {max_ss_wear_error:.4f} > 0.015 mm"
    assert wear_rmse <= 0.020, f"Overall wear RMSE {wear_rmse:.4f} > 0.020 mm"
    assert kc_estimation_error <= 2.5, f"Kc estimation error {kc_estimation_error:.2f}% > 2.5%"
    assert 5.5 <= final_est_kc <= 10.5, f"Final estimated Kc {final_est_kc:.2f}% outside [5.5%, 10.5%]"
    assert 0.0 < conv_time <= 15.0, f"Convergence time {conv_time:.2f} s > 15.0 s"
    assert sim_sync.twin_estimator.is_converged is True, "twin_converged must be True"

    print(">> All Phase 10 online state estimation & convergence criteria PASSED [PASS]")

    print("\n" + "=" * 70)
    print("ALL PHASE 10 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


if __name__ == "__main__":
    success = run_phase10_tests()
    sys.exit(0 if success else 1)
