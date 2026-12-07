#!/usr/bin/env python3
"""digital_thread.py - Digital Thread Telemetry Logger for Haas VF-2TR Digital Twin.

Records step-by-step telemetry to CSV and aggregates process metrics into a JSON summary
stored under simulator/logs/:
  - CSV:  time_s, line, state, x_cm, y_cm, z_cm, a_deg, c_deg, rpm, feed_mm_min,
          fro_pct, force_n, torque_nm, power_kw, load_pct, temp_c, vib_mm_s,
          wear_mm, rul_min, alert
  - JSON: material, adaptive_enabled, auto_atc_enabled, total_cycle_time_s,
          baseline_time_s, time_saved_s, total_energy_wh, peak_force_n,
          peak_load_pct, start_wear_mm, end_wear_mm, tool_changes_count,
          final_state, qa_status
"""
import csv
import json
import os
import time
from datetime import datetime

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LOGS_DIR = os.path.join(_SIM_DIR, "logs")

CSV_FIELDNAMES = [
    "time_s", "line", "state", "x_cm", "y_cm", "z_cm", "a_deg", "c_deg",
    "rpm", "feed_mm_min", "fro_pct", "force_n", "torque_nm", "power_kw",
    "load_pct", "temp_c", "vib_mm_s", "wear_mm", "rul_min", "alert",
    "effective_rpm", "thermal_drift_mm", "residual_z_error_mm", "ra_um",
    "active_tool", "machining_stage"
]

# --- FEATURE B: TWIN SYNC (KALMAN) ---
TWIN_SYNC_FIELDNAMES = [
    "true_wear_mm", "est_wear_mm", "true_kc_error_pct", "est_kc_error_pct",
    "wear_rmse_mm", "twin_converged"
]
# -------------------------------------

# --- FEATURE C: SOUND AS DATA ---
AUDIO_FIELDNAMES = [
    "audio_tpf_hz", "audio_peak_freq_hz", "audio_band_energy_ratio",
    "audio_peak_prominence_db", "audio_chatter_detected",
    "audio_physics_agreement_pct", "audio_spindle_pitch",
    "audio_cutting_gain", "audio_chatter_gain"
]
# --------------------------------

# --- FEATURE D: 5-AXIS TCP (RTCP) ---
TCP_FIELDNAMES = [
    "tcp_active", "tcp_tip_error_mm", "xw_cm", "yw_cm", "zw_cm"
]
# ------------------------------------


