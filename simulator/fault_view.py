"""
Haas VF-2TR Digital Twin - Event-Driven Fault View Dispatcher
============================================================

HONESTY NOTE:
-------------
Fault-to-part mapping is a rule-based diagnostic lookup from simulated AI
classifications, physical telemetry thresholds, and alarm codes to top-level CAD
part groups. Internal sub-components (such as individual spindle bearings,
ballscrew nuts, or internal seals) are not modeled separately in the CAD hierarchy,
so highlighting and exploded isolation operate strictly at the part-group level.

Feature E: Fault View & Exploded Diagnostics (--fault-view)
"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from fault_map import resolve_fault, DiagnosticResult, FORCED_FAULT_PRESETS, load_fault_offsets_config
except ImportError:
    from simulator.fault_map import resolve_fault, DiagnosticResult, FORCED_FAULT_PRESETS, load_fault_offsets_config


@dataclass
class FaultViewEvent:
    """Record of an emitted fault view command for auditing and offline testing."""
    action: str  # "Set_Fault_View" or "Clear_Fault_View"
    params: Dict[str, Any]
    timestamp: float = 0.0


class FaultViewController:
    """
    Event-driven controller for Haas VF-2TR 3D Exploded Fault Diagnostics.

    Key Behaviors:
    - Transition-Only Emission: Emits Set_Fault_View or Clear_Fault_View ONLY on
      state transitions (never 30 Hz spam).
    - Non-Blocking Dispatch: Asynchronous worker thread sends Unreal Remote Control
      calls without stalling the 30 Hz machine streaming loop.
    - Graceful Tolerance: Ignores HTTP 400/404 if Unreal Blueprint functions are not
      yet compiled.
    - Dashboard Integration: Exposes get_payload_dict() for telemetry stream.
    """

    def __init__(
        self,
        enabled: bool = False,
        forced_fault: Optional[str] = None,
        client: Any = None,
        actor_path: Optional[str] = None,
        dry_run: bool = False,
    ):
        self.enabled = bool(enabled)
        self.forced_fault = forced_fault.lower().strip() if forced_fault else None
        self.client = client
        self.actor_path = actor_path
        self.dry_run = dry_run or (client is None)

        self.offsets_cfg = load_fault_offsets_config()

        # (active: bool, fault_code: str, part_group: str, severity: str, explode: bool)
        self._last_signature: Optional[Tuple[bool, str, str, str, bool]] = None
        self._current_result: Optional[DiagnosticResult] = None
        self._fault_active: bool = False

        # Audit history of emitted events (useful for tests and offline verification)
        self.emitted_events: List[FaultViewEvent] = []

        # Background async worker queue
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._worker_thread = threading.Thread(target=self._dispatch_worker, daemon=True)
        self._worker_thread.start()

    def process_frame(
        self,
        row: Dict[str, Any],
        ai_prediction: Optional[Dict[str, Any]] = None,
        forced_fault_override: Optional[str] = None,
    ) -> Optional[DiagnosticResult]:
        """
        Evaluate current frame telemetry and dispatch Set_Fault_View / Clear_Fault_View
        only on state signature transitions.
        """
        if not self.enabled and not forced_fault_override and not self.forced_fault:
            return None

        state = str(row.get("state", "IDLE"))
        alarm = str(row.get("alarm", row.get("alert", "")))
        ai_class = "healthy"
        if ai_prediction:
            ai_class = str(ai_prediction.get("fault_class", "healthy"))

        metrics = {
            "vibration_mm_s": float(row.get("vibration_mm_s", row.get("vib_mm_s", 0.0))),
            "tool_wear_mm": float(row.get("tool_wear_mm", row.get("wear_mm", 0.0))),
            "spindle_temp_c": float(row.get("spindle_temp_c", row.get("temp_c", 25.0))),
        }

        active_forced = forced_fault_override or self.forced_fault
        diag_res = resolve_fault(
            state=state,
            alarm=alarm,
            ai_class=ai_class,
            metrics=metrics,
            forced_fault=active_forced,
            config=self.offsets_cfg,
        )
        self._current_result = diag_res

        # If state transitioned to IDLE or DONE with no forced fault, clear active fault
        is_idle_done = state.upper() in ("IDLE", "DONE") and not active_forced
        if is_idle_done:
            sig = (False, "", "none", "nominal", False)
        else:
            sig = (
                diag_res.fault_detected,
                diag_res.fault_code,
                diag_res.part_group,
                diag_res.severity,
                diag_res.explode,
            )

        # Detect transition
        if sig != self._last_signature:
            was_active = self._fault_active
            is_active = sig[0] and sig[3] in ("critical", "warning")

            if is_active:
                # Fault activated or changed
                self._emit_set_fault_view(diag_res)
                self._fault_active = True
            elif was_active:
                # Transitioned from active fault back to healthy / IDLE
                self._emit_clear_fault_view()
                self._fault_active = False

            self._last_signature = sig

        return diag_res

    def clear(self, force: bool = False):
        """Explicitly clear fault view and restore nominal machine appearance."""
        if self._fault_active or force:
            self._emit_clear_fault_view()
            self._fault_active = False
            self._last_signature = (False, "", "none", "nominal", False)
            self._current_result = None

    def _emit_set_fault_view(self, res: DiagnosticResult):
        """Queue non-blocking Set_Fault_View RPC call."""
        # Calculate Cartesian explode offset in cm: direction * distance_cm
        dx, dy, dz = res.direction
        dist = res.distance_cm
        offset_cm = [round(dx * dist, 2), round(dy * dist, 2), round(dz * dist, 2)]

        params = {
            "FaultCode": res.fault_code,
            "PartGroup": res.part_group,
            "Severity": res.severity,
            "LabelText": res.description,
            "Explode": res.explode,
            "DirectionX": float(dx),
            "DirectionY": float(dy),
            "DirectionZ": float(dz),
            "DistanceCm": float(dist),
            "OffsetX": offset_cm[0],
            "OffsetY": offset_cm[1],
            "OffsetZ": offset_cm[2],
        }

        event = FaultViewEvent(action="Set_Fault_View", params=params)
        self.emitted_events.append(event)
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            pass

    def _emit_clear_fault_view(self):
        """Queue non-blocking Clear_Fault_View RPC call."""
        params: Dict[str, Any] = {}
        event = FaultViewEvent(action="Clear_Fault_View", params=params)
        self.emitted_events.append(event)
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            pass

    def _dispatch_worker(self):
        """Worker thread executing HTTP calls to Unreal Remote Control."""
        while True:
            event = self._queue.get()
            try:
                if self.client is not None and self.actor_path and not self.dry_run:
                    self.client.call_single(self.actor_path, event.action, event.params)
            except Exception:
                # Non-fatal: gracefully ignore if Unreal is offline or RPC is not compiled
                pass
            finally:
                self._queue.task_done()

    def get_payload_dict(self) -> Dict[str, Any]:
        """
        Return structured dictionary representation for telemetry streaming
        and Web Dashboard payload.
        """
        res = self._current_result
        if res is None or not res.fault_detected:
            return {
                "fault_view_active": False,
                "fault_code": "",
                "part_group": "none",
                "severity": "nominal",
                "label_text": "Nominal operation",
                "explode": False,
                "offset_cm": [0.0, 0.0, 0.0],
            }

        dx, dy, dz = res.direction
        dist = res.distance_cm
        return {
            "fault_view_active": bool(self._fault_active or (res.severity in ("critical", "warning"))),
            "fault_code": str(res.fault_code),
            "part_group": str(res.part_group),
            "severity": str(res.severity),
            "label_text": str(res.description),
            "explode": bool(res.explode),
            "offset_cm": [round(dx * dist, 2), round(dy * dist, 2), round(dz * dist, 2)],
        }
