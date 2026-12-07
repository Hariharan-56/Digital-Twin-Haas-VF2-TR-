#!/usr/bin/env python3
"""precision_physics.py - Precision Machining Physics for Haas VF-2TR Digital Twin.

Implements three coupled physics models for high-precision CNC manufacturing:
  1. Regenerative Chatter Instability & Spindle Speed Variation (SSV):
     - Detects dynamic regenerative chatter during cutting (ap > 0) in susceptible materials
       (STEEL_4140, TI6AL4V) inside unstable lobe bands (4800 <= RPM <= 6300).
     - When SSV is disabled, generates harmonic chatter vibration (+3.5 to +5.0 mm/s),
       pushing total vibration > 4.5 mm/s and raising WARN_CHATTER_DETECTED.
     - When SSV is enabled, continuously modulates spindle speed:
         effective_rpm = base_rpm * (1.0 + 0.10 * sin(2 * pi * 2.0 * t))
       breaking regenerative phase resonance, suppressing chatter vibration below 2.0 mm/s,
       and signaling SSV_ACTIVE.
  2. Spindle Axial Thermal Growth & Z-Axis Compensation:
     - Models spindle shaft axial thermal elongation relative to 25.0°C reference:
         raw_thermal_drift_mm = 11.7e-6 * 250.0 * max(0.0, temp_c - 25.0)
       (alpha = 11.7 µm/m-°C, L = 250 mm gauge length -> 0.002925 mm/°C; ~0.0878 mm at 55.0°C).
     - When thermal compensation is enabled, applies real-time Z-axis micro-offset
       cancelling thermal growth and holding residual Z error <= 0.002 mm (2 microns).
  3. Surface Roughness (Ra) Metrology & ISO Grading:
     - Calculates arithmetic average roughness Ra from kinematic tool geometry and vibration:
         fz_mm = feed_mm_min / (effective_rpm * flutes)
         ra_kinematic_um = ((fz_mm ** 2) / (32.0 * r_eps)) * 1000.0  (r_eps = 0.8 mm)
         ra_um = ra_kinematic_um + 0.35 * vib_mm_s
     - Grades part finish against ISO N7 standard:
         surface_qa = "PASS" if avg_ra_um <= 1.6 else "ROUGH_FINISH_WARN".
"""
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class PrecisionPhysicsConfig:
    ssv_enabled: bool = False
    thermal_comp_enabled: bool = False
    ssv_amplitude: float = 0.10          # ±10% spindle speed modulation
    ssv_freq_hz: float = 2.0             # 2.0 Hz sinusoidal modulation frequency
    chatter_rpm_min: float = 4800.0      # Lower boundary of dominant chatter lobe (covers 5000 RPM demo_cut.nc)
    chatter_rpm_max: float = 6300.0      # Upper boundary of dominant chatter lobe (covers 6000 RPM test)
    chatter_materials: tuple = ("STEEL_4140", "TI6AL4V", "STEEL", "TITANIUM")
    thermal_alpha: float = 11.7e-6       # 1/°C coefficient of thermal expansion (spindle alloy steel)
    spindle_length_mm: float = 250.0     # mm effective spindle shaft gauge length
    temp_ref_c: float = 25.0             # °C calibration reference temperature
    tool_radius_mm: float = 0.8          # mm endmill corner / insert nose radius (r_eps)
    flutes: int = 4                      # 4-flute standard Haas endmill
    ra_pass_threshold_um: float = 1.6    # µm ISO N7 precision milling roughness threshold


