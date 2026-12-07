#!/usr/bin/env python3
"""batch_scheduler.py - Multi-Part Batch Production Scheduler for Haas VF-2TR Digital Twin.

Simulates and streams multi-part production batches (N >= 1) carrying forward cumulative
flank wear and RUL across consecutive workpieces:
  - Proactive Tool Management: Estimates wear delta for upcoming parts; if Part k would
    breach the 0.30 mm / 15-min critical threshold mid-cut, schedules and executes a planned
    between-part ATC swap (Run_Demo_Scenario(3) when streaming live, resetting wear = 0.0 mm
    and RUL = 240 min) before Part k begins.
  - Digital Thread Batch Logging: Persists structured JSON batch reports under simulator/logs/:
    simulator/logs/<timestamp>_batch_<N>_report.json tracking per-part KPIs and batch statistics.
  - Live & Headless Modes: Runs standalone in headless simulation mode or streams to Unreal Engine
    with synchronous Remote Control between-part resets.
"""
import os
import sys
import json
import time
from datetime import datetime
from dataclasses import dataclass

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

DEFAULT_LOGS_DIR = os.path.join(_SIM_DIR, "logs")

try:
    from machine_sim import Simulator, Config
except ImportError:
    from simulator.machine_sim import Simulator, Config

try:
    from predictive_maintenance import PredictiveMaintenanceManager, ToolHealthConfig
except ImportError:
    from simulator.predictive_maintenance import PredictiveMaintenanceManager, ToolHealthConfig


