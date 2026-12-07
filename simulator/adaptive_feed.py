#!/usr/bin/env python3
"""adaptive_feed.py - Closed-loop adaptive feed rate controller for CNC machining.

Regulates Spindle_Load_Pct to target_load_pct via discrete PI feedback,
accelerates air-cutting with air_boost_fro, caps feed near vibration/wear thresholds,
and applies slew-rate limiting for physically smooth axis acceleration.
"""
import math
import sys

try:
    from signals import compute_kienzle_force, KIENZLE_MATERIALS
except ImportError:
    from simulator.signals import compute_kienzle_force, KIENZLE_MATERIALS


class AdaptiveFeedController:
    """Closed-loop adaptive feed rate controller for CNC machining.

    Parameters:
      target_load_pct: Spindle load setpoint (% of 22.4 kW vector drive, default 8.0%)
      fro_min: Minimum allowable feed rate override (% default 25.0%)
      fro_max: Maximum allowable feed rate override (% default 140.0%)
      air_boost_fro: Feed rate override during air cutting (% default 130.0%)
      slew_rate_pct_s: Max FRO change per second (%/s, default 150.0%/s)
      kp: Proportional gain (default 3.0)
      ki: Integral gain (default 5.0)
      vib_threshold: Vibration warning threshold (mm/s, default 4.5)
      wear_threshold: Tool flank wear threshold (mm, default 0.25)
    """

    def __init__(self, target_load_pct=8.0, fro_min=25.0, fro_max=140.0,
                 air_boost_fro=130.0, slew_rate_pct_s=150.0, kp=3.0, ki=5.0,
                 vib_threshold=4.5, wear_threshold=0.25, initial_fro=100.0):
        self.target_load_pct = float(target_load_pct)
        self.fro_min = float(fro_min)
        self.fro_max = float(fro_max)
        self.air_boost_fro = float(air_boost_fro)
        self.slew_rate_pct_s = float(slew_rate_pct_s)
        self.kp = float(kp)
        self.ki = float(ki)
        self.vib_threshold = float(vib_threshold)
        self.wear_threshold = float(wear_threshold)

        # State
        self.fro = float(initial_fro)
        self.integral = 0.0
        self.last_error = 0.0

        # Metrics tracking
        self.baseline_time_s = 0.0
        self.adaptive_time_s = 0.0
        self.peak_load_pct = 0.0
        self.min_fro_pct = float(initial_fro)
        self.max_fro_pct = float(initial_fro)

    def reset(self, initial_fro=100.0):
        """Resets controller state and cycle metrics."""
        self.fro = float(initial_fro)
        self.integral = 0.0
        self.last_error = 0.0
        self.baseline_time_s = 0.0
        self.adaptive_time_s = 0.0
        self.peak_load_pct = 0.0
        self.min_fro_pct = float(initial_fro)
        self.max_fro_pct = float(initial_fro)

    def compute_safe_fro(self, material, ap_mm, ae_mm, feed_cmd_mm_min, rpm,
                         tool_diameter_mm=12.0, flutes=4, wear=0.0):
        """Calculates theoretical max FRO to avoid exceeding target_load_pct."""
        if ap_mm <= 0 or ae_mm <= 0 or feed_cmd_mm_min <= 0 or rpm <= 0:
            return self.air_boost_fro

        mat = KIENZLE_MATERIALS.get(material, KIENZLE_MATERIALS["AL6061"])
        kc1_1 = mat["kc1_1"]
        mc = mat["mc"]

        p_idle_kw = 1.0 * (rpm / 8100.0) if rpm > 0 else 0.0
        p_idle_pct = 100.0 * p_idle_kw / 22.4

        if self.target_load_pct <= p_idle_pct:
            return self.fro_min

        p_cut_target_kw = 22.4 * ((self.target_load_pct - p_idle_pct) / 100.0)
        denom = (tool_diameter_mm / 2000.0) * (2.0 * math.pi * rpm / 60000.0)
        if denom <= 0:
            return self.fro_min

        fc_target = p_cut_target_kw / denom
        wear_factor = 1.0 + 0.65 * min(wear / 0.3, 1.5)
        b = ap_mm
        h_pow = fc_target / (kc1_1 * b * wear_factor)
        if h_pow <= 0:
            return self.fro_min

        h_target = h_pow ** (1.0 / (1.0 - mc))
        ae_ratio = min(1.0, max(0.01, ae_mm / tool_diameter_mm))
        fz_target = h_target / math.sqrt(ae_ratio)
        feed_target = fz_target * rpm * flutes

        safe_fro = 100.0 * (feed_target / feed_cmd_mm_min)
        return safe_fro

    def step(self, dt, state, fc_n, current_load_pct, feed_cmd_mm_min,
             material="AL6061", ap_mm=0.0, ae_mm=0.0, rpm=0.0,
             vibration_mm_s=0.0, tool_wear_mm=0.0, fro_ceiling=None):
        """Runs one discrete controller step and returns the updated FRO %."""
        # Track metrics
        self.peak_load_pct = max(self.peak_load_pct, current_load_pct)

        if state != "CUT":
            # Rapid or stationary: hold at 100% or derated ceiling
            target_fro = min(100.0, fro_ceiling) if fro_ceiling is not None else 100.0
            self.integral = 0.0
        elif fc_n <= 0.0 or ap_mm <= 0.0:
            # Air-cut mode: boost to air_boost_fro (or derated ceiling)
            target_fro = min(self.air_boost_fro, fro_ceiling) if fro_ceiling is not None else self.air_boost_fro
            self.integral = 0.0
        else:
            # Cutting mode: closed-loop PI regulation
            error = self.target_load_pct - current_load_pct
            self.integral += error * dt
            # Anti-windup
            self.integral = max(-50.0, min(50.0, self.integral))

            pi_fro = 100.0 + self.kp * error + self.ki * self.integral

            # Safe feedforward cap to prevent plunge overshoot
            safe_fro = self.compute_safe_fro(material, ap_mm, ae_mm, feed_cmd_mm_min, rpm, wear=tool_wear_mm)

            # Combine PI regulation with safe ceiling
            target_fro = min(pi_fro, safe_fro)

        # Apply vibration & wear guard
        eff_max = self.fro_max
        if fro_ceiling is not None:
            eff_max = min(eff_max, float(fro_ceiling))
        elif tool_wear_mm >= 0.20:
            eff_max = min(eff_max, 75.0)

        if vibration_mm_s > self.vib_threshold:
            vib_penalty = ((vibration_mm_s - self.vib_threshold) / 1.5) * 50.0
            eff_max = max(self.fro_min, eff_max - vib_penalty)
        if tool_wear_mm > self.wear_threshold:
            wear_penalty = ((tool_wear_mm - self.wear_threshold) / 0.05) * 40.0
            eff_max = max(self.fro_min, eff_max - wear_penalty)

        target_fro = max(self.fro_min, min(eff_max, target_fro))

        # Apply slew-rate limiting
        max_delta = self.slew_rate_pct_s * dt
        if target_fro > self.fro:
            self.fro = min(target_fro, self.fro + max_delta)
        else:
            self.fro = max(target_fro, self.fro - max_delta)

        self.min_fro_pct = min(self.min_fro_pct, self.fro)
        self.max_fro_pct = max(self.max_fro_pct, self.fro)

        return self.fro
