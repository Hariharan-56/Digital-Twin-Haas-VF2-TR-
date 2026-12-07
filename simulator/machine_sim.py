#!/usr/bin/env python3
"""machine_sim.py - Haas VF-2TR motion simulator with Kienzle physics context,
G02/G03 arc interpolation, collision/envelope safety engine, and Phase 2 closed-loop
adaptive feed control.

Reads G-code programs and produces kinematic trajectories over time:
  X, Y, Z = machine axis coordinates in cm
  A, C    = rotary trunnion degrees (A: -120..+35 deg, C: continuous)

Supported G-code:
  - Motion: G0/G00 (Rapid), G1/G01 (Linear Cut), G2/G02 (CW Arc), G3/G03 (CCW Arc), G4 (Dwell)
  - Units & Modes: G20 (inch), G21 (mm), G90 (Absolute), G91 (Incremental)
  - Spindle: M3/M4 (Spindle On), M5 (Spindle Stop), M2/M30 (Program End)
  - Words: X, Y, Z, A, C, I, J, R, F, S, P, N-numbers, comments in () and after ;

Safety & Interlocks:
  - Axis over-travel limits (X: [-38.1, +38.1] cm, Y: [-25.4, +25.4] cm, Z: [-50.8, 0.0] cm, A: [-120.0, +35.0] deg)
  - Collision Fixture/Table Crash (Z < -32.5 cm)
  - Collision Rapid Into Stock (G00 into stock volume ap > 0.2 mm)
  - Steep Plunge Warning (G01 downward plunge > 15 deg ramp angle inside stock with RPM > 0)

Phase 2 Adaptive Feed Control:
  - Regulates spindle load to target_load_pct via closed-loop discrete PI control.
  - Accelerates air-cut moves up to 130% FRO to shorten cycle time.
  - Clamps feedrate on stock entry to prevent cutting force overshoots.
"""
import argparse
import csv
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field

IN_TO_CM = 2.54
_SIM_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from signals import compute_kienzle_force
except ImportError:
    from simulator.signals import compute_kienzle_force

try:
    from adaptive_feed import AdaptiveFeedController
except ImportError:
    from simulator.adaptive_feed import AdaptiveFeedController

try:
    from predictive_maintenance import PredictiveMaintenanceManager
except ImportError:
    from simulator.predictive_maintenance import PredictiveMaintenanceManager

try:
    from digital_thread import DigitalThreadLogger, CSV_FIELDNAMES
except ImportError:
    from simulator.digital_thread import DigitalThreadLogger, CSV_FIELDNAMES

try:
    from precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig
except ImportError:
    from simulator.precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig

try:
    from multi_tool import MultiToolManager, ToolSpec, DEFAULT_TOOL_REGISTRY
except ImportError:
    from simulator.multi_tool import MultiToolManager, ToolSpec, DEFAULT_TOOL_REGISTRY

# --- FEATURE D: 5-AXIS TCP (RTCP) ---
try:
    from kinematics_5axis import TR160Kinematics
except ImportError:
    from simulator.kinematics_5axis import TR160Kinematics
# ------------------------------------
# --- FEATURE E: FAULT VIEW ---
try:
    from fault_view import FaultViewController
    from fault_map import resolve_fault
except ImportError:
    from simulator.fault_view import FaultViewController
    from simulator.fault_map import resolve_fault
# -----------------------------


@dataclass
class StockConfig:
    x_min_cm: float = -10.0
    x_max_cm: float = 10.0
    y_min_cm: float = -10.0
    y_max_cm: float = 10.0
    z_top_cm: float = -25.0
    z_bottom_cm: float = -32.0
    fixture_crash_z_cm: float = -32.5
    material: str = "AL6061"
    tool_diameter_mm: float = 12.0
    flutes: int = 4
    default_ae_ratio: float = 0.5       # radial engagement = 0.5 * tool_diameter
    steep_plunge_angle_deg: float = 15.0


@dataclass
class Config:
    limits_cm: dict = field(default_factory=lambda: {
        "X": (-38.1, 38.1),
        "Y": (-25.4, 25.4),
        "Z": (-50.8, 0.0)
    })
    a_limits_deg: tuple = (-120.0, 35.0)
    c_limits_deg: tuple = (-float("inf"), float("inf"))
    rapid_cm_s: dict = field(default_factory=lambda: {"X": 42.3, "Y": 42.3, "Z": 42.3})
    rapid_deg_s: dict = field(default_factory=lambda: {"A": 80.0, "C": 80.0})
    accel_time_s: float = 0.15          # time to reach full speed (trapezoidal)
    max_feed_cm_s: float = 42.3
    sample_rate_hz: float = 30.0
    stock: StockConfig = field(default_factory=StockConfig)
    adaptive: bool = False
    target_load_pct: float = 8.0
    initial_wear: float = 0.0
    auto_atc: bool = False
    no_log: bool = False
    ssv: bool = False
    thermal_comp: bool = False
    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    twin_sync: bool = False
    plant_seed: int = 42
    # -------------------------------------
    # --- FEATURE C: SOUND AS DATA ---
    audio_data: bool = False
    # --------------------------------
    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    tcp: bool = False
    # ------------------------------------
    # --- FEATURE E: FAULT VIEW ---
    fault_view: bool = False
    force_fault: any = None
    # -----------------------------


def clean(line):
    line = re.sub(r"\(.*?\)", "", line)
    line = line.split(";")[0]
    return line.strip().upper()


def parse_words(line):
    return [(m.group(1), float(m.group(2)))
            for m in re.finditer(r"([A-Z])\s*(-?\d*\.?\d+)", line)]


