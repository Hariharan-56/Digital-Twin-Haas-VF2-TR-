#!/usr/bin/env python3
"""hidden_physical_machine.py - Synthetic Ground-Truth CNC Plant for Online Twin Synchronization.

> [!CAUTION]
> **SYNTHETIC GROUND-TRUTH PLANT DISCLAIMER**
> This module models a synthetic software ground-truth plant designed exclusively to evaluate
> and benchmark online state estimation algorithms (e.g. Extended Kalman Filtering) for the
> Haas VF-2TR 5-Axis CNC Digital Twin. It DOES NOT represent empirical physical sensor logs or
> physical hardware data from an actual Haas machine tool. All secret material hardness offsets,
> accelerated wear dynamics, sensor noise, and thermal drifts represent synthetic mathematical
> perturbations modeled to stress-test digital twin observability and synchronization.

Feature B (--twin-sync) benchmark parameters (defined in ASSUMPTIONS.md Section 8):
  - Secret Material Cutting Force Constant Offset: +8.0% (Kc multiplier = 1.08)
  - Accelerated Flank Wear Rate Multiplier: 1.35x nominal wear rate
  - Initial Hidden Flank Wear Step Offset: +0.015 mm
  - Slow Sensor Bias Drifts:
      * Spindle Load Drift: +0.005 %/min (+8.33e-5 %/s)
      * Spindle Temperature Drift: +0.02 °C/min (+3.33e-4 °C/s)
  - Zero-Mean Gaussian Measurement Noises:
      * sigma_load = 0.25 %
      * sigma_vib  = 0.18 mm/s
      * sigma_temp = 0.35 °C
"""
import math
import random
from typing import Dict, Optional, Tuple

try:
    from signals import KIENZLE_MATERIALS
except ImportError:
    try:
        from simulator.signals import KIENZLE_MATERIALS
    except ImportError:
        KIENZLE_MATERIALS = {
            "AL6061": {"kc1_1": 790.0, "mc": 0.23},
            "STEEL_4140": {"kc1_1": 2100.0, "mc": 0.25},
            "TI6AL4V": {"kc1_1": 1650.0, "mc": 0.22},
        }