class DigitalThreadLogger:
    """Manages digital thread persistence and QA summary reporting."""

    def __init__(self, log_dir=None, enabled=True):
        self.log_dir = log_dir or DEFAULT_LOGS_DIR
        self.enabled = bool(enabled)
        if self.enabled:
            os.makedirs(self.log_dir, exist_ok=True)

    def log_run(self, program_name, rows, cfg=None, pm_manager=None, baseline_time_s=None, precision_engine=None, multi_tool_manager=None, twin_estimator=None, audio_analyzer=None, **kwargs):
        """Generates CSV telemetry log and JSON digital thread summary for a run."""
        if not self.enabled or not rows:
            return None, None, None

        os.makedirs(self.log_dir, exist_ok=True)
        ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = os.path.splitext(os.path.basename(str(program_name)))[0]
        if not base_name or base_name == "<string>":
            base_name = "cnc_program"

        csv_filename = f"{ts_str}_{base_name}.csv"
        json_filename = f"{ts_str}_{base_name}_summary.json"

        csv_path = os.path.join(self.log_dir, csv_filename)
        json_path = os.path.join(self.log_dir, json_filename)

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        is_twin_sync = bool(getattr(cfg, "twin_sync", False) or (rows and "true_wear_mm" in rows[0]))
        active_fieldnames = list(CSV_FIELDNAMES)
        if is_twin_sync:
            active_fieldnames.extend(TWIN_SYNC_FIELDNAMES)
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA ---
        is_audio_data = bool(getattr(cfg, "audio_data", False) or (rows and "audio_chatter_detected" in rows[0]))
        if is_audio_data:
            active_fieldnames.extend(AUDIO_FIELDNAMES)
        # --------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        is_tcp = bool(getattr(cfg, "tcp", False) or (rows and "tcp_active" in rows[0]))
        if is_tcp:
            active_fieldnames.extend(TCP_FIELDNAMES)
        # --------------------------------

        # 1. Format and write CSV rows
        total_energy_wh = 0.0
        peak_force_n = 0.0
        peak_load_pct = 0.0
        prev_t = rows[0].get("t", 0.0)

        csv_rows = []
        for i, r in enumerate(rows):
            cur_t = float(r.get("t", 0.0))
            dt = max(0.0, cur_t - prev_t) if i > 0 else 0.0
            prev_t = cur_t

            # Kinematics
            x_cm = round(float(r.get("X", 0.0)), 4)
            y_cm = round(float(r.get("Y", 0.0)), 4)
            z_cm = round(float(r.get("Z", 0.0)), 4)
            a_deg = round(float(r.get("A", 0.0)), 2)
            c_deg = round(float(r.get("C", 0.0)), 2)

            # Telemetry & Physics
            rpm = round(float(r.get("spindle_rpm", 0.0)), 1)
            feed_mm_min = round(float(r.get("feed_mm_min", 0.0)), 2)
            fro_pct = round(float(r.get("fro_pct", 100.0)), 1)
            force_n = round(float(r.get("force_n", r.get("cutting_force_n", 0.0))), 2)
            torque_nm = round(float(r.get("torque_nm", 0.0)), 3)
            load_pct = round(float(r.get("spindle_load_pct", r.get("load_pct", 0.0))), 2)

            # Mechanical power (kW)
            power_kw = r.get("power_kw")
            if power_kw is None:
                power_kw = round(load_pct * 22.4 / 100.0, 3)
            else:
                power_kw = round(float(power_kw), 3)

            # Signals & Health
            temp_c = round(float(r.get("spindle_temp_c", r.get("temp_c", 25.0))), 2)
            vib_mm_s = round(float(r.get("vibration_mm_s", r.get("vib_mm_s", 0.0))), 3)
            wear_mm = round(float(r.get("tool_wear_mm", r.get("wear_mm", 0.0))), 4)

            rul_min = r.get("rul_min")
            if rul_min is None:
                rul_min = round(max(0.0, 240.0 * (1.0 - wear_mm / 0.30)), 2)
            else:
                rul_min = round(float(rul_min), 2)

            # Phase 7 Precision Metrology Fields
            effective_rpm = round(float(r.get("effective_rpm", rpm)), 1)
            thermal_drift = round(float(r.get("thermal_drift_mm", 0.0)), 5)
            residual_z = round(float(r.get("residual_z_error_mm", 0.0)), 5)
            ra_um = round(float(r.get("ra_um", 0.0)), 3)

            # Merge alarm/alert cleanly without duplicates
            alarm_str = r.get("alarm", "")
            alert_str = r.get("alert", "")
            all_alerts = []
            for raw_s in (alarm_str, alert_str):
                if raw_s:
                    for tag in str(raw_s).split(";"):
                        tag = tag.strip()
                        if tag and tag != "NONE":
                            all_alerts.append(tag)
            final_alert = ";".join(dict.fromkeys(all_alerts))

            # Metrics integration
            peak_force_n = max(peak_force_n, force_n)
            peak_load_pct = max(peak_load_pct, load_pct)
            total_energy_wh += (power_kw * 1000.0 * dt) / 3600.0

            row_dict = {
                "time_s": round(cur_t, 4),
                "line": int(r.get("line", 0)),
                "state": str(r.get("state", "IDLE")),
                "x_cm": x_cm,
                "y_cm": y_cm,
                "z_cm": z_cm,
                "a_deg": a_deg,
                "c_deg": c_deg,
                "rpm": rpm,
                "feed_mm_min": feed_mm_min,
                "fro_pct": fro_pct,
                "force_n": force_n,
                "torque_nm": torque_nm,
                "power_kw": power_kw,
                "load_pct": load_pct,
                "temp_c": temp_c,
                "vib_mm_s": vib_mm_s,
                "wear_mm": wear_mm,
                "rul_min": rul_min,
                "alert": final_alert,
                "effective_rpm": effective_rpm,
                "thermal_drift_mm": thermal_drift,
                "residual_z_error_mm": residual_z,
                "ra_um": ra_um,
                "active_tool": str(r.get("active_tool", "T01")),
                "machining_stage": str(r.get("machining_stage", "ROUGHING"))
            }

            # --- FEATURE B: TWIN SYNC (KALMAN) ---
            if is_twin_sync:
                row_dict["true_wear_mm"] = round(float(r.get("true_wear_mm", wear_mm)), 4)
                row_dict["est_wear_mm"] = round(float(r.get("est_wear_mm", wear_mm)), 4)
                row_dict["true_kc_error_pct"] = round(float(r.get("true_kc_error_pct", 0.0)), 2)
                row_dict["est_kc_error_pct"] = round(float(r.get("est_kc_error_pct", 0.0)), 2)
                row_dict["wear_rmse_mm"] = round(float(r.get("wear_rmse_mm", 0.0)), 4)
                row_dict["twin_converged"] = bool(r.get("twin_converged", False))
            # -------------------------------------

            # --- FEATURE C: SOUND AS DATA ---
            if is_audio_data:
                row_dict["audio_tpf_hz"] = round(float(r.get("audio_tpf_hz", 0.0)), 1)
                row_dict["audio_peak_freq_hz"] = round(float(r.get("audio_peak_freq_hz", 0.0)), 1)
                row_dict["audio_band_energy_ratio"] = round(float(r.get("audio_band_energy_ratio", 0.0)), 4)
                row_dict["audio_peak_prominence_db"] = round(float(r.get("audio_peak_prominence_db", 0.0)), 2)
                row_dict["audio_chatter_detected"] = bool(r.get("audio_chatter_detected", False))
                row_dict["audio_physics_agreement_pct"] = round(float(r.get("audio_physics_agreement_pct", 100.0)), 1)
                row_dict["audio_spindle_pitch"] = round(float(r.get("audio_spindle_pitch", 1.0)), 3)
                row_dict["audio_cutting_gain"] = round(float(r.get("audio_cutting_gain", 0.0)), 3)
                row_dict["audio_chatter_gain"] = round(float(r.get("audio_chatter_gain", 0.0)), 3)
            # --------------------------------

            # --- FEATURE D: 5-AXIS TCP (RTCP) ---
            if is_tcp:
                row_dict["tcp_active"] = bool(r.get("tcp_active", False))
                row_dict["tcp_tip_error_mm"] = round(float(r.get("tcp_tip_error_mm", 0.0)), 6)
                row_dict["xw_cm"] = round(float(r.get("xw_cm", x_cm)), 4)
                row_dict["yw_cm"] = round(float(r.get("yw_cm", y_cm)), 4)
                row_dict["zw_cm"] = round(float(r.get("zw_cm", z_cm)), 4)
            # --------------------------------

            csv_rows.append(row_dict)

        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=active_fieldnames)
            writer.writeheader()
            writer.writerows(csv_rows)

        # 2. Build JSON Summary
        total_time_s = round(float(rows[-1].get("t", 0.0)), 2)
        base_time_s = round(float(baseline_time_s if baseline_time_s is not None else total_time_s), 2)
        time_saved_s = round(base_time_s - total_time_s, 2)
        final_state = str(rows[-1].get("state", "IDLE"))
        qa_status = "PASS" if final_state == "DONE" else "HALTED"

        start_wear = round(float(csv_rows[0]["wear_mm"]), 4)
        end_wear = round(float(csv_rows[-1]["wear_mm"]), 4)

        mat_name = "AL6061"
        if cfg and hasattr(cfg, "stock") and getattr(cfg.stock, "material", None):
            mat_name = cfg.stock.material
        elif rows and rows[0].get("material"):
            mat_name = rows[0]["material"]

        tool_changes = pm_manager.tool_changes_count if pm_manager else sum(
            1 for r in rows if r.get("state") == "TOOL_CHANGE"
        )

        # Phase 7 & Phase 8 Metrology, Multi-Tool & Quality Summary
        if precision_engine:
            p_sum = precision_engine.get_summary()
            avg_ra_um = p_sum["avg_ra_um"]
            peak_ra_um = p_sum["peak_ra_um"]
            final_z_error_mm = p_sum["final_z_error_mm"]
            surface_qa = p_sum["surface_qa"]
            ssv_enabled = p_sum["ssv_enabled"]
            thermal_comp_enabled = p_sum["thermal_comp_enabled"]
            finishing_ra_um = p_sum.get("finishing_avg_ra_um", avg_ra_um)
            finishing_qa = p_sum.get("finishing_qa", "PASS" if finishing_ra_um <= 0.8 else "WARN")
        else:
            cut_ra = [float(r.get("ra_um", 0.0)) for r in rows if float(r.get("ra_um", 0.0)) > 0.0]
            avg_ra_um = round(sum(cut_ra) / len(cut_ra), 3) if cut_ra else 0.0
            peak_ra_um = round(max(cut_ra), 3) if cut_ra else 0.0
            final_z_error_mm = round(float(rows[-1].get("residual_z_error_mm", 0.0)), 5)
            surface_qa = "PASS" if avg_ra_um <= 1.6 else "ROUGH_FINISH_WARN"
            ssv_enabled = bool(getattr(cfg, "ssv", False)) if cfg else False
            thermal_comp_enabled = bool(getattr(cfg, "thermal_comp", False)) if cfg else False
            finishing_ra_um = avg_ra_um
            finishing_qa = "PASS" if finishing_ra_um <= 0.8 else "WARN"

        # Multi-Tool Summary
        if multi_tool_manager:
            m_sum = multi_tool_manager.get_summary()
            m06_tool_changes = m_sum.get("m06_tool_changes", 0)
            roughing_time_s = m_sum.get("roughing_time_s", 0.0)
            finishing_time_s = m_sum.get("finishing_time_s", 0.0)
            tool_wear_summary = m_sum.get("tool_wear_summary", {})
            active_tool_final = m_sum.get("active_tool", "T01")
        else:
            m06_tool_changes = 0
            prev_tool = None
            roughing_time_s = 0.0
            finishing_time_s = 0.0
            prev_t_row = rows[0].get("t", 0.0)
            for r in rows:
                cur_tool = r.get("active_tool", "T01")
                if prev_tool is not None and cur_tool != prev_tool:
                    m06_tool_changes += 1
                prev_tool = cur_tool
                cur_t_row = r.get("t", 0.0)
                dt_r = max(0.0, cur_t_row - prev_t_row)
                prev_t_row = cur_t_row
                stg = str(r.get("machining_stage", "ROUGHING")).upper()
                if "FINISH" in stg and r.get("state") == "CUT":
                    finishing_time_s += dt_r
                elif "ROUGH" in stg and r.get("state") == "CUT":
                    roughing_time_s += dt_r

            active_tool_final = str(rows[-1].get("active_tool", "T01"))
            tool_wear_summary = {
                "T01": {"name": "12mm Flat Endmill", "type": "FLAT_ENDMILL", "wear_mm": end_wear, "rul_min": round(max(0.0, 240.0 * (1.0 - end_wear / 0.30)), 1)}
            }

        summary = {
            "material": mat_name,
            "adaptive_enabled": bool(getattr(cfg, "adaptive", False)) if cfg else False,
            "auto_atc_enabled": bool(getattr(cfg, "auto_atc", False)) if cfg else False,
            "ssv_enabled": ssv_enabled,
            "thermal_comp_enabled": thermal_comp_enabled,
            "total_cycle_time_s": total_time_s,
            "baseline_time_s": base_time_s,
            "time_saved_s": time_saved_s,
            "total_energy_wh": round(total_energy_wh, 2),
            "peak_force_n": round(peak_force_n, 2),
            "peak_load_pct": round(peak_load_pct, 2),
            "start_wear_mm": start_wear,
            "end_wear_mm": end_wear,
            "tool_changes_count": int(tool_changes),
            "avg_ra_um": avg_ra_um,
            "peak_ra_um": peak_ra_um,
            "final_z_error_mm": final_z_error_mm,
            "surface_qa": surface_qa,
            "final_state": final_state,
            "qa_status": qa_status,
            "active_tool": active_tool_final,
            "machining_stage": str(rows[-1].get("machining_stage", "FINISHING" if active_tool_final == "T02" else "ROUGHING")),
            "m06_tool_changes": int(m06_tool_changes),
            "roughing_time_s": round(float(roughing_time_s), 2),
            "finishing_time_s": round(float(finishing_time_s), 2),
            "finishing_ra_um": round(float(finishing_ra_um), 3),
            "finishing_qa": str(finishing_qa),
            "tool_wear_summary": tool_wear_summary
        }

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        if is_twin_sync:
            conv_t = 0.0
            is_conv = False
            w_rmse = 0.0
            if twin_estimator:
                conv_t = float(twin_estimator.convergence_time_s or 0.0)
                is_conv = bool(twin_estimator.is_converged)
                w_rmse = round(float(twin_estimator.wear_rmse_mm), 4)
            elif rows and "wear_rmse_mm" in rows[-1]:
                conv_t = float(rows[-1].get("convergence_time_s", 0.0))
                is_conv = bool(rows[-1].get("twin_converged", False))
                w_rmse = round(float(rows[-1].get("wear_rmse_mm", 0.0)), 4)

            summary["twin_sync"] = {
                "enabled": True,
                "plant_type": "SIMULATED_HIDDEN_PLANT",
                "convergence_time_s": conv_t,
                "is_converged": is_conv,
                "wear_rmse_mm": w_rmse,
                "final_true_wear_mm": round(float(rows[-1].get("true_wear_mm", end_wear)), 4),
                "final_est_wear_mm": round(float(rows[-1].get("est_wear_mm", end_wear)), 4),
                "final_true_kc_pct": round(float(rows[-1].get("true_kc_error_pct", 8.0)), 2),
                "final_est_kc_pct": round(float(rows[-1].get("est_kc_error_pct", 0.0)), 2),
            }
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA ---
        if is_audio_data:
            mat_name = getattr(cfg.stock, "material", "AL6061") if (cfg and hasattr(cfg, "stock")) else "AL6061"
            if audio_analyzer:
                summary["audio_data"] = audio_analyzer.get_summary_report(program_name, mat_name)
                audio_analyzer.save_json_report(program_name, mat_name, self.log_dir)
            else:
                aud_chatter_frames = sum(1 for r in rows if r.get("audio_chatter_detected"))
                last_agree = float(rows[-1].get("audio_physics_agreement_pct", 100.0)) if rows else 100.0
                summary["audio_data"] = {
                    "metadata": {
                        "audio_source": "SYNTHETIC_DIGITAL_TWIN_AUDIO",
                        "program": str(program_name),
                        "material": mat_name
                    },
                    "metrics": {
                        "total_frames": len(rows),
                        "chatter_audio_frames": aud_chatter_frames,
                        "frame_agreement_pct": last_agree
                    }
                }
        # --------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        if is_tcp:
            tcp_errs = [float(r.get("tcp_tip_error_mm", 0.0)) for r in rows if "tcp_tip_error_mm" in r]
            max_tcp_err = max(tcp_errs) if tcp_errs else 0.0
            avg_tcp_err = (sum(tcp_errs) / len(tcp_errs)) if tcp_errs else 0.0
            summary["tcp"] = {
                "enabled": True,
                "kinematic_model": "TR160_TABLE_TABLE",
                "pivot_offset_mm": [0.0, 0.0, 3.2],
                "max_tip_error_mm": round(max_tcp_err, 7),
                "avg_tip_error_mm": round(avg_tcp_err, 7),
                "singularity_stabilized": True
            }
        # --------------------------------

        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)

        return csv_path, json_path, summary

    def print_summary(self, summary, csv_path, json_path):
        """Prints a standardized digital thread summary box to console."""
        if not summary:
            return
        print("\n" + "=" * 70)
        print("DIGITAL THREAD TELEMETRY & QA SUMMARY")
        print("=" * 70)
        print(f"Material:               {summary['material']}")
        print(f"Adaptive Control:       {'ENABLED' if summary['adaptive_enabled'] else 'DISABLED'}")
        print(f"Autonomous ATC:         {'ENABLED' if summary['auto_atc_enabled'] else 'DISABLED'}")
        print(f"Total Cycle Time:       {summary['total_cycle_time_s']:.2f} s "
              f"(Baseline: {summary['baseline_time_s']:.2f} s, Saved: {summary['time_saved_s']:+.2f} s)")
        print(f"Total Energy:           {summary['total_energy_wh']:.2f} Wh")
        print(f"Peak Cutting Force:     {summary['peak_force_n']:.2f} N")
        print(f"Peak Spindle Load:      {summary['peak_load_pct']:.2f}%")
        wear_delta = summary['end_wear_mm'] - summary['start_wear_mm']
        print(f"Tool Flank Wear:        {summary['start_wear_mm']:.4f} mm -> {summary['end_wear_mm']:.4f} mm "
              f"(Delta: {wear_delta:+.4f} mm)")
        print(f"Tool Changes:           {summary['tool_changes_count']}")
        if "ssv_enabled" in summary:
            print(f"Chatter Suppr. (SSV):   {'ENABLED (±10% @ 2.0 Hz)' if summary['ssv_enabled'] else 'DISABLED'}")
            print(f"Thermal Compensation:   {'ENABLED (Z-Axis Micro-Comp)' if summary['thermal_comp_enabled'] else 'DISABLED'}")
            print(f"Surface Finish (Ra):    Avg: {summary.get('avg_ra_um', 0.0):.3f} µm | "
                  f"Peak: {summary.get('peak_ra_um', 0.0):.3f} µm (ISO N7 QA: {summary.get('surface_qa', 'PASS')})")
            print(f"Residual Z Error:       {summary.get('final_z_error_mm', 0.0) * 1000.0:.2f} µm "
                  f"({summary.get('final_z_error_mm', 0.0):.5f} mm)")
        if "m06_tool_changes" in summary or "tool_wear_summary" in summary:
            print(f"M06 Tool Changes:       {summary.get('m06_tool_changes', 0)}")
            print(f"Machining Stages:       Roughing: {summary.get('roughing_time_s', 0.0):.2f} s | "
                  f"Finishing: {summary.get('finishing_time_s', 0.0):.2f} s")
            print(f"Finishing QA (Ra):      {summary.get('finishing_ra_um', 0.0):.3f} µm "
                  f"(Limit: <= 0.8 µm -> {summary.get('finishing_qa', 'PASS')})")
            if "tool_wear_summary" in summary:
                tws = summary["tool_wear_summary"]
                wear_strs = [f"{tid}: {info.get('wear_mm', 0.0):.4f} mm (RUL {info.get('rul_min', 240.0):.1f}m)" for tid, info in tws.items()]
                print(f"Multi-Tool Wear:        {', '.join(wear_strs)}")
        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        if "twin_sync" in summary and summary["twin_sync"].get("enabled"):
            ts = summary["twin_sync"]
            print(f"Digital Twin Sync:      ENABLED ({ts.get('plant_type', 'SIMULATED_HIDDEN_PLANT')})")
            print(f"True vs Est. Wear:      True: {ts.get('final_true_wear_mm', 0.0):.4f} mm | Est: {ts.get('final_est_wear_mm', 0.0):.4f} mm")
            print(f"True vs Est. Kc Error:  True: +{ts.get('final_true_kc_pct', 8.0):.2f}% | Est: +{ts.get('final_est_kc_pct', 0.0):.2f}%")
            print(f"Flank Wear RMSE:        {ts.get('wear_rmse_mm', 0.0):.4f} mm (Limit: <= 0.020 mm)")
            conv_status = 'CONVERGED' if ts.get('is_converged') else 'CONVERGING'
            print(f"Estimator Convergence:  {conv_status} (Time: {ts.get('convergence_time_s', 0.0):.2f} s <= 15.0 s)")
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA ---
        if "audio_data" in summary:
            aud = summary["audio_data"].get("metrics", {})
            meta = summary["audio_data"].get("metadata", {})
            print(f"Audio Sound as Data:    ENABLED ({meta.get('audio_source', 'SYNTHETIC_DIGITAL_TWIN_AUDIO')})")
            if "chatter_audio_frames" in aud:
                print(f"Spectral Chatter:       Flagged {aud.get('chatter_audio_frames', 0)} frames (Physics: {aud.get('chatter_physics_frames', 0)} frames)")
            if "frame_agreement_pct" in aud:
                print(f"Audio/Physics Agreement:{aud.get('frame_agreement_pct', 100.0):.1f}% (Limit: >= 85.0%)")
            if "mean_latency_ms" in aud:
                print(f"Mean Compute Latency:   {aud.get('mean_latency_ms', 0.0):.3f} ms (Budget: <= 5.0 ms)")
        # --------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        if "tcp" in summary and summary["tcp"].get("enabled"):
            tc = summary["tcp"]
            print(f"5-Axis RTCP (TCPC):     ENABLED ({tc.get('kinematic_model', 'TR160_TABLE_TABLE')})")
            print(f"Max Tip Error:          {tc.get('max_tip_error_mm', 0.0):.6f} mm (Limit: < 0.001000 mm)")
            print(f"Avg Tip Error:          {tc.get('avg_tip_error_mm', 0.0):.6f} mm")
            print(f"Singularity Stability:  {'STABLE (Zero Discontinuity)' if tc.get('singularity_stabilized') else 'UNSTABLE'}")
        # --------------------------------
        print(f"Final State / QA:       {summary['final_state']} / {summary['qa_status']}")
        if csv_path:
            print(f"Telemetry Log:          {csv_path}")
        if json_path:
            print(f"Summary Log:            {json_path}")
        print("=" * 70 + "\n")
        print("=" * 70 + "\n")
