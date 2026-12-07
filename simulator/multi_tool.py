#!/usr/bin/env python3
"""multi_tool.py - Multi-Tool Registry & Flank Wear Isolation Manager for Haas VF-2TR Digital Twin.

Manages CNC carousel tool pockets, active tool geometries, independent tool flank wear tracking,
and automated tool changer (ATC) swaps between roughing and finishing cycles.

Supported Tool Pockets:
  - T01 (ROUGH_FLAT_12MM):
      * 12.0 mm diameter 4-flute flat endmill with corner radius r_eps = 0.8 mm
      * Optimized for bulk material removal (heavy roughing passes)
      * Cutting force factor: 1.0, Wear rate factor: 1.15
      * Stage: "ROUGHING"
  - T02 (FINISH_BALL_8MM):
      * 8.0 mm diameter 4-flute ball-nose endmill with corner radius r_eps = 4.0 mm
      * Optimized for fine surface finish and contouring (ISO N7 QA finish)
      * Cutting force factor: 0.85, Wear rate factor: 0.65
      * Stage: "FINISHING"
"""

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple, Any


@dataclass
class ToolSpec:
    tool_id: int
    name: str
    tool_type: str                  # "FLAT_ENDMILL", "BALL_NOSE", etc.
    diameter_mm: float
    flutes: int
    corner_radius_mm: float         # r_eps (mm) for kinematic surface roughness
    cutting_force_factor: float = 1.0
    wear_rate_factor: float = 1.0
    stage: str = "ROUGHING"

    @property
    def tool_code(self) -> str:
        return f"T{self.tool_id:02d}"


DEFAULT_TOOL_REGISTRY: Dict[int, ToolSpec] = {
    1: ToolSpec(
        tool_id=1,
        name="12mm Flat Endmill",
        tool_type="FLAT_ENDMILL",
        diameter_mm=12.0,
        flutes=4,
        corner_radius_mm=0.8,
        cutting_force_factor=1.0,
        wear_rate_factor=1.15,
        stage="ROUGHING",
    ),
    2: ToolSpec(
        tool_id=2,
        name="8mm Ball-Nose Endmill",
        tool_type="BALL_NOSE",
        diameter_mm=8.0,
        flutes=4,
        corner_radius_mm=4.0,
        cutting_force_factor=0.85,
        wear_rate_factor=0.65,
        stage="FINISHING",
    ),
}


class MultiToolManager:
    """Manages multi-tool carousel pockets, independent wear states, and ATC swaps."""

    def __init__(self, tools: Optional[Dict[int, ToolSpec]] = None, initial_tool_id: int = 1):
        self.tools: Dict[int, ToolSpec] = dict(tools or DEFAULT_TOOL_REGISTRY)
        self.active_tool_id: int = initial_tool_id if initial_tool_id in self.tools else 1
        self.pending_tool_id: Optional[int] = None
        self.wear_by_tool: Dict[int, float] = {tid: 0.0 for tid in self.tools}
        self.rul_by_tool: Dict[int, float] = {tid: 240.0 for tid in self.tools}
        self.stage_durations: Dict[str, float] = {
            "ROUGHING": 0.0,
            "FINISHING": 0.0,
            "TOOL_CHANGE": 0.0,
        }
        self.m06_tool_changes: int = 0
        self.total_m06_commands: int = 0

    def get_tool(self, tool_id: Optional[int] = None) -> ToolSpec:
        tid = self.active_tool_id if tool_id is None else tool_id
        if tid not in self.tools:
            return self.tools[1]
        return self.tools[tid]

    def get_active_tool(self) -> ToolSpec:
        return self.get_tool(self.active_tool_id)

    def get_active_tool_code(self) -> str:
        return self.get_active_tool().tool_code

    def get_stage(self) -> str:
        return self.get_active_tool().stage

    def select_tool(self, tool_id: int):
        """Pre-selects tool pocket (called upon G-code T<nn> word)."""
        self.pending_tool_id = int(tool_id)

    def change_tool(self, target_tool_id: Optional[int] = None) -> Tuple[ToolSpec, bool]:
        """
        Executes M06 tool change.
        Returns:
            (new_active_tool, did_swap: bool)
        """
        self.total_m06_commands += 1
        tid = target_tool_id if target_tool_id is not None else self.pending_tool_id
        if tid is None:
            tid = self.active_tool_id

        did_swap = (tid != self.active_tool_id)
        if did_swap:
            self.m06_tool_changes += 1
            if tid in self.tools:
                self.active_tool_id = tid
            else:
                self.tools[tid] = ToolSpec(
                    tool_id=tid,
                    name=f"Tool {tid}",
                    tool_type="UNKNOWN",
                    diameter_mm=10.0,
                    flutes=4,
                    corner_radius_mm=0.8,
                    cutting_force_factor=1.0,
                    wear_rate_factor=1.0,
                    stage="FINISHING" if tid > 1 else "ROUGHING"
                )
                self.wear_by_tool[tid] = 0.0
                self.rul_by_tool[tid] = 240.0
            self.active_tool_id = tid

        self.pending_tool_id = None
        return self.get_active_tool(), did_swap

    def update_wear(self, dt: float, d_wear_base: float) -> float:
        """Applies wear to the active tool scaled by wear_rate_factor."""
        tool = self.get_active_tool()
        d_wear = d_wear_base * tool.wear_rate_factor
        cur_wear = self.wear_by_tool.get(self.active_tool_id, 0.0) + d_wear
        self.wear_by_tool[self.active_tool_id] = cur_wear
        rul = max(0.0, 240.0 * (1.0 - cur_wear / 0.30))
        self.rul_by_tool[self.active_tool_id] = rul
        return cur_wear

    def record_stage_time(self, stage: str, dt: float):
        st = stage.upper()
        if st not in self.stage_durations:
            self.stage_durations[st] = 0.0
        self.stage_durations[st] += dt

    def get_summary(self) -> dict:
        return {
            "active_tool": self.get_active_tool_code(),
            "active_tool_name": self.get_active_tool().name,
            "m06_tool_changes": self.m06_tool_changes,
            "roughing_time_s": round(self.stage_durations.get("ROUGHING", 0.0), 2),
            "finishing_time_s": round(self.stage_durations.get("FINISHING", 0.0), 2),
            "tool_wear_summary": {
                f"T{tid:02d}": {
                    "name": self.tools[tid].name,
                    "type": self.tools[tid].tool_type,
                    "wear_mm": round(self.wear_by_tool.get(tid, 0.0), 4),
                    "rul_min": round(self.rul_by_tool.get(tid, 240.0), 2),
                    "corner_radius_mm": self.tools[tid].corner_radius_mm,
                    "diameter_mm": self.tools[tid].diameter_mm
                }
                for tid in sorted(self.tools.keys())
            }
        }
