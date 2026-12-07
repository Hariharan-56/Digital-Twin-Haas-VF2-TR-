#!/usr/bin/env python3
"""gcode_optimizer.py - Physics-Informed G-Code Post-Processor Optimizer.

Analyzes G-code programs block-by-block using Mechanistic Kienzle cutting force physics,
axial depth calculations, and workpiece stock boundaries. Rewrites programs with:
  1. Air-Cut Acceleration: Boosts non-cutting G01 positioning moves above workpiece (ap == 0)
     by 1.35x to reduce non-productive cycle time, with smooth step-down before stock entry.
  2. Feed-Forward Load Clamping: Clamps cutting feed rates (ap > 0) so open-loop execution
     (FRO = 100%, adaptive=False) strictly regulates spindle load <= target_load_pct.
  3. Safety Preservation: Preserves all retracts (Z0.0), spindle commands, and return-to-home.
  4. Optimization Reporting: Outputs side-by-side comparison table of original vs. optimized metrics.
"""
import os
import re
import sys
import math
from dataclasses import dataclass

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

try:
    from signals import KIENZLE_MATERIALS, compute_kienzle_force
except ImportError:
    from simulator.signals import KIENZLE_MATERIALS, compute_kienzle_force

try:
    from machine_sim import Simulator, Config, StockConfig, parse_words, clean, IN_TO_CM
except ImportError:
    from simulator.machine_sim import Simulator, Config, StockConfig, parse_words, clean, IN_TO_CM


def solve_feed_for_target_load(material, ap_mm, ae_mm, rpm, target_load_pct,
                               tool_diameter_mm=12.0, flutes=4, wear=0.025,
                               spindle_power_kw=22.4, idle_power_kw=1.0, max_rpm=8100.0):
    """
    Inverts the Mechanistic Kienzle model to compute the exact feed rate (mm/min)
    that limits spindle load to target_load_pct with an integrated flank wear margin.
    """
    if ap_mm <= 0.0 or ae_mm <= 0.0 or rpm <= 0.0:
        return None

    p_idle_kw = idle_power_kw * (rpm / max_rpm)
    target_power_kw = (target_load_pct / 100.0) * spindle_power_kw
    p_cut_target_kw = target_power_kw - p_idle_kw

    if p_cut_target_kw <= 0.0:
        return 10.0  # Idle power already meets or exceeds target

    mat = KIENZLE_MATERIALS.get(material, KIENZLE_MATERIALS["AL6061"])
    kc1_1 = mat["kc1_1"]
    mc = mat["mc"]
    wear_factor = 1.0 + 0.65 * min(wear / 0.30, 1.5)

    # Mechanical cutting power: P_cut (kW) = Torque * 2 * pi * rpm / 60000
    # Torque (Nm) = Fc * (D / 2000)
    # Fc = P_cut * 60,000,000 / (D * pi * rpm)
    fc_target = (p_cut_target_kw * 60000000.0) / (tool_diameter_mm * math.pi * rpm)

    denom = kc1_1 * ap_mm * wear_factor
    if denom <= 0:
        return 10.0

    h_target = (fc_target / denom) ** (1.0 / (1.0 - mc))
    ae_ratio = min(1.0, max(0.01, ae_mm / tool_diameter_mm))
    fz_target = h_target / math.sqrt(ae_ratio)
    feed_target = fz_target * rpm * flutes

    return max(10.0, feed_target)