class BatchScheduler:
    """Orchestrates multi-part batch manufacturing simulation and digital thread tracking."""

    def __init__(self, program, batch_size=1, material="AL6061", adaptive=False,
                 target_load_pct=8.0, initial_wear=0.0, proactive_atc=False,
                 auto_atc=False, rate_hz=30.0, no_log=False, log_dir=None):
        self.program_path = program if (isinstance(program, str) and os.path.exists(program)) else None
        if self.program_path:
            with open(self.program_path, "r", encoding="utf-8") as fh:
                self.program_text = fh.read()
        else:
            self.program_text = str(program)

        self.batch_size = max(1, int(batch_size))
        self.material = material
        self.adaptive = bool(adaptive)
        self.target_load_pct = float(target_load_pct)
        self.initial_wear = float(initial_wear)
        self.proactive_atc = bool(proactive_atc)
        self.auto_atc = bool(auto_atc)
        self.rate_hz = float(rate_hz)
        self.no_log = bool(no_log)
        self.log_dir = log_dir or DEFAULT_LOGS_DIR

        os.makedirs(self.log_dir, exist_ok=True)

    def _estimate_part_wear(self):
        """Runs a fast headless dry-run to determine the expected flank wear delta per part."""
        cfg_dry = Config()
        cfg_dry.stock.material = self.material
        cfg_dry.adaptive = self.adaptive
        cfg_dry.target_load_pct = self.target_load_pct
        cfg_dry.initial_wear = 0.0
        cfg_dry.no_log = True
        sim_dry = Simulator(self.program_text, cfg_dry)
        sim_dry.run()
        return max(0.005, sim_dry.pm_manager.wear_mm)

    def run_batch(self, client=None, object_path=None, stream_player=None):
        """Executes the batch of N parts, managing tool health, wear carry-over, and reporting."""
        ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        prog_name = os.path.basename(self.program_path) if self.program_path else "cnc_program"
        report_filename = f"{ts_str}_batch_{self.batch_size}_report.json"
        report_path = os.path.join(self.log_dir, report_filename)

        current_wear = self.initial_wear
        pm_cfg = ToolHealthConfig()
        delta_w_est = self._estimate_part_wear()

        parts_results = []
        total_cycle_time = 0.0
        total_energy_wh = 0.0
        total_planned_atc = 0
        total_midcut_atc = 0
        unplanned_midcut_stops = 0

        print("\n" + "=" * 70)
        print(f"HAAS VF-2TR MULTI-PART BATCH SCHEDULER: {self.batch_size} PARTS")
        print("=" * 70)
        print(f"Program:               {prog_name}")
        print(f"Material:              {self.material}")
        print(f"Batch Size:            {self.batch_size} units")
        print(f"Initial Tool Wear:     {self.initial_wear:.4f} mm")
        print(f"Estimated Wear / Part: {delta_w_est:.4f} mm")
        print(f"Adaptive Control:      {'ENABLED' if self.adaptive else 'DISABLED'}")
        print(f"Proactive ATC:         {'ENABLED' if self.proactive_atc else 'DISABLED'}")
        print(f"Autonomous ATC:        {'ENABLED' if self.auto_atc else 'DISABLED'}")
        print("=" * 70 + "\n")

        for k in range(1, self.batch_size + 1):
            # 1. Proactive Between-Part ATC Check
            planned_this_part = False
            pred_wear = current_wear + delta_w_est
            rem_frac = max(0.0, (pm_cfg.wear_critical_mm - pred_wear) / pm_cfg.wear_critical_mm)
            pred_rul = pm_cfg.nominal_rul_min * rem_frac
            will_breach_critical = (pred_wear >= pm_cfg.wear_critical_mm) or (pred_rul <= pm_cfg.rul_critical_min)

            if self.proactive_atc and will_breach_critical:
                total_planned_atc += 1
                planned_this_part = True
                print(f">> [PROACTIVE ATC] Planned between-part tool change executed before Part #{k}:")
                print(f"   Wear: {current_wear:.4f} mm -> 0.0000 mm | RUL: {pred_rul:.1f} min -> 240.0 min")

                # If streaming to Unreal, trigger Scenario 3 (ATC Tool Change)
                if client and object_path:
                    try:
                        client.call_single(object_path, "Run_Demo_Scenario", {"Scenario_Index": 3})
                        print(f"   [Unreal Link] Triggered Run_Demo_Scenario(3) for Part #{k} ATC cycle.")
                        time.sleep(1.8)
                    except Exception as e:
                        print(f"   [Unreal Link WARNING] Could not trigger Run_Demo_Scenario(3): {e}")

                current_wear = 0.0

            part_start_wear = current_wear

            # 2. Run Simulation for Part k
            cfg = Config()
            cfg.stock.material = self.material
            cfg.adaptive = self.adaptive
            cfg.target_load_pct = self.target_load_pct
            cfg.initial_wear = part_start_wear
            cfg.auto_atc = self.auto_atc
            cfg.sample_rate_hz = self.rate_hz
            cfg.no_log = self.no_log

            part_prog_id = f"{os.path.splitext(prog_name)[0]}_part_{k}"
            sim = Simulator(self.program_text, cfg, program_name=part_prog_id)
            rows = sim.run()
            last_row = rows[-1]

            part_cycle_time = float(last_row["t"])
            part_end_wear = float(sim.pm_manager.wear_mm)
            part_midcut_atc = int(sim.pm_manager.tool_changes_count)
            part_state = str(last_row["state"])
            part_qa = "PASS" if part_state == "DONE" else "HALTED"

            # Compute part energy and peak metrics
            part_peak_load = max((r.get("spindle_load_pct", 0.0) for r in rows if r.get("ap_mm", 0) > 0), default=0.0)
            part_peak_force = max((r.get("cutting_force_n", r.get("force_n", 0.0)) for r in rows), default=0.0)

            part_energy_wh = 0.0
            prev_t = rows[0].get("t", 0.0)
            for idx_r, r in enumerate(rows):
                cur_t = float(r.get("t", 0.0))
                dt = max(0.0, cur_t - prev_t) if idx_r > 0 else 0.0
                prev_t = cur_t
                ld = float(r.get("spindle_load_pct", 0.0))
                p_kw = ld * 22.4 / 100.0
                part_energy_wh += (p_kw * 1000.0 * dt) / 3600.0

            # 3. Stream to Unreal if connected
            if client and object_path and stream_player:
                try:
                    stream_player(rows, object_path, client)
                except Exception as e:
                    print(f"   [Streaming Warning] Frame playback error on Part #{k}: {e}")

            # 4. Accumulate Results
            part_record = {
                "part_number": k,
                "start_wear_mm": round(part_start_wear, 4),
                "end_wear_mm": round(part_end_wear, 4),
                "cycle_time_s": round(part_cycle_time, 2),
                "peak_load_pct": round(part_peak_load, 2),
                "peak_force_n": round(part_peak_force, 2),
                "planned_tool_change": planned_this_part,
                "midcut_tool_changes": part_midcut_atc,
                "final_state": part_state,
                "qa_status": part_qa
            }
            parts_results.append(part_record)

            total_cycle_time += part_cycle_time
            total_energy_wh += part_energy_wh
            total_midcut_atc += part_midcut_atc
            current_wear = part_end_wear

            atc_desc = "PLANNED" if planned_this_part else (f"MID-CUT ({part_midcut_atc})" if part_midcut_atc > 0 else "None")
            print(f"Part #{k:02d}: Wear {part_start_wear:.4f} -> {part_end_wear:.4f} mm | "
                  f"Time: {part_cycle_time:.2f} s | Peak Load: {part_peak_load:.2f}% | "
                  f"ATC: {atc_desc:<11} | QA: {part_qa}")

            if part_state == "ALARM":
                unplanned_midcut_stops += 1
                alarm_msg = last_row.get("alarm", "UNKNOWN_ALARM")
                print(f"\n[BATCH HALTED] Part #{k} halted mid-cut with alarm: {alarm_msg}")
                if not self.auto_atc:
                    print("Halting remaining batch execution.")
                    break

        # 5. Build and Save Batch Report
        completed_count = len([p for p in parts_results if p["qa_status"] == "PASS"])
        overall_qa = "PASS" if unplanned_midcut_stops == 0 and completed_count == self.batch_size else "HALTED"

        report = {
            "batch_id": f"{ts_str}_batch_{self.batch_size}",
            "program_name": prog_name,
            "material": self.material,
            "adaptive_enabled": self.adaptive,
            "proactive_atc_enabled": self.proactive_atc,
            "auto_atc_enabled": self.auto_atc,
            "parts_requested": self.batch_size,
            "parts_completed": completed_count,
            "total_cycle_time_s": round(total_cycle_time, 2),
            "total_energy_wh": round(total_energy_wh, 2),
            "total_tool_changes": total_planned_atc + total_midcut_atc,
            "planned_tool_changes": total_planned_atc,
            "midcut_tool_changes": total_midcut_atc,
            "unplanned_midcut_stops": unplanned_midcut_stops,
            "overall_qa_status": overall_qa,
            "parts": parts_results
        }

        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

        self.print_batch_summary(report, report_path)
        return report_path, report

    def print_batch_summary(self, r, report_path=None):
        """Prints formatted batch production report to console."""
        print("\n" + "=" * 75)
        print("MULTI-PART BATCH PRODUCTION & DIGITAL THREAD REPORT")
        print("=" * 75)
        print(f"Batch ID:                  {r['batch_id']}")
        print(f"Program:                   {r['program_name']}")
        print(f"Material:                  {r['material']}")
        print(f"Adaptive Control:          {'ENABLED' if r['adaptive_enabled'] else 'DISABLED'}")
        print(f"Proactive Tool Management: {'ENABLED' if r['proactive_atc_enabled'] else 'DISABLED'}")
        print(f"Parts Requested / Done:    {r['parts_requested']} / {r['parts_completed']}")
        print(f"Total Batch Cycle Time:    {r['total_cycle_time_s']:.2f} s")
        print(f"Total Batch Energy:        {r['total_energy_wh']:.2f} Wh")
        print(f"Tool Changes:              {r['total_tool_changes']} (Planned: {r['planned_tool_changes']}, Mid-Cut: {r['midcut_tool_changes']})")
        print(f"Unplanned Mid-Cut Stops:   {r['unplanned_midcut_stops']}")
        print(f"Overall Batch QA:          {r['overall_qa_status']}")
        print("-" * 75)
        print(f"{'Part':<6} {'Start Wear':<12} {'End Wear':<12} {'Time (s)':<10} {'Peak Load':<11} {'ATC Event':<12} {'QA'}")
        print("-" * 75)
        for p in r["parts"]:
            atc_str = "PLANNED" if p["planned_tool_change"] else (f"MID-CUT ({p['midcut_tool_changes']})" if p["midcut_tool_changes"] > 0 else "None")
            print(f"#{p['part_number']:<5} {p['start_wear_mm']:.4f} mm   {p['end_wear_mm']:.4f} mm   "
                  f"{p['cycle_time_s']:<10.2f} {p['peak_load_pct']:<10.2f}% {atc_str:<12} {p['qa_status']}")
        print("-" * 75)
        if report_path:
            print(f"Batch Report Saved:        {report_path}")
        print("=" * 75 + "\n")


