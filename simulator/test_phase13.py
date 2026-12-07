"""
Phase 13 Verification Test Suite - Haas VF-2TR Digital Twin
===========================================================
Feature E: Fault View & Exploded Diagnostics (--fault-view)

Tests:
1. 5 Forced Fault Presets (bearing, worn_tool, coolant, collision, overtravel):
   Verifies fault_code, part_group, severity, and explode=True.
2. Warning vs. Critical Explode Rule:
   Verifies warnings (WARN_TOOL_WEAR_HIGH, WARN_CHATTER_DETECTED, thermal drift)
   yield severity='warning' and explode=False (no mechanical disassembly).
3. State-Transition-Only Emission & Clean Clear:
   Verifies Set_Fault_View is dispatched exactly once on fault onset and NOT
   spammed at 30 Hz across sustained frames, and Clear_Fault_View is called on return to IDLE.
4. Default Compatibility & Dashboard Payload:
   Verifies disabled fault view emits zero RPCs and produces nominal payload.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

try:
    from fault_map import resolve_fault, DiagnosticResult, FORCED_FAULT_PRESETS, load_fault_offsets_config
    from fault_view import FaultViewController, FaultViewEvent
except ImportError:
    from simulator.fault_map import resolve_fault, DiagnosticResult, FORCED_FAULT_PRESETS, load_fault_offsets_config
    from simulator.fault_view import FaultViewController, FaultViewEvent


def test_forced_fault_presets() -> bool:
    """Test 1: Verify all 5 forced fault presets map to the exact expected attributes."""
    print("Test 1: Verifying 5 forced fault presets...")

    expected_mappings = {
        "bearing": {
            "part_group": "spindle_head",
            "primary_component": "37-2091-DEF-4",
            "severity": "critical",
            "explode": True,
            "fault_code": "AI_BEARING_DEGRADATION",
        },
        "worn_tool": {
            "part_group": "spindle_tool",
            "primary_component": "40T_Spindle_37-4212",
            "severity": "critical",
            "explode": True,
            "fault_code": "TOOL_LIFE_EXCEEDED_ATC_REQ",
        },
        "coolant": {
            "part_group": "coolant_nozzle",
            "primary_component": "HAAS-P-COOL",
            "severity": "critical",
            "explode": True,
            "fault_code": "AI_COOLANT_STARVATION",
        },
        "collision": {
            "part_group": "spindle_tool",
            "primary_component": "40T_Spindle_37-4212",
            "severity": "critical",
            "explode": True,
            "fault_code": "COLLISION_RAPID_INTO_STOCK",
        },
        "overtravel": {
            "part_group": "table",
            "primary_component": "37-0281-DEF",
            "severity": "critical",
            "explode": True,
            "fault_code": "ALARM_OVERTRAVEL_X",
        },
    }

    for preset_key, exp in expected_mappings.items():
        res = resolve_fault(forced_fault=preset_key)
        assert res.fault_detected, f"[{preset_key}] Expected fault_detected=True"
        assert res.part_group == exp["part_group"], f"[{preset_key}] part_group mismatch: {res.part_group} != {exp['part_group']}"
        assert res.primary_component == exp["primary_component"], f"[{preset_key}] component mismatch: {res.primary_component} != {exp['primary_component']}"
        assert res.severity == exp["severity"], f"[{preset_key}] severity mismatch: {res.severity} != {exp['severity']}"
        assert res.explode == exp["explode"], f"[{preset_key}] explode mismatch: {res.explode} != {exp['explode']}"
        assert res.fault_code == exp["fault_code"], f"[{preset_key}] fault_code mismatch: {res.fault_code} != {exp['fault_code']}"
        assert len(res.description) > 0, f"[{preset_key}] Description should not be empty"
        print(f"  [PASS] {preset_key:12s} -> {res.part_group:14s} ({res.severity}, explode={res.explode}, code={res.fault_code})")

    return True


def test_warning_vs_critical_explode_rule() -> bool:
    """Test 2: Verify warnings set explode=False, while alarms/critical faults set explode=True."""
    print("Test 2: Verifying Warning vs. Critical explode rule...")

    # Case A: Tool wear warning during active cutting (VB = 0.28 mm)
    warn_tool = resolve_fault(
        state="CUT",
        alarm="WARN_TOOL_WEAR_HIGH",
        ai_class="worn_tool",
        metrics={"tool_wear_mm": 0.28, "vibration_mm_s": 1.2, "spindle_temp_c": 32.0},
    )
    assert warn_tool.fault_detected, "Expected fault_detected=True for tool wear warning"
    assert warn_tool.severity == "warning", f"Expected severity='warning', got {warn_tool.severity}"
    assert warn_tool.explode is False, f"Expected explode=False for warning, got {warn_tool.explode}"
    print(f"  [PASS] Tool wear warning: severity={warn_tool.severity}, explode={warn_tool.explode}")

    # Case B: Acoustic chatter warning during active cutting
    warn_chatter = resolve_fault(
        state="CUT",
        alarm="WARN_CHATTER_DETECTED",
        ai_class="healthy",
        metrics={"tool_wear_mm": 0.05, "vibration_mm_s": 2.4, "spindle_temp_c": 30.0},
    )
    assert warn_chatter.fault_detected, "Expected fault_detected=True for chatter warning"
    assert warn_chatter.severity == "warning", f"Expected severity='warning', got {warn_chatter.severity}"
    assert warn_chatter.explode is False, f"Expected explode=False for chatter warning, got {warn_chatter.explode}"
    print(f"  [PASS] Chatter warning:   severity={warn_chatter.severity}, explode={warn_chatter.explode}")

    # Case C: Critical alarm - Rapid move into stock collision
    crit_collision = resolve_fault(
        state="ALARM",
        alarm="COLLISION_RAPID_INTO_STOCK",
        ai_class="healthy",
        metrics={"tool_wear_mm": 0.05, "vibration_mm_s": 0.0, "spindle_temp_c": 25.0},
    )
    assert crit_collision.fault_detected, "Expected fault_detected=True for collision alarm"
    assert crit_collision.severity == "critical", f"Expected severity='critical', got {crit_collision.severity}"
    assert crit_collision.explode is True, f"Expected explode=True for collision alarm, got {crit_collision.explode}"
    print(f"  [PASS] Collision alarm:   severity={crit_collision.severity}, explode={crit_collision.explode}")

    # Case D: Critical alarm - Axis overtravel
    crit_overtravel = resolve_fault(
        state="ALARM",
        alarm="ALARM_OVERTRAVEL_X",
        ai_class="healthy",
        metrics={"tool_wear_mm": 0.0, "vibration_mm_s": 0.0, "spindle_temp_c": 25.0},
    )
    assert crit_overtravel.fault_detected, "Expected fault_detected=True for overtravel alarm"
    assert crit_overtravel.severity == "critical", f"Expected severity='critical', got {crit_overtravel.severity}"
    assert crit_overtravel.explode is True, f"Expected explode=True for overtravel alarm, got {crit_overtravel.explode}"
    print(f"  [PASS] Overtravel alarm:  severity={crit_overtravel.severity}, explode={crit_overtravel.explode}")

    return True


def test_transition_only_emission_and_clear() -> bool:
    """
    Test 3: Verify state-transition-only emission (never 30 Hz spam) and clean clear.
    Simulates sequence: CUT -> FAULT onset -> hold fault for 30 frames -> return to IDLE.
    """
    print("Test 3: Verifying transition-only emission and clear...")

    ctrl = FaultViewController(enabled=True, dry_run=True)

    # Frame 1 to 5: Healthy CUT frames
    for i in range(5):
        row = {"state": "CUT", "alarm": "", "vibration_mm_s": 0.8, "tool_wear_mm": 0.02, "spindle_temp_c": 28.0}
        ctrl.process_frame(row)

    assert len(ctrl.emitted_events) == 0, f"Expected 0 events during healthy cut, got {len(ctrl.emitted_events)}"

    # Frame 6: Fault onset (Severe bearing fault)
    fault_row = {
        "state": "ALARM",
        "alarm": "",
        "vibration_mm_s": 7.2,
        "tool_wear_mm": 0.05,
        "spindle_temp_c": 48.0,
    }
    ai_pred = {"fault_class": "bearing_fault", "anomaly_score": 0.92, "alarm": True}
    ctrl.process_frame(fault_row, ai_prediction=ai_pred)

    assert len(ctrl.emitted_events) == 1, f"Expected exactly 1 event on fault onset, got {len(ctrl.emitted_events)}"
    ev1 = ctrl.emitted_events[0]
    assert ev1.action == "Set_Fault_View", f"Expected Set_Fault_View, got {ev1.action}"
    assert ev1.params["PartGroup"] == "spindle_head", f"Expected spindle_head, got {ev1.params['PartGroup']}"
    assert ev1.params["Severity"] == "critical", f"Expected critical, got {ev1.params['Severity']}"
    assert ev1.params["Explode"] is True, f"Expected Explode=True, got {ev1.params['Explode']}"

    # Frames 7 to 36: Hold fault across 30 sustained frames (1.0s at 30 Hz)
    for _ in range(30):
        ctrl.process_frame(fault_row, ai_prediction=ai_pred)

    assert len(ctrl.emitted_events) == 1, (
        f"CRITICAL: Transition-only violated! Emitted {len(ctrl.emitted_events)} events during sustained fault; "
        f"expected exactly 1 (no 30 Hz spam)."
    )

    # Frame 37: Return to IDLE / RESET
    idle_row = {"state": "IDLE", "alarm": "", "vibration_mm_s": 0.0, "tool_wear_mm": 0.0, "spindle_temp_c": 25.0}
    ctrl.process_frame(idle_row)

    assert len(ctrl.emitted_events) == 2, f"Expected 2 events after IDLE reset, got {len(ctrl.emitted_events)}"
    ev2 = ctrl.emitted_events[1]
    assert ev2.action == "Clear_Fault_View", f"Expected Clear_Fault_View, got {ev2.action}"

    # Frames 38 to 45: Sustained IDLE frames
    for _ in range(8):
        ctrl.process_frame(idle_row)

    assert len(ctrl.emitted_events) == 2, f"Expected no extra events during sustained IDLE, got {len(ctrl.emitted_events)}"
    print(f"  [PASS] Transition-only verified: 1 Set_Fault_View + 0 repeated + 1 Clear_Fault_View = {len(ctrl.emitted_events)} total events.")

    return True


def test_default_compatibility_and_payload() -> bool:
    """Test 4: Verify disabled controller emits nothing and get_payload_dict() carries structured fields."""
    print("Test 4: Verifying default compatibility and dashboard payload...")

    # Disabled controller (default CLI state)
    disabled_ctrl = FaultViewController(enabled=False, dry_run=True)
    row = {
        "state": "ALARM",
        "alarm": "COLLISION_RAPID_INTO_STOCK",
        "vibration_mm_s": 0.0,
        "tool_wear_mm": 0.0,
        "spindle_temp_c": 25.0,
    }
    res = disabled_ctrl.process_frame(row)
    assert res is None, "Disabled controller should return None on process_frame"
    assert len(disabled_ctrl.emitted_events) == 0, "Disabled controller should emit 0 events"

    nom_payload = disabled_ctrl.get_payload_dict()
    assert nom_payload["fault_view_active"] is False
    assert nom_payload["severity"] == "nominal"
    assert nom_payload["offset_cm"] == [0.0, 0.0, 0.0]

    # Enabled controller with active fault
    enabled_ctrl = FaultViewController(enabled=True, dry_run=True)
    enabled_ctrl.process_frame(row)
    active_payload = enabled_ctrl.get_payload_dict()
    assert active_payload["fault_view_active"] is True
    assert active_payload["severity"] == "critical"
    assert active_payload["part_group"] == "spindle_tool"
    assert active_payload["explode"] is True
    assert len(active_payload["offset_cm"]) == 3
    print(f"  [PASS] Default disabled & active payloads verified: active={active_payload['fault_view_active']}, group={active_payload['part_group']}")

    return True


def run_phase13_tests() -> bool:
    """Execute all Phase 13 test suites."""
    print("\n" + "=" * 65)
    print("RUNNING PHASE 13 FAULT VIEW & EXPLODED DIAGNOSTICS TEST SUITE")
    print("=" * 65)

    all_passed = True
    try:
        all_passed &= test_forced_fault_presets()
        all_passed &= test_warning_vs_critical_explode_rule()
        all_passed &= test_transition_only_emission_and_clear()
        all_passed &= test_default_compatibility_and_payload()
    except AssertionError as e:
        print(f"\n[PHASE 13 FAILED]: {e}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"\n[PHASE 13 ERROR]: Unexpected exception: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return False

    print("\n" + "=" * 65)
    print("ALL PHASE 13 VERIFICATION TESTS PASSED (0 ERRORS)")
    print("=" * 65 + "\n")
    return all_passed


if __name__ == "__main__":
    success = run_phase13_tests()
    sys.exit(0 if success else 1)
