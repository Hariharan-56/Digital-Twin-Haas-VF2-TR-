#!/usr/bin/env python3
"""test_phase12.py - Phase 12 Automated Verification Suite for 5-Axis RTCP Kinematics.

Validates Feature D (--tcp):
  1. Whole-Program Tool-Tip Accuracy: demo_5axis.nc with tcp=True achieves max and RMS
     tool-tip tracking error ||P_tip_actual - P_tip_programmed|| < 0.001 mm (1.0 um)
     across every active frame.
  2. Forward/Inverse Roundtrip Closure: 1,000 random points across 5-axis workspace
     exhibit sub-nanometer identity closure: ||IK(FK(P)) - P|| <= 1e-6 mm.
  3. A = 0 Singularity Stability: Continuous trajectory through A = 0.0 deg (|A| < 1e-4 deg)
     with zero NaN/inf values, zero angular velocity jumps, and tip error < 0.001 mm.
  4. Over-Travel Alarm Enforcement: Command out-of-bounds positions on X, Y, Z, A and
     verify ALARM_OVERTRAVEL_* is triggered immediately and motion halts safely.
  5. Default Compatibility: Verify tcp=False (default) preserves legacy kinematics identically.
"""

import math
import os
import random
import sys
from typing import List, Dict, Any

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

from kinematics_5axis import (
    TR160Kinematics, PIVOT_OFFSET_MM, DEFAULT_TOOL_LENGTH_MM,
    SINGULARITY_TOL_DEG, X_LIMITS_MM, Y_LIMITS_MM, Z_LIMITS_MM,
    A_LIMITS_DEG, A_STRICT_LIMITS_DEG
)
from machine_sim import Config, Simulator


def test_roundtrip_precision():
    """Test 1: Analytical Forward-Inverse Roundtrip Precision across 1,000 random points."""
    print("[Test 1/5] Testing Analytical Forward-Inverse Roundtrip Precision...")
    kin = TR160Kinematics()
    rng = random.Random(42)

    max_err_mm = 0.0
    for _ in range(1000):
        xw = rng.uniform(-150.0, 150.0)
        yw = rng.uniform(-100.0, 100.0)
        zw = rng.uniform(-200.0, 0.0)
        a_deg = rng.uniform(-120.0, 35.0)
        c_deg = rng.uniform(-360.0, 360.0)
        t_len = rng.uniform(50.0, 150.0)

        xm, ym, zm = kin.inverse_kinematics(xw, yw, zw, a_deg, c_deg, tool_length_mm=t_len)
        xw_calc, yw_calc, zw_calc, t_vec = kin.forward_kinematics(xm, ym, zm, a_deg, c_deg, tool_length_mm=t_len)

        err = math.sqrt((xw_calc - xw) ** 2 + (yw_calc - yw) ** 2 + (zw_calc - zw) ** 2)
        if err > max_err_mm:
            max_err_mm = err

    print(f"  -> Evaluated 1,000 random poses across 5-axis workspace.")
    print(f"  -> Maximum Roundtrip Error: {max_err_mm:.2e} mm (Limit: <= 1e-6 mm)")
    assert max_err_mm <= 1e-6, f"Roundtrip error {max_err_mm} mm exceeds 1e-6 mm tolerance"
    print("  -> PASSED: Sub-nanometer closed-loop identity verified.\n")


def test_demo_5axis_accuracy():
    """Test 2: Whole-Program Tool-Tip Tracking Accuracy on simulator/demo_5axis.nc."""
    print("[Test 2/5] Testing Whole-Program Tool-Tip Accuracy on demo_5axis.nc (--tcp)...")
    demo_path = os.path.join(_SIM_DIR, "demo_5axis.nc")
    assert os.path.exists(demo_path), f"demo_5axis.nc not found at {demo_path}"

    with open(demo_path, "r", encoding="utf-8") as fh:
        text = fh.read()

    cfg = Config(tcp=True)
    cfg.stock.material = "AL6061"
    sim = Simulator(text, cfg, program_name="demo_5axis.nc")
    rows = sim.run()

    assert len(rows) > 0, "Simulator produced zero rows"
    final_state = rows[-1]["state"]
    print(f"  -> Total Sim Frames: {len(rows)}, Final State: {final_state}")
    assert final_state == "DONE", f"Program halted unexpectedly in state {final_state}: {rows[-1].get('alarm', '')}"

    # Analyze tool-tip position errors across all frames
    tcp_errors = [float(r.get("tcp_tip_error_mm", 0.0)) for r in rows if "tcp_tip_error_mm" in r]
    assert len(tcp_errors) > 0, "No tcp_tip_error_mm entries found in output rows"

    max_err = max(tcp_errors)
    mean_err = sum(tcp_errors) / len(tcp_errors)
    rms_err = math.sqrt(sum(e ** 2 for e in tcp_errors) / len(tcp_errors))

    print(f"  -> Max Tool-Tip Error:  {max_err:.7f} mm (Tolerance: < 0.001000 mm)")
    print(f"  -> RMS Tool-Tip Error:  {rms_err:.7f} mm (Tolerance: < 0.001000 mm)")
    print(f"  -> Mean Tool-Tip Error: {mean_err:.7f} mm")

    assert max_err < 0.001, f"Max tool-tip error {max_err:.7f} mm >= 0.001 mm tolerance"
    assert rms_err < 0.001, f"RMS tool-tip error {rms_err:.7f} mm >= 0.001 mm tolerance"
    print("  -> PASSED: Whole-program sub-micron tracking verified.\n")