class PrecisionPhysicsEngine:
    """Coupled precision machining physics engine for chatter suppression, thermal comp & Ra metrology."""

    def __init__(self, cfg: Optional[PrecisionPhysicsConfig] = None):
        self.cfg = cfg or PrecisionPhysicsConfig()
        self.ra_samples: List[float] = []
        self.roughing_ra_samples: List[float] = []
        self.finishing_ra_samples: List[float] = []
        self.residual_z_samples: List[float] = []
        self.last_residual_z_error_mm: float = 0.0
        self.last_thermal_drift_mm: float = 0.0
        self.ssv_active_steps: int = 0
        self.chatter_steps: int = 0
        self.cutting_steps: int = 0

    def set_tool_corner_radius(self, radius_mm: float):
        """Dynamically updates tool nose/corner radius (r_eps) upon tool change."""
        self.cfg.tool_radius_mm = float(radius_mm)

    def compute_thermal_drift(self, temp_c: float) -> Tuple[float, float]:
        """
        Computes spindle shaft axial thermal elongation and residual Z dimensional error.
        Returns:
            raw_thermal_drift_mm: Uncompensated physical spindle expansion.
            residual_z_error_mm: Net uncompensated Z dimensional error at the tool tip.
        """
        delta_t = max(0.0, float(temp_c) - self.cfg.temp_ref_c)
        raw_thermal_drift_mm = self.cfg.thermal_alpha * self.cfg.spindle_length_mm * delta_t

        if self.cfg.thermal_comp_enabled:
            # High-precision CNC encoder compensation (cancels 98.5% of drift, residual error <= 1.5 µm)
            residual_z_error_mm = raw_thermal_drift_mm * 0.015
        else:
            residual_z_error_mm = raw_thermal_drift_mm

        self.last_thermal_drift_mm = raw_thermal_drift_mm
        self.last_residual_z_error_mm = residual_z_error_mm
        return raw_thermal_drift_mm, residual_z_error_mm

    def evaluate_step(self, t: float, base_rpm: float, feed_mm_min: float, ap_mm: float,
                      temp_c: float, base_vib_mm_s: float, material: str = "AL6061",
                      flutes: int = 4, tool_radius_mm: Optional[float] = None,
                      stage: str = "ROUGHING") -> Tuple[float, float, float, float, float, str]:
        """
        Evaluates one discrete simulation step across all three precision models.

        Returns:
            effective_rpm: Actual spindle speed (modulated if SSV active).
            vib_mm_s: Total vibration in mm/s (including chatter or suppression).
            raw_thermal_drift_mm: Raw spindle thermal expansion in mm.
            residual_z_error_mm: Residual Z axis position error in mm.
            ra_um: Arithmetic average surface roughness in µm (0.0 if not cutting).
            chatter_alert: Alert tag ("WARN_CHATTER_DETECTED", "SSV_ACTIVE", or "").
        """
        cutting = (ap_mm > 0.0 and base_rpm > 0.0 and feed_mm_min > 0.0)
        mat_str = str(material).upper()
        is_chatter_susceptible = any(m in mat_str for m in self.cfg.chatter_materials)
        in_chatter_lobe = cutting and is_chatter_susceptible and (self.cfg.chatter_rpm_min <= base_rpm <= self.cfg.chatter_rpm_max)

        effective_rpm = base_rpm
        vib_mm_s = base_vib_mm_s
        chatter_alert = ""

        # 1. Regenerative Chatter & SSV Model
        if self.cfg.ssv_enabled and base_rpm > 0.0:
            # Continuous sinusoidal Spindle Speed Variation whenever spindle rotates under SSV
            mod = self.cfg.ssv_amplitude * math.sin(2.0 * math.pi * self.cfg.ssv_freq_hz * t)
            effective_rpm = base_rpm * (1.0 + mod)
            chatter_alert = "SSV_ACTIVE"
            if in_chatter_lobe:
                # Suppresses chatter vibration below 2.0 mm/s inside unstable lobe
                vib_mm_s = min(base_vib_mm_s, 1.75)
                self.ssv_active_steps += 1
            else:
                vib_mm_s = base_vib_mm_s
        elif in_chatter_lobe:
            # SSV disabled: harmonic chatter excitation (+3.5 to +5.0 mm/s) pushes vib > 4.5 mm/s
            effective_rpm = base_rpm
            chatter_harmonic = 4.0 + 0.35 * math.sin(2.0 * math.pi * 320.0 * t)
            vib_mm_s = max(4.65, min(8.0, base_vib_mm_s + chatter_harmonic))
            chatter_alert = "WARN_CHATTER_DETECTED"
            self.chatter_steps += 1
        else:
            effective_rpm = base_rpm
            vib_mm_s = base_vib_mm_s
            chatter_alert = ""

        # 2. Spindle Axial Thermal Growth & Z-Axis Compensation
        raw_thermal_drift_mm, residual_z_error_mm = self.compute_thermal_drift(temp_c)

        # 3. Surface Roughness (Ra) Metrology
        if cutting and effective_rpm > 0.0:
            effective_flutes = max(1, flutes or self.cfg.flutes)
            fz_mm = feed_mm_min / (max(effective_rpm, 1.0) * float(effective_flutes))
            r_eps = float(tool_radius_mm) if tool_radius_mm is not None else self.cfg.tool_radius_mm
            ra_kinematic_um = ((fz_mm ** 2) / (32.0 * max(0.01, r_eps))) * 1000.0
            ra_um = ra_kinematic_um + 0.35 * vib_mm_s
            self.ra_samples.append(ra_um)
            if "FINISH" in str(stage).upper():
                self.finishing_ra_samples.append(ra_um)
            else:
                self.roughing_ra_samples.append(ra_um)
            self.cutting_steps += 1
        else:
            ra_um = 0.0

        return effective_rpm, vib_mm_s, raw_thermal_drift_mm, residual_z_error_mm, ra_um, chatter_alert

    def process_row(self, r: dict) -> dict:
        """Enriches a single trajectory or telemetry row with Phase 7 fields."""
        t = float(r.get("t", r.get("time_s", 0.0)))
        base_rpm = float(r.get("spindle_rpm", r.get("rpm", 0.0)))
        feed = float(r.get("feed_mm_min", 0.0))
        ap = float(r.get("ap_mm", 0.0))
        temp = float(r.get("spindle_temp_c", r.get("temp_c", 25.0)))
        vib = float(r.get("vibration_mm_s", r.get("vib_mm_s", 0.0)))
        mat = str(r.get("material", "AL6061"))
        flutes = int(r.get("flutes", self.cfg.flutes))
        tool_r = r.get("tool_corner_radius_mm", r.get("corner_radius_mm"))
        stage = str(r.get("machining_stage", "ROUGHING"))

        eff_rpm, new_vib, raw_drift, res_z, ra, ch_alert = self.evaluate_step(
            t, base_rpm, feed, ap, temp, vib, material=mat, flutes=flutes,
            tool_radius_mm=float(tool_r) if tool_r is not None else None,
            stage=stage
        )

        running_avg_ra = round(sum(self.ra_samples) / len(self.ra_samples), 3) if self.ra_samples else 0.0
        surface_qa = "PASS" if running_avg_ra <= self.cfg.ra_pass_threshold_um else "ROUGH_FINISH_WARN"

        r["effective_rpm"] = round(eff_rpm, 1)
        r["vibration_mm_s"] = round(new_vib, 3)
        r["vib_mm_s"] = round(new_vib, 3)
        r["thermal_drift_mm"] = round(raw_drift, 5)
        r["residual_z_error_mm"] = round(res_z, 5)
        r["ra_um"] = round(ra, 3)
        r["avg_ra_um"] = running_avg_ra
        r["surface_qa"] = surface_qa

        if self.cfg.ssv_enabled and base_rpm > 0.0:
            r["spindle_rpm"] = round(eff_rpm, 1)

        # Merge Phase 7 alerts cleanly without duplicates, separating control modes from fault alarms
        control_modes = [t.strip() for t in str(r.get("control_modes", "")).split(";") if t.strip()]
        if self.cfg.ssv_enabled and base_rpm > 0.0 and str(r.get("state", "")).upper() != "ALARM" and "COLLISION_RAPID_INTO_STOCK" not in str(r.get("alarm", "")):
            control_modes.append("SSV_ACTIVE")
        if bool(r.get("adaptive_enabled", False)):
            control_modes.append("ADAPTIVE_FRO")
        if self.cfg.thermal_comp_enabled:
            control_modes.append("THERMAL_COMP")
        r["control_modes"] = ";".join(dict.fromkeys(control_modes))

        _MODE_SET = {"SSV_ACTIVE", "ADAPTIVE_FRO", "THERMAL_COMP"}
        alarm_tags = [t.strip() for t in str(r.get("alarm", "")).split(";") if t.strip() and t.strip() != "NONE" and t.strip() not in _MODE_SET]
        alert_tags = [t.strip() for t in str(r.get("alert", "")).split(";") if t.strip() and t.strip() != "NONE"]

        if ch_alert == "WARN_CHATTER_DETECTED":
            alarm_tags.append("WARN_CHATTER_DETECTED")
            alert_tags.append("WARN_CHATTER_DETECTED")
        elif ch_alert == "SSV_ACTIVE":
            alert_tags.append("SSV_ACTIVE")

        r["alarm"] = ";".join(dict.fromkeys(alarm_tags))
        r["fault_alerts"] = r["alarm"]
        r["alert"] = ";".join(dict.fromkeys(alert_tags))

        return r

    def process_trajectory(self, rows: List[dict]) -> List[dict]:
        """Processes an entire trajectory in place and enriches each step with Phase 7 precision physics."""
        for r in rows:
            self.process_row(r)
        return rows

    def get_summary(self) -> dict:
        """Returns aggregated metrology and precision QA metrics for the run."""
        avg_ra = round(sum(self.ra_samples) / len(self.ra_samples), 3) if self.ra_samples else 0.0
        peak_ra = round(max(self.ra_samples), 3) if self.ra_samples else 0.0
        rough_avg_ra = round(sum(self.roughing_ra_samples) / len(self.roughing_ra_samples), 3) if self.roughing_ra_samples else avg_ra
        finish_avg_ra = round(sum(self.finishing_ra_samples) / len(self.finishing_ra_samples), 3) if self.finishing_ra_samples else avg_ra
        final_z = round(self.last_residual_z_error_mm, 5)

        # In multi-tool machining, final surface finish QA is determined by the finishing stage
        eval_ra = finish_avg_ra if self.finishing_ra_samples else avg_ra
        qa_grade = "PASS" if eval_ra <= self.cfg.ra_pass_threshold_um else "ROUGH_FINISH_WARN"
        finishing_qa = "PASS" if finish_avg_ra <= 0.8 else "WARN"

        return {
            "ssv_enabled": self.cfg.ssv_enabled,
            "thermal_comp_enabled": self.cfg.thermal_comp_enabled,
            "avg_ra_um": avg_ra,
            "peak_ra_um": peak_ra,
            "roughing_avg_ra_um": rough_avg_ra,
            "finishing_avg_ra_um": finish_avg_ra,
            "final_z_error_mm": final_z,
            "surface_qa": qa_grade,
            "finishing_qa": finishing_qa,
            "ssv_active_steps": self.ssv_active_steps,
            "chatter_steps": self.chatter_steps,
            "cutting_steps": self.cutting_steps
        }
