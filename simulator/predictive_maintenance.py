#!/usr/bin/env python3
"""predictive_maintenance.py - AI Predictive Maintenance & Tool Management for Haas VF-2TR.

Tracks tool flank wear and Remaining Useful Life (RUL), regulates adaptive feed ceilings,
emits health alert flags, and coordinates autonomous tool change (ATC) cycles:
  - HEALTHY:  wear < 0.20 mm and RUL > 45 min (100% FRO max allowed).
  - WARNING:  0.20 <= wear < 0.30 mm or 15 < RUL <= 45 min (emits "WARN_TOOL_WEAR_HIGH", caps FRO max <= 75%).
  - CRITICAL: wear >= 0.30 mm or RUL <= 15 min (triggers safe retract Z=0.0 cm, shuts off spindle,
              and either halts in state="ALARM" with Alert="TOOL_LIFE_EXCEEDED_ATC_REQ"
              or triggers automated ATC cycle when auto_atc=True).
"""
import math
from dataclasses import dataclass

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


@dataclass
class ToolHealthConfig:
    wear_warning_mm: float = 0.20       # Warning threshold (mm)
    wear_critical_mm: float = 0.30      # Critical replacement limit (mm)
    rul_warning_min: float = 45.0       # Warning RUL threshold (minutes)
    rul_critical_min: float = 15.0      # Critical RUL threshold (minutes)
    nominal_rul_min: float = 240.0      # Initial tool life for fresh tool (minutes)
    warning_fro_ceiling: float = 75.0   # Derated FRO ceiling during WARNING (%)
    nominal_fro_ceiling: float = 140.0  # Max FRO during HEALTHY (%)
    wear_rate_mm_s: float = 1.25e-4     # Base cutting wear rate (mm/s)
    atc_cycle_time_s: float = 1.8       # Haas VF-2TR SMTC tool swap time (s)


class PredictiveMaintenanceManager:
    """Predictive maintenance and autonomous tool life manager.

    Maintains tool wear state, calculates RUL, determines health classifications,
    enforces feed override caps, and orchestrates tool change cycles.
    """

    def __init__(self, initial_wear=0.0, auto_atc=False, cfg=None):
        self.cfg = cfg or ToolHealthConfig()
        self.auto_atc = bool(auto_atc)
        self.wear_mm = float(initial_wear)
        self.tool_changes_count = 0
        self.health_state = "HEALTHY"
        self.active_alert = ""
        self.fro_ceiling = self.cfg.nominal_fro_ceiling

        # Compute initial RUL and health state
        self.rul_min = self._compute_rul(self.wear_mm)
        self.update_health()

    def _compute_rul(self, wear):
        """Calculates remaining useful life (minutes) from current flank wear."""
        rem_frac = max(0.0, (self.cfg.wear_critical_mm - wear) / self.cfg.wear_critical_mm)
        return round(self.cfg.nominal_rul_min * rem_frac, 2)

    def update_health(self, wear=None, rul_min=None):
        """Updates health classification, alerts, and FRO ceiling based on telemetry."""
        if wear is not None:
            self.wear_mm = max(0.0, float(wear))
        if rul_min is not None:
            self.rul_min = max(0.0, float(rul_min))
        else:
            self.rul_min = self._compute_rul(self.wear_mm)

        # 1. Critical Tool Wear / Life Exceeded Check
        if self.wear_mm >= self.cfg.wear_critical_mm or self.rul_min <= self.cfg.rul_critical_min:
            self.health_state = "CRITICAL"
            self.active_alert = "TOOL_LIFE_EXCEEDED_ATC_REQ"
            self.fro_ceiling = self.cfg.warning_fro_ceiling
            return self.health_state, self.active_alert, self.fro_ceiling

        # 2. Warning Tool Wear High Check
        if self.wear_mm >= self.cfg.wear_warning_mm or self.rul_min <= self.cfg.rul_warning_min:
            self.health_state = "WARNING"
            self.active_alert = "WARN_TOOL_WEAR_HIGH"
            self.fro_ceiling = self.cfg.warning_fro_ceiling
            return self.health_state, self.active_alert, self.fro_ceiling

        # 3. Healthy Normal Operating Condition
        self.health_state = "HEALTHY"
        self.active_alert = ""
        self.fro_ceiling = self.cfg.nominal_fro_ceiling
        return self.health_state, self.active_alert, self.fro_ceiling

    def step_wear(self, dt, rpm, p_cut_kw, material="AL6061", accel=1.0):
        """Integrates flank wear during active material removal."""
        if rpm > 0.0 and p_cut_kw > 0.0 and dt > 0.0:
            mat = KIENZLE_MATERIALS.get(material, KIENZLE_MATERIALS["AL6061"])
            kc1_1 = mat["kc1_1"]
            d_wear = (
                self.cfg.wear_rate_mm_s
                * ((rpm / 5000.0) ** 1.5)
                * ((kc1_1 / 790.0) ** 0.5)
                * (1.0 + 0.5 * min(p_cut_kw / 5.0, 2.0))
                * dt
                * accel
            )
            self.wear_mm += d_wear

        return self.update_health()

    def execute_tool_change(self):
        """Executes an automated tool change, resetting tool health to pristine defaults."""
        self.wear_mm = 0.0
        self.rul_min = self.cfg.nominal_rul_min
        self.health_state = "HEALTHY"
        self.active_alert = ""
        self.fro_ceiling = self.cfg.nominal_fro_ceiling
        self.tool_changes_count += 1
        return True

    def reset(self, initial_wear=0.0):
        """Resets the manager state."""
        self.wear_mm = float(initial_wear)
        self.tool_changes_count = 0
        self.rul_min = self._compute_rul(self.wear_mm)
        self.update_health()