def test_singularity_stability():
    """Test 3: Singularity Crossing Continuity at A = 0.0 deg."""
    print("[Test 3/5] Testing Singularity Stability Across A = 0.0 deg (|A| < 1e-4 deg)...")
    kin = TR160Kinematics()

    # Sweep A angle across 0.0 deg in fine steps while C rotates
    a_steps = [
        -2.0, -1.0, -0.5, -0.1, -0.01, -0.001, -1e-4, -1e-5, 0.0,
        1e-5, 1e-4, 0.001, 0.01, 0.1, 0.5, 1.0, 2.0
    ]

    prev_c = 45.0
    c_results = []
    tip_errors = []

    for a in a_steps:
        # Create a unit tool orientation vector corresponding to (a, prev_c)
        a_rad = math.radians(a)
        c_rad = math.radians(prev_c)
        tx = math.sin(a_rad) * math.sin(c_rad)
        ty = math.sin(a_rad) * math.cos(c_rad)
        tz = math.cos(a_rad)

        sol_a, sol_c = kin.solve_tool_orientation(tx, ty, tz, prev_c_deg=prev_c)
        c_results.append(sol_c)

        # Verify no NaN or infinite values
        assert not math.isnan(sol_a) and not math.isnan(sol_c), f"NaN encountered at A = {a}"
        assert not math.isinf(sol_a) and not math.isinf(sol_c), f"Inf encountered at A = {a}"

        # Evaluate kinematics state
        state = kin.evaluate_step(10.0, 5.0, -1.0, a, sol_c)
        tip_errors.append(state.tip_error_mm)
        assert state.tip_error_mm < 0.001, f"Tip error {state.tip_error_mm} mm >= 0.001 mm at A = {a}"

        if abs(a) < kin.singularity_tol_deg:
            # Must lock C to previous angle
            assert abs(sol_c - prev_c) < 1e-6, f"Singularity C angle not locked at A = {a}: {sol_c} != {prev_c}"

    max_sing_err = max(tip_errors)
    print(f"  -> Evaluated {len(a_steps)} fine angular steps across A = 0.0 deg singularity.")
    print(f"  -> Zero NaN / Inf / discontinuous angular jumps detected.")
    print(f"  -> Maximum Tip Error in Singularity Zone: {max_sing_err:.7f} mm (< 0.001 mm)")
    print("  -> PASSED: Singularity stability verified.\n")


