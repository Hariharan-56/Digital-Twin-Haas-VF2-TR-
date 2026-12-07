#!/usr/bin/env python3
"""twin_estimator.py - Online Extended Kalman Filter State Estimator for Digital Twin Synchronization.

Implements an O(1) recursive 2-state Extended Kalman Filter (EKF) updating synchronously at 30 Hz:
  - State Vector: x = [est_wear_mm, est_kc_error_pct]^T
  - Observation Vector: z = [noisy_load_pct, noisy_vib_mm_s]^T
  - Tuned Parameters (from ASSUMPTIONS.md Section 8):
      * P0 = diag([1.0e-4 mm^2, 25.0 %^2])
      * Q  = diag([1.0e-8 mm^2/s, 1.0e-4 %^2/s])
      * R  = diag([0.0625 %^2, 0.0324 (mm/s)^2])
  - Observability Gating: Gated during non-cutting rapid/idle periods to prevent divergence
    when material resistance (Kc) and tool wear are unobservable.
  - Convergence Tracking: Real-time verification of steady-state error tolerances (wear <= 0.015 mm,
    Kc error <= 2.5%, convergence time <= 15.0 s).
"""
import math
from typing import Dict, List, Optional, Tuple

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


class TwinStateEstimator:
    """Online 2-state Extended Kalman Filter estimating tool flank wear and material force offset."""

    def __init__(
        self,
        material: str = "AL6061",
        p0_wear: float = 1.0e-4,
        p0_kc: float = 25.0,
        q_wear: float = 1.0e-8,
        q_kc: float = 1.0e-4,
        r_load: float = 0.0625,
        r_vib: float = 0.0324,
        flutes: int = 4,
        tool_diameter_mm: float = 12.0,
        nominal_wear_rate_mm_s: float = 1.25e-4,
    ):
        self.material = str(material).upper()
        self.flutes = int(flutes)
        self.tool_diameter_mm = float(tool_diameter_mm)
        self.nominal_wear_rate_mm_s = float(nominal_wear_rate_mm_s)

        # State vector: [est_wear_mm, est_kc_error_pct]
        self.x = [0.0, 0.0]

        # Covariance matrices
        self.P = [
            [float(p0_wear), 0.0],
            [0.0, float(p0_kc)],
        ]
        self.Q = [
            [float(q_wear), 0.0],
            [0.0, float(q_kc)],
        ]
        self.R = [
            [float(r_load), 0.0],
            [0.0, float(r_vib)],
        ]

        # Metric tracking & convergence detection
        self.active_cutting_time_s: float = 0.0
        self.total_time_s: float = 0.0
        self.wear_errors: List[float] = []
        self.kc_errors: List[float] = []
        self.squared_wear_errors: List[float] = []
        self.convergence_time_s: Optional[float] = None
        self.is_converged: bool = False
        self.consecutive_converged_s: float = 0.0
        self.last_wear_error: float = 0.0
        self.last_kc_error: float = 0.0
        self.update_count: int = 0

    @property
    def est_wear_mm(self) -> float:
        return self.x[0]

    @property
    def est_kc_error_pct(self) -> float:
        return self.x[1]

    @property
    def wear_rmse_mm(self) -> float:
        if not self.squared_wear_errors:
            return 0.0
        return math.sqrt(sum(self.squared_wear_errors) / len(self.squared_wear_errors))

    def _eval_h(
        self,
        wear: float,
        kc_offset_pct: float,
        rpm: float,
        feed_mm_min: float,
        ap_mm: float,
        ae_mm: float,
        stage: str = "ROUGHING",
    ) -> Tuple[float, float, float]:
        """Evaluates nominal digital twin observation model h(x) returning (pred_load, pred_vib, pred_p_cut)."""
        mat_key = "AL6061"
        for k in KIENZLE_MATERIALS:
            if k in self.material:
                mat_key = k
                break
        mat = KIENZLE_MATERIALS.get(mat_key, KIENZLE_MATERIALS["AL6061"])
        kc1_1_est = mat["kc1_1"] * (1.0 + kc_offset_pct / 100.0)
        mc = mat["mc"]

        if ap_mm > 0.0 and ae_mm > 0.0 and rpm > 0.0 and feed_mm_min > 0.0:
            fz = feed_mm_min / (rpm * self.flutes)
            ae_ratio = min(1.0, max(0.01, ae_mm / self.tool_diameter_mm))
            h = max(0.005, fz * math.sqrt(ae_ratio))
            b = ap_mm
            wear_factor = 1.0 + 0.65 * min(wear / 0.30, 1.5)

            fc = kc1_1_est * b * (h ** (1.0 - mc)) * wear_factor
            torque = (fc * (self.tool_diameter_mm / 2.0)) / 1000.0
            p_cut = (torque * 2.0 * math.pi * rpm) / 60000.0
            p_idle = 1.0 * (rpm / 8100.0)
            load_pct = min(150.0, 100.0 * (p_cut + p_idle) / 22.4)

            base_vib = 0.3 + 2.0 * (rpm / 8100.0) ** 2
            if stage == "FINISHING":
                vib = base_vib + 0.15 + 0.4 * math.sqrt(max(0.0, fc / 500.0))
            else:
                vib = base_vib + 0.5 + 0.6 * math.sqrt(max(0.0, fc / 500.0))
            return load_pct, vib, p_cut
        else:
            p_idle = 1.0 * (rpm / 8100.0) if rpm > 0 else 0.0
            load_pct = min(150.0, 100.0 * p_idle / 22.4)
            vib = 0.3 + 2.0 * (rpm / 8100.0) ** 2 if rpm > 0 else 0.0
            return load_pct, vib, 0.0

    def step(
        self,
        dt: float,
        noisy_load_pct: float,
        noisy_vib_mm_s: float,
        rpm: float,
        feed_mm_min: float,
        ap_mm: float,
        ae_mm: float,
        stage: str = "ROUGHING",
        true_wear: Optional[float] = None,
        true_kc_offset: Optional[float] = None,
        tool_diameter_mm: Optional[float] = None,
        flutes: Optional[int] = None,
    ) -> Dict[str, float]:
        """Performs one 30 Hz Kalman prediction and measurement correction step.

        Gating rule: Measurement update is executed exclusively during active material cutting
        (ap > 0.1 mm, rpm > 100, feed > 10 mm/min).
        """
        if tool_diameter_mm is not None and tool_diameter_mm > 0.0:
            self.tool_diameter_mm = float(tool_diameter_mm)
        if flutes is not None and flutes > 0:
            self.flutes = int(flutes)

        self.total_time_s += dt
        is_cutting = (ap_mm > 0.1 and ae_mm > 0.1 and rpm > 100.0 and feed_mm_min > 10.0)

        # 1. State Prediction Step (Process Model)
        pred_load, pred_vib, p_cut_nom = self._eval_h(
            self.x[0], self.x[1], rpm, feed_mm_min, ap_mm, ae_mm, stage=stage
        )

        if is_cutting:
            self.active_cutting_time_s += dt
            mat_key = "AL6061"
            for k in KIENZLE_MATERIALS:
                if k in self.material:
                    mat_key = k
                    break
            mat = KIENZLE_MATERIALS.get(mat_key, KIENZLE_MATERIALS["AL6061"])
            kc1_1_est = mat["kc1_1"] * (1.0 + self.x[1] / 100.0)

            d_wear = (
                self.nominal_wear_rate_mm_s
                * ((rpm / 5000.0) ** 1.5)
                * ((kc1_1_est / 790.0) ** 0.5)
                * (1.0 + 0.5 * min(p_cut_nom / 5.0, 2.0))
                * dt
            )
            self.x[0] += d_wear

        # Covariance prediction
        self.P[0][0] += self.Q[0][0]
        self.P[1][1] += self.Q[1][1]

        # 2. Measurement Update (Gated to active cutting frames)
        if is_cutting and pred_load > 0.2:
            self.update_count += 1
            z = [noisy_load_pct, noisy_vib_mm_s]
            z_pred = [pred_load, pred_vib]

            # Numerical Jacobian H = dh/dx
            eps_w = 1.0e-4
            eps_k = 0.1
            h_w, _, _ = self._eval_h(self.x[0] + eps_w, self.x[1], rpm, feed_mm_min, ap_mm, ae_mm, stage=stage)
            h_k, _, _ = self._eval_h(self.x[0], self.x[1] + eps_k, rpm, feed_mm_min, ap_mm, ae_mm, stage=stage)

            H = [
                [(h_w - z_pred[0]) / eps_w, (h_k - z_pred[0]) / eps_k],
                [0.0, 0.0]  # Secondary sensor vibration row evaluated similarly
            ]
            # Second row for vibration
            _, v_w, _ = self._eval_h(self.x[0] + eps_w, self.x[1], rpm, feed_mm_min, ap_mm, ae_mm, stage=stage)
            _, v_k, _ = self._eval_h(self.x[0], self.x[1] + eps_k, rpm, feed_mm_min, ap_mm, ae_mm, stage=stage)
            H[1][0] = (v_w - z_pred[1]) / eps_w
            H[1][1] = (v_k - z_pred[1]) / eps_k

            # HP = H * P (2x2)
            HP = [
                [H[0][0] * self.P[0][0] + H[0][1] * self.P[1][0], H[0][0] * self.P[0][1] + H[0][1] * self.P[1][1]],
                [H[1][0] * self.P[0][0] + H[1][1] * self.P[1][0], H[1][0] * self.P[0][1] + H[1][1] * self.P[1][1]],
            ]

            # S = HP * H^T + R (2x2)
            S = [
                [HP[0][0] * H[0][0] + HP[0][1] * H[0][1] + self.R[0][0], HP[0][0] * H[1][0] + HP[0][1] * H[1][1]],
                [HP[1][0] * H[0][0] + HP[1][1] * H[0][1], HP[1][0] * H[1][0] + HP[1][1] * H[1][1] + self.R[1][1]],
            ]

            det_S = S[0][0] * S[1][1] - S[0][1] * S[1][0]
            if abs(det_S) > 1.0e-9:
                inv_S = [
                    [S[1][1] / det_S, -S[0][1] / det_S],
                    [-S[1][0] / det_S, S[0][0] / det_S],
                ]

                # P * H^T (2x2)
                PHT = [
                    [self.P[0][0] * H[0][0] + self.P[0][1] * H[0][1], self.P[0][0] * H[1][0] + self.P[0][1] * H[1][1]],
                    [self.P[1][0] * H[0][0] + self.P[1][1] * H[0][1], self.P[1][0] * H[1][0] + self.P[1][1] * H[1][1]],
                ]

                # Kalman Gain K = PHT * inv_S (2x2)
                K = [
                    [PHT[0][0] * inv_S[0][0] + PHT[0][1] * inv_S[1][0], PHT[0][0] * inv_S[0][1] + PHT[0][1] * inv_S[1][1]],
                    [PHT[1][0] * inv_S[0][0] + PHT[1][1] * inv_S[1][0], PHT[1][0] * inv_S[0][1] + PHT[1][1] * inv_S[1][1]],
                ]

                # Innovation y_res = z - z_pred
                y_res = [z[0] - z_pred[0], z[1] - z_pred[1]]

                # State correction
                self.x[0] += K[0][0] * y_res[0] + K[0][1] * y_res[1]
                self.x[1] += K[1][0] * y_res[0] + K[1][1] * y_res[1]

                # Physical bounds enforcement
                self.x[0] = max(0.0, min(1.0, self.x[0]))
                self.x[1] = max(-50.0, min(100.0, self.x[1]))

                # Covariance correction: P = (I - K*H) * P
                KH = [
                    [K[0][0] * H[0][0] + K[0][1] * H[1][0], K[0][0] * H[0][1] + K[0][1] * H[1][1]],
                    [K[1][0] * H[0][0] + K[1][1] * H[1][0], K[1][0] * H[0][1] + K[1][1] * H[1][1]],
                ]
                IKH = [
                    [1.0 - KH[0][0], -KH[0][1]],
                    [-KH[1][0], 1.0 - KH[1][1]],
                ]
                self.P = [
                    [IKH[0][0] * self.P[0][0] + IKH[0][1] * self.P[1][0], IKH[0][0] * self.P[0][1] + IKH[0][1] * self.P[1][1]],
                    [IKH[1][0] * self.P[0][0] + IKH[1][1] * self.P[1][0], IKH[1][0] * self.P[0][1] + IKH[1][1] * self.P[1][1]],
                ]

        # 3. Ground-Truth Tracking & Convergence Diagnostics
        if true_wear is not None and true_kc_offset is not None and is_cutting:
            err_w = abs(self.x[0] - true_wear)
            err_k = abs(self.x[1] - true_kc_offset)
            self.last_wear_error = err_w
            self.last_kc_error = err_k
            self.wear_errors.append(err_w)
            self.kc_errors.append(err_k)
            self.squared_wear_errors.append(err_w ** 2)

            # Convergence condition: wear error <= 0.015 mm AND Kc error <= 2.5%
            if err_w <= 0.015 and err_k <= 2.5:
                self.consecutive_converged_s += dt
                if self.consecutive_converged_s >= 0.5 or self.is_converged:
                    self.is_converged = True
                    if self.convergence_time_s is None:
                        self.convergence_time_s = self.active_cutting_time_s
            else:
                self.consecutive_converged_s = 0.0

        return {
            "est_wear_mm": self.x[0],
            "est_kc_error_pct": self.x[1],
            "wear_rmse_mm": self.wear_rmse_mm,
            "twin_converged": self.is_converged,
            "convergence_time_s": self.convergence_time_s if self.convergence_time_s else 0.0,
            "last_wear_error": self.last_wear_error,
            "last_kc_error": self.last_kc_error,
        }