def main():
    import argparse
    p = argparse.ArgumentParser(description="Multi-Part Batch Production Scheduler")
    p.add_argument("program", help="Path to G-code program (.nc)")
    p.add_argument("--batch", type=int, default=1, help="Number of consecutive parts in batch (default: 1)")
    p.add_argument("--material", default="AL6061", choices=["AL6061", "STEEL_4140", "TI6AL4V"])
    p.add_argument("--adaptive", action="store_true", help="Enable closed-loop adaptive feed control")
    p.add_argument("--target-load", type=float, default=8.0, help="Target spindle load percentage")
    p.add_argument("--initial-wear", type=float, default=0.0, help="Initial tool flank wear in mm")
    p.add_argument("--proactive-atc", action="store_true", help="Enable proactive between-part tool changes")
    p.add_argument("--auto-atc", action="store_true", help="Enable autonomous tool change on critical wear")
    p.add_argument("--no-log", action="store_true", help="Disable per-part digital thread CSV logging")
    args = p.parse_args()

    scheduler = BatchScheduler(
        args.program, batch_size=args.batch, material=args.material,
        adaptive=args.adaptive, target_load_pct=args.target_load,
        initial_wear=args.initial_wear, proactive_atc=args.proactive_atc,
        auto_atc=args.auto_atc, no_log=args.no_log
    )
    scheduler.run_batch()


if __name__ == "__main__":
    main()