class HiddenPhysicalMachine:
    """Synthetic ground-truth physical plant containing secret parameter perturbations and noisy sensors."""

    plant_type: str = "SIMULATED_HIDDEN_PLANT"

    def __init__(
        self,
        material: str = "AL6061",
        initial_wear_mm: float = 0.0,
        seed: int = 42,
        kc_offset_pct: float = 8.0,
        wear_rate_multiplier: float = 1.35,
        initial_wear_offset_mm: float = 0.015,
        sigma_load: float = 0.25,
        sigma_vib: float = 0.18,
        sigma_temp: float = 0.35,
        drift_load_pct_per_min: float = 0.005,
        drift_temp_c_per_min: float = 0.02,
    ):
        self.material = str(material).upper()
        self.rng = random.Random(seed)

        # Secret ground-truth perturbations (hidden from nominal twin)
        self.true_kc_error_pct = float(kc_offset_pct)
        self.kc_multiplier = 1.0 + (self.true_kc_error_pct / 100.0)
        self.wear_rate_multiplier = float(wear_rate_multiplier)
        self.initial_wear_offset_mm = float(initial_wear_offset_mm)

        # Plant internal states
        self.true_wear_mm = max(0.0, float(initial_wear_mm) + self.initial_wear_offset_mm)
        self.sim_time_s = 0.0
        self.true_fc_n = 0.0
        self.true_torque_nm = 0.0
        self.true_p_cut_kw = 0.0
        self.true_load_pct = 0.0
        self.true_vib_mm_s = 0.0
        self.true_temp_c = 25.0

        # Sensor noise & drift parameters
        self.sigma_load = float(sigma_load)
        self.sigma_vib = float(sigma_vib)
        self.sigma_temp = float(sigma_temp)
        self.drift_load_per_s = float(drift_load_pct_per_min) / 60.0
        self.drift_temp_per_s = float(drift_temp_c_per_min) / 60.0

        # Latest noisy observations
        self.noisy_load_pct = 0.0
        self.noisy_vib_mm_s = 0.0
        self.noisy_temp_c = 25.0

    def step(
        self,
        dt: float,
        rpm: float,
        feed_mm_min: float,
        ap_mm: float,
        ae_mm: float,
        tool_diameter_mm: float = 12.0,
        flutes: int = 4,
        nominal_wear_rate_mm_s: float = 1.25e-4,
        stage: str = "ROUGHING",
    ) -> Tuple[float, float, float]:
        """Advances hidden plant physical dynamics and generates noisy sensor readings.

        Returns:
            noisy_load_pct: Spindle load reading (%) with additive noise and bias drift.
            noisy_vib_mm_s: Vibration reading (mm/s) with additive Gaussian noise.
            noisy_temp_c: Spindle temperature (°C) with noise and thermal bias drift.
        """
        self.sim_time_s += dt

        # 1. Kienzle force calculation using secret perturbed Kc and true wear
        mat_key = "AL6061"
        for k in KIENZLE_MATERIALS:
            if k in self.material:
                mat_key = k
                break
        mat = KIENZLE_MATERIALS.get(mat_key, KIENZLE_MATERIALS["AL6061"])
        true_kc1_1 = mat["kc1_1"] * self.kc_multiplier
        mc = mat["mc"]

        is_cutting = (ap_mm > 0.0 and ae_mm > 0.0 and rpm > 0.0 and feed_mm_min > 0.0)

        if is_cutting:
            fz = feed_mm_min / (rpm * flutes)
            ae_ratio = min(1.0, max(0.01, ae_mm / tool_diameter_mm))
            h = max(0.005, fz * math.sqrt(ae_ratio))
            b = ap_mm
            wear_factor = 1.0 + 0.65 * min(self.true_wear_mm / 0.30, 1.5)

            self.true_fc_n = true_kc1_1 * b * (h ** (1.0 - mc)) * wear_factor
            self.true_torque_nm = (self.true_fc_n * (tool_diameter_mm / 2.0)) / 1000.0
            self.true_p_cut_kw = (self.true_torque_nm * 2.0 * math.pi * rpm) / 60000.0
            p_idle = 1.0 * (rpm / 8100.0)
            self.true_load_pct = min(150.0, 100.0 * (self.true_p_cut_kw + p_idle) / 22.4)

            # Accelerated flank wear integration
            d_wear = (
                nominal_wear_rate_mm_s
                * ((rpm / 5000.0) ** 1.5)
                * ((true_kc1_1 / 790.0) ** 0.5)
                * (1.0 + 0.5 * min(self.true_p_cut_kw / 5.0, 2.0))
                * dt
                * self.wear_rate_multiplier
            )
            self.true_wear_mm += d_wear

            # Physical structural vibration
            base_vib = 0.3 + 2.0 * (rpm / 8100.0) ** 2
            if stage == "FINISHING":
                self.true_vib_mm_s = base_vib + 0.15 + 0.4 * math.sqrt(max(0.0, self.true_fc_n / 500.0))
            else:
                self.true_vib_mm_s = base_vib + 0.5 + 0.6 * math.sqrt(max(0.0, self.true_fc_n / 500.0))

            # Thermal model (cutting heating)
            self.true_temp_c = 25.0 + min(35.0, (self.true_p_cut_kw / 22.4) * 35.0)
        else:
            p_idle = 1.0 * (rpm / 8100.0) if rpm > 0 else 0.0
            self.true_fc_n = 0.0
            self.true_torque_nm = 0.0
            self.true_p_cut_kw = 0.0
            self.true_load_pct = min(150.0, 100.0 * p_idle / 22.4)
            self.true_vib_mm_s = 0.3 + 2.0 * (rpm / 8100.0) ** 2 if rpm > 0 else 0.0
            self.true_temp_c = 25.0

        # 2. Additive zero-mean Gaussian noise & slow linear bias drift
        noise_load = self.rng.gauss(0.0, self.sigma_load)
        noise_vib = self.rng.gauss(0.0, self.sigma_vib)
        noise_temp = self.rng.gauss(0.0, self.sigma_temp)

        drift_load = self.sim_time_s * self.drift_load_per_s
        drift_temp = self.sim_time_s * self.drift_temp_per_s

        self.noisy_load_pct = max(0.0, self.true_load_pct + drift_load + noise_load)
        self.noisy_vib_mm_s = max(0.0, self.true_vib_mm_s + noise_vib)
        self.noisy_temp_c = self.true_temp_c + drift_temp + noise_temp

        return self.noisy_load_pct, self.noisy_vib_mm_s, self.noisy_temp_c

    def observe(self) -> Tuple[float, float, float]:
        """Exposes ONLY noisy physical sensor readings to the digital twin."""
        return self.noisy_load_pct, self.noisy_vib_mm_s, self.noisy_temp_c

    def get_ground_truth(self) -> Dict[str, float]:
        """Provides ground-truth plant parameters for offline verification & benchmarking."""
        return {
            "plant_type": self.plant_type,
            "true_wear_mm": self.true_wear_mm,
            "true_kc_error_pct": self.true_kc_error_pct,
            "kc_multiplier": self.kc_multiplier,
            "wear_rate_multiplier": self.wear_rate_multiplier,
            "true_load_pct": self.true_load_pct,
            "true_vib_mm_s": self.true_vib_mm_s,
            "true_temp_c": self.true_temp_c,
            "true_fc_n": self.true_fc_n,
        }
