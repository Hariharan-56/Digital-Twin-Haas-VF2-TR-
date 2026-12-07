#!/usr/bin/env python3
"""kinematics_5axis.py - 5-Axis TR160 Trunnion Forward & Inverse Kinematics Engine.

Implements Tool Centre Point Management (RTCP / TCPC / Haas G234 equivalent) for the
Haas VF-2TR vertical machining center equipped with a TR160 dual-axis trunnion table.

Kinematic Configuration:
  - Machine Topology: Table-Table / Trunnion-Table dual-rotary kinematics:
      Workpiece Chain: Base -> Saddle (Y) -> Table (X) -> Trunnion (A) -> Platter (C) -> Workpiece (WCS)
      Tool Spindle Chain: Base -> Spindle Head (Z) -> Tool (TCP)
  - Pivot Offset Vector: Distance from A-tilt axis centerline to C-platter top face:
      pivot_offset_mm = (0.0, 0.0, 3.2)  [VERIFIED from CAD ground truth]
  - Coordinate Systems:
      * WCS (Workpiece Coordinate System): Origin (0,0,0) at center of platter top face.
      * MCS (Machine Coordinate System): Linear actuator commands (Xm, Ym, Zm).
  - Singularity Handling:
      At A = 0.0 deg (platter flat), rotary C axis is collinear with spindle Z axis.
      When |A| < 1e-4 deg (1.745e-6 rad), Delta_C = 0 angle-lock mitigation is applied
      to prevent discontinuous rotary jumping and numerical chatter.
  - Travel Limits:
      X in [-381.0, +381.0] mm  (ALARM_OVERTRAVEL_X)
      Y in [-254.0, +254.0] mm  (ALARM_OVERTRAVEL_Y)
      Z in [-508.0, 0.0] mm     (ALARM_OVERTRAVEL_Z)
      A in [-120.0, +120.0] deg (ALARM_OVERTRAVEL_A; strict clamp [-120.0, +35.0] deg)
"""

import math
from dataclasses import dataclass
from typing import Dict, Optional, Tuple, Any

# Geometric constants from ASSUMPTIONS.md Section 10
PIVOT_OFFSET_MM: Tuple[float, float, float] = (0.0, 0.0, 3.2)
DEFAULT_TOOL_LENGTH_MM: float = 75.0
SINGULARITY_TOL_DEG: float = 1e-4          # 0.0001 deg (~1.745e-6 rad)

# Physical travel limits in millimeters and degrees
X_LIMITS_MM: Tuple[float, float] = (-381.0, 381.0)
Y_LIMITS_MM: Tuple[float, float] = (-254.0, 254.0)
Z_LIMITS_MM: Tuple[float, float] = (-508.0, 0.0)
A_LIMITS_DEG: Tuple[float, float] = (-120.0, 120.0)
A_STRICT_LIMITS_DEG: Tuple[float, float] = (-120.0, 35.0)


@dataclass
class KinematicState:
    """Snapshot of 5-axis kinematic position, orientation, and tracking accuracy."""
    xw_mm: float
    yw_mm: float
    zw_mm: float
    xm_mm: float
    ym_mm: float
    zm_mm: float
    a_deg: float
    c_deg: float
    tool_vector: Tuple[float, float, float]
    tip_error_mm: float
    is_singularity: bool
    alarm: str = ""