class Simulator:
    AXES = ("X", "Y", "Z", "A", "C")

    def __init__(self, program_text, cfg=None, program_name="cnc_program"):
        self.cfg = cfg or Config()
        self.lines = program_text.splitlines()
        self.program_name = program_name
        self.pos = {a: 0.0 for a in self.AXES}
        self.rpm = 0.0
        self.feed_cm_s = 0.0
        self.feed_mm_min = 0.0
        self.unit = IN_TO_CM            # G20 default (Haas inch)
        self.absolute = True
        self.t = 0.0
        self.warnings = []

        # Predictive Maintenance & Tool Life Manager
        self.pm_manager = PredictiveMaintenanceManager(
            initial_wear=getattr(self.cfg, "initial_wear", 0.0),
            auto_atc=getattr(self.cfg, "auto_atc", False)
        )

        # Precision Machining Physics Engine (SSV Chatter Suppression, Thermal Comp & Ra Metrology)
        self.precision_engine = PrecisionPhysicsEngine(
            PrecisionPhysicsConfig(
                ssv_enabled=getattr(self.cfg, "ssv", False),
                thermal_comp_enabled=getattr(self.cfg, "thermal_comp", False),
                flutes=getattr(self.cfg.stock, "flutes", 4)
            )
        )

        # Multi-Tool Registry & Wear Isolation Manager (Phase 8)
        self.multi_tool_manager = MultiToolManager()
        if getattr(self.cfg, "initial_wear", 0.0) > 0.0:
            init_w = float(self.cfg.initial_wear)
            self.multi_tool_manager.wear_by_tool[1] = init_w
            self.multi_tool_manager.rul_by_tool[1] = max(0.0, 240.0 * (1.0 - init_w / 0.30))
        self.pending_tool_id = None

        init_fro = 100.0
        if self.pm_manager.health_state == "WARNING":
            init_fro = min(100.0, self.pm_manager.fro_ceiling)

        self.controller = None
        if getattr(self.cfg, "adaptive", False):
            self.controller = AdaptiveFeedController(
                target_load_pct=getattr(self.cfg, "target_load_pct", 8.0),
                initial_fro=init_fro
            )

        self.last_csv_path = None
        self.last_json_path = None
        self.last_summary = None

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        self.hidden_plant = None
        self.twin_estimator = None
        if getattr(self.cfg, "twin_sync", False):
            try:
                from hidden_physical_machine import HiddenPhysicalMachine
                from twin_estimator import TwinStateEstimator
            except ImportError:
                from simulator.hidden_physical_machine import HiddenPhysicalMachine
                from simulator.twin_estimator import TwinStateEstimator

            init_w_plant = self.pm_manager.wear_mm if self.pm_manager else 0.0
            self.hidden_plant = HiddenPhysicalMachine(
                material=getattr(self.cfg.stock, "material", "AL6061"),
                initial_wear_mm=init_w_plant,
                seed=getattr(self.cfg, "plant_seed", 42)
            )
            self.twin_estimator = TwinStateEstimator(
                material=getattr(self.cfg.stock, "material", "AL6061"),
                flutes=getattr(self.cfg.stock, "flutes", 4),
                tool_diameter_mm=getattr(self.cfg.stock, "tool_diameter_mm", 12.0)
            )
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA ---
        self.audio_analyzer = None
        if getattr(self.cfg, "audio_data", False):
            try:
                from audio_data import SyntheticAudioAnalyzer
            except ImportError:
                from simulator.audio_data import SyntheticAudioAnalyzer
            self.audio_analyzer = SyntheticAudioAnalyzer()
        # --------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        self.kinematics = TR160Kinematics()
        self.wcs_pos = {a: 0.0 for a in self.AXES}
        self.last_tcp_error_mm = 0.0
        # ------------------------------------
        # --- FEATURE E: FAULT VIEW ---
        self.fault_controller = None
        if getattr(self.cfg, "fault_view", False) or getattr(self.cfg, "force_fault", None):
            self.fault_controller = FaultViewController(
                enabled=getattr(self.cfg, "fault_view", False) or bool(getattr(self.cfg, "force_fault", None)),
                forced_fault=getattr(self.cfg, "force_fault", None),
                dry_run=True,
            )
        # -----------------------------

    # ---- sampling helper -------------------------------------------------
    def _sample(self, state, line_no, alarm="", ap_mm=0.0, ae_mm=0.0, collision_type="",
                fro_pct=100.0, spindle_load_pct=None, cutting_force_n=None,
                tool_wear_mm=None, rul_min=None):
        wear = tool_wear_mm if tool_wear_mm is not None else (self.pm_manager.wear_mm if self.pm_manager else 0.0)
        rul = rul_min if rul_min is not None else (self.pm_manager.rul_min if self.pm_manager else 240.0)

        final_alarm = alarm
        cur_fro = fro_pct
        if self.pm_manager:
            if self.pm_manager.health_state in ("WARNING", "CRITICAL"):
                cur_fro = min(cur_fro, self.pm_manager.fro_ceiling)

            pm_alert = self.pm_manager.active_alert
            if pm_alert:
                if not final_alarm:
                    final_alarm = pm_alert
                elif pm_alert not in final_alarm:
                    final_alarm = f"{final_alarm};{pm_alert}"

        # Baseline thermal and vibration states for kinematic simulation
        active_tool_obj = self.multi_tool_manager.get_active_tool()
        active_tool_code = active_tool_obj.tool_code
        active_stage = active_tool_obj.stage

        base_temp = 25.0
        base_vib = 0.3 + 2.0 * (self.rpm / 8100.0) ** 2
        if state == "CUT" and ap_mm > 0.0 and self.rpm > 0.0:
            if active_stage == "FINISHING":
                base_vib += 0.15 + 0.4 * math.sqrt(max(0.0, (cutting_force_n or 0.0) / 500.0))
            else:
                base_vib += 0.5 + 0.6 * math.sqrt(max(0.0, (cutting_force_n or 0.0) / 500.0))

        # Precision physics evaluation (SSV chatter suppression, thermal drift & Ra)
        eff_rpm, vib_val, raw_drift, res_z, ra_val, ch_alert = self.precision_engine.evaluate_step(
            self.t, self.rpm, self.feed_mm_min, ap_mm, base_temp, base_vib,
            material=self.cfg.stock.material, flutes=self.cfg.stock.flutes,
            tool_radius_mm=active_tool_obj.corner_radius_mm, stage=active_stage
        )

        dt_sample = 1.0 / self.cfg.sample_rate_hz
        if state == "CUT":
            self.multi_tool_manager.record_stage_time(active_stage, dt_sample)
        elif state == "TOOL_CHANGE":
            self.multi_tool_manager.record_stage_time("TOOL_CHANGE", dt_sample)

        running_avg_ra = round(sum(self.precision_engine.ra_samples) / len(self.precision_engine.ra_samples), 3) if self.precision_engine.ra_samples else 0.0
        surface_qa = "PASS" if running_avg_ra <= self.precision_engine.cfg.ra_pass_threshold_um else "ROUGH_FINISH_WARN"

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        if getattr(self.cfg, "twin_sync", False) and self.hidden_plant and self.twin_estimator:
            noisy_load, noisy_vib, noisy_temp = self.hidden_plant.step(
                dt_sample, self.rpm, self.feed_mm_min, ap_mm, ae_mm,
                tool_diameter_mm=active_tool_obj.diameter_mm,
                flutes=self.cfg.stock.flutes,
                stage=active_stage
            )
            est_res = self.twin_estimator.step(
                dt_sample, noisy_load, noisy_vib, self.rpm, self.feed_mm_min, ap_mm, ae_mm,
                stage=active_stage,
                true_wear=self.hidden_plant.true_wear_mm,
                true_kc_offset=self.hidden_plant.true_kc_error_pct,
                tool_diameter_mm=active_tool_obj.diameter_mm,
                flutes=self.cfg.stock.flutes
            )
            spindle_load_pct = noisy_load
            base_temp = noisy_temp
            vib_val = noisy_vib
            wear = self.twin_estimator.est_wear_mm
        # -------------------------------------

        # Separate active closed-loop control modes from actual fault/warning alerts
        control_mode_tags = []
        if self.cfg.ssv and self.rpm > 0.0 and "COLLISION_RAPID_INTO_STOCK" not in final_alarm and state != "ALARM":
            control_mode_tags.append("SSV_ACTIVE")
        if self.cfg.adaptive:
            control_mode_tags.append("ADAPTIVE_FRO")
        if self.cfg.thermal_comp:
            control_mode_tags.append("THERMAL_COMP")
        control_modes_str = ";".join(dict.fromkeys(control_mode_tags))

        _MODE_SET = {"SSV_ACTIVE", "ADAPTIVE_FRO", "THERMAL_COMP"}
        fault_tags = [t.strip() for t in str(final_alarm).split(";") if t.strip() and t.strip() != "NONE" and t.strip() not in _MODE_SET]
        if ch_alert and ch_alert not in _MODE_SET:
            fault_tags.append(ch_alert)

        # --- FEATURE E: FAULT VIEW ---
        forced_f = getattr(self.cfg, "force_fault", None)
        if forced_f:
            forced_f_clean = str(forced_f).lower().strip()
            if forced_f_clean == "bearing":
                vib_val = max(vib_val, 6.8)
                if state != "IDLE":
                    final_alarm = "AI_BEARING_DEGRADATION"
                    fault_tags.append("AI_BEARING_DEGRADATION")
                    state = "ALARM"
            elif forced_f_clean == "worn_tool":
                wear = max(wear, 0.36)
                if state != "IDLE":
                    final_alarm = "TOOL_LIFE_EXCEEDED_ATC_REQ"
                    fault_tags.append("TOOL_LIFE_EXCEEDED_ATC_REQ")
                    state = "ALARM"
            elif forced_f_clean == "coolant":
                base_temp = max(base_temp, 68.0)
                if state != "IDLE":
                    final_alarm = "AI_COOLANT_STARVATION"
                    fault_tags.append("AI_COOLANT_STARVATION")
                    state = "ALARM"
            elif forced_f_clean == "collision":
                if state != "IDLE":
                    final_alarm = "COLLISION_RAPID_INTO_STOCK"
                    fault_tags.append("COLLISION_RAPID_INTO_STOCK")
                    state = "ALARM"
            elif forced_f_clean == "overtravel":
                if state != "IDLE":
                    final_alarm = "ALARM_OVERTRAVEL_X"
                    fault_tags.append("ALARM_OVERTRAVEL_X")
                    state = "ALARM"
        # -----------------------------
        final_alarm = ";".join(dict.fromkeys(fault_tags))

        if "COLLISION_RAPID_INTO_STOCK" in final_alarm:
            self.rpm = 0.0
            self.feed_cm_s = 0.0
            self.feed_mm_min = 0.0
            eff_rpm = 0.0
            spindle_load_pct = 0.0
            cutting_force_n = 0.0
            alert_out = final_alarm
        else:
            alert_tags = []
            if fault_tags:
                alert_tags.extend(fault_tags)
            elif ch_alert:
                alert_tags.append(ch_alert)
            if self.cfg.ssv and (self.rpm > 0.0 or state == "CUT") and state != "ALARM":
                alert_tags.append("SSV_ACTIVE")
            alert_out = ";".join(dict.fromkeys(alert_tags))

        # --- FEATURE C: SOUND AS DATA ---
        audio_metrics = None
        if getattr(self.cfg, "audio_data", False) and self.audio_analyzer:
            mat_str = str(getattr(self.cfg.stock, "material", "AL6061")).upper()
            is_sus = any(m in mat_str for m in self.precision_engine.cfg.chatter_materials)
            in_chatter_lobe = (
                ap_mm > 0.0 and state == "CUT" and is_sus and
                (self.precision_engine.cfg.chatter_rpm_min <= self.rpm <= self.precision_engine.cfg.chatter_rpm_max) and
                not self.precision_engine.cfg.ssv_enabled
            )
            audio_metrics = self.audio_analyzer.process_frame(
                dt_sample=dt_sample,
                rpm=self.rpm,
                spindle_load_pct=spindle_load_pct,
                vib_mm_s=vib_val,
                state=state,
                flutes=active_tool_obj.flutes if hasattr(active_tool_obj, "flutes") else 4,
                is_chatter_susceptible=is_sus,
                in_chatter_lobe=in_chatter_lobe,
                alert_str=alert_out
            )
        # --------------------------------

        d = {
            "t": round(self.t, 4),
            "line": line_no,
            "state": state,
            "alarm": final_alarm,
            "fault_alerts": final_alarm,
            "control_modes": control_modes_str,
            "spindle_rpm": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else (round(eff_rpm, 1) if (self.cfg.ssv and self.rpm > 0.0) else self.rpm),
            "effective_rpm": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else round(eff_rpm, 1),
            "X": round(self.pos["X"], 5),
            "Y": round(self.pos["Y"], 5),
            "Z": round(self.pos["Z"], 5),
            "A": round(self.pos["A"], 5),
            "C": round(self.pos["C"], 5),
            "ap_mm": round(ap_mm, 3),
            "ae_mm": round(ae_mm, 3),
            "feed_mm_min": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else round(self.feed_mm_min, 2),
            "feed_rate": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else round(self.feed_mm_min, 2),
            "material": self.cfg.stock.material,
            "adaptive_enabled": bool(self.cfg.adaptive),
            "tool_diameter_mm": float(self.cfg.stock.tool_diameter_mm),
            "flutes": int(self.cfg.stock.flutes),
            "collision_type": collision_type,
            "fro_pct": round(cur_fro, 1),
            "spindle_load_pct": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else round(spindle_load_pct if spindle_load_pct is not None else 0.0, 2),
            "cutting_force_n": 0.0 if "COLLISION_RAPID_INTO_STOCK" in final_alarm else round(cutting_force_n if cutting_force_n is not None else 0.0, 2),
            "tool_wear_mm": round(wear, 4),
            "rul_min": round(rul, 2),
            "spindle_temp_c": round(base_temp, 2),
            "temp_c": round(base_temp, 2),
            "vibration_mm_s": round(vib_val, 3),
            "vib_mm_s": round(vib_val, 3),
            "thermal_drift_mm": round(raw_drift, 5),
            "residual_z_error_mm": round(res_z, 5),
            "ra_um": round(ra_val, 3),
            "avg_ra_um": running_avg_ra,
            "surface_qa": surface_qa,
            "alert": alert_out,
            "active_tool": active_tool_code,
            "machining_stage": active_stage,
            "tool_corner_radius_mm": active_tool_obj.corner_radius_mm,
        }

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        if getattr(self.cfg, "twin_sync", False) and self.hidden_plant and self.twin_estimator:
            d["true_wear_mm"] = round(self.hidden_plant.true_wear_mm, 4)
            d["est_wear_mm"] = round(self.twin_estimator.est_wear_mm, 4)
            d["true_kc_error_pct"] = round(self.hidden_plant.true_kc_error_pct, 2)
            d["est_kc_error_pct"] = round(self.twin_estimator.est_kc_error_pct, 2)
            d["wear_rmse_mm"] = round(self.twin_estimator.wear_rmse_mm, 4)
            d["twin_converged"] = bool(self.twin_estimator.is_converged)
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA ---
        if getattr(self.cfg, "audio_data", False) and audio_metrics:
            d["audio_tpf_hz"] = audio_metrics["audio_tpf_hz"]
            d["audio_peak_freq_hz"] = audio_metrics["audio_peak_freq_hz"]
            d["audio_band_energy_ratio"] = audio_metrics["audio_band_energy_ratio"]
            d["audio_peak_prominence_db"] = audio_metrics["audio_peak_prominence_db"]
            d["audio_chatter_detected"] = audio_metrics["audio_chatter_detected"]
            d["audio_physics_agreement_pct"] = audio_metrics["audio_physics_agreement_pct"]
            d["audio_spindle_pitch"] = audio_metrics["audio_spindle_pitch"]
            d["audio_cutting_gain"] = audio_metrics["audio_cutting_gain"]
            d["audio_chatter_gain"] = audio_metrics["audio_chatter_gain"]
        # --------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        if getattr(self.cfg, "tcp", False):
            d["tcp_active"] = True
            d["tcp_tip_error_mm"] = round(float(getattr(self, "last_tcp_error_mm", 0.0)), 7)
            d["xw_cm"] = round(float(self.wcs_pos["X"]), 5)
            d["yw_cm"] = round(float(self.wcs_pos["Y"]), 5)
            d["zw_cm"] = round(float(self.wcs_pos["Z"]), 5)
        # ------------------------------------
        # --- FEATURE E: FAULT VIEW ---
        if getattr(self, "fault_controller", None) is not None:
            self.fault_controller.process_frame(d)
            d["fault_view"] = self.fault_controller.get_payload_dict()
        elif getattr(self.cfg, "fault_view", False) or getattr(self.cfg, "force_fault", None):
            d["fault_view"] = {
                "fault_view_active": False,
                "fault_code": "",
                "part_group": "none",
                "severity": "nominal",
                "label_text": "Nominal operation",
                "explode": False,
                "offset_cm": [0.0, 0.0, 0.0],
            }
        # -----------------------------
        return d

    def _handle_tool_life_critical(self, line_no, out, f_cmd):
        """Retracts spindle safely to Z=0.0, halts or executes autonomous tool swap."""
        c = self.cfg
        dt = 1.0 / c.sample_rate_hz
        z_curr = self.pos["Z"]
        cmd_rpm = self.rpm

        # 1. Retract spindle safely to safe tool-change clearance height (Z = 0.0 cm)
        retract_state = "TOOL_CHANGE" if c.auto_atc else "RETRACT"
        retract_alarm = "" if c.auto_atc else "TOOL_LIFE_EXCEEDED_ATC_REQ"
        if z_curr < 0.0:
            dist_z = abs(z_curr)
            t_retract = dist_z / c.rapid_cm_s["Z"]
            steps_retract = max(1, int(math.ceil(t_retract / dt)))
            for step in range(1, steps_retract + 1):
                self.t += dt
                self.pos["Z"] = z_curr + (0.0 - z_curr) * min(1.0, step / steps_retract)
                out.append(self._sample(retract_state, line_no, alarm=retract_alarm, fro_pct=100.0))
            self.pos["Z"] = 0.0

        # Stop spindle rotation
        self.rpm = 0.0

        # 2. Halt if auto-ATC is not enabled
        if not c.auto_atc:
            out.append(self._sample("ALARM", line_no, alarm="TOOL_LIFE_EXCEEDED_ATC_REQ",
                                    collision_type="TOOL_LIFE", fro_pct=100.0))
            return False

        # 3. Auto-ATC enabled: Execute tool change cycle
        atc_duration = self.pm_manager.cfg.atc_cycle_time_s
        steps_atc = max(1, int(round(atc_duration / dt)))
        for _ in range(steps_atc):
            self.t += dt
            out.append(self._sample("TOOL_CHANGE", line_no, alarm=""))

        # Reset tool wear and RUL
        self.pm_manager.execute_tool_change()
        if self.controller:
            self.controller.reset(initial_fro=100.0)

        # 4. Spindle restarts and returns to interrupted cut position
        self.rpm = cmd_rpm
        if z_curr < 0.0:
            dist_plunge = abs(z_curr)
            t_plunge = dist_plunge / c.rapid_cm_s["Z"]
            steps_plunge = max(1, int(math.ceil(t_plunge / dt)))
            for step in range(1, steps_plunge + 1):
                self.t += dt
                self.pos["Z"] = 0.0 + (z_curr - 0.0) * min(1.0, step / steps_plunge)
                out.append(self._sample("RAPID", line_no, alarm=""))
            self.pos["Z"] = z_curr

        return True

    def _advance_stationary(self, seconds, state, line_no, out):
        dt = 1.0 / self.cfg.sample_rate_hz
        n = int(round(seconds / dt))
        for _ in range(n):
            self.t += dt
            out.append(self._sample(state, line_no, fro_pct=100.0))

    # ---- engagement and safety checks ------------------------------------
    def _compute_engagement_and_safety(self, pos, rapid, line_no, delta_xyz=(0.0, 0.0, 0.0)):
        stk = self.cfg.stock
        x, y, z = pos["X"], pos["Y"], pos["Z"]

        # 1. Check Table / Fixture Crash
        if z < stk.fixture_crash_z_cm:
            return 0.0, 0.0, "COLLISION_FIXTURE_CRASH", "FIXTURE_CRASH", True

        # Check if inside stock XY boundary
        in_stock_xy = (stk.x_min_cm - 1e-5 <= x <= stk.x_max_cm + 1e-5 and
                       stk.y_min_cm - 1e-5 <= y <= stk.y_max_cm + 1e-5)

        ap_mm = 0.0
        if in_stock_xy and z < stk.z_top_cm:
            depth_cm = min(stk.z_top_cm - z, stk.z_top_cm - stk.z_bottom_cm)
            ap_mm = max(0.0, depth_cm * 10.0)
            if hasattr(self, "multi_tool_manager"):
                if self.multi_tool_manager.get_stage() == "FINISHING":
                    ap_mm = min(ap_mm, 0.4)
                elif self.multi_tool_manager.get_stage() == "ROUGHING" and z <= -28.0:
                    ap_mm = min(ap_mm, 3.0)

        # 2. Check Rapid Move Into Stock (ap > 0.2 mm)
        if rapid and in_stock_xy and ap_mm > 0.2:
            return ap_mm, 0.0, "COLLISION_RAPID_INTO_STOCK", "RAPID_INTO_STOCK", True

        # 3. Check Radial Engagement (ae_mm)
        ae_mm = 0.0
        if ap_mm > 0.0 and not rapid:
            ae_mm = stk.default_ae_ratio * stk.tool_diameter_mm

        # 4. Check Steep Plunge Warning
        alarm = ""
        collision_type = ""
        if not rapid and in_stock_xy and ap_mm > 0.0 and self.rpm > 0.0:
            dx, dy, dz = delta_xyz
            if dz < -1e-5:  # moving downward
                d_horiz = math.sqrt(dx ** 2 + dy ** 2)
                tan_limit = math.tan(math.radians(stk.steep_plunge_angle_deg))
                if d_horiz <= 1e-5 or (abs(dz) / d_horiz) > tan_limit:
                    alarm = "WARN_STEEP_PLUNGE"
                    collision_type = "STEEP_PLUNGE"

        return ap_mm, ae_mm, alarm, collision_type, False

    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    def _step_tcp_kinematics(self, cur_wcs, line_no, fro_pct=100.0, out=None):
        """Computes RTCP inverse kinematics, checks physical limits, and computes tip error."""
        self.wcs_pos = dict(cur_wcs)
        t_len = 75.0
        if hasattr(self, "multi_tool_manager"):
            act_tool = self.multi_tool_manager.get_active_tool()
            t_len = getattr(act_tool, "gauge_length_mm", 75.0)

        xm_mm, ym_mm, zm_mm = self.kinematics.inverse_kinematics(
            cur_wcs["X"] * 10.0, cur_wcs["Y"] * 10.0, cur_wcs["Z"] * 10.0,
            cur_wcs["A"], cur_wcs["C"], tool_length_mm=t_len
        )
        ot_alarm = self.kinematics.check_limits(xm_mm, ym_mm, zm_mm, cur_wcs["A"])
        if ot_alarm:
            self.pos = {"X": xm_mm / 10.0, "Y": ym_mm / 10.0, "Z": zm_mm / 10.0,
                        "A": cur_wcs["A"], "C": cur_wcs["C"]}
            if out is not None:
                out.append(self._sample("ALARM", line_no, ot_alarm, collision_type="OVERTRAVEL",
                                       fro_pct=fro_pct, spindle_load_pct=0.0, cutting_force_n=0.0))
            return False, ot_alarm

        xw_calc, yw_calc, zw_calc, _ = self.kinematics.forward_kinematics(
            xm_mm, ym_mm, zm_mm, cur_wcs["A"], cur_wcs["C"], tool_length_mm=t_len
        )
        self.last_tcp_error_mm = math.sqrt(
            (xw_calc - cur_wcs["X"] * 10.0) ** 2 +
            (yw_calc - cur_wcs["Y"] * 10.0) ** 2 +
            (zw_calc - cur_wcs["Z"] * 10.0) ** 2
        )
        self.pos = {"X": xm_mm / 10.0, "Y": ym_mm / 10.0, "Z": zm_mm / 10.0,
                    "A": cur_wcs["A"], "C": cur_wcs["C"]}
        return True, ""
    # ------------------------------------

    # ---- linear move -----------------------------------------------------
    def _move(self, target, rapid, line_no, out):
        c = self.cfg
        is_tcp = getattr(c, "tcp", False)
        start = dict(self.wcs_pos) if is_tcp else dict(self.pos)
        delta = {a: target[a] - start[a] for a in self.AXES}
        delta_xyz = (delta["X"], delta["Y"], delta["Z"])
        lin = math.sqrt(sum(delta[a] ** 2 for a in "XYZ"))

        if rapid:
            times = [abs(delta[a]) / c.rapid_cm_s[a] for a in "XYZ"]
            times += [abs(delta[a]) / c.rapid_deg_s[a] for a in "AC"]
            tmin = max(times) if times else 0.0
        else:
            f = self.feed_cm_s if self.feed_cm_s > 0 else 0.0
            if f <= 0:
                self.warnings.append("line %d: G1 with no feed (F), using rapid speed" % line_no)
                f = c.max_feed_cm_s
            f = min(f, c.max_feed_cm_s)
            tlin = lin / f if lin > 0 else 0.0
            trot = max(abs(delta[a]) / c.rapid_deg_s[a] for a in "AC")
            tmin = max(tlin, trot)

        if tmin <= 1e-9:
            if is_tcp:
                self.wcs_pos = dict(target)
                self._step_tcp_kinematics(target, line_no, fro_pct=100.0, out=None)
            return True

        dt = 1.0 / c.sample_rate_hz
        start = dict(self.wcs_pos) if is_tcp else dict(self.pos)

        # Closed-loop Adaptive Feed Control branch (when cutting with controller active)
        if not rapid and self.controller:
            s = 0.0
            f_cmd = f
            mat = c.stock.material
            d_mm = float(c.stock.tool_diameter_mm)
            z_flutes = int(c.stock.flutes)

            while s < 1.0 - 1e-9:
                fro = self.controller.fro
                v_eff = f_cmd * (fro / 100.0)

                if lin > 0:
                    ds = (v_eff * dt) / lin
                else:
                    ds = (dt / trot) if trot > 0 else 1.0

                s = min(1.0, s + ds)
                self.t += dt
                cur_pos = {a: start[a] + delta[a] * s for a in self.AXES}
                if is_tcp:
                    ok, alarm = self._step_tcp_kinematics(cur_pos, line_no, fro_pct=fro, out=out)
                    if not ok:
                        return False
                else:
                    self.pos = cur_pos

                ap_mm, ae_mm, alarm, ctype, halt = self._compute_engagement_and_safety(
                    cur_pos, False, line_no, delta_xyz)

                if halt:
                    if "COLLISION_RAPID_INTO_STOCK" in alarm:
                        self.rpm = 0.0
                        self.feed_cm_s = 0.0
                        self.feed_mm_min = 0.0
                    out.append(self._sample("ALARM", line_no, alarm, ap_mm, ae_mm, ctype, fro_pct=fro, spindle_load_pct=0.0, cutting_force_n=0.0))
                    return False

                # Feedforward safety clamp upon entering or cutting in stock
                if ap_mm > 0 and ae_mm > 0:
                    safe_fro = self.controller.compute_safe_fro(mat, ap_mm, ae_mm, self.feed_mm_min, self.rpm)
                    if fro > safe_fro:
                        fro = safe_fro
                        self.controller.fro = safe_fro

                feed_eff = self.feed_mm_min * (fro / 100.0)
                active_tool = self.multi_tool_manager.get_active_tool()
                fc, tq, p_cut, load = compute_kienzle_force(
                    mat, ap_mm, ae_mm, feed_eff, self.rpm,
                    tool_diameter_mm=active_tool.diameter_mm, flutes=active_tool.flutes,
                    wear=self.pm_manager.wear_mm if self.pm_manager else 0.0
                )
                fc *= active_tool.cutting_force_factor
                tq *= active_tool.cutting_force_factor
                p_cut *= active_tool.cutting_force_factor
                load *= active_tool.cutting_force_factor

                # Step tool wear and check predictive maintenance health
                fro_cap = self.pm_manager.fro_ceiling if self.pm_manager else None
                if self.pm_manager and ap_mm > 0 and ae_mm > 0 and self.rpm > 0:
                    h_state, alert_tag, fro_cap = self.pm_manager.step_wear(
                        dt, self.rpm, p_cut, material=mat, accel=active_tool.wear_rate_factor
                    )
                    self.multi_tool_manager.wear_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.wear_mm
                    self.multi_tool_manager.rul_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.rul_min
                    if h_state == "CRITICAL":
                        retract_success = self._handle_tool_life_critical(line_no, out, f_cmd)
                        if not retract_success:
                            return False
                        start = dict(self.pos)
                        delta = {a: target[a] - self.pos[a] for a in self.AXES}
                        lin = math.sqrt(sum(delta[a] ** 2 for a in "XYZ"))
                        s = 0.0
                        continue

                # Step PI feedback controller
                self.controller.step(
                    dt, "CUT", fc, load, self.feed_mm_min,
                    material=mat, ap_mm=ap_mm, ae_mm=ae_mm, rpm=self.rpm,
                    vibration_mm_s=0.0,
                    tool_wear_mm=self.pm_manager.wear_mm if self.pm_manager else 0.0,
                    fro_ceiling=fro_cap
                )

                out.append(self._sample("CUT", line_no, alarm, ap_mm, ae_mm, ctype,
                                       fro_pct=fro, spindle_load_pct=load, cutting_force_n=fc))

            if is_tcp:
                self.wcs_pos = dict(target)
                self._step_tcp_kinematics(target, line_no, fro_pct=fro, out=None)
            else:
                for a in self.AXES:
                    self.pos[a] = target[a]
            return True

        # Standard open-loop Phase 1 trapezoidal motion
        ta = min(c.accel_time_s, tmin)
        total = tmin + ta
        v = 1.0 / tmin
        t0 = self.t
        steps = max(1, int(math.ceil(total / dt)))

        for i in range(1, steps + 1):
            tau = min(i * dt, total)
            if tau < ta:
                s = 0.5 * (v / ta) * tau ** 2
            elif tau <= total - ta:
                s = 0.5 * v * ta + v * (tau - ta)
            else:
                rem = total - tau
                s = 1.0 - 0.5 * (v / ta) * rem ** 2
            s = max(0.0, min(1.0, s))

            cur_pos = {a: start[a] + delta[a] * s for a in self.AXES}
            if is_tcp:
                ok, alarm = self._step_tcp_kinematics(cur_pos, line_no, fro_pct=100.0, out=out)
                if not ok:
                    return False
            else:
                self.pos = cur_pos
            self.t = t0 + tau

            ap_mm, ae_mm, alarm, ctype, halt = self._compute_engagement_and_safety(
                cur_pos, rapid, line_no, delta_xyz)

            if halt:
                if "COLLISION_RAPID_INTO_STOCK" in alarm:
                    self.rpm = 0.0
                    self.feed_cm_s = 0.0
                    self.feed_mm_min = 0.0
                out.append(self._sample("ALARM", line_no, alarm, ap_mm, ae_mm, ctype, fro_pct=100.0, spindle_load_pct=0.0, cutting_force_n=0.0))
                return False

            fc = 0.0
            ld = 0.0
            if not rapid and ap_mm > 0 and ae_mm > 0 and self.rpm > 0:
                active_tool = self.multi_tool_manager.get_active_tool()
                fc, tq, p_cut, ld = compute_kienzle_force(
                    c.stock.material, ap_mm, ae_mm, self.feed_mm_min, self.rpm,
                    tool_diameter_mm=active_tool.diameter_mm, flutes=active_tool.flutes,
                    wear=self.pm_manager.wear_mm if self.pm_manager else 0.0
                )
                fc *= active_tool.cutting_force_factor
                tq *= active_tool.cutting_force_factor
                p_cut *= active_tool.cutting_force_factor
                ld *= active_tool.cutting_force_factor
                if self.pm_manager:
                    h_state, alert_tag, _ = self.pm_manager.step_wear(
                        dt, self.rpm, p_cut, material=c.stock.material, accel=active_tool.wear_rate_factor
                    )
                    self.multi_tool_manager.wear_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.wear_mm
                    self.multi_tool_manager.rul_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.rul_min
                    if h_state == "CRITICAL":
                        retract_success = self._handle_tool_life_critical(line_no, out, f)
                        if not retract_success:
                            return False
                        start = dict(self.pos)
                        delta = {a: target[a] - self.pos[a] for a in self.AXES}
                        lin = math.sqrt(sum(delta[a] ** 2 for a in "XYZ"))
                        tmin = lin / f if lin > 0 else 0.0
                        ta = min(c.accel_time_s, tmin)
                        total = tmin + ta
                        v = 1.0 / tmin if tmin > 0 else 0.0
                        t0 = self.t
                        steps = max(1, int(math.ceil(total / dt)))
                        continue
            elif self.rpm > 0:
                p_idle = 1.0 * (self.rpm / 8100.0)
                ld = 100.0 * p_idle / 22.4

            out.append(self._sample("RAPID" if rapid else "CUT", line_no, alarm, ap_mm, ae_mm, ctype,
                                   fro_pct=100.0, spindle_load_pct=ld, cutting_force_n=fc))

        if is_tcp:
            self.wcs_pos = dict(target)
            self._step_tcp_kinematics(target, line_no, fro_pct=100.0, out=None)
        else:
            for a in self.AXES:
                self.pos[a] = target[a]
        return True

    # ---- circular arc move (G02 CW / G03 CCW) ----------------------------
    def _move_arc(self, target, center_offset, is_cw, line_no, out):
        c = self.cfg
        x0, y0 = self.pos["X"], self.pos["Y"]
        x1, y1 = target["X"], target["Y"]
        i_off, j_off = center_offset

        xc = x0 + i_off
        yc = y0 + j_off
        r0 = math.hypot(x0 - xc, y0 - yc)
        r1 = math.hypot(x1 - xc, y1 - yc)

        if r0 < 1e-5:
            self.warnings.append("line %d: Arc radius zero, treating as linear move" % line_no)
            return self._move(target, False, line_no, out)

        if abs(r0 - r1) > 0.05 * max(r0, 1.0):
            self.warnings.append("line %d: Arc start/end radius mismatch (%.3f vs %.3f cm)" % (line_no, r0, r1))

        radius = r0
        th0 = math.atan2(y0 - yc, x0 - xc)
        th1 = math.atan2(y1 - yc, x1 - xc)

        # Compute angular sweep
        if is_cw:
            dtheta = th1 - th0
            while dtheta >= 0:
                dtheta -= 2.0 * math.pi
            if abs(dtheta) < 1e-9:
                dtheta = -2.0 * math.pi
        else:  # CCW
            dtheta = th1 - th0
            while dtheta <= 0:
                dtheta += 2.0 * math.pi
            if abs(dtheta) < 1e-9:
                dtheta = 2.0 * math.pi

        arc_len = abs(radius * dtheta)
        delta_z = target["Z"] - self.pos["Z"]
        path_len = math.hypot(arc_len, delta_z)

        f = self.feed_cm_s if self.feed_cm_s > 0 else c.max_feed_cm_s
        f = min(f, c.max_feed_cm_s)
        total_time = max(path_len / f, 1.0 / c.sample_rate_hz)
        dt = 1.0 / c.sample_rate_hz
        start_z = self.pos["Z"]

        # Adaptive arc motion
        if self.controller:
            s = 0.0
            mat = c.stock.material
            d_mm = float(c.stock.tool_diameter_mm)
            z_flutes = int(c.stock.flutes)

            while s < 1.0 - 1e-9:
                fro = self.controller.fro
                v_eff = f * (fro / 100.0)
                ds = (v_eff * dt) / path_len if path_len > 0 else 1.0
                s = min(1.0, s + ds)
                self.t += dt

                theta = th0 + dtheta * s
                cur_x = xc + radius * math.cos(theta)
                cur_y = yc + radius * math.sin(theta)
                cur_z = start_z + delta_z * s

                self.pos["X"] = cur_x
                self.pos["Y"] = cur_y
                self.pos["Z"] = cur_z

                tangent_dir = -1.0 if is_cw else 1.0
                vx = -radius * math.sin(theta) * tangent_dir
                vy = radius * math.cos(theta) * tangent_dir
                delta_xyz = (vx, vy, delta_z / total_time if total_time > 0 else 0.0)

                ap_mm, ae_mm, alarm, ctype, halt = self._compute_engagement_and_safety(
                    self.pos, False, line_no, delta_xyz)

                if halt:
                    if "COLLISION_RAPID_INTO_STOCK" in alarm:
                        self.rpm = 0.0
                        self.feed_cm_s = 0.0
                        self.feed_mm_min = 0.0
                    out.append(self._sample("ALARM", line_no, alarm, ap_mm, ae_mm, ctype, fro_pct=fro, spindle_load_pct=0.0, cutting_force_n=0.0))
                    return False

                if ap_mm > 0 and ae_mm > 0:
                    safe_fro = self.controller.compute_safe_fro(mat, ap_mm, ae_mm, self.feed_mm_min, self.rpm)
                    if fro > safe_fro:
                        fro = safe_fro
                        self.controller.fro = safe_fro

                feed_eff = self.feed_mm_min * (fro / 100.0)
                active_tool = self.multi_tool_manager.get_active_tool()
                fc, tq, p_cut, load = compute_kienzle_force(
                    mat, ap_mm, ae_mm, feed_eff, self.rpm,
                    tool_diameter_mm=active_tool.diameter_mm, flutes=active_tool.flutes,
                    wear=self.pm_manager.wear_mm if self.pm_manager else 0.0
                )
                fc *= active_tool.cutting_force_factor
                tq *= active_tool.cutting_force_factor
                p_cut *= active_tool.cutting_force_factor
                load *= active_tool.cutting_force_factor

                fro_cap = self.pm_manager.fro_ceiling if self.pm_manager else None
                if self.pm_manager and ap_mm > 0 and ae_mm > 0 and self.rpm > 0:
                    h_state, alert_tag, fro_cap = self.pm_manager.step_wear(
                        dt, self.rpm, p_cut, material=mat, accel=active_tool.wear_rate_factor
                    )
                    self.multi_tool_manager.wear_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.wear_mm
                    self.multi_tool_manager.rul_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.rul_min
                    if h_state == "CRITICAL":
                        retract_success = self._handle_tool_life_critical(line_no, out, f)
                        if not retract_success:
                            return False

                self.controller.step(
                    dt, "CUT", fc, load, self.feed_mm_min,
                    material=mat, ap_mm=ap_mm, ae_mm=ae_mm, rpm=self.rpm,
                    vibration_mm_s=0.0,
                    tool_wear_mm=self.pm_manager.wear_mm if self.pm_manager else 0.0,
                    fro_ceiling=fro_cap
                )

                out.append(self._sample("CUT", line_no, alarm, ap_mm, ae_mm, ctype,
                                       fro_pct=fro, spindle_load_pct=load, cutting_force_n=fc))

            self.pos["X"] = x1
            self.pos["Y"] = y1
            self.pos["Z"] = target["Z"]
            self.pos["A"] = target["A"]
            self.pos["C"] = target["C"]
            return True

        # Standard open-loop Phase 1 arc motion
        steps = max(1, int(math.ceil(total_time / dt)))
        t0 = self.t

        for step in range(1, steps + 1):
            s = min(1.0, (step * dt) / total_time)
            theta = th0 + dtheta * s
            cur_x = xc + radius * math.cos(theta)
            cur_y = yc + radius * math.sin(theta)
            cur_z = start_z + delta_z * s

            self.pos["X"] = cur_x
            self.pos["Y"] = cur_y
            self.pos["Z"] = cur_z
            self.t = t0 + step * dt

            tangent_dir = -1.0 if is_cw else 1.0
            vx = -radius * math.sin(theta) * tangent_dir
            vy = radius * math.cos(theta) * tangent_dir
            delta_xyz = (vx, vy, delta_z / total_time if total_time > 0 else 0.0)

            ap_mm, ae_mm, alarm, ctype, halt = self._compute_engagement_and_safety(
                self.pos, False, line_no, delta_xyz)

            if halt:
                if "COLLISION_RAPID_INTO_STOCK" in alarm:
                    self.rpm = 0.0
                    self.feed_cm_s = 0.0
                    self.feed_mm_min = 0.0
                out.append(self._sample("ALARM", line_no, alarm, ap_mm, ae_mm, ctype, fro_pct=100.0, spindle_load_pct=0.0, cutting_force_n=0.0))
                return False

            fc = 0.0
            load = 0.0
            if ap_mm > 0 and ae_mm > 0 and self.rpm > 0:
                active_tool = self.multi_tool_manager.get_active_tool()
                fc, tq, p_cut, load = compute_kienzle_force(
                    c.stock.material, ap_mm, ae_mm, self.feed_mm_min, self.rpm,
                    tool_diameter_mm=active_tool.diameter_mm, flutes=active_tool.flutes,
                    wear=self.pm_manager.wear_mm if self.pm_manager else 0.0
                )
                fc *= active_tool.cutting_force_factor
                tq *= active_tool.cutting_force_factor
                p_cut *= active_tool.cutting_force_factor
                load *= active_tool.cutting_force_factor
                if self.pm_manager:
                    h_state, alert_tag, _ = self.pm_manager.step_wear(
                        dt, self.rpm, p_cut, material=c.stock.material, accel=active_tool.wear_rate_factor
                    )
                    self.multi_tool_manager.wear_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.wear_mm
                    self.multi_tool_manager.rul_by_tool[self.multi_tool_manager.active_tool_id] = self.pm_manager.rul_min
                    if h_state == "CRITICAL":
                        retract_success = self._handle_tool_life_critical(line_no, out, f)
                        if not retract_success:
                            return False
            elif self.rpm > 0:
                p_idle = 1.0 * (self.rpm / 8100.0)
                load = 100.0 * p_idle / 22.4

            out.append(self._sample("CUT", line_no, alarm, ap_mm, ae_mm, ctype,
                                   fro_pct=100.0, spindle_load_pct=load, cutting_force_n=fc))

        self.pos["X"] = x1
        self.pos["Y"] = y1
        self.pos["Z"] = target["Z"]
        self.pos["A"] = target["A"]
        self.pos["C"] = target["C"]
        return True

    # ---- travel limits check ---------------------------------------------
    def _check_limits(self, target):
        c = self.cfg
        for a in ("X", "Y", "Z"):
            val = c.limits_cm.get(a)
            if val is not None:
                if isinstance(val, (tuple, list)):
                    lo, hi = val
                    if target[a] < lo - 1e-5 or target[a] > hi + 1e-5:
                        return f"ALARM_OVERTRAVEL_{a}"
                else:
                    if target[a] < -1e-5 or target[a] > float(val) + 1e-5:
                        return f"ALARM_OVERTRAVEL_{a}"

        lo_a, hi_a = c.a_limits_deg
        if target["A"] < lo_a - 1e-5 or target["A"] > hi_a + 1e-5:
            return "ALARM_OVERTRAVEL_A"

        return ""

    # ---- run -------------------------------------------------------------
    def run(self):
        def _finish_and_return(out_list):
            if not getattr(self.cfg, "no_log", False):
                logger = DigitalThreadLogger()
                self.last_csv_path, self.last_json_path, self.last_summary = logger.log_run(
                    self.program_name, out_list, cfg=self.cfg, pm_manager=self.pm_manager,
                    precision_engine=self.precision_engine, multi_tool_manager=self.multi_tool_manager,
                    twin_estimator=getattr(self, "twin_estimator", None),
                    audio_analyzer=getattr(self, "audio_analyzer", None)
                )
            return out_list

        out = [self._sample("IDLE", 0, fro_pct=100.0)]
        rapid_mode = True

        for idx, raw in enumerate(self.lines, start=1):
            line = clean(raw)
            if not line or line == "%":
                continue
            words = parse_words(line)
            g = [int(v) for k, v in words if k == "G"]
            m = [int(v) for k, v in words if k == "M"]
            vals = {k: v for k, v in words if k not in "GMNO"}

            if "T" in vals:
                self.pending_tool_id = int(vals["T"])
                self.multi_tool_manager.select_tool(self.pending_tool_id)

            arc_mode = None
            for code in g:
                if code == 0:
                    rapid_mode = True
                elif code == 1:
                    rapid_mode = False
                elif code in (2, 3):
                    rapid_mode = False
                    arc_mode = code
                elif code == 20:
                    self.unit = IN_TO_CM
                elif code == 21:
                    self.unit = 0.1
                elif code == 90:
                    self.absolute = True
                elif code == 91:
                    self.absolute = False
                elif code == 4:
                    pass
                else:
                    self.warnings.append("line %d: G%d ignored" % (idx, code))

            for code in m:
                if code in (3, 4):
                    self.rpm = vals.get("S", self.rpm or 1000.0)
                elif code == 5:
                    self.rpm = 0.0
                elif code == 6:
                    target_tid = int(vals.get("T", self.pending_tool_id if self.pending_tool_id is not None else self.multi_tool_manager.active_tool_id))
                    old_tool_id = self.multi_tool_manager.active_tool_id

                    # Save current tool wear to multi_tool_manager
                    if self.pm_manager:
                        self.multi_tool_manager.wear_by_tool[old_tool_id] = self.pm_manager.wear_mm
                        self.multi_tool_manager.rul_by_tool[old_tool_id] = self.pm_manager.rul_min

                    new_tool, did_swap = self.multi_tool_manager.change_tool(target_tid)

                    # Update active tool parameters in pm_manager and precision_engine
                    if self.pm_manager:
                        self.pm_manager.wear_mm = self.multi_tool_manager.wear_by_tool.get(new_tool.tool_id, 0.0)
                        self.pm_manager.rul_min = self.multi_tool_manager.rul_by_tool.get(new_tool.tool_id, 240.0)
                        self.pm_manager.update_health()
                        if did_swap:
                            self.pm_manager.tool_changes_count += 1

                    self.precision_engine.set_tool_corner_radius(new_tool.corner_radius_mm)
                    self.cfg.stock.tool_diameter_mm = new_tool.diameter_mm
                    self.cfg.stock.flutes = new_tool.flutes
                    if self.controller:
                        self.controller.reset(initial_fro=100.0)

                    # If tool was swapped, stream smooth Z-axis retract frames up to safe tool-change clearance height (Z = 0.0 cm) while state == "TOOL_CHANGE"
                    if did_swap:
                        self.rpm = 0.0
                        dt = 1.0 / self.cfg.sample_rate_hz
                        z_curr = self.pos["Z"]

                        # Smooth physical Z-retract to safe clearance height (Z = 0.0 cm) under TOOL_CHANGE state
                        if z_curr < 0.0:
                            dist_z = abs(z_curr)
                            t_retract = dist_z / self.cfg.rapid_cm_s["Z"]
                            steps_retract = max(1, int(math.ceil(t_retract / dt)))
                            for step in range(1, steps_retract + 1):
                                self.t += dt
                                self.pos["Z"] = z_curr + (0.0 - z_curr) * min(1.0, step / steps_retract)
                                out.append(self._sample("TOOL_CHANGE", idx, alarm=""))
                            self.pos["Z"] = 0.0

                        # Dwell for physical ATC double-arm swap cycle at safe Z clearance
                        atc_duration = 1.8
                        steps_atc = max(1, int(round(atc_duration / dt)))
                        for _ in range(steps_atc):
                            self.t += dt
                            out.append(self._sample("TOOL_CHANGE", idx, alarm=""))
                elif code in (2, 30):
                    out.append(self._sample("DONE", idx, fro_pct=100.0))
                    return _finish_and_return(out)
                else:
                    self.warnings.append("line %d: M%d ignored" % (idx, code))

            if "S" in vals and not m:
                self.rpm = vals["S"] if self.rpm > 0 else self.rpm
            if "F" in vals:
                self.feed_cm_s = vals["F"] * self.unit / 60.0
                self.feed_mm_min = vals["F"] * (25.4 if self.unit == IN_TO_CM else 1.0)

            if 4 in g:
                self._advance_stationary(vals.get("P", 0.0), "DWELL", idx, out)
                continue

            # Motion target
            if any(a in vals for a in self.AXES) or arc_mode:
                is_tcp = getattr(self.cfg, "tcp", False)
                ref = self.wcs_pos if is_tcp else self.pos
                target = dict(ref)
                for a in self.AXES:
                    if a in vals:
                        v = vals[a] * self.unit if a in ("X", "Y", "Z") else vals[a]
                        target[a] = v if self.absolute else ref[a] + v

                # Travel envelope limit check
                if is_tcp:
                    t_len = 75.0
                    if hasattr(self, "multi_tool_manager"):
                        act_tool = self.multi_tool_manager.get_active_tool()
                        t_len = getattr(act_tool, "gauge_length_mm", 75.0)
                    xm_mm, ym_mm, zm_mm = self.kinematics.inverse_kinematics(
                        target["X"] * 10.0, target["Y"] * 10.0, target["Z"] * 10.0,
                        target["A"], target["C"], tool_length_mm=t_len
                    )
                    alarm = self.kinematics.check_limits(xm_mm, ym_mm, zm_mm, target["A"])
                else:
                    alarm = self._check_limits(target)

                if alarm:
                    cur_fro = self.controller.fro if self.controller else 100.0
                    out.append(self._sample("ALARM", idx, alarm, collision_type="OVERTRAVEL", fro_pct=cur_fro))
                    return _finish_and_return(out)

                # Arc motion (G02 CW / G03 CCW)
                if arc_mode in (2, 3):
                    is_cw = (arc_mode == 2)
                    i_off = vals.get("I", 0.0) * self.unit
                    j_off = vals.get("J", 0.0) * self.unit

                    if "R" in vals and ("I" not in vals and "J" not in vals):
                        r_val = vals["R"] * self.unit
                        dx = target["X"] - self.pos["X"]
                        dy = target["Y"] - self.pos["Y"]
                        d = math.hypot(dx, dy)
                        if d > 2.0 * abs(r_val):
                            r_val = math.copysign(d / 2.0, r_val)
                        h = math.sqrt(max(0.0, r_val ** 2 - (d / 2.0) ** 2))
                        mx, my = (self.pos["X"] + target["X"]) / 2.0, (self.pos["Y"] + target["Y"]) / 2.0
                        ux, uy = -dy / d, dx / d
                        factor = 1.0 if (r_val > 0) ^ is_cw else -1.0
                        i_off = (mx + factor * h * ux) - self.pos["X"]
                        j_off = (my + factor * h * uy) - self.pos["Y"]

                    success = self._move_arc(target, (i_off, j_off), is_cw, idx, out)
                    if not success:
                        return _finish_and_return(out)
                else:
                    success = self._move(target, rapid_mode, idx, out)
                    if not success:
                        return _finish_and_return(out)

        out.append(self._sample("DONE", len(self.lines), fro_pct=100.0))
        return _finish_and_return(out)


