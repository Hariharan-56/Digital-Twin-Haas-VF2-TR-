"""
Haas VF-2TR Digital Twin - Fault-to-Part Group Diagnostic Mapping Engine
========================================================================

HONESTY NOTE:
-------------
This diagnosis is a rule-based lookup from simulated AI classifications,
alarm codes, and physical telemetry thresholds to top-level CAD part groups.
Internal sub-components (such as individual spindle bearings, internal seals,
or specific ballscrews) are not modeled separately in the CAD hierarchy, so
highlighting and exploded isolation operate strictly at the part-group level.

Feature E: Fault View & Exploded Diagnostics (--fault-view)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_FILE = Path(__file__).resolve().parent / "fault_offsets.json"

# Default fallback config in case fault_offsets.json is missing or corrupted
DEFAULT_CONFIG: Dict[str, Any] = {
    "materials": {
        "critical_color_rgba": [0.95, 0.08, 0.05, 1.0],
        "warning_color_rgba": [1.0, 0.78, 0.05, 1.0],
        "nominal_color_rgba": [0.35, 0.37, 0.40, 1.0],
        "pulse_hz": 2.0,
        "emissive_min": 2.5,
        "emissive_max": 8.0,
        "dim_brightness": 0.25,
    },
    "part_groups": {
        "base_castings": {"components": ["VF2_01_Base"], "direction": [0.0, 0.0, -1.0], "distance_cm": 35.0},
        "saddle": {"components": ["37-0059-DEF"], "direction": [0.0, 1.0, 0.0], "distance_cm": 45.0},
        "table": {"components": ["37-0281-DEF"], "direction": [0.0, 1.0, 0.0], "distance_cm": 70.0},
        "trunnion": {"components": ["SM_RotaryBody", "SM_Trunnion", "SM_160mmPlatter"], "direction": [0.0, 1.0, 0.15], "distance_cm": 95.0},
        "spindle_head": {"components": ["37-2091-DEF-4"], "direction": [0.0, 0.0, 1.0], "distance_cm": 65.0},
        "spindle_tool": {"components": ["40T_Spindle_37-4212"], "direction": [0.0, 0.25, 1.0], "distance_cm": 90.0},
        "coolant_nozzle": {"components": ["HAAS-P-COOL"], "direction": [1.0, 0.2, 0.2], "distance_cm": 55.0},
        "doors": {"components": ["37-0400-LEFT_DOOR", "37-0400-RIGHT_DOOR", "37-0400-SIDE_DOORS-main"], "direction": [0.0, 1.0, 0.1], "distance_cm": 85.0},
        "main_enclosure": {"components": ["37-0400-DEF-main", "AIR-CABIN_CLOSED", "10000064525_defeature", "ELECTIRCAL_CABINET_DOOR_CLOSED", "10000095056_defeature", "ENCLOSURE_EXHAUST_SYSTEM"], "direction": [0.0, -0.35, 1.0], "distance_cm": 80.0},
        "pendant": {"components": ["Pendant_body", "Pendant_storage"], "direction": [1.0, 0.2, 0.0], "distance_cm": 75.0},
        "tool_changer": {"components": ["37-3531-DEF", "37-3531-ARM-DEF_001"], "direction": [-1.0, 0.0, 0.1], "distance_cm": 75.0},
        "chip_conveyor": {"components": ["CONV-HOLDER-VF-SM", "CONV-SHELF-VF-SM"], "direction": [-1.0, 0.25, -0.1], "distance_cm": 65.0},
    },
}


def load_fault_offsets_config() -> Dict[str, Any]:
    """Load fault explode offsets and shader configuration from fault_offsets.json."""
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return DEFAULT_CONFIG


@dataclass
class DiagnosticResult:
    """Diagnostic outcome resolved from simulated telemetry and fault conditions."""
    fault_detected: bool
    part_group: str
    primary_component: str
    secondary_components: List[str] = field(default_factory=list)
    severity: str = "nominal"  # "critical", "warning", or "nominal"
    explode: bool = False
    fault_code: str = ""
    description: str = ""
    pulse_hz: float = 0.0
    color_rgba: List[float] = field(default_factory=lambda: [0.35, 0.37, 0.40, 1.0])
    emissive_min: float = 0.0
    emissive_max: float = 0.0
    direction: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    distance_cm: float = 0.0
    camera_offset_cm: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# 5 Standard Forced-Fault Presets for Testing & Demonstrations
FORCED_FAULT_PRESETS: Dict[str, Dict[str, Any]] = {
    "bearing": {
        "part_group": "spindle_head",
        "primary_component": "37-2091-DEF-4",
        "secondary_components": ["40T_Spindle_37-4212"],
        "severity": "critical",
        "explode": True,
        "fault_code": "AI_BEARING_DEGRADATION",
        "description": "Spindle bearing cage/race defect (severe 6.8 mm/s vibration and acoustic chatter harmonics).",
    },
    "worn_tool": {
        "part_group": "spindle_tool",
        "primary_component": "40T_Spindle_37-4212",
        "secondary_components": ["37-2091-DEF-4"],
        "severity": "critical",
        "explode": True,
        "fault_code": "TOOL_LIFE_EXCEEDED_ATC_REQ",
        "description": "Tool flank wear VB >= 0.35 mm exceeded threshold; tool replacement required.",
    },
    "coolant": {
        "part_group": "coolant_nozzle",
        "primary_component": "HAAS-P-COOL",
        "secondary_components": [],
        "severity": "critical",
        "explode": True,
        "fault_code": "AI_COOLANT_STARVATION",
        "description": "Coolant pump starvation or nozzle blockage; thermal dissipation collapsed.",
    },
    "collision": {
        "part_group": "spindle_tool",
        "primary_component": "40T_Spindle_37-4212",
        "secondary_components": ["37-2091-DEF-4"],
        "severity": "critical",
        "explode": True,
        "fault_code": "COLLISION_RAPID_INTO_STOCK",
        "description": "G00 rapid traverse into stock material with non-zero cutting engagement.",
    },
    "overtravel": {
        "part_group": "table",
        "primary_component": "37-0281-DEF",
        "secondary_components": ["37-0059-DEF"],
        "severity": "critical",
        "explode": True,
        "fault_code": "ALARM_OVERTRAVEL_X",
        "description": "X-axis hardware limit switch exceeded travel boundary [-38.1, +38.1] cm.",
    },
}


def resolve_fault(
    state: str = "IDLE",
    alarm: str = "",
    ai_class: str = "healthy",
    metrics: Optional[Dict[str, Any]] = None,
    forced_fault: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
) -> DiagnosticResult:
    """
    Resolve machine state, alarms, AI fault classifications, and physical telemetry
    into a structured DiagnosticResult targeting the appropriate CAD part group.

    Parameters:
    -----------
    state : str
        Machine state ('IDLE', 'RUN', 'CUT', 'ALARM', 'DONE', etc.)
    alarm : str
        Alarm / warning string (e.g. 'COLLISION_RAPID_INTO_STOCK', 'ALARM_OVERTRAVEL_X',
        'WARN_TOOL_WEAR_HIGH', 'WARN_CHATTER_DETECTED', etc.)
    ai_class : str
        AI classification ('healthy', 'worn_tool', 'bearing_fault', 'coolant_fault')
    metrics : dict, optional
        Physical metrics such as {'tool_wear_mm': 0.32, 'vibration_mm_s': 6.2, 'spindle_temp_c': 58.0}
    forced_fault : str, optional
        Override key ('bearing', 'worn_tool', 'coolant', 'collision', 'overtravel')
    config : dict, optional
        Loaded fault_offsets.json configuration
    """
    cfg = config or load_fault_offsets_config()
    mat_cfg = cfg.get("materials", DEFAULT_CONFIG["materials"])
    groups_cfg = cfg.get("part_groups", DEFAULT_CONFIG["part_groups"])

    # 1. Check for Forced Fault Presets
    if forced_fault and forced_fault.lower() in FORCED_FAULT_PRESETS:
        ff = FORCED_FAULT_PRESETS[forced_fault.lower()]
        p_group = ff["part_group"]
        grp_data = groups_cfg.get(p_group, {})
        return DiagnosticResult(
            fault_detected=True,
            part_group=p_group,
            primary_component=ff["primary_component"],
            secondary_components=ff.get("secondary_components", []),
            severity=ff["severity"],
            explode=ff["explode"],
            fault_code=ff["fault_code"],
            description=ff["description"],
            pulse_hz=mat_cfg.get("pulse_hz", 2.0),
            color_rgba=mat_cfg.get("critical_color_rgba", [0.95, 0.08, 0.05, 1.0]),
            emissive_min=mat_cfg.get("emissive_min", 2.5),
            emissive_max=mat_cfg.get("emissive_max", 8.0),
            direction=grp_data.get("direction", [0.0, 0.0, 1.0]),
            distance_cm=grp_data.get("distance_cm", 60.0),
            camera_offset_cm=grp_data.get("camera_offset_cm", [70.0, 90.0, 110.0]),
        )

    m = metrics or {}
    vibration = float(m.get("vibration_mm_s", 0.0))
    wear_mm = float(m.get("tool_wear_mm", 0.0))
    temp_c = float(m.get("spindle_temp_c", 22.0))
    is_alarm_state = state.upper() == "ALARM"
    alarm_str = (alarm or "").strip().upper()
    ai_str = (ai_class or "healthy").strip().lower()

    target_group: Optional[str] = None
    prim_comp: str = ""
    sec_comps: List[str] = []
    severity: str = "nominal"
    explode: bool = False
    fault_code: str = ""
    desc: str = ""

    # 2. Priority A: Hardware Alarms & Physical Collisions (Critical -> Explode)
    if "COLLISION" in alarm_str:
        target_group = "spindle_tool"
        prim_comp = "40T_Spindle_37-4212"
        sec_comps = ["37-2091-DEF-4"]
        severity = "critical"
        explode = True
        fault_code = alarm_str
        desc = "Severe machine collision detected; immediate spindle stop and exploded inspection engaged."
    elif "OVERTRAVEL_X" in alarm_str:
        target_group = "table"
        prim_comp = "37-0281-DEF"
        sec_comps = ["37-0059-DEF"]
        severity = "critical"
        explode = True
        fault_code = alarm_str
        desc = "X-axis over-travel limit switch triggered."
    elif "OVERTRAVEL_Y" in alarm_str:
        target_group = "saddle"
        prim_comp = "37-0059-DEF"
        sec_comps = []
        severity = "critical"
        explode = True
        fault_code = alarm_str
        desc = "Y-axis over-travel limit switch triggered."
    elif "OVERTRAVEL_Z" in alarm_str:
        target_group = "spindle_head"
        prim_comp = "37-2091-DEF-4"
        sec_comps = ["40T_Spindle_37-4212"]
        severity = "critical"
        explode = True
        fault_code = alarm_str
        desc = "Z-axis over-travel limit switch triggered."
    elif "OVERTRAVEL_A" in alarm_str or "OVERTRAVEL_C" in alarm_str:
        target_group = "trunnion"
        prim_comp = "SM_RotaryBody"
        sec_comps = ["SM_Trunnion", "SM_160mmPlatter"]
        severity = "critical"
        explode = True
        fault_code = alarm_str
        desc = "TR160 Rotary trunnion rotary axis limit switch triggered."

    # 3. Priority B: Tool Wear & Chatter Alarms
    elif "TOOL_LIFE_EXCEEDED" in alarm_str or wear_mm >= 0.35:
        target_group = "spindle_tool"
        prim_comp = "40T_Spindle_37-4212"
        sec_comps = ["37-2091-DEF-4"]
        severity = "critical" if is_alarm_state or wear_mm >= 0.35 else "warning"
        explode = is_alarm_state or wear_mm >= 0.35
        fault_code = "TOOL_LIFE_EXCEEDED_ATC_REQ" if wear_mm >= 0.35 else alarm_str
        desc = f"Tool life depleted (flank wear {wear_mm:.3f} mm >= 0.35 mm limit); ATC tool replacement required."
    elif "WARN_TOOL_WEAR_HIGH" in alarm_str or wear_mm >= 0.25:
        target_group = "spindle_tool"
        prim_comp = "40T_Spindle_37-4212"
        sec_comps = ["37-2091-DEF-4"]
        severity = "warning"
        explode = False
        fault_code = "WARN_TOOL_WEAR_HIGH"
        desc = f"Elevated tool flank wear detected ({wear_mm:.3f} mm); approaching replacement threshold."
    elif "WARN_CHATTER_DETECTED" in alarm_str:
        target_group = "spindle_tool"
        prim_comp = "40T_Spindle_37-4212"
        sec_comps = ["37-2091-DEF-4"]
        severity = "warning"
        explode = False
        fault_code = "WARN_CHATTER_DETECTED"
        desc = "Regenerative acoustic and vibration chatter detected during cutting pass."

    # 4. Priority C: AI Fault Classifications & Physical Anomaly Thresholds
    elif ai_str == "bearing_fault" or vibration >= 6.0:
        target_group = "spindle_head"
        prim_comp = "37-2091-DEF-4"
        sec_comps = ["40T_Spindle_37-4212"]
        is_crit = is_alarm_state or vibration >= 6.0
        severity = "critical" if is_crit else "warning"
        explode = is_crit
        fault_code = "AI_BEARING_FAULT"
        desc = f"Spindle bearing defect diagnosed (vibration {vibration:.2f} mm/s, acoustic high-frequency peaks)."
    elif ai_str == "coolant_fault" or (temp_c >= 55.0 and "coolant" in ai_str):
        target_group = "coolant_nozzle"
        prim_comp = "HAAS-P-COOL"
        sec_comps = []
        is_crit = is_alarm_state or temp_c >= 65.0
        severity = "critical" if is_crit else "warning"
        explode = is_crit
        fault_code = "AI_COOLANT_FAULT"
        desc = f"Coolant delivery failure or nozzle obstruction (spindle temperature {temp_c:.1f} °C)."
    elif ai_str == "worn_tool":
        target_group = "spindle_tool"
        prim_comp = "40T_Spindle_37-4212"
        sec_comps = ["37-2091-DEF-4"]
        severity = "warning"
        explode = False
        fault_code = "AI_WORN_TOOL"
        desc = "AI model classified tool state as worn based on cutting force and load signatures."
    elif temp_c >= 55.0:
        target_group = "spindle_head"
        prim_comp = "37-2091-DEF-4"
        sec_comps = ["40T_Spindle_37-4212"]
        severity = "warning"
        explode = False
        fault_code = "WARN_THERMAL_DRIFT"
        desc = f"Elevated spindle head temperature ({temp_c:.1f} °C); potential thermal expansion drift."

    # 5. Nominal / Healthy Condition
    if target_group is None:
        return DiagnosticResult(
            fault_detected=False,
            part_group="none",
            primary_component="none",
            severity="nominal",
            explode=False,
            fault_code="",
            description="Machine operating within nominal tolerances.",
            pulse_hz=0.0,
            color_rgba=mat_cfg.get("nominal_color_rgba", [0.35, 0.37, 0.40, 1.0]),
            emissive_min=0.0,
            emissive_max=0.0,
            direction=[0.0, 0.0, 0.0],
            distance_cm=0.0,
            camera_offset_cm=[0.0, 0.0, 0.0],
        )

    # Resolve geometry and color from config
    grp_data = groups_cfg.get(target_group, {})
    if not prim_comp and grp_data.get("components"):
        prim_comp = grp_data["components"][0]

    color = mat_cfg.get("critical_color_rgba", [0.95, 0.08, 0.05, 1.0]) if severity == "critical" else mat_cfg.get("warning_color_rgba", [1.0, 0.78, 0.05, 1.0])
    pulse = mat_cfg.get("pulse_hz", 2.0) if severity in ("critical", "warning") else 0.0
    e_min = mat_cfg.get("emissive_min", 2.5) if severity == "critical" else 1.0
    e_max = mat_cfg.get("emissive_max", 8.0) if severity == "critical" else 3.5

    return DiagnosticResult(
        fault_detected=True,
        part_group=target_group,
        primary_component=prim_comp,
        secondary_components=sec_comps,
        severity=severity,
        explode=explode,
        fault_code=fault_code,
        description=desc,
        pulse_hz=pulse,
        color_rgba=color,
        emissive_min=e_min,
        emissive_max=e_max,
        direction=grp_data.get("direction", [0.0, 0.0, 1.0]),
        distance_cm=grp_data.get("distance_cm", 60.0),
        camera_offset_cm=grp_data.get("camera_offset_cm", [70.0, 90.0, 110.0]),
    )


def list_supported_faults() -> List[str]:
    """Return list of supported forced fault preset keys."""
    return list(FORCED_FAULT_PRESETS.keys())