class TR160Kinematics:
    """Forward and Inverse RTCP kinematics engine for Haas VF-2TR with TR160 trunnion."""

    def __init__(
        self,
        pivot_offset_mm: Tuple[float, float, float] = PIVOT_OFFSET_MM,
        default_tool_length_mm: float = DEFAULT_TOOL_LENGTH_MM,
        singularity_tol_deg: float = SINGULARITY_TOL_DEG,
        strict_a_limit: bool = True
    ):
        self.pivot_offset_mm = tuple(float(v) for v in pivot_offset_mm)
        self.default_tool_length_mm = float(default_tool_length_mm)
        self.singularity_tol_deg = float(singularity_tol_deg)
        self.strict_a_limit = bool(strict_a_limit)

        self.x_limits_mm = X_LIMITS_MM
        self.y_limits_mm = Y_LIMITS_MM
        self.z_limits_mm = Z_LIMITS_MM
        self.a_limits_deg = A_LIMITS_DEG
        self.a_strict_limits_deg = A_STRICT_LIMITS_DEG

    # -------------------------------------------------------------------------
    # Forward Kinematics (FK: Machine Linear -> Workpiece WCS)
    # -------------------------------------------------------------------------
    def forward_kinematics(
        self,
        xm: float,
        ym: float,
        zm: float,
        a_deg: float,
        c_deg: float,
        tool_length_mm: Optional[float] = None
    ) -> Tuple[float, float, float, Tuple[float, float, float]]:
        """Computes actual tool-tip position (xw, yw, zw) in WCS and tool axis orientation (tx, ty, tz).

        Args:
            xm, ym, zm: Physical machine linear coordinates in mm.
            a_deg: Trunnion tilt angle in degrees about machine X.
            c_deg: Platter rotation angle in degrees about platter normal.
            tool_length_mm: Active tool gauge length in mm (default: self.default_tool_length_mm).

        Returns:
            Tuple of (xw, yw, zw, (tx, ty, tz)) in mm and unit orientation vector.
        """
        a_rad = math.radians(a_deg)
        c_rad = math.radians(c_deg)
        cos_a = math.cos(a_rad)
        sin_a = math.sin(a_rad)
        cos_c = math.cos(c_rad)
        sin_c = math.sin(c_rad)
        dz = self.pivot_offset_mm[2]

        # 1. Shift machine coordinates relative to trunnion A-axis pivot
        p_shift_y = ym + dz * sin_a
        p_shift_z = zm - dz * (cos_a - 1.0)

        # 2. Reverse trunnion tilt: R_A(-A)
        x_rot = xm
        y_rot = p_shift_y * cos_a + p_shift_z * sin_a
        z_rot = -p_shift_y * sin_a + p_shift_z * cos_a

        # 3. Reverse platter spin: R_C(-C)
        xw = x_rot * cos_c + y_rot * sin_c
        yw = -x_rot * sin_c + y_rot * cos_c
        zw = z_rot

        # 4. Tool orientation unit vector pointing from cutter tip to spindle holder in WCS
        tx = sin_a * sin_c
        ty = sin_a * cos_c
        tz = cos_a

        return (xw, yw, zw, (tx, ty, tz))

    # -------------------------------------------------------------------------
    # Inverse Kinematics (IK: Workpiece WCS -> Compensated Machine Linear)
    # -------------------------------------------------------------------------
    def inverse_kinematics(
        self,
        xw: float,
        yw: float,
        zw: float,
        a_deg: float,
        c_deg: float,
        tool_length_mm: Optional[float] = None
    ) -> Tuple[float, float, float]:
        """Computes RTCP-compensated machine linear coordinates (xm, ym, zm) in mm.

        Guarantees that forward_kinematics(xm, ym, zm, a_deg, c_deg) lands on
        (xw, yw, zw) to machine floating-point precision (< 1e-12 mm).

        Args:
            xw, yw, zw: Programmed tool-tip coordinates in WCS (mm).
            a_deg: Trunnion tilt angle in degrees.
            c_deg: Platter spin angle in degrees.
            tool_length_mm: Active tool gauge length in mm (default: self.default_tool_length_mm).

        Returns:
            Tuple of (xm, ym, zm) physical machine linear commands in mm.
        """
        a_rad = math.radians(a_deg)
        c_rad = math.radians(c_deg)
        cos_a = math.cos(a_rad)
        sin_a = math.sin(a_rad)
        cos_c = math.cos(c_rad)
        sin_c = math.sin(c_rad)
        dz = self.pivot_offset_mm[2]

        xm = xw * cos_c - yw * sin_c
        ym = xw * cos_a * sin_c + yw * cos_a * cos_c - zw * sin_a - dz * sin_a
        zm = xw * sin_a * sin_c + yw * sin_a * cos_c + zw * cos_a + dz * (cos_a - 1.0)

        return (xm, ym, zm)

    # -------------------------------------------------------------------------
    # Centimeter Convenience API (for direct simulator integration)
    # -------------------------------------------------------------------------
    def forward_kinematics_cm(
        self,
        xm_cm: float,
        ym_cm: float,
        zm_cm: float,
        a_deg: float,
        c_deg: float,
        tool_length_mm: Optional[float] = None
    ) -> Tuple[float, float, float, Tuple[float, float, float]]:
        """Forward kinematics operating in centimeters."""
        xw, yw, zw, t_vec = self.forward_kinematics(
            xm_cm * 10.0, ym_cm * 10.0, zm_cm * 10.0, a_deg, c_deg, tool_length_mm
        )
        return (xw / 10.0, yw / 10.0, zw / 10.0, t_vec)

    def inverse_kinematics_cm(
        self,
        xw_cm: float,
        yw_cm: float,
        zw_cm: float,
        a_deg: float,
        c_deg: float,
        tool_length_mm: Optional[float] = None
    ) -> Tuple[float, float, float]:
        """Inverse kinematics operating in centimeters."""
        xm, ym, zm = self.inverse_kinematics(
            xw_cm * 10.0, yw_cm * 10.0, zw_cm * 10.0, a_deg, c_deg, tool_length_mm
        )
        return (xm / 10.0, ym / 10.0, zm / 10.0)

    # -------------------------------------------------------------------------
    # Tool Orientation Inverse Solver & Singularity Handling
    # -------------------------------------------------------------------------
    def solve_tool_orientation(
        self,
        tx: float,
        ty: float,
        tz: float,
        prev_c_deg: float = 0.0
    ) -> Tuple[float, float]:
        """Solves rotary angles (a_deg, c_deg) for a given tool orientation unit vector (tx, ty, tz).

        Near A = 0.0 deg (|a_deg| < singularity_tol_deg), applies Delta_C = 0 angle-lock mitigation
        to prevent discontinuous C-axis rotation jumps and numerical division-by-zero.
        """
        norm = math.sqrt(tx * tx + ty * ty + tz * tz)
        if norm > 1e-9:
            tx /= norm
            ty /= norm
            tz /= norm
        else:
            return 0.0, prev_c_deg

        tz_clamped = max(-1.0, min(1.0, tz))
        a_rad = math.acos(tz_clamped)
        a_deg = math.degrees(a_rad)

        # Check gimbal lock singularity zone
        horiz_norm = math.sqrt(tx * tx + ty * ty)
        if abs(a_deg) < self.singularity_tol_deg or horiz_norm < 1e-7:
            # Singularity: lock C to preceding angle
            return 0.0, prev_c_deg

        c_rad = math.atan2(tx, ty)
        c_deg = math.degrees(c_rad)
        return a_deg, c_deg

    # -------------------------------------------------------------------------
    # Physical Travel Limits Validation
    # -------------------------------------------------------------------------
    def check_limits(
        self,
        xm: float,
        ym: float,
        zm: float,
        a_deg: float,
        strict_a: Optional[bool] = None
    ) -> str:
        """Validates compensated machine coordinates (mm) against physical axis limits.

        Returns:
            Alarm tag ('ALARM_OVERTRAVEL_X', 'ALARM_OVERTRAVEL_Y', 'ALARM_OVERTRAVEL_Z', 'ALARM_OVERTRAVEL_A')
            or empty string '' if within limits.
        """
        tol = 1e-5
        if xm < self.x_limits_mm[0] - tol or xm > self.x_limits_mm[1] + tol:
            return "ALARM_OVERTRAVEL_X"
        if ym < self.y_limits_mm[0] - tol or ym > self.y_limits_mm[1] + tol:
            return "ALARM_OVERTRAVEL_Y"
        if zm < self.z_limits_mm[0] - tol or zm > self.z_limits_mm[1] + tol:
            return "ALARM_OVERTRAVEL_Z"

        use_strict = self.strict_a_limit if strict_a is None else strict_a
        a_lim = self.a_strict_limits_deg if use_strict else self.a_limits_deg
        if a_deg < a_lim[0] - tol or a_deg > a_lim[1] + tol:
            return "ALARM_OVERTRAVEL_A"

        return ""

    def check_limits_cm(
        self,
        xm_cm: float,
        ym_cm: float,
        zm_cm: float,
        a_deg: float,
        strict_a: Optional[bool] = None
    ) -> str:
        """Validates compensated machine coordinates (cm) against physical axis limits."""
        return self.check_limits(xm_cm * 10.0, ym_cm * 10.0, zm_cm * 10.0, a_deg, strict_a)

    def evaluate_step(
        self,
        xw_mm: float,
        yw_mm: float,
        zw_mm: float,
        a_deg: float,
        c_deg: float,
        tool_length_mm: Optional[float] = None,
        prev_c_deg: float = 0.0
    ) -> KinematicState:
        """Complete evaluation of forward, inverse, tracking error, singularity, and travel limits."""
        t_len = tool_length_mm if tool_length_mm is not None else self.default_tool_length_mm
        xm, ym, zm = self.inverse_kinematics(xw_mm, yw_mm, zw_mm, a_deg, c_deg, t_len)
        xw_act, yw_act, zw_act, t_vec = self.forward_kinematics(xm, ym, zm, a_deg, c_deg, t_len)

        err_mm = math.sqrt((xw_act - xw_mm) ** 2 + (yw_act - yw_mm) ** 2 + (zw_act - zw_mm) ** 2)
        alarm = self.check_limits(xm, ym, zm, a_deg)
        is_sing = abs(a_deg) < self.singularity_tol_deg

        return KinematicState(
            xw_mm=xw_act,
            yw_mm=yw_act,
            zw_mm=zw_act,
            xm_mm=xm,
            ym_mm=ym,
            zm_mm=zm,
            a_deg=a_deg,
            c_deg=c_deg,
            tool_vector=t_vec,
            tip_error_mm=err_mm,
            is_singularity=is_sing,
            alarm=alarm
        )