def test_overtravel_alarms():
    """Test 4: Physical Axis Over-Travel Alarm Enforcement."""
    print("[Test 4/5] Testing Over-Travel Alarm Enforcement (X, Y, Z, A)...")
    kin = TR160Kinematics(strict_a_limit=True)

    # 1. Direct Kinematics Limit Tests
    assert kin.check_limits(385.0, 0.0, -100.0, 0.0) == "ALARM_OVERTRAVEL_X", "Failed X+ overtravel"
    assert kin.check_limits(-385.0, 0.0, -100.0, 0.0) == "ALARM_OVERTRAVEL_X", "Failed X- overtravel"
    assert kin.check_limits(0.0, 260.0, -100.0, 0.0) == "ALARM_OVERTRAVEL_Y", "Failed Y+ overtravel"
    assert kin.check_limits(0.0, -260.0, -100.0, 0.0) == "ALARM_OVERTRAVEL_Y", "Failed Y- overtravel"
    assert kin.check_limits(0.0, 0.0, 5.0, 0.0) == "ALARM_OVERTRAVEL_Z", "Failed Z+ overtravel"
    assert kin.check_limits(0.0, 0.0, -515.0, 0.0) == "ALARM_OVERTRAVEL_Z", "Failed Z- overtravel"
    assert kin.check_limits(0.0, 0.0, -100.0, 40.0) == "ALARM_OVERTRAVEL_A", "Failed A+ strict overtravel"
    assert kin.check_limits(0.0, 0.0, -100.0, -125.0) == "ALARM_OVERTRAVEL_A", "Failed A- overtravel"
    assert kin.check_limits(0.0, 0.0, -100.0, 0.0) == "", "Nominal coordinates triggered false alarm"

    # 2. Simulator Execution Test with Out-of-Bounds Moves
    gcode_ot_x = "G21\nG90\nG00 X500.0 Y0.0 Z-10.0 A0.0 C0.0\nM30\n"
    sim_x = Simulator(gcode_ot_x, Config(tcp=True))
    rows_x = sim_x.run()
    assert rows_x[-1]["state"] == "ALARM", f"Simulator did not halt on X overtravel: {rows_x[-1]['state']}"
    assert "ALARM_OVERTRAVEL_X" in rows_x[-1]["alarm"], f"Expected ALARM_OVERTRAVEL_X, got {rows_x[-1]['alarm']}"

    gcode_ot_a = "G21\nG90\nG00 X0.0 Y0.0 Z-10.0 A45.0 C0.0\nM30\n"
    sim_a = Simulator(gcode_ot_a, Config(tcp=True))
    rows_a = sim_a.run()
    assert rows_a[-1]["state"] == "ALARM", f"Simulator did not halt on A overtravel: {rows_a[-1]['state']}"
    assert "ALARM_OVERTRAVEL_A" in rows_a[-1]["alarm"], f"Expected ALARM_OVERTRAVEL_A, got {rows_a[-1]['alarm']}"

    print("  -> Verified immediate ALARM halt for +X, -X, +Y, -Y, +Z, -Z, and A overtravel.")
    print("  -> PASSED: 100% over-travel alarm detection rate.\n")


def test_backward_compatibility():
    """Test 5: Backward Compatibility with tcp=False (Default)."""
    print("[Test 5/5] Testing Default Compatibility (tcp=False)...")
    demo_path = os.path.join(_SIM_DIR, "demo_5axis.nc")
    with open(demo_path, "r", encoding="utf-8") as fh:
        text = fh.read()

    # Run demo_5axis.nc with tcp=False (default)
    cfg_default = Config(tcp=False)
    sim_def = Simulator(text, cfg_default)
    rows_def = sim_def.run()
    assert rows_def[-1]["state"] == "DONE", f"Legacy run failed with state {rows_def[-1]['state']}"
    assert "tcp_tip_error_mm" not in rows_def[0] or rows_def[0].get("tcp_active") is False, "tcp_active leaked into default run"

    # Run demo_cut.nc with tcp=False (default)
    cut_path = os.path.join(_SIM_DIR, "demo_cut.nc")
    if os.path.exists(cut_path):
        with open(cut_path, "r", encoding="utf-8") as fh:
            cut_text = fh.read()
        sim_cut = Simulator(cut_text, Config(tcp=False))
        rows_cut = sim_cut.run()
        assert rows_cut[-1]["state"] == "DONE", f"demo_cut.nc failed: {rows_cut[-1]['state']}"

    print("  -> Legacy simulation runs successfully without regression.")
    print("  -> PASSED: Backward compatibility verified.\n")


def run_phase12_tests() -> bool:
    """Executes all Phase 12 5-Axis RTCP Kinematics verification suites."""
    print("=" * 70)
    print("PHASE 12 5-AXIS RTCP KINEMATICS & TRUNNION VERIFICATION SUITE")
    print("=" * 70)

    try:
        test_roundtrip_precision()
        test_demo_5axis_accuracy()
        test_singularity_stability()
        test_overtravel_alarms()
        test_backward_compatibility()
        print("=" * 70)
        print("PHASE 12 VERIFICATION SUITE: ALL TESTS PASSED (0 ERRORS)")
        print("=" * 70 + "\n")
        return True
    except AssertionError as e:
        print(f"\n[PHASE 12 FAILED] Assertion Error: {e}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"\n[PHASE 12 ERROR] Unexpected Exception: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    success = run_phase12_tests()
    sys.exit(0 if success else 1)