class GCodeOptimizer:
    """Physics-informed post-processor optimizer for CNC G-code."""

    def __init__(self, program, material="STEEL_4140", target_load_pct=8.0,
                 initial_wear_mm=0.0, output_nc=None, air_boost_factor=1.35,
                 stock_cfg=None):
        self.program_path = program if (isinstance(program, str) and os.path.exists(program)) else None
        if self.program_path:
            with open(self.program_path, "r", encoding="utf-8") as fh:
                self.raw_text = fh.read()
        else:
            self.raw_text = str(program)

        self.material = material
        self.target_load_pct = float(target_load_pct)
        self.initial_wear_mm = float(initial_wear_mm)
        self.air_boost_factor = float(air_boost_factor)
        self.stock_cfg = stock_cfg or StockConfig(material=self.material)

        if output_nc:
            self.output_nc = output_nc
        elif self.program_path:
            base, ext = os.path.splitext(self.program_path)
            self.output_nc = f"{base}_optimized{ext or '.nc'}"
        else:
            self.output_nc = os.path.join(_SIM_DIR, "demo_cut_optimized.nc")

    def optimize(self):
        """Runs physics analysis pass and produces optimized G-code with inline comments."""
        # 1. Baseline Open-Loop Simulation
        cfg_base = Config()
        cfg_base.stock.material = self.material
        cfg_base.adaptive = False
        cfg_base.no_log = True
        sim_base = Simulator(self.raw_text, cfg_base)
        rows_base = sim_base.run()
        base_time = rows_base[-1]["t"]
        base_peak_load = max((r.get("spindle_load_pct", 0.0) for r in rows_base if r.get("ap_mm", 0) > 0), default=0.0)

        # 2. Block-by-Block Analysis and Optimization
        lines = self.raw_text.splitlines()
        opt_lines = []
        blocks_rewritten = 0

        pos = {"X": 0.0, "Y": 0.0, "Z": 0.0, "A": 0.0, "C": 0.0}
        unit = 0.1  # G21 mm default
        absolute = True
        current_rpm = 0.0
        current_feed = 0.0
        current_motion = None
        stk = self.stock_cfg

        # Compute optimal cutting feed for nominal depth (ap = 5mm, ae = 6mm)
        f_cut_opt = solve_feed_for_target_load(
            self.material, ap_mm=5.0, ae_mm=stk.default_ae_ratio * stk.tool_diameter_mm,
            rpm=current_rpm or 5000.0, target_load_pct=self.target_load_pct,
            wear=max(self.initial_wear_mm, 0.025)
        )
        f_cut_opt = round(f_cut_opt, 1) if f_cut_opt else 310.0

        for line_idx, raw in enumerate(lines, 1):
            line_clean = clean(raw)
            if not line_clean or line_clean.startswith("(") or line_clean.startswith(";"):
                opt_lines.append(raw)
                continue

            words = parse_words(line_clean)
            g_codes = [int(v) for k, v in words if k == "G"]
            m_codes = [int(v) for k, v in words if k == "M"]
            vals = {k: v for k, v in words if k not in "GMNO"}

            for g in g_codes:
                if g in (0, 1, 2, 3):
                    current_motion = g
                elif g == 20:
                    unit = IN_TO_CM
                elif g == 21:
                    unit = 0.1
                elif g == 90:
                    absolute = True
                elif g == 91:
                    absolute = False

            for m in m_codes:
                if m in (3, 4):
                    current_rpm = vals.get("S", current_rpm or 5000.0)
                elif m == 5:
                    current_rpm = 0.0

            if "S" in vals and not m_codes:
                current_rpm = vals["S"]
            if "F" in vals:
                current_feed = vals["F"]

            # Check if this line performs motion
            has_motion = any(a in vals for a in ("X", "Y", "Z", "A", "C")) or current_motion in (2, 3)
            if not has_motion:
                opt_lines.append(raw)
                continue

            start_pos = dict(pos)
            target_pos = dict(pos)
            for a in ("X", "Y", "Z"):
                if a in vals:
                    val_cm = vals[a] * unit
                    target_pos[a] = val_cm if absolute else pos[a] + val_cm
            for a in ("A", "C"):
                if a in vals:
                    target_pos[a] = vals[a] if absolute else pos[a] + vals[a]

            z0 = start_pos["Z"]
            z1 = target_pos["Z"]
            z_top = stk.z_top_cm

            in_stock_xy = (
                stk.x_min_cm - 1e-5 <= target_pos["X"] <= stk.x_max_cm + 1e-5 and
                stk.y_min_cm - 1e-5 <= target_pos["Y"] <= stk.y_max_cm + 1e-5
            )

            # Rapid moves (G0) are preserved
            if current_motion == 0:
                opt_lines.append(raw)
                pos = target_pos
                continue

            # Case A: Stock-entry plunge transition (Z travels from air into stock)
            if current_motion == 1 and in_stock_xy and z0 > z_top and z1 < z_top:
                blocks_rewritten += 1
                # Format Z_top in G-code units
                z_top_val = z_top / unit
                z_top_str = f"{int(round(z_top_val))}" if abs(z_top_val - round(z_top_val)) < 1e-4 else f"{z_top_val:g}"
                z1_val = z1 / unit
                z1_str = f"{int(round(z1_val))}" if abs(z1_val - round(z1_val)) < 1e-4 else f"{z1_val:g}"

                f_air = round(current_feed * self.air_boost_factor, 1)
                f_air_str = f"{int(round(f_air))}" if abs(f_air - round(f_air)) < 1e-4 else f"{f_air:g}"

                # Calculate optimal entry feed
                ap_entry = max(0.0, (z_top - z1) * 10.0)
                f_entry = solve_feed_for_target_load(
                    self.material, ap_entry, stk.default_ae_ratio * stk.tool_diameter_mm,
                    current_rpm or 5000.0, self.target_load_pct, wear=max(self.initial_wear_mm, 0.025)
                )
                f_entry = round(f_entry, 1) if f_entry else f_cut_opt

                sub_1 = f"G1 Z{z_top_str} F{f_air_str} ; OPT: AIR-CUT ACCELERATION ({self.air_boost_factor:.2f}x)"
                sub_2 = f"G1 Z{z1_str} F{f_entry} ; OPT: STOCK-ENTRY (LOAD CLAMP <= {self.target_load_pct:.1f}%)"
                opt_lines.append(sub_1)
                opt_lines.append(sub_2)
                current_feed = f_entry
                pos = target_pos
                continue

            # Case B: Retract out of stock (Z travels upward out of stock)
            if current_motion == 1 and in_stock_xy and z0 < z_top and z1 >= z_top:
                blocks_rewritten += 1
                z_top_val = z_top / unit
                z_top_str = f"{int(round(z_top_val))}" if abs(z_top_val - round(z_top_val)) < 1e-4 else f"{z_top_val:g}"
                z1_val = z1 / unit
                z1_str = f"{int(round(z1_val))}" if abs(z1_val - round(z1_val)) < 1e-4 else f"{z1_val:g}"

                f_air = round(current_feed * self.air_boost_factor, 1)
                f_air_str = f"{int(round(f_air))}" if abs(f_air - round(f_air)) < 1e-4 else f"{f_air:g}"

                sub_1 = f"G1 Z{z_top_str} F{f_cut_opt} ; OPT: STOCK-EXIT (LOAD CLAMP <= {self.target_load_pct:.1f}%)"
                sub_2 = f"G1 Z{z1_str} F{f_air_str} ; OPT: AIR-CUT ACCELERATION ({self.air_boost_factor:.2f}x)"
                opt_lines.append(sub_1)
                opt_lines.append(sub_2)
                current_feed = f_air
                pos = target_pos
                continue

            # Case C: Entirely in air (ap == 0)
            if z0 >= z_top and z1 >= z_top and current_motion == 1:
                blocks_rewritten += 1
                f_air = round(current_feed * self.air_boost_factor, 1)
                f_air_str = f"{int(round(f_air))}" if abs(f_air - round(f_air)) < 1e-4 else f"{f_air:g}"
                # Replace or append F
                if "F" in raw:
                    new_line = re.sub(r"F\s*\d*\.?\d+", f"F{f_air_str}", raw)
                else:
                    new_line = f"{raw} F{f_air_str}"
                opt_lines.append(f"{new_line} ; OPT: AIR-CUT ACCELERATION ({self.air_boost_factor:.2f}x)")
                current_feed = f_air
                pos = target_pos
                continue

            # Case D: Active cutting move inside stock (ap > 0)
            depth_cm = min(z_top - z1, z_top - stk.z_bottom_cm)
            ap_mm = max(0.0, depth_cm * 10.0)
            ae_mm = stk.default_ae_ratio * stk.tool_diameter_mm

            # Check simulated load at original programmed feed
            _, _, _, orig_load_pct = compute_kienzle_force(
                self.material, ap_mm, ae_mm, current_feed, current_rpm or 5000.0,
                wear=max(self.initial_wear_mm, 0.025)
            )

            if orig_load_pct > self.target_load_pct:
                blocks_rewritten += 1
                f_opt = solve_feed_for_target_load(
                    self.material, ap_mm, ae_mm, current_rpm or 5000.0, self.target_load_pct,
                    wear=max(self.initial_wear_mm, 0.025)
                )
                f_opt = round(f_opt, 1) if f_opt else f_cut_opt
                # Replace or append F
                if "F" in raw:
                    new_line = re.sub(r"F\s*\d*\.?\d+", f"F{f_opt}", raw)
                else:
                    new_line = f"{raw} F{f_opt}"
                opt_lines.append(f"{new_line} ; OPT: LOAD CLAMP ({orig_load_pct:.1f}% -> {self.target_load_pct:.1f}%)")
            else:
                opt_lines.append(raw)

            pos = target_pos

        opt_text = "\n".join(opt_lines) + "\n"

        # 3. Validation Simulation Pass on Optimized Program
        cfg_opt = Config()
        cfg_opt.stock.material = self.material
        cfg_opt.adaptive = False
        cfg_opt.no_log = True
        sim_opt = Simulator(opt_text, cfg_opt)
        rows_opt = sim_opt.run()
        opt_time = rows_opt[-1]["t"]
        opt_peak_load = max((r.get("spindle_load_pct", 0.0) for r in rows_opt if r.get("ap_mm", 0) > 0), default=0.0)

        # 4. Save to Output File
        os.makedirs(os.path.dirname(os.path.abspath(self.output_nc)), exist_ok=True)
        with open(self.output_nc, "w", encoding="utf-8") as fh:
            fh.write(opt_text)

        summary = {
            "program": self.program_path or "cnc_program.nc",
            "output_nc": self.output_nc,
            "material": self.material,
            "target_load_pct": self.target_load_pct,
            "blocks_rewritten": blocks_rewritten,
            "original_cycle_time_s": round(base_time, 2),
            "optimized_cycle_time_s": round(opt_time, 2),
            "original_peak_load_pct": round(base_peak_load, 2),
            "optimized_peak_load_pct": round(opt_peak_load, 2),
            "qa_status": "PASS" if opt_peak_load <= self.target_load_pct + 0.2 and rows_opt[-1]["state"] == "DONE" else "WARN"
        }

        self.print_report(summary)
        return self.output_nc, opt_text, summary

    def print_report(self, s):
        """Prints formatted side-by-side optimization report table."""
        print("\n" + "=" * 70)
        print("PHYSICS-INFORMED G-CODE POST-PROCESSOR OPTIMIZATION REPORT")
        print("=" * 70)
        print(f"Program:                   {s['program']}")
        print(f"Material:                  {s['material']}")
        print(f"Target Spindle Load:       {s['target_load_pct']:.1f}%")
        print(f"Blocks Rewritten:          {s['blocks_rewritten']}")
        print("-" * 70)
        print(f"{'Metric':<28} {'Original':<18} {'Optimized':<18}")
        print("-" * 70)
        print(f"{'Estimated Cycle Time:':<28} {s['original_cycle_time_s']:.2f} s           {s['optimized_cycle_time_s']:.2f} s")
        print(f"{'Peak Spindle Load:':<28} {s['original_peak_load_pct']:.2f}%            {s['optimized_peak_load_pct']:.2f}% (<= {s['target_load_pct'] + 0.2:.1f}%)")
        print(f"{'Open-Loop QA Status:':<28} {'-':<18} {s['qa_status']}")
        print("-" * 70)
        print(f"Optimized File Written:    {s['output_nc']}")
        print("=" * 70 + "\n")


def main():
    import argparse
    p = argparse.ArgumentParser(description="Physics-Informed G-Code Post-Processor Optimizer")
    p.add_argument("program", help="Path to input .nc program")
    p.add_argument("--output-nc", default=None, help="Path for optimized output .nc")
    p.add_argument("--material", default="STEEL_4140", choices=["AL6061", "STEEL_4140", "TI6AL4V"])
    p.add_argument("--target-load", type=float, default=8.0, help="Target spindle load % (default: 8.0)")
    p.add_argument("--initial-wear", type=float, default=0.0, help="Initial tool flank wear in mm (default: 0.0)")
    p.add_argument("--air-boost", type=float, default=1.35, help="Air cut feed boost factor (default: 1.35)")
    args = p.parse_args()

    opt = GCodeOptimizer(
        args.program, material=args.material, target_load_pct=args.target_load,
        initial_wear_mm=args.initial_wear, output_nc=args.output_nc,
        air_boost_factor=args.air_boost
    )
    opt.optimize()


if __name__ == "__main__":
    main()