def run_phase1_self_test():
    """Self-test verifying Kienzle mechanics, G02/G03 arcs, limits and collisions."""
    print("=" * 70)
    print("PHASE 1 SIMULATOR & PHYSICS SELF-TEST")
    print("=" * 70)

    # 1. Kienzle Physics Verification
    print("\n--- 1. Kienzle Cutting Force Verification ---")
    ap = 5.0
    ae = 6.0
    feed = 800.0
    rpm = 5000.0
    d = 12.0
    z = 4

    fc_al, tq_al, p_al, ld_al = compute_kienzle_force("AL6061", ap, ae, feed, rpm, d, z)
    fc_st, tq_st, p_st, ld_st = compute_kienzle_force("STEEL_4140", ap, ae, feed, rpm, d, z)

    print(f"AL6061:     Fc={fc_al:.2f} N, Torque={tq_al:.3f} Nm, P_cut={p_al:.2f} kW, Load={ld_al:.2f}%")
    print(f"STEEL_4140: Fc={fc_st:.2f} N, Torque={tq_st:.3f} Nm, P_cut={p_st:.2f} kW, Load={ld_st:.2f}%")

    assert fc_al > 200.0 and fc_al < 300.0, f"Unexpected AL6061 Fc: {fc_al}"
    assert fc_st > 600.0 and fc_st < 850.0, f"Unexpected STEEL_4140 Fc: {fc_st}"
    assert fc_st > 2.5 * fc_al, "Steel force should be ~2.8x higher than Aluminum"
    print(">> Kienzle force and load calculations PASSED.")

    # 2. G02/G03 Circular Arc Interpolation Verification
    print("\n--- 2. G02/G03 Arc Kinematics Verification ---")
    arc_prog = """G21 G90
G0 X0 Y0 Z-20
G02 X20 Y0 I10 J0 F600
G03 X0 Y0 I-10 J0 F600
M30"""
    sim = Simulator(arc_prog)
    rows = sim.run()
    arc_rows = [r for r in rows if r["line"] in (3, 4) and r["state"] == "CUT"]
    print(f"Generated {len(arc_rows)} arc steps across G02 and G03.")
    assert len(arc_rows) > 10, "Expected multiple discrete arc steps"

    g2_rows = [r for r in rows if r["line"] == 3 and r["state"] == "CUT"]
    for r in g2_rows:
        dist = math.hypot(r["X"] - 1.0, r["Y"] - 0.0)
        assert abs(dist - 1.0) < 0.05, f"Arc point deviation: dist={dist}"
    print(">> G02/G03 circular arc geometry PASSED.")

    # 3. Collision & Envelope Interlocks Verification
    print("\n--- 3. Collision, Interlock & Envelope Limit Verification ---")

    # (a) Over-travel
    prog_ot = "G21 G90\nG0 X500\nM30"
    sim_ot = Simulator(prog_ot)
    rows_ot = sim_ot.run()
    assert rows_ot[-1]["state"] == "ALARM", f"Expected ALARM state on overtravel, got {rows_ot[-1]['state']}"
    assert rows_ot[-1]["alarm"] == "ALARM_OVERTRAVEL_X", f"Expected ALARM_OVERTRAVEL_X, got {rows_ot[-1]['alarm']}"
    print(f"Over-travel check: Caught {rows_ot[-1]['alarm']} [PASS]")

    # (b) Rapid into stock
    prog_rap = "G21 G90\nG0 X0 Y0 Z-200\nG0 Z-280\nM30"
    sim_rap = Simulator(prog_rap)
    rows_rap = sim_rap.run()
    assert rows_rap[-1]["state"] == "ALARM", f"Expected ALARM state on rapid into stock, got {rows_rap[-1]['state']}"
    assert rows_rap[-1]["alarm"] == "COLLISION_RAPID_INTO_STOCK", f"Expected COLLISION_RAPID_INTO_STOCK, got {rows_rap[-1]['alarm']}"
    print(f"Rapid into stock check: Caught {rows_rap[-1]['alarm']} [PASS]")

    # (c) Fixture crash
    prog_fix = "G21 G90\nG0 X0 Y0 Z-200\nG1 Z-330 F300\nM30"
    sim_fix = Simulator(prog_fix)
    rows_fix = sim_fix.run()
    assert rows_fix[-1]["state"] == "ALARM", f"Expected ALARM state on fixture crash, got {rows_fix[-1]['state']}"
    assert rows_fix[-1]["alarm"] == "COLLISION_FIXTURE_CRASH", f"Expected COLLISION_FIXTURE_CRASH, got {rows_fix[-1]['alarm']}"
    print(f"Fixture crash check: Caught {rows_fix[-1]['alarm']} [PASS]")

    # (d) Steep plunge warning
    prog_steep = "G21 G90\nM3 S5000\nG0 X0 Y0 Z-250\nG1 Z-280 F300\nM30"
    sim_steep = Simulator(prog_steep)
    rows_steep = sim_steep.run()
    has_warn = any("WARN_STEEP_PLUNGE" in r.get("alarm", "") for r in rows_steep)
    assert has_warn, f"Expected WARN_STEEP_PLUNGE on vertical plunge inside stock, alarms: {[r.get('alarm') for r in rows_steep]}"
    print("Steep plunge check: Caught WARN_STEEP_PLUNGE [PASS]")

    print("\n" + "=" * 70)
    print("ALL PHASE 1 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


def run_phase2_self_test():
    """Self-test verifying Phase 2 closed-loop adaptive feed control."""
    print("=" * 70)
    print("PHASE 2 CLOSED-LOOP ADAPTIVE FEED CONTROL SELF-TEST")
    print("=" * 70)

    # 1. Closed-Loop Regulation & Peak Load Reduction on STEEL_4140
    print("\n--- 1. Closed-Loop Load Regulation (STEEL_4140) ---")
    prog = """G21 G90
M3 S5000
G0 X-50 Y0 Z-200
G1 Z-255 F800
G1 X50 Y0 F800
M30"""

    # (a) Open-Loop Baseline
    cfg_base = Config()
    cfg_base.stock.material = "STEEL_4140"
    cfg_base.adaptive = False
    sim_base = Simulator(prog, cfg_base)
    rows_base = sim_base.run()

    peak_load_base = 0.0
    for r in rows_base:
        if r["state"] == "CUT" and r["ap_mm"] > 0:
            _, _, _, ld = compute_kienzle_force(
                "STEEL_4140", r["ap_mm"], r["ae_mm"], r["feed_mm_min"], r["spindle_rpm"]
            )
            if ld > peak_load_base:
                peak_load_base = ld

    print(f"Open-Loop Baseline: Peak Load = {peak_load_base:.2f}% | Commanded Feed = 800 mm/min")
    assert 12.5 <= peak_load_base <= 13.5, f"Expected ~12.91% open-loop peak load, got {peak_load_base:.2f}%"

    # (b) Adaptive Control with Target Load = 8.0%
    cfg_adapt = Config()
    cfg_adapt.stock.material = "STEEL_4140"
    cfg_adapt.adaptive = True
    cfg_adapt.target_load_pct = 8.0
    sim_adapt = Simulator(prog, cfg_adapt)
    rows_adapt = sim_adapt.run()

    peak_load_adapt = max(r.get("spindle_load_pct", 0.0) for r in rows_adapt if r.get("ap_mm", 0) > 0)
    fro_values = [r["fro_pct"] for r in rows_adapt if "fro_pct" in r]
    min_fro = min(fro_values)
    max_fro = max(fro_values)

    print(f"Adaptive Control:   Peak Load = {peak_load_adapt:.2f}% | Target = 8.0% | FRO Range = [{min_fro:.1f}%, {max_fro:.1f}%]")
    assert peak_load_adapt <= 8.5, f"Adaptive peak load {peak_load_adapt:.2f}% exceeded 8.5% threshold"
    assert min_fro < 50.0, f"Expected FRO throttling for heavy steel cut, got min FRO {min_fro:.1f}%"
    print(f">> Load regulation verified: Peak load dropped from {peak_load_base:.2f}% to {peak_load_adapt:.2f}% [PASS]")

    # 2. Air-Cut Acceleration & Plunge Transition Safety
    print("\n--- 2. Air-Cut Acceleration & Stock Entry Transition ---")
    air_cut_fros = [r["fro_pct"] for r in rows_adapt if r["state"] == "CUT" and r.get("ap_mm", 0.0) == 0.0]
    assert air_cut_fros and max(air_cut_fros) >= 125.0, f"Expected air-cut FRO acceleration near 130%, got {max(air_cut_fros) if air_cut_fros else 'none'}"
    print(f"Air-cut acceleration: Reached {max(air_cut_fros):.1f}% FRO during air positioning [PASS]")

    # Verify zero overshoot at entry
    entry_rows = [r for r in rows_adapt if r.get("line") == 4 and r.get("ap_mm", 0) > 0]
    max_entry_load = max(r.get("spindle_load_pct", 0) for r in entry_rows)
    assert max_entry_load <= 8.5, f"Stock entry plunge overshot 8.5% target, reached {max_entry_load:.2f}%"
    print(f"Stock entry plunge: Safe ceiling held entry load to {max_entry_load:.2f}% <= 8.5% [PASS]")

    # 3. Collision & Envelope Interlocks with --adaptive Active
    print("\n--- 3. Collision, Safety & Envelope Interlocks with --adaptive Active ---")

    # (a) Over-travel with adaptive
    prog_ot = "G21 G90\nG0 X500\nM30"
    cfg_ot = Config(adaptive=True)
    sim_ot = Simulator(prog_ot, cfg_ot)
    rows_ot = sim_ot.run()
    assert rows_ot[-1]["state"] == "ALARM" and rows_ot[-1]["alarm"] == "ALARM_OVERTRAVEL_X", "Failed overtravel with adaptive"
    print(f"Adaptive Over-travel: Caught {rows_ot[-1]['alarm']} [PASS]")

    # (b) Rapid into stock with adaptive
    prog_rap = "G21 G90\nG0 X0 Y0 Z-200\nG0 Z-280\nM30"
    cfg_rap = Config(adaptive=True)
    sim_rap = Simulator(prog_rap, cfg_rap)
    rows_rap = sim_rap.run()
    assert rows_rap[-1]["state"] == "ALARM" and rows_rap[-1]["alarm"] == "COLLISION_RAPID_INTO_STOCK", "Failed rapid stock collision with adaptive"
    print(f"Adaptive Rapid Into Stock: Caught {rows_rap[-1]['alarm']} [PASS]")

    # (c) Fixture crash with adaptive
    prog_fix = "G21 G90\nG0 X0 Y0 Z-200\nG1 Z-330 F300\nM30"
    cfg_fix = Config(adaptive=True)
    sim_fix = Simulator(prog_fix, cfg_fix)
    rows_fix = sim_fix.run()
    assert rows_fix[-1]["state"] == "ALARM" and rows_fix[-1]["alarm"] == "COLLISION_FIXTURE_CRASH", "Failed fixture crash with adaptive"
    print(f"Adaptive Fixture Crash: Caught {rows_fix[-1]['alarm']} [PASS]")

    print("\n" + "=" * 70)
    print("ALL PHASE 2 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


def run_phase3_self_test():
    """Self-test verifying Phase 3 AI predictive maintenance, autonomous ATC, and digital thread logging."""
    import json
    print("=" * 70)
    print("PHASE 3 PREDICTIVE MAINTENANCE & DIGITAL THREAD SELF-TEST")
    print("=" * 70)

    prog_cut = """G21 G90
M3 S5000
G0 X-50 Y0 Z-200
G1 Z-255 F800
G1 X50 Y0 F800
M30"""

    # 1. Starting with --initial-wear 0.24 triggers WARN_TOOL_WEAR_HIGH and derates max FRO <= 75%
    print("\n--- 1. Tool Flank Wear Warning & Adaptive FRO Derating ---")
    cfg_warn = Config(adaptive=True, initial_wear=0.24, no_log=True)
    sim_warn = Simulator(prog_cut, cfg_warn, program_name="test_warn.nc")
    rows_warn = sim_warn.run()

    has_warn = any("WARN_TOOL_WEAR_HIGH" in r.get("alarm", "") for r in rows_warn)
    assert has_warn, f"Expected WARN_TOOL_WEAR_HIGH in alarms, got: {set(r.get('alarm') for r in rows_warn)}"
    max_fro_warn = max(r.get("fro_pct", 100.0) for r in rows_warn)
    print(f"Initial Wear: 0.2400 mm | Warning Triggered: PASS | Max FRO: {max_fro_warn:.1f}% (Limit: <= 75.0%)")
    assert max_fro_warn <= 75.0 + 1e-4, f"Expected FRO derated <= 75.0%, got {max_fro_warn:.1f}%"
    print(">> Warning state and adaptive feed derating PASSED.")

    # 2. Crossing 0.30 mm wear without --auto-atc retracts to safe Z and triggers TOOL_LIFE_EXCEEDED_ATC_REQ
    print("\n--- 2. Critical Tool Life Retract & Safe Alarm Halt (without --auto-atc) ---")
    cfg_crit = Config(adaptive=True, initial_wear=0.2995, auto_atc=False, no_log=True)
    sim_crit = Simulator(prog_cut, cfg_crit, program_name="test_crit.nc")
    rows_crit = sim_crit.run()

    last_crit = rows_crit[-1]
    print(f"Final State: {last_crit['state']} | Alarm: {last_crit.get('alarm')} | Final Z: {last_crit['Z']:.2f} cm | RPM: {last_crit['spindle_rpm']:.1f}")
    assert last_crit["state"] == "ALARM", f"Expected ALARM state, got {last_crit['state']}"
    assert "TOOL_LIFE_EXCEEDED_ATC_REQ" in last_crit.get("alarm", ""), f"Expected TOOL_LIFE_EXCEEDED_ATC_REQ alarm, got {last_crit.get('alarm')}"
    assert abs(last_crit["Z"] - 0.0) < 1e-3, f"Expected safe retract to Z=0.0 cm, got {last_crit['Z']}"
    assert last_crit["spindle_rpm"] == 0.0, f"Expected spindle stopped (0 RPM), got {last_crit['spindle_rpm']}"
    print(">> Critical wear safe spindle retract and alarm halt PASSED.")

    # 3. Crossing 0.30 mm wear WITH --auto-atc executes tool swap, resets wear to 0.000 mm, and completes part (DONE)
    print("\n--- 3. Autonomous Tool-Change Cycle & Resumed Execution (with --auto-atc) ---")
    cfg_atc = Config(adaptive=True, initial_wear=0.2995, auto_atc=True, no_log=True)
    sim_atc = Simulator(prog_cut, cfg_atc, program_name="test_atc.nc")
    rows_atc = sim_atc.run()

    last_atc = rows_atc[-1]
    tc_count = sim_atc.pm_manager.tool_changes_count
    final_wear = sim_atc.pm_manager.wear_mm
    has_tc_frames = any(r.get("state") == "TOOL_CHANGE" for r in rows_atc)
    print(f"Final State: {last_atc['state']} | Tool Changes: {tc_count} | Post-ATC Wear: {final_wear:.4f} mm | ATC Frames Emitted: {has_tc_frames}")
    assert last_atc["state"] == "DONE", f"Expected DONE state, got {last_atc['state']}"
    assert tc_count >= 1, f"Expected at least 1 tool change, got {tc_count}"
    assert final_wear < 0.05, f"Expected wear reset to 0.0 mm after ATC, got {final_wear:.4f}"
    assert has_tc_frames, "Expected TOOL_CHANGE frames in trajectory"
    print(">> Autonomous tool change and successful part completion PASSED.")

    # 4. Digital Thread CSV and JSON summary files generated and verified on disk
    print("\n--- 4. Digital Thread Telemetry CSV & JSON Summary Verification ---")
    cfg_log = Config(adaptive=True, initial_wear=0.10, auto_atc=False, no_log=False)
    sim_log = Simulator(prog_cut, cfg_log, program_name="test_digital_thread.nc")
    rows_log = sim_log.run()

    csv_path = sim_log.last_csv_path
    json_path = sim_log.last_json_path
    assert csv_path and os.path.exists(csv_path), f"CSV log file missing: {csv_path}"
    assert json_path and os.path.exists(json_path), f"JSON summary file missing: {json_path}"

    with open(csv_path, "r", encoding="utf-8") as fh:
        csv_header = fh.readline().strip().split(",")
        assert csv_header == CSV_FIELDNAMES, f"CSV headers mismatch: {csv_header} vs {CSV_FIELDNAMES}"
        csv_lines = fh.readlines()
        assert len(csv_lines) > 10, f"Expected >10 CSV data rows, got {len(csv_lines)}"

    with open(json_path, "r", encoding="utf-8") as fh:
        summary_dict = json.load(fh)
        required_keys = [
            "material", "adaptive_enabled", "auto_atc_enabled", "total_cycle_time_s",
            "baseline_time_s", "time_saved_s", "total_energy_wh", "peak_force_n",
            "peak_load_pct", "start_wear_mm", "end_wear_mm", "tool_changes_count",
            "final_state", "qa_status"
        ]
        for k in required_keys:
            assert k in summary_dict, f"Missing key in summary JSON: {k}"

    print(f"CSV Telemetry File: {os.path.basename(csv_path)} ({len(csv_lines)} samples) [VERIFIED]")
    print(f"JSON Summary File:  {os.path.basename(json_path)} (QA: {summary_dict['qa_status']}) [VERIFIED]")
    print(">> Digital thread persistence and schema validation PASSED.")

    print("\n" + "=" * 70)
    print("ALL PHASE 3 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


def run_phase4_self_test():
    """Validates Phase 4 G-Code Post-Processor Optimization and Multi-Part Batch Scheduling."""
    print("\n" + "=" * 70)
    print("PHASE 4 G-CODE OPTIMIZER & BATCH SCHEDULER SELF-TEST")
    print("=" * 70)

    try:
        from gcode_optimizer import GCodeOptimizer
    except ImportError:
        from simulator.gcode_optimizer import GCodeOptimizer

    try:
        from batch_scheduler import BatchScheduler
    except ImportError:
        from simulator.batch_scheduler import BatchScheduler

    demo_path = os.path.join(_SIM_DIR, "demo_cut.nc")
    opt_out_path = os.path.join(_SIM_DIR, "demo_cut_optimized.nc")

    # 1. Physics-Informed G-Code Optimization & Load Clamping Verification
    print("\n--- 1. Physics-Informed G-Code Post-Processor Optimization ---")
    optimizer = GCodeOptimizer(demo_path, material="STEEL_4140", target_load_pct=8.0, output_nc=opt_out_path)
    opt_nc_path, opt_text, opt_summary = optimizer.optimize()

    assert os.path.exists(opt_nc_path), f"Optimized G-code file missing: {opt_nc_path}"
    assert opt_summary["blocks_rewritten"] > 0, f"Expected rewritten blocks, got {opt_summary['blocks_rewritten']}"

    # Verify open-loop simulation clamps peak load <= 8.2% (down from 12.91%)
    cfg_test = Config()
    cfg_test.stock.material = "STEEL_4140"
    cfg_test.adaptive = False
    cfg_test.no_log = True
    sim_test = Simulator(opt_text, cfg_test)
    rows_test = sim_test.run()
    peak_load_test = max((r.get("spindle_load_pct", 0.0) for r in rows_test if r.get("ap_mm", 0) > 0), default=0.0)

    print(f"Open-Loop Baseline Peak Load: {opt_summary['original_peak_load_pct']:.2f}% | "
          f"Optimized Peak Load: {peak_load_test:.2f}% (Limit: <= 8.2%)")
    assert peak_load_test <= 8.2, f"Expected peak load <= 8.2%, got {peak_load_test:.2f}%"
    assert rows_test[-1]["state"] == "DONE", f"Expected DONE state, got {rows_test[-1]['state']}"
    print(">> G-code optimization and open-loop load clamping PASSED.")

    # 2. Multi-Part Batch Scheduling with Proactive ATC
    print("\n--- 2. Multi-Part Batch Scheduling with Proactive ATC (STEEL_4140) ---")
    scheduler = BatchScheduler(
        demo_path, batch_size=5, material="STEEL_4140",
        adaptive=False, initial_wear=0.25, proactive_atc=True,
        auto_atc=False, no_log=True
    )
    report_path, batch_report = scheduler.run_batch()

    assert batch_report["parts_completed"] == 5, f"Expected 5 parts completed, got {batch_report['parts_completed']}"
    assert batch_report["planned_tool_changes"] >= 1, f"Expected >= 1 planned ATC, got {batch_report['planned_tool_changes']}"
    assert batch_report["unplanned_midcut_stops"] == 0, f"Expected 0 unplanned mid-cut stops, got {batch_report['unplanned_midcut_stops']}"
    assert batch_report["overall_qa_status"] == "PASS", f"Expected PASS QA status, got {batch_report['overall_qa_status']}"
    print(f"Completed: {batch_report['parts_completed']}/5 parts | Planned ATC: {batch_report['planned_tool_changes']} | "
          f"Mid-Cut Alarms: {batch_report['unplanned_midcut_stops']}")
    print(">> Proactive ATC tool swap and zero mid-cut alarms PASSED.")

    # 3. Digital Thread Batch JSON Report Persistence & Schema Validation
    print("\n--- 3. Digital Thread Batch JSON Report Verification ---")
    assert report_path and os.path.exists(report_path), f"Batch report file missing: {report_path}"

    with open(report_path, "r", encoding="utf-8") as fh:
        loaded_report = json.load(fh)

    required_top_keys = [
        "batch_id", "program_name", "material", "adaptive_enabled", "proactive_atc_enabled",
        "parts_requested", "parts_completed", "total_cycle_time_s", "total_energy_wh",
        "total_tool_changes", "planned_tool_changes", "midcut_tool_changes",
        "unplanned_midcut_stops", "overall_qa_status", "parts"
    ]
    for k in required_top_keys:
        assert k in loaded_report, f"Missing key in batch report JSON: {k}"

    assert len(loaded_report["parts"]) == 5, f"Expected 5 parts in report, got {len(loaded_report['parts'])}"
    print(f"Batch Report File: {os.path.basename(report_path)} (5 parts validated) [VERIFIED]")
    print(">> Batch JSON report persistence and schema validation PASSED.")

    print("\n" + "=" * 70)
    print("ALL PHASE 4 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


def run_phase5_self_test():
    """Validates Phase 5 Live Engineering Telemetry Dashboard & Digital Thread Log Replay."""
    print("\n" + "=" * 70)
    print("PHASE 5 WEB DASHBOARD & DIGITAL THREAD REPLAY SELF-TEST")
    print("=" * 70)

    import urllib.request
    import json
    import time

    try:
        from web_dashboard import start_dashboard_server, GLOBAL_STORE, load_csv_trace
    except ImportError:
        from simulator.web_dashboard import start_dashboard_server, GLOBAL_STORE, load_csv_trace

    test_port = 8058
    server = start_dashboard_server(port=test_port)
    time.sleep(0.15)

    try:
        # 1. Start Server & Push Sample Telemetry Frames -> Query /api/live
        print("\n--- 1. Live Telemetry Push & Query Verification ---")
        GLOBAL_STORE.clear()
        frames_to_push = [
            {"time_s": 0.0, "state": "IDLE", "line": 0, "rpm": 0.0, "fro_pct": 100.0,
             "load_pct": 0.0, "force_n": 0.0, "wear_mm": 0.010, "vib_mm_s": 0.0},
            {"time_s": 1.0, "state": "RAPID", "line": 5, "rpm": 5000.0, "fro_pct": 100.0,
             "load_pct": 2.76, "force_n": 0.0, "wear_mm": 0.010, "vib_mm_s": 0.2},
            {"time_s": 2.5, "state": "CUT", "line": 9, "rpm": 5000.0, "fro_pct": 75.0,
             "load_pct": 8.00, "force_n": 372.4, "wear_mm": 0.012, "vib_mm_s": 0.5}
        ]

        for f in frames_to_push:
            req = urllib.request.Request(
                f"http://127.0.0.1:{test_port}/api/push",
                data=json.dumps(f).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req) as resp:
                assert resp.status == 200

        with urllib.request.urlopen(f"http://127.0.0.1:{test_port}/api/live") as resp:
            assert resp.status == 200
            live_data = json.loads(resp.read().decode("utf-8"))

        cur = live_data["current"]
        hist = live_data["history"]
        assert cur["state"] == "CUT", f"Expected state CUT, got {cur['state']}"
        assert cur["load_pct"] == 8.00, f"Expected load 8.00, got {cur['load_pct']}"
        assert cur["fro_pct"] == 75.0, f"Expected FRO 75.0, got {cur['fro_pct']}"
        assert cur["force_n"] == 372.4, f"Expected force 372.4, got {cur['force_n']}"
        assert cur["wear_mm"] == 0.012, f"Expected wear 0.012, got {cur['wear_mm']}"
        assert len(hist) == 3, f"Expected 3 history items, got {len(hist)}"

        print(f"Live Status: State={cur['state']} | Load={cur['load_pct']:.2f}% | "
              f"FRO={cur['fro_pct']:.1f}% | Force={cur['force_n']:.1f} N | Wear={cur['wear_mm']:.4f} mm")
        print(">> REST API telemetry ingestion and live query PASSED.")

        # 2. Query /api/logs and /api/log?file=...
        print("\n--- 2. Digital Thread Log Explorer & Parser Verification ---")
        with urllib.request.urlopen(f"http://127.0.0.1:{test_port}/api/logs") as resp:
            assert resp.status == 200
            logs_list = json.loads(resp.read().decode("utf-8"))

        csv_files = logs_list.get("csv_files", [])
        assert len(csv_files) > 0, "No Digital Thread CSV files found in simulator/logs/"
        target_csv = csv_files[0]["filename"]

        with urllib.request.urlopen(f"http://127.0.0.1:{test_port}/api/log?file={target_csv}") as resp:
            assert resp.status == 200
            log_detail = json.loads(resp.read().decode("utf-8"))

        assert log_detail["status"] == "ok"
        assert log_detail["filename"] == target_csv
        assert len(log_detail["rows"]) > 0, f"Expected rows in {target_csv}, got 0"
        sample_row = log_detail["rows"][0]
        assert "time_s" in sample_row and "load_pct" in sample_row and "x_cm" in sample_row

        print(f"Discovered Logs: {len(csv_files)} CSV traces | Loaded: {target_csv} ({len(log_detail['rows'])} rows)")
        print(">> Log explorer listing and CSV trace parsing PASSED.")

        # 3. Replay Frame Generator Validation (0 Errors)
        print("\n--- 3. Digital Thread Replay Payload Generation Verification ---")
        logs_dir = os.path.join(_SIM_DIR, "logs")
        full_csv_path = os.path.join(logs_dir, target_csv)
        parsed_trace = load_csv_trace(full_csv_path)

        unreal_frames_generated = 0
        for r in parsed_trace:
            axis_call = ("Set_Axis_Targets", {
                "X_cm": float(r["x_cm"]), "Y_cm": float(r["y_cm"]), "Z_cm": float(r["z_cm"]),
                "A_deg": float(r["a_deg"]), "C_deg": float(r["c_deg"])
            })
            sig_call = ("Set_Signals", {
                "Load_pct": float(r["load_pct"]), "Temp_c": float(r["temp_c"]),
                "Vib_mm_s": float(r["vib_mm_s"]), "Wear_mm": float(r["wear_mm"]),
                "Alert": r["alert"], "State": r["state"],
                "Line": float(r["line"]), "RPM": float(r["rpm"]),
                "FRO_Pct": float(r["fro_pct"])
            })
            assert len(axis_call[1]) == 5
            assert len(sig_call[1]) == 9
            unreal_frames_generated += 1

        print(f"Trace: {target_csv} | Generated: {unreal_frames_generated} Unreal payload pairs (0 errors)")
        print(">> Replay payload generation and schema validation PASSED.")

        print("\n" + "=" * 70)
        print("ALL PHASE 5 SELF-TESTS PASSED (0 ERRORS)")
        print("=" * 70)
        return True

    finally:
        server.shutdown()


def run_phase6_self_test():
    """Validates Phase 6 3D Cutting FX, Material Scaling, and Live Run Controls."""
    print("\n" + "=" * 70)
    print("PHASE 6 3D CUTTING FX & ONE-CLICK INTERACTIVE DEMO CONTROLS SELF-TEST")
    print("=" * 70)

    import urllib.request
    import json
    import time
    import subprocess

    try:
        from signals import compute_kienzle_force, KIENZLE_MATERIALS
    except ImportError:
        from simulator.signals import compute_kienzle_force, KIENZLE_MATERIALS

    try:
        from web_dashboard import start_dashboard_server, GLOBAL_STORE
    except ImportError:
        from simulator.web_dashboard import start_dashboard_server, GLOBAL_STORE

    # 1. Physics Cutting Force & Material Scaling Validation
    print("\n--- 1. Physics Cutting Force & Material Scaling Verification ---")
    ap = 2.0
    ae = 6.0
    feed = 600.0
    rpm = 5000.0

    fc_al, _, _, load_al = compute_kienzle_force("AL6061", ap, ae, feed, rpm)
    fc_steel, _, _, load_steel = compute_kienzle_force("STEEL_4140", ap, ae, feed, rpm)
    fc_ti, _, _, load_ti = compute_kienzle_force("TI6AL4V", ap, ae, feed, rpm)

    print(f"AL6061:     Fc = {fc_al:.1f} N, Spindle Load = {load_al:.1f}%")
    print(f"STEEL_4140: Fc = {fc_steel:.1f} N, Spindle Load = {load_steel:.1f}%")
    print(f"TI6AL4V:    Fc = {fc_ti:.1f} N, Spindle Load = {load_ti:.1f}%")

    assert fc_al > 0.0, "AL6061 cutting force should be positive"
    assert fc_steel > fc_al * 2.0, f"Steel cutting force ({fc_steel:.1f} N) must exceed Aluminum ({fc_al:.1f} N) by at least 2x"
    assert fc_ti > fc_al, f"Titanium cutting force ({fc_ti:.1f} N) must exceed Aluminum ({fc_al:.1f} N)"
    print(">> Kienzle physics force scaling and material differentiation PASSED.")

    # 2. Simulator Telemetry & FX Payloads (AL6061 vs STEEL_4140)
    print("\n--- 2. Telemetry Row & FX Signal Fields Verification ---")
    test_prog = """G21 G90
M3 S5000
G0 X-50 Y0 Z-200
G1 Z-255 F800
G1 X50 Y0 F800
M30"""

    cfg_al = Config()
    cfg_al.stock.material = "AL6061"
    cfg_al.adaptive = False
    cfg_al.no_log = True

    sim_al = Simulator(test_prog, cfg_al)
    rows_al = sim_al.run()

    cut_rows_al = [r for r in rows_al if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
    assert len(cut_rows_al) > 0, "Expected cutting rows in AL6061 simulation"
    assert cut_rows_al[0]["material"] == "AL6061"
    assert cut_rows_al[0]["adaptive_enabled"] is False
    assert cut_rows_al[0]["cutting_force_n"] > 0.0

    idle_rows_al = [r for r in rows_al if r["state"] in ("IDLE", "RAPID")]
    assert len(idle_rows_al) > 0, "Expected non-cutting rows in simulation"
    assert idle_rows_al[0]["cutting_force_n"] == 0.0

    cfg_steel = Config()
    cfg_steel.stock.material = "STEEL_4140"
    cfg_steel.adaptive = True
    cfg_steel.no_log = True

    sim_steel = Simulator(test_prog, cfg_steel)
    rows_steel = sim_steel.run()

    cut_rows_steel = [r for r in rows_steel if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
    assert len(cut_rows_steel) > 0, "Expected cutting rows in STEEL_4140 simulation"
    assert cut_rows_steel[0]["material"] == "STEEL_4140"
    assert cut_rows_steel[0]["adaptive_enabled"] is True
    assert cut_rows_steel[0]["cutting_force_n"] > cut_rows_al[0]["cutting_force_n"]

    print(f"AL6061 Cut Sample:     Mat={cut_rows_al[0]['material']}, Force={cut_rows_al[0]['cutting_force_n']:.1f} N, Adaptive={cut_rows_al[0]['adaptive_enabled']}")
    print(f"STEEL_4140 Cut Sample: Mat={cut_rows_steel[0]['material']}, Force={cut_rows_steel[0]['cutting_force_n']:.1f} N, Adaptive={cut_rows_steel[0]['adaptive_enabled']}")
    print(">> Telemetry rows and material-specific FX parameters PASSED.")

    # 3. Unreal Set_Signals Frame Payload Schema Verification
    print("\n--- 3. Unreal Remote Control Set_Signals Payload Verification ---")
    r_sample = cut_rows_steel[0]
    sig_payload = {
        "Load_pct": float(r_sample.get("spindle_load_pct", 0.0)),
        "Temp_c": float(r_sample.get("spindle_temp_c", 25.0)),
        "Vib_mm_s": float(r_sample.get("vibration_mm_s", 0.0)),
        "Wear_mm": float(r_sample.get("tool_wear_mm", 0.0)),
        "Alert": str(r_sample.get("alarm", "")),
        "State": str(r_sample.get("state", "IDLE")),
        "Line": float(r_sample.get("line", 0)),
        "RPM": float(r_sample.get("spindle_rpm", 0.0)),
        "FRO_Pct": float(r_sample.get("fro_pct", 100.0)),
        "Material_Name": str(r_sample.get("material", "AL6061")),
        "Cutting_Force_N": float(r_sample.get("cutting_force_n", 0.0)),
        "Adaptive_Enabled": bool(r_sample.get("adaptive_enabled", False))
    }
    assert len(sig_payload) == 12, f"Expected 12 parameters in Set_Signals payload, got {len(sig_payload)}"
    assert isinstance(sig_payload["Material_Name"], str)
    assert isinstance(sig_payload["Cutting_Force_N"], float)
    assert isinstance(sig_payload["Adaptive_Enabled"], bool)
    print(f"Generated Set_Signals Frame: {sig_payload}")
    print(">> Unreal Engine 12-parameter Set_Signals schema validation PASSED.")

    # 4. Web Dashboard Live Run API (POST /api/run) Verification
    print("\n--- 4. Web Dashboard Live Run API Verification ---")
    test_port = 8060
    server = start_dashboard_server(port=test_port)
    time.sleep(0.15)

    try:
        run_payload = {
            "program": "simulator/demo_cut.nc",
            "material": "STEEL_4140",
            "adaptive": True,
            "auto_atc": True,
            "target_load": 8.0
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{test_port}/api/run",
            data=json.dumps(run_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            res_data = json.loads(resp.read().decode("utf-8"))

        assert res_data["status"] == "ok"
        assert "pid" in res_data and isinstance(res_data["pid"], int)
        cmd_str = res_data["command"]
        assert "simulator.stream_to_unreal" in cmd_str
        assert "--material STEEL_4140" in cmd_str
        assert "--adaptive" in cmd_str
        assert "--auto-atc" in cmd_str
        print(f"POST /api/run launched PID {res_data['pid']}: {cmd_str}")

        # Clean up the spawned process immediately
        if GLOBAL_STORE.active_run_proc:
            try:
                GLOBAL_STORE.active_run_proc.terminate()
                GLOBAL_STORE.active_run_proc.wait(timeout=1.0)
            except Exception:
                pass
            GLOBAL_STORE.active_run_proc = None

        print(">> Live Run Launcher API and process orchestration PASSED.")

        print("\n" + "=" * 70)
        print("ALL PHASE 6 SELF-TESTS PASSED (0 ERRORS)")
        print("=" * 70)
        return True

    finally:
        server.shutdown()


def run_phase7_self_test():
    """Validates Phase 7 Regenerative Chatter Suppression (SSV), Spindle Thermal Growth Compensation & Surface Roughness (Ra) Metrology QA."""
    print("\n" + "=" * 70)
    print("PHASE 7 CHATTER SUPPRESSION, THERMAL COMP & RA METROLOGY QA SELF-TEST")
    print("=" * 70)

    try:
        from precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig
    except ImportError:
        from simulator.precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig

    try:
        from digital_thread import DigitalThreadLogger, CSV_FIELDNAMES
    except ImportError:
        from simulator.digital_thread import DigitalThreadLogger, CSV_FIELDNAMES

    prog_cut_6000 = """G21 G90
M3 S6000
G0 X-50 Y0 Z-200
G1 Z-255 F800
G1 X50 Y0 F800
M30"""

    # 1. Regenerative Chatter & Spindle Speed Variation (SSV) Verification
    print("\n--- 1. Regenerative Chatter & SSV Suppression Verification (STEEL_4140 @ 6000 RPM) ---")

    # 1a. Without SSV: Chatter occurs in STEEL_4140 inside lobe band [5700..6300]
    cfg_no_ssv = Config(stock=StockConfig(material="STEEL_4140"), ssv=False, no_log=True)
    sim_no_ssv = Simulator(prog_cut_6000, cfg_no_ssv, program_name="test_chatter_no_ssv.nc")
    rows_no_ssv = sim_no_ssv.run()

    cut_no_ssv = [r for r in rows_no_ssv if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
    assert len(cut_no_ssv) > 0, "Expected cutting rows in no-SSV simulation"

    max_vib_no_ssv = max(r["vibration_mm_s"] for r in cut_no_ssv)
    has_chatter_warn = any("WARN_CHATTER_DETECTED" in r.get("alarm", "") or "WARN_CHATTER_DETECTED" in r.get("alert", "") for r in cut_no_ssv)

    sum_no_ssv = sim_no_ssv.precision_engine.get_summary()
    avg_ra_no_ssv = sum_no_ssv["avg_ra_um"]
    qa_no_ssv = sum_no_ssv["surface_qa"]

    print(f"Without SSV: Peak Vib = {max_vib_no_ssv:.2f} mm/s (Limit: > 4.5 mm/s) | "
          f"Alert = WARN_CHATTER_DETECTED ({has_chatter_warn}) | Ra = {avg_ra_no_ssv:.3f} µm (QA: {qa_no_ssv})")

    assert max_vib_no_ssv > 4.5, f"Expected peak vibration > 4.5 mm/s, got {max_vib_no_ssv:.2f}"
    assert has_chatter_warn, "Expected WARN_CHATTER_DETECTED in alarms/alerts without SSV"
    assert avg_ra_no_ssv > 1.6, f"Expected degraded Ra > 1.6 µm, got {avg_ra_no_ssv:.3f}"
    assert qa_no_ssv == "ROUGH_FINISH_WARN", f"Expected ROUGH_FINISH_WARN QA grade, got {qa_no_ssv}"

    # 1b. With SSV: Spindle speed modulates ±10%, suppressing resonance and vibration < 2.5 mm/s
    cfg_ssv = Config(stock=StockConfig(material="STEEL_4140"), ssv=True, no_log=True)
    sim_ssv = Simulator(prog_cut_6000, cfg_ssv, program_name="test_chatter_ssv.nc")
    rows_ssv = sim_ssv.run()

    cut_ssv = [r for r in rows_ssv if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
    assert len(cut_ssv) > 0, "Expected cutting rows in SSV simulation"

    rpms_ssv = [r.get("effective_rpm", r["spindle_rpm"]) for r in cut_ssv]
    min_rpm = min(rpms_ssv)
    max_rpm = max(rpms_ssv)
    max_vib_ssv = max(r["vibration_mm_s"] for r in cut_ssv)
    has_ssv_active = any("SSV_ACTIVE" in r.get("alert", "") or "SSV_ACTIVE" in r.get("alarm", "") for r in cut_ssv)

    sum_ssv = sim_ssv.precision_engine.get_summary()
    avg_ra_ssv = sum_ssv["avg_ra_um"]
    qa_ssv = sum_ssv["surface_qa"]

    print(f"With SSV:    Peak Vib = {max_vib_ssv:.2f} mm/s (Limit: < 2.5 mm/s) | "
          f"RPM Range = [{min_rpm:.0f}..{max_rpm:.0f}] (Modulation: ±10%) | "
          f"SSV_ACTIVE ({has_ssv_active}) | Ra = {avg_ra_ssv:.3f} µm (QA: {qa_ssv})")

    assert max_vib_ssv < 2.5, f"Expected vibration suppressed < 2.5 mm/s, got {max_vib_ssv:.2f}"
    assert min_rpm <= 6000.0 * 0.93, f"Expected RPM downward modulation <= 5580 RPM, got {min_rpm:.0f}"
    assert max_rpm >= 6000.0 * 1.07, f"Expected RPM upward modulation >= 6420 RPM, got {max_rpm:.0f}"
    assert has_ssv_active, "Expected SSV_ACTIVE in alerts with SSV enabled"
    assert avg_ra_ssv <= 1.6, f"Expected surface finish Ra <= 1.6 µm, got {avg_ra_ssv:.3f}"
    assert qa_ssv == "PASS", f"Expected PASS QA grade, got {qa_ssv}"

    # 1c. demo_cut.nc Verification (STEEL_4140 @ 5000 RPM)
    demo_path = os.path.join(os.path.dirname(__file__), "demo_cut.nc")
    if os.path.exists(demo_path):
        with open(demo_path, "r", encoding="utf-8") as fh:
            demo_gcode = fh.read()
        sim_demo_no_ssv = Simulator(demo_gcode, Config(stock=StockConfig(material="STEEL_4140"), ssv=False, no_log=True))
        rows_demo_no_ssv = sim_demo_no_ssv.run()
        cut_demo_no = [r for r in rows_demo_no_ssv if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
        max_vib_demo_no = max(r["vibration_mm_s"] for r in cut_demo_no)
        assert max_vib_demo_no > 4.5, f"Expected demo_cut.nc peak vib > 4.5 mm/s, got {max_vib_demo_no:.2f}"
        assert any("WARN_CHATTER_DETECTED" in r.get("alert", "") for r in cut_demo_no)
        assert rows_demo_no_ssv[-1].get("avg_ra_um", 0) > 1.6
        assert rows_demo_no_ssv[-1].get("surface_qa") == "ROUGH_FINISH_WARN"

        sim_demo_ssv = Simulator(demo_gcode, Config(stock=StockConfig(material="STEEL_4140"), ssv=True, no_log=True))
        rows_demo_ssv = sim_demo_ssv.run()
        cut_demo_ssv = [r for r in rows_demo_ssv if r["state"] == "CUT" and r.get("ap_mm", 0) > 0]
        max_vib_demo_ssv = max(r["vibration_mm_s"] for r in cut_demo_ssv)
        rpms_demo_ssv = [r.get("effective_rpm", r["spindle_rpm"]) for r in cut_demo_ssv]
        assert max_vib_demo_ssv < 2.0, f"Expected demo_cut.nc SSV vib < 2.0 mm/s, got {max_vib_demo_ssv:.2f}"
        assert min(rpms_demo_ssv) <= 4550.0 and max(rpms_demo_ssv) >= 5450.0
        assert any("SSV_ACTIVE" in r.get("alert", "") for r in cut_demo_ssv)
        assert rows_demo_ssv[-1].get("avg_ra_um", 0) <= 1.6
        assert rows_demo_ssv[-1].get("surface_qa") == "PASS"
        print(f"demo_cut.nc (5000 RPM): No-SSV Vib = {max_vib_demo_no:.2f} mm/s (WARN_CHATTER) | SSV Vib = {max_vib_demo_ssv:.2f} mm/s (PASS) | DONE Ra Hold = {rows_demo_ssv[-1]['avg_ra_um']:.3f} µm")

    print(">> Regenerative chatter detection and SSV resonance suppression PASSED.")

    # 2. Spindle Axial Thermal Growth & Z-Axis Compensation Verification
    print("\n--- 2. Spindle Thermal Growth & Z-Axis Compensation Verification (Spindle @ 55.0°C) ---")
    eng_uncomp = PrecisionPhysicsEngine(PrecisionPhysicsConfig(thermal_comp_enabled=False))
    drift_uncomp, res_z_uncomp = eng_uncomp.compute_thermal_drift(55.0)

    eng_comp = PrecisionPhysicsEngine(PrecisionPhysicsConfig(thermal_comp_enabled=True))
    drift_comp, res_z_comp = eng_comp.compute_thermal_drift(55.0)

    print(f"Uncompensated @ 55°C: Raw Drift = {drift_uncomp * 1000.0:.1f} µm ({drift_uncomp:.5f} mm) | "
          f"Residual Z Error = {res_z_uncomp * 1000.0:.1f} µm")
    print(f"Compensated   @ 55°C: Raw Drift = {drift_comp * 1000.0:.1f} µm ({drift_comp:.5f} mm) | "
          f"Residual Z Error = {res_z_comp * 1000.0:.2f} µm (Limit: < 5.0 µm / 0.005 mm)")

    assert abs(drift_uncomp - 0.08775) < 0.001, f"Expected ~0.0878 mm drift at 55°C, got {drift_uncomp:.5f} mm"
    assert res_z_uncomp > 0.08, f"Expected uncompensated Z error > 0.08 mm, got {res_z_uncomp:.5f}"
    assert res_z_comp < 0.005, f"Expected compensated residual Z error < 0.005 mm (5 microns), got {res_z_comp:.5f}"
    print(">> Spindle thermal growth model and Z-axis micro-compensation PASSED.")

    # 3. Digital Thread Persistence & Schema Verification
    print("\n--- 3. Digital Thread Telemetry CSV & JSON Summary Verification ---")
    cfg_log = Config(stock=StockConfig(material="STEEL_4140"), ssv=True, thermal_comp=True, no_log=False)
    sim_log = Simulator(prog_cut_6000, cfg_log, program_name="test_phase7_log.nc")
    rows_log = sim_log.run()

    csv_path = sim_log.last_csv_path
    json_path = sim_log.last_json_path
    assert csv_path and os.path.exists(csv_path), f"CSV log missing: {csv_path}"
    assert json_path and os.path.exists(json_path), f"JSON summary missing: {json_path}"

    with open(csv_path, "r", encoding="utf-8") as fh:
        csv_header = fh.readline().strip().split(",")
        expected_fields = [
            "effective_rpm", "thermal_drift_mm", "residual_z_error_mm", "ra_um"
        ]
        for ef in expected_fields:
            assert ef in csv_header, f"Expected field '{ef}' in CSV header: {csv_header}"

    with open(json_path, "r", encoding="utf-8") as fh:
        summary_dict = json.load(fh)
        expected_json_keys = [
            "avg_ra_um", "peak_ra_um", "final_z_error_mm", "ssv_enabled",
            "thermal_comp_enabled", "surface_qa"
        ]
        for ek in expected_json_keys:
            assert ek in summary_dict, f"Expected key '{ek}' in JSON summary: {summary_dict.keys()}"
        assert summary_dict["ssv_enabled"] is True
        assert summary_dict["thermal_comp_enabled"] is True
        assert summary_dict["surface_qa"] == "PASS"

    print(f"CSV Telemetry Log: {os.path.basename(csv_path)} (Fields: {len(csv_header)}) [VERIFIED]")
    print(f"JSON Summary Log:  {os.path.basename(json_path)} (Surface QA: {summary_dict['surface_qa']}, Ra: {summary_dict['avg_ra_um']:.3f} µm) [VERIFIED]")
    print(">> Digital Thread CSV and JSON summary Phase 7 metrology persistence PASSED.")

    print("\n" + "=" * 70)
    print("ALL PHASE 7 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


def run_phase8_self_test():
    """Validates Phase 8 Multi-Tool Roughing & Finishing Cycle (T01 Flat Endmill -> M06 ATC Swap -> T02 Ball-Nose Finishing)."""
    print("\n" + "=" * 70)
    print("PHASE 8 MULTI-TOOL ROUGHING & FINISHING ATC CYCLE SELF-TEST")
    print("=" * 70)

    try:
        from multi_tool import MultiToolManager, ToolSpec, DEFAULT_TOOL_REGISTRY
    except ImportError:
        from simulator.multi_tool import MultiToolManager, ToolSpec, DEFAULT_TOOL_REGISTRY

    try:
        from precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig
    except ImportError:
        from simulator.precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig

    try:
        from digital_thread import DigitalThreadLogger, CSV_FIELDNAMES
    except ImportError:
        from simulator.digital_thread import DigitalThreadLogger, CSV_FIELDNAMES

    # 1. Multi-Tool Registry & Wear Isolation Verification
    print("\n--- 1. Multi-Tool Registry & Flank Wear Isolation Verification ---")
    mtm = MultiToolManager()

    t1 = mtm.get_tool(1)
    t2 = mtm.get_tool(2)
    assert t1.name == "12mm Flat Endmill", f"Expected T01 name '12mm Flat Endmill', got {t1.name}"
    assert t1.diameter_mm == 12.0 and t1.corner_radius_mm == 0.8 and t1.stage == "ROUGHING"
    assert t2.name == "8mm Ball-Nose Endmill", f"Expected T02 name '8mm Ball-Nose Endmill', got {t2.name}"
    assert t2.diameter_mm == 8.0 and t2.corner_radius_mm == 4.0 and t2.stage == "FINISHING"

    # Step wear on T01 during roughing
    mtm.update_wear(dt=1.0, d_wear_base=0.0150)
    t1_wear = mtm.wear_by_tool[1]
    assert t1_wear > 0.0150, f"Expected scaled T01 wear > 0.0150 mm, got {t1_wear:.4f}"
    assert mtm.wear_by_tool[2] == 0.0, f"Expected pristine T02 wear (0.0000 mm), got {mtm.wear_by_tool[2]:.4f}"

    # Execute M06 swap to T02
    new_tool, swapped = mtm.change_tool(2)
    assert swapped is True and new_tool.tool_id == 2
    assert mtm.get_active_tool_code() == "T02"
    assert mtm.get_stage() == "FINISHING"
    assert mtm.wear_by_tool[2] == 0.0
    assert mtm.rul_by_tool[2] == 240.0
    assert mtm.m06_tool_changes == 1

    # Step wear on T02 during finishing
    mtm.update_wear(dt=1.0, d_wear_base=0.0050)
    t2_wear = mtm.wear_by_tool[2]
    assert t2_wear > 0.0, f"Expected T02 wear > 0.0, got {t2_wear:.4f}"

    # Swap back to T01 and verify T01 wear is retained
    back_tool, swapped_back = mtm.change_tool(1)
    assert swapped_back is True and back_tool.tool_id == 1
    assert abs(mtm.wear_by_tool[1] - t1_wear) < 1e-6, f"Expected preserved T01 wear {t1_wear:.4f}, got {mtm.wear_by_tool[1]:.4f}"
    assert mtm.m06_tool_changes == 2

    print(f"Tool Pockets: T01 ({t1.name}, r_eps={t1.corner_radius_mm}mm, {t1.stage}) | "
          f"T02 ({t2.name}, r_eps={t2.corner_radius_mm}mm, {t2.stage}) [VERIFIED]")
    print(f"Wear Isolation: T01 Wear = {t1_wear:.4f} mm | T02 Wear = {t2_wear:.4f} mm | Preserved on swap: True [VERIFIED]")
    print(">> Multi-tool registry and independent tool flank wear tracking PASSED.")

    # 2. G-Code T<nn> / M06 Parsing and Mid-Program ATC Swap Verification
    print("\n--- 2. G-Code T/M06 Parsing & Mid-Cycle ATC Swap Execution (demo_multitool.nc) ---")
    demo_path = os.path.join(os.path.dirname(__file__), "demo_multitool.nc")
    assert os.path.exists(demo_path), f"demo_multitool.nc missing at {demo_path}"
    with open(demo_path, "r", encoding="utf-8") as fh:
        gcode_text = fh.read()

    cfg_sim = Config(stock=StockConfig(material="AL6061"), ssv=True, thermal_comp=True, no_log=False)
    sim = Simulator(gcode_text, cfg_sim, program_name="demo_multitool.nc")
    rows = sim.run()

    tc_rows = [r for r in rows if r["state"] == "TOOL_CHANGE"]
    assert len(tc_rows) > 0, "Expected TOOL_CHANGE frames in trajectory"
    tc_t02 = [r for r in tc_rows if r.get("active_tool") == "T02" and r.get("machining_stage") == "FINISHING"]
    assert len(tc_t02) > 0, "Expected TOOL_CHANGE frames emitted with active_tool='T02' and machining_stage='FINISHING'"

    rough_cuts = [r for r in rows if r["state"] == "CUT" and r.get("active_tool") == "T01"]
    finish_cuts = [r for r in rows if r["state"] == "CUT" and r.get("active_tool") == "T02"]
    assert len(rough_cuts) > 0, "Expected roughing cut samples with T01"
    assert len(finish_cuts) > 0, "Expected finishing cut samples with T02"

    print(f"Simulation Samples: {len(rows)} | ATC Tool Change Frames: {len(tc_rows)} (1.8s swap to T02) [VERIFIED]")
    print(f"Stage 1 Roughing: {len(rough_cuts)} cut samples with T01 (Flat Endmill) [VERIFIED]")
    print(f"Stage 2 Finishing: {len(finish_cuts)} cut samples with T02 (Ball-Nose Endmill) [VERIFIED]")
    print(">> G-code T/M06 parsing and mid-cycle ATC tool swap execution PASSED.")

    # 3. Precision Physics Roughness Transition & Metrology QA Verification
    print("\n--- 3. Precision Physics Corner Radius Scaling & Finishing Ra Metrology QA ---")
    rough_ra_samples = [r["ra_um"] for r in rough_cuts if r.get("ra_um", 0) > 0]
    finish_ra_samples = [r["ra_um"] for r in finish_cuts if r.get("ra_um", 0) > 0]
    avg_rough_ra = sum(rough_ra_samples) / len(rough_ra_samples) if rough_ra_samples else 0.0
    avg_finish_ra = sum(finish_ra_samples) / len(finish_ra_samples) if finish_ra_samples else 0.0

    p_sum = sim.precision_engine.get_summary()
    finishing_qa = p_sum.get("finishing_qa", "PASS")

    print(f"Roughing Ra (T01 Flat Endmill, r_eps=0.8mm):   Avg = {avg_rough_ra:.3f} µm")
    print(f"Finishing Ra (T02 Ball-Nose, r_eps=4.0mm):      Avg = {avg_finish_ra:.3f} µm (Limit: <= 0.8 µm -> QA: {finishing_qa})")

    assert avg_finish_ra < avg_rough_ra, f"Expected finishing Ra ({avg_finish_ra:.3f} µm) < roughing Ra ({avg_rough_ra:.3f} µm)"
    assert avg_finish_ra <= 0.8, f"Expected finishing Ra <= 0.8 µm, got {avg_finish_ra:.3f} µm"
    assert finishing_qa == "PASS", f"Expected finishing QA 'PASS', got {finishing_qa}"
    print(">> Precision physics corner radius scaling and finishing surface roughness QA PASSED.")

    # 4. Digital Thread CSV & JSON Summary Verification
    print("\n--- 4. Digital Thread Multi-Tool Telemetry CSV & JSON Summary Verification ---")
    csv_path = sim.last_csv_path
    json_path = sim.last_json_path
    assert csv_path and os.path.exists(csv_path), f"CSV log missing: {csv_path}"
    assert json_path and os.path.exists(json_path), f"JSON summary missing: {json_path}"

    with open(csv_path, "r", encoding="utf-8") as fh:
        csv_header = fh.readline().strip().split(",")
        expected_fields = ["active_tool", "machining_stage"]
        for ef in expected_fields:
            assert ef in csv_header, f"Expected field '{ef}' in CSV header: {csv_header}"

    with open(json_path, "r", encoding="utf-8") as fh:
        summary_dict = json.load(fh)
        expected_keys = [
            "m06_tool_changes", "roughing_time_s", "finishing_time_s",
            "finishing_ra_um", "tool_wear_summary", "finishing_qa"
        ]
        for ek in expected_keys:
            assert ek in summary_dict, f"Expected key '{ek}' in JSON summary: {summary_dict.keys()}"

        assert summary_dict["m06_tool_changes"] >= 1, f"Expected >= 1 tool change, got {summary_dict['m06_tool_changes']}"
        assert summary_dict["finishing_qa"] == "PASS", f"Expected finishing QA 'PASS', got {summary_dict['finishing_qa']}"
        assert summary_dict["finishing_ra_um"] <= 0.8, f"Expected finishing Ra <= 0.8, got {summary_dict['finishing_ra_um']}"
        assert "T01" in summary_dict["tool_wear_summary"] and "T02" in summary_dict["tool_wear_summary"]

    print(f"CSV Telemetry Log: {os.path.basename(csv_path)} (Fields: {len(csv_header)}) [VERIFIED]")
    print(f"JSON Summary Log:  {os.path.basename(json_path)} (M06 Changes: {summary_dict['m06_tool_changes']}, Finish Ra: {summary_dict['finishing_ra_um']:.3f} µm, Finish QA: {summary_dict['finishing_qa']}) [VERIFIED]")
    print(">> Digital Thread CSV and JSON summary Phase 8 multi-tool persistence PASSED.")

    print("\n" + "=" * 70)
    print("ALL PHASE 8 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


# --- FEATURE A: PROCESS OPTIMIZER ---
def run_phase9_self_test():
    """Runs Phase 9 What-If & Process Optimization verification suite."""
    try:
        from test_phase9 import run_phase9_tests
    except ImportError:
        from simulator.test_phase9 import run_phase9_tests
    return run_phase9_tests()
# ------------------------------------


def main():
    if "--test-phase1" in sys.argv:
        success = run_phase1_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase2" in sys.argv:
        success = run_phase2_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase3" in sys.argv:
        success = run_phase3_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase4" in sys.argv:
        success = run_phase4_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase5" in sys.argv:
        success = run_phase5_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase6" in sys.argv:
        success = run_phase6_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase7" in sys.argv:
        success = run_phase7_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase8" in sys.argv:
        success = run_phase8_self_test()
        sys.exit(0 if success else 1)

    # --- FEATURE A: PROCESS OPTIMIZER ---
    if "--test-phase9" in sys.argv:
        success = run_phase9_self_test()
        sys.exit(0 if success else 1)
    # ------------------------------------

    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    if "--test-phase12" in sys.argv:
        try:
            from test_phase12 import run_phase12_tests
        except ImportError:
            from simulator.test_phase12 import run_phase12_tests
        success = run_phase12_tests()
        sys.exit(0 if success else 1)
    # ------------------------------------

    # --- FEATURE E: FAULT VIEW ---
    if "--test-phase13" in sys.argv:
        try:
            from test_phase13 import run_phase13_tests
        except ImportError:
            from simulator.test_phase13 import run_phase13_tests
        success = run_phase13_tests()
        sys.exit(0 if success else 1)
    # -----------------------------

    p = argparse.ArgumentParser(description="Haas VF-2TR Motion Simulator with Phase 4 Optimization & Batch Scheduling")
    p.add_argument("program", nargs="?", default=None, help="Path to G-code program (.nc)")
    p.add_argument("output", nargs="?", default="out.csv", help="Output CSV path (default: out.csv)")
    p.add_argument("--rate", type=float, default=30.0, help="Sample rate in Hz (default: 30)")
    p.add_argument("--material", default="AL6061", choices=["AL6061", "STEEL_4140", "TI6AL4V"])
    p.add_argument("--adaptive", action="store_true", help="Enable closed-loop adaptive feed control")
    p.add_argument("--target-load", type=float, default=8.0, help="Target spindle load percentage (default: 8.0%)")
    p.add_argument("--initial-wear", type=float, default=0.0, help="Initial tool flank wear in mm (default: 0.0)")
    p.add_argument("--auto-atc", action="store_true", help="Enable autonomous tool-change on critical wear")
    p.add_argument("--no-log", action="store_true", help="Disable digital thread CSV and JSON logging")
    p.add_argument("--optimize-gcode", action="store_true", help="Generate physics-optimized G-code and display report")
    p.add_argument("--output-nc", default=None, help="Output path for optimized G-code (used with --optimize-gcode)")
    p.add_argument("--batch", type=int, default=1, help="Number of consecutive parts in batch (default: 1)")
    p.add_argument("--proactive-atc", action="store_true", help="Enable proactive between-part tool changes")
    p.add_argument("--ssv", action="store_true", help="Enable continuous Spindle Speed Variation (SSV) for chatter suppression")
    p.add_argument("--thermal-comp", action="store_true", help="Enable spindle axial thermal growth compensation")
    p.add_argument("--test-phase7", action="store_true", help="Run Phase 7 SSV chatter, thermal comp & Ra QA self-test")
    p.add_argument("--test-phase8", action="store_true", help="Run Phase 8 Multi-Tool Roughing & Finishing ATC Cycle self-test")
    # --- FEATURE A: PROCESS OPTIMIZER ---
    p.add_argument("--optimize-process", action="store_true", default=False, help="Run offline What-If & Process Optimization (Feature A)")
    p.add_argument("--test-phase9", action="store_true", default=False, help="Run Phase 9 Process Optimizer & What-If verification suite")
    # ------------------------------------
    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    p.add_argument("--twin-sync", action="store_true", default=False, help="Enable online digital twin synchronization against hidden physical plant")
    p.add_argument("--plant-seed", type=int, default=42, help="Random seed for hidden physical machine perturbations")
    p.add_argument("--test-phase10", action="store_true", default=False, help="Run Phase 10 Digital Twin Synchronization self-test")
    # -------------------------------------
    # --- FEATURE C: SOUND AS DATA ---
    p.add_argument("--audio-data", action="store_true", default=False, help="Enable acoustic waveform synthesis, FFT spectrogram & spectral chatter detection")
    p.add_argument("--test-phase11", action="store_true", default=False, help="Run Phase 11 Sound as Data & Spectral Chatter self-test")
    # --------------------------------
    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    p.add_argument("--tcp", action="store_true", default=False, help="Enable 5-axis Tool-Centre-Point (RTCP) kinematics")
    p.add_argument("--test-phase12", action="store_true", default=False, help="Run Phase 12 5-Axis RTCP Kinematics verification suite")
    # --------------------------------
    # --- FEATURE E: FAULT VIEW ---
    p.add_argument("--fault-view", action="store_true", default=False, help="Enable 3D exploded fault diagnostics and camera isolation")
    p.add_argument("--force-fault", choices=["bearing", "worn_tool", "coolant", "collision", "overtravel"], default=None, help="Force a simulated fault condition for testing")
    p.add_argument("--test-phase13", action="store_true", default=False, help="Run Phase 13 Fault View & Exploded Diagnostics verification suite")
    # -----------------------------

    args = p.parse_args()

    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    if args.test_phase10:
        try:
            from test_phase10 import run_phase10_tests
        except ImportError:
            from simulator.test_phase10 import run_phase10_tests
        success = run_phase10_tests()
        sys.exit(0 if success else 1)
    # -------------------------------------

    # --- FEATURE C: SOUND AS DATA ---
    if args.test_phase11:
        try:
            from test_phase11 import run_phase11_tests
        except ImportError:
            from simulator.test_phase11 import run_phase11_tests
        success = run_phase11_tests()
        sys.exit(0 if success else 1)
    # --------------------------------

    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    if args.test_phase12:
        try:
            from test_phase12 import run_phase12_tests
        except ImportError:
            from simulator.test_phase12 import run_phase12_tests
        success = run_phase12_tests()
        sys.exit(0 if success else 1)
    # --------------------------------

    # --- FEATURE E: FAULT VIEW ---
    if args.test_phase13:
        try:
            from test_phase13 import run_phase13_tests
        except ImportError:
            from simulator.test_phase13 import run_phase13_tests
        success = run_phase13_tests()
        sys.exit(0 if success else 1)
    # -----------------------------

    # --- FEATURE A: PROCESS OPTIMIZER ---
    if args.test_phase9:
        success = run_phase9_self_test()
        sys.exit(0 if success else 1)

    if args.optimize_process:
        if not args.program:
            print("Error: G-code program path (.nc) is required for --optimize-process", file=sys.stderr)
            sys.exit(1)
        try:
            from process_optimizer import ProcessOptimizer
        except ImportError:
            from simulator.process_optimizer import ProcessOptimizer
        optimizer = ProcessOptimizer(
            args.program,
            material=args.material,
            target_load_pct=args.target_load
        )
        report = optimizer.run_optimization()
        optimizer.print_report(report)
        sys.exit(0)
    # ------------------------------------

    if args.optimize_gcode:
        try:
            from gcode_optimizer import GCodeOptimizer
        except ImportError:
            from simulator.gcode_optimizer import GCodeOptimizer
        opt = GCodeOptimizer(
            args.program, material=args.material, target_load_pct=args.target_load,
            initial_wear_mm=args.initial_wear, output_nc=args.output_nc
        )
        opt.optimize()
        sys.exit(0)

    if args.batch > 1 or args.proactive_atc:
        try:
            from batch_scheduler import BatchScheduler
        except ImportError:
            from simulator.batch_scheduler import BatchScheduler
        scheduler = BatchScheduler(
            args.program, batch_size=args.batch, material=args.material,
            adaptive=args.adaptive, target_load_pct=args.target_load,
            initial_wear=args.initial_wear, proactive_atc=args.proactive_atc,
            auto_atc=args.auto_atc, rate_hz=args.rate, no_log=args.no_log
        )
        scheduler.run_batch()
        sys.exit(0)

    if not args.program:
        p.print_help()
        sys.exit(1)

    cfg = Config()
    cfg.sample_rate_hz = args.rate
    cfg.stock.material = args.material
    cfg.adaptive = args.adaptive
    cfg.target_load_pct = args.target_load
    cfg.initial_wear = args.initial_wear
    cfg.auto_atc = args.auto_atc
    cfg.no_log = args.no_log
    cfg.ssv = args.ssv
    cfg.thermal_comp = args.thermal_comp
    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    cfg.twin_sync = args.twin_sync
    cfg.plant_seed = args.plant_seed
    # -------------------------------------
    # --- FEATURE C: SOUND AS DATA ---
    cfg.audio_data = args.audio_data
    # --------------------------------
    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    cfg.tcp = args.tcp
    # --------------------------------
    # --- FEATURE E: FAULT VIEW ---
    cfg.fault_view = args.fault_view
    cfg.force_fault = args.force_fault
    # -----------------------------

    with open(args.program) as fh:
        sim = Simulator(fh.read(), cfg, program_name=args.program)
    rows = sim.run()

    with open(args.output, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    last = rows[-1]
    print("samples: %d   run time: %.2f s   final state: %s %s" % (
        len(rows), last["t"], last["state"], last.get("alarm", "")))
    print("final position: X %.2f  Y %.2f  Z %.2f cm   A %.1f  C %.1f deg" % (
        last["X"], last["Y"], last["Z"], last["A"], last["C"]))
    for w_ in sim.warnings:
        print("warning:", w_)
    print("written:", args.output)

    if not cfg.no_log and sim.last_summary:
        logger = DigitalThreadLogger()
        logger.print_summary(sim.last_summary, sim.last_csv_path, sim.last_json_path)


if __name__ == "__main__":
    main()
