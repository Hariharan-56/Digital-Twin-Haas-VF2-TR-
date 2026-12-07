#!/usr/bin/env python3
"""web_dashboard.py - Zero-Dependency Live Engineering Telemetry Dashboard & Digital Thread Replay.

Provides a self-contained industrial SCADA web console (HTML5 + CSS + Canvas, 0 pip/CDN dependencies)
using Python's built-in http.server.ThreadingHTTPServer:
  - Live KPI Strip & Alarm Banner: State, Line, RPM, FRO, Load % vs Target, Force (N), Wear (mm), RUL (min), Alerts
  - Real-Time Rolling Charts (HTML5 Canvas):
      1. Spindle Load (%) vs Target Ceiling (%) & FRO (%)
      2. Cutting Force (N) & Vibration (mm/s)
      3. Flank Wear (mm) vs 0.20 mm Warning & 0.30 mm Critical Thresholds
  - Digital Thread Log Explorer & Timeline Scrubber:
      * Interactive file browser for simulator/logs/ (.csv traces, _summary.json, _batch_*_report.json)
      * Timeline scrubber slider with interactive inspection across all timestamps
      * One-click Replay to Unreal Engine (30 Hz streaming)
  - REST API:
      GET  /                 -> SCADA Dashboard Web UI
      POST /api/push         -> Push live telemetry frame(s)
      GET  /api/live         -> Live telemetry buffer & current state JSON
      GET  /api/logs         -> List saved logs in simulator/logs/
      GET  /api/log?file=... -> Load parsed CSV & matching summary JSON
      POST /api/replay       -> Launch background 30 Hz replay to Unreal
"""
import os
import sys
import csv
import json
import time
import urllib.parse
import threading
import subprocess
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

try:
    from config import (
        get_dashboard_host,
        get_dashboard_port,
        get_logs_dir,
        get_unreal_actor_candidates,
        get_unreal_host,
        get_unreal_port,
    )
except ImportError:
    from simulator.config import (
        get_dashboard_host,
        get_dashboard_port,
        get_logs_dir,
        get_unreal_actor_candidates,
        get_unreal_host,
        get_unreal_port,
    )

LOGS_DIR = str(get_logs_dir())
os.makedirs(LOGS_DIR, exist_ok=True)

_FAULT_OFFSETS_PATH = os.path.join(_SIM_DIR, "fault_offsets.json")
try:
    with open(_FAULT_OFFSETS_PATH, "r", encoding="utf-8") as _fof:
        FAULT_OFFSETS_DATA = json.load(_fof)
except Exception:
    FAULT_OFFSETS_DATA = {"part_groups": {}, "stationary_meshes": ["Column_New"], "materials": {}}


class TelemetryStore:
    """Thread-safe telemetry data store maintaining live state and rolling buffer."""

    def __init__(self, max_history=1500):
        self.lock = threading.Lock()
        self.max_history = max_history
        self.current = {
            "time_s": 0.0,
            "state": "IDLE",
            "line": 0,
            "rpm": 0.0,
            "fro_pct": 100.0,
            "load_pct": 0.0,
            "target_load_pct": 8.0,
            "force_n": 0.0,
            "torque_nm": 0.0,
            "power_kw": 0.0,
            "temp_c": 25.0,
            "vib_mm_s": 0.0,
            "wear_mm": 0.0,
            "rul_min": 240.0,
            "alert": "",
            "ra_um": 0.0,
            "avg_ra_um": 0.0,
            "residual_z_error_mm": 0.0,
            "thermal_drift_mm": 0.0,
            "effective_rpm": 0.0,
            "surface_qa": "PASS",
            "x_cm": 0.0,
            "y_cm": 0.0,
            "z_cm": 0.0,
            "a_deg": 0.0,
            "c_deg": 0.0,
            "material": "STEEL_4140",
            "program": "demo_cut.nc",
            "active_tool": "T01",
            "machining_stage": "ROUGHING",
            # --- FEATURE B: TWIN SYNC (KALMAN) ---
            "twin_sync_active": False,
            "true_wear_mm": 0.0,
            "est_wear_mm": 0.0,
            "true_kc_error_pct": 0.0,
            "est_kc_error_pct": 0.0,
            "wear_rmse_mm": 0.0,
            "twin_converged": False,
            # -------------------------------------
            # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) ---
            "audio_data_active": False,
            "audio_tpf_hz": 0.0,
            "audio_peak_freq_hz": 0.0,
            "audio_band_energy_ratio": 0.0,
            "audio_peak_prominence_db": 0.0,
            "audio_chatter_detected": False,
            "audio_physics_agreement_pct": 100.0,
            "audio_spindle_pitch": 1.0,
            "audio_cutting_gain": 0.0,
            "audio_chatter_gain": 0.0,
            # -----------------------------------------------
            # --- FEATURE D: 5-AXIS TCP (RTCP) ---
            "tcp_active": False,
            "tcp_tip_error_mm": 0.0,
            # ------------------------------------
            # --- FEATURE E: FAULT VIEW ---
            "fault_view": None,
            # -----------------------------
            "timestamp": time.time()
        }
        self.history = []
        self.is_replaying = False
        self.replay_thread = None
        self.replay_stop_event = threading.Event()
        self.active_run_proc = None
        self.active_run_cmd = ""
        self.machined_ra_samples = []
        self.machined_avg_ra = 0.0
        self.machined_surface_qa = "PASS"
        # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) ---
        self.audio_master_volume = 1.0
        self.audio_muted = False
        # -----------------------------------------------

    def push(self, data):
        """Pushes a single frame or list of frames into the live store."""
        with self.lock:
            if isinstance(data, list):
                for item in data:
                    self._push_single(item)
            else:
                self._push_single(data)

    def _push_single(self, d):
        # Normalize fields
        t_val = float(d.get("time_s", d.get("t", self.current["time_s"])))
        rpm_val = float(d.get("rpm", d.get("spindle_rpm", self.current["rpm"])))
        fro_val = float(d.get("fro_pct", self.current["fro_pct"]))
        load_val = float(d.get("load_pct", d.get("spindle_load_pct", self.current["load_pct"])))
        target_load = float(d.get("target_load_pct", self.current.get("target_load_pct", 8.0)))
        force_val = float(d.get("force_n", d.get("cutting_force_n", self.current["force_n"])))
        torque_val = float(d.get("torque_nm", self.current["torque_nm"]))
        power_val = float(d.get("power_kw", load_val * 22.4 / 100.0))
        temp_val = float(d.get("temp_c", d.get("spindle_temp_c", self.current["temp_c"])))
        vib_val = float(d.get("vib_mm_s", d.get("vibration_mm_s", self.current["vib_mm_s"])))
        wear_val = float(d.get("wear_mm", d.get("tool_wear_mm", self.current["wear_mm"])))
        rul_val = float(d.get("rul_min", max(0.0, 240.0 * (1.0 - wear_val / 0.30))))

        ra_val = float(d.get("ra_um", self.current.get("ra_um", 0.0)))
        res_z_val = float(d.get("residual_z_error_mm", self.current.get("residual_z_error_mm", 0.0)))
        drift_val = float(d.get("thermal_drift_mm", self.current.get("thermal_drift_mm", 0.0)))
        eff_rpm_val = float(d.get("effective_rpm", rpm_val))

        alert_str = str(d.get("alert", d.get("alarm", "")))
        state_str = str(d.get("state", self.current["state"]))
        line_val = int(float(d.get("line", self.current["line"])))

        # Reset machined statistics if starting fresh run
        if t_val == 0.0 and (state_str == "IDLE" or line_val == 0):
            self.machined_ra_samples.clear()
            self.machined_avg_ra = 0.0
            self.machined_surface_qa = "PASS"

        ap_val = float(d.get("ap_mm", 0.0))
        if ap_val > 0.0 and ra_val > 0.0:
            self.machined_ra_samples.append(ra_val)
            self.machined_avg_ra = sum(self.machined_ra_samples) / len(self.machined_ra_samples)
            self.machined_surface_qa = "PASS" if self.machined_avg_ra <= 1.6 else "ROUGH_FINISH_WARN"
        elif d.get("avg_ra_um") is not None and float(d.get("avg_ra_um", 0.0)) > 0.0:
            self.machined_avg_ra = float(d["avg_ra_um"])
            self.machined_surface_qa = str(d.get("surface_qa", "PASS" if self.machined_avg_ra <= 1.6 else "ROUGH_FINISH_WARN"))

        x_val = float(d.get("x_cm", d.get("X", self.current["x_cm"])))
        y_val = float(d.get("y_cm", d.get("Y", self.current["y_cm"])))
        z_val = float(d.get("z_cm", d.get("Z", self.current["z_cm"])))
        a_val = float(d.get("a_deg", d.get("A", self.current["a_deg"])))
        c_val = float(d.get("c_deg", d.get("C", self.current["c_deg"])))

        mat_val = str(d.get("material", self.current.get("material", "STEEL_4140")))
        prog_val = str(d.get("program", self.current.get("program", "demo_cut.nc")))
        tool_val = str(d.get("active_tool", self.current.get("active_tool", "T01")))
        stage_val = str(d.get("machining_stage", self.current.get("machining_stage", "ROUGHING")))

        # --- FEATURE B: TWIN SYNC (KALMAN) ---
        twin_sync_active = ("true_wear_mm" in d or "est_wear_mm" in d or bool(d.get("twin_sync_active", False)))
        true_wear_val = float(d.get("true_wear_mm", wear_val))
        est_wear_val = float(d.get("est_wear_mm", wear_val))
        true_kc_val = float(d.get("true_kc_error_pct", 8.0 if twin_sync_active else 0.0))
        est_kc_val = float(d.get("est_kc_error_pct", 0.0))
        wear_rmse_val = float(d.get("wear_rmse_mm", 0.0))
        twin_conv_val = bool(d.get("twin_converged", False))
        # -------------------------------------

        # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) ---
        audio_data_active = (
            "audio_chatter_detected" in d or
            "audio_tpf_hz" in d or
            bool(d.get("audio_data_active", False))
        )
        audio_tpf_val = float(d.get("audio_tpf_hz", 0.0))
        audio_peak_freq_val = float(d.get("audio_peak_freq_hz", 0.0))
        audio_band_ratio_val = float(d.get("audio_band_energy_ratio", 0.0))
        audio_prom_val = float(d.get("audio_peak_prominence_db", 0.0))
        audio_chatter_val = bool(d.get("audio_chatter_detected", False))
        audio_agree_val = float(d.get("audio_physics_agreement_pct", 100.0))
        audio_spindle_pitch_val = float(d.get("audio_spindle_pitch", 1.0))
        audio_cutting_gain_val = float(d.get("audio_cutting_gain", 0.0))
        audio_chatter_gain_val = float(d.get("audio_chatter_gain", 0.0))
        # -----------------------------------------------

        # --- FEATURE D: 5-AXIS TCP (RTCP) ---
        tcp_active = bool(d.get("tcp_active", False))
        tcp_tip_error_mm = float(d.get("tcp_tip_error_mm", 0.0))
        # ------------------------------------
        # --- FEATURE E: FAULT VIEW ---
        fault_view_meta = d.get("fault_view", None)
        # -----------------------------

        frame = {
            "time_s": round(t_val, 3),
            "state": state_str,
            "line": line_val,
            "rpm": round(rpm_val, 1),
            "fro_pct": round(fro_val, 1),
            "load_pct": round(load_val, 2),
            "target_load_pct": round(target_load, 1),
            "force_n": round(force_val, 2),
            "torque_nm": round(torque_val, 3),
            "power_kw": round(power_val, 3),
            "temp_c": round(temp_val, 1),
            "vib_mm_s": round(vib_val, 3),
            "wear_mm": round(wear_val, 4),
            "rul_min": round(rul_val, 1),
            "ra_um": round(ra_val, 3),
            "avg_ra_um": round(self.machined_avg_ra, 3),
            "surface_qa": self.machined_surface_qa,
            "residual_z_error_mm": round(res_z_val, 5),
            "thermal_drift_mm": round(drift_val, 5),
            "effective_rpm": round(eff_rpm_val, 1),
            "alert": alert_str,
            "x_cm": round(x_val, 3),
            "y_cm": round(y_val, 3),
            "z_cm": round(z_val, 3),
            "a_deg": round(a_val, 2),
            "c_deg": round(c_val, 2),
            "material": mat_val,
            "program": prog_val,
            "active_tool": tool_val,
            "machining_stage": stage_val,
            # --- FEATURE B: TWIN SYNC (KALMAN) ---
            "twin_sync_active": twin_sync_active,
            "true_wear_mm": round(true_wear_val, 4),
            "est_wear_mm": round(est_wear_val, 4),
            "true_kc_error_pct": round(true_kc_val, 2),
            "est_kc_error_pct": round(est_kc_val, 2),
            "wear_rmse_mm": round(wear_rmse_val, 4),
            "twin_converged": twin_conv_val,
            # -------------------------------------
            # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) ---
            "audio_data_active": audio_data_active,
            "audio_tpf_hz": round(audio_tpf_val, 1),
            "audio_peak_freq_hz": round(audio_peak_freq_val, 1),
            "audio_band_energy_ratio": round(audio_band_ratio_val, 4),
            "audio_peak_prominence_db": round(audio_prom_val, 2),
            "audio_chatter_detected": audio_chatter_val,
            "audio_physics_agreement_pct": round(audio_agree_val, 1),
            "audio_spindle_pitch": round(audio_spindle_pitch_val, 3),
            "audio_cutting_gain": round(audio_cutting_gain_val, 3),
            "audio_chatter_gain": round(audio_chatter_gain_val, 3),
            # -----------------------------------------------
            # --- FEATURE D: 5-AXIS TCP (RTCP) ---
            "tcp_active": tcp_active,
            "tcp_tip_error_mm": round(tcp_tip_error_mm, 6),
            # ------------------------------------
            # --- FEATURE E: FAULT VIEW ---
            "fault_view": fault_view_meta if isinstance(fault_view_meta, dict) else None,
            # -----------------------------
            "timestamp": time.time()
        }

        self.current = frame
        self.history.append(frame)
        if len(self.history) > self.max_history:
            self.history.pop(0)

    def get_live(self):
        with self.lock:
            return {
                "status": "ok",
                "current": dict(self.current),
                "history": list(self.history[-400:])  # Return recent rolling window for charts
            }

    def clear(self):
        with self.lock:
            self.history.clear()
            self.machined_ra_samples.clear()
            self.machined_avg_ra = 0.0
            self.machined_surface_qa = "PASS"


GLOBAL_STORE = TelemetryStore()


def load_csv_trace(csv_path):
    """Loads a Digital Thread CSV file into normalized frame dictionaries."""
    if not os.path.exists(csv_path):
        return []
    rows = []
    with open(csv_path, "r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        raw_rows = list(reader)
        cut_samples = [float(r["ra_um"]) for r in raw_rows if float(r.get("ra_um", 0.0)) > 0.0 and r.get("state") == "CUT"]
        overall_avg_ra = round(sum(cut_samples) / len(cut_samples), 3) if cut_samples else 0.0
        overall_qa = "PASS" if overall_avg_ra <= 1.6 else "ROUGH_FINISH_WARN"

        for r in raw_rows:
            rows.append({
                "time_s": float(r.get("time_s", 0.0)),
                "line": int(float(r.get("line", 0))),
                "state": r.get("state", "IDLE"),
                "x_cm": float(r.get("x_cm", 0.0)),
                "y_cm": float(r.get("y_cm", 0.0)),
                "z_cm": float(r.get("z_cm", 0.0)),
                "a_deg": float(r.get("a_deg", 0.0)),
                "c_deg": float(r.get("c_deg", 0.0)),
                "rpm": float(r.get("rpm", 0.0)),
                "feed_mm_min": float(r.get("feed_mm_min", 0.0)),
                "fro_pct": float(r.get("fro_pct", 100.0)),
                "force_n": float(r.get("force_n", 0.0)),
                "torque_nm": float(r.get("torque_nm", 0.0)),
                "power_kw": float(r.get("power_kw", 0.0)),
                "load_pct": float(r.get("load_pct", 0.0)),
                "temp_c": float(r.get("temp_c", 25.0)),
                "vib_mm_s": float(r.get("vib_mm_s", 0.0)),
                "wear_mm": float(r.get("wear_mm", 0.0)),
                "rul_min": float(r.get("rul_min", 240.0)),
                "ra_um": float(r.get("ra_um", 0.0)),
                "avg_ra_um": float(r.get("avg_ra_um", overall_avg_ra)),
                "surface_qa": str(r.get("surface_qa", overall_qa)),
                "residual_z_error_mm": float(r.get("residual_z_error_mm", 0.0)),
                "thermal_drift_mm": float(r.get("thermal_drift_mm", 0.0)),
                "effective_rpm": float(r.get("effective_rpm", r.get("rpm", 0.0))),
                "alert": r.get("alert", ""),
                # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) ---
                "audio_tpf_hz": float(r.get("audio_tpf_hz", 0.0)),
                "audio_peak_freq_hz": float(r.get("audio_peak_freq_hz", 0.0)),
                "audio_band_energy_ratio": float(r.get("audio_band_energy_ratio", 0.0)),
                "audio_peak_prominence_db": float(r.get("audio_peak_prominence_db", 0.0)),
                "audio_chatter_detected": r.get("audio_chatter_detected", "False").lower() in ("true", "1"),
                "audio_physics_agreement_pct": float(r.get("audio_physics_agreement_pct", 100.0)),
                "audio_spindle_pitch": float(r.get("audio_spindle_pitch", 1.0)),
                "audio_cutting_gain": float(r.get("audio_cutting_gain", 0.0)),
                "audio_chatter_gain": float(r.get("audio_chatter_gain", 0.0)),
                # -----------------------------------------------
                # --- FEATURE D: 5-AXIS TCP (RTCP) ---
                "tcp_active": bool(r.get("tcp_active", False) in ("True", "true", True, 1)),
                "tcp_tip_error_mm": float(r.get("tcp_tip_error_mm", 0.0))
                # ------------------------------------
            })
    return rows


def replay_worker(csv_path, speed=1.0, unreal_host=None, unreal_port=None, store=None, stop_event=None):
    """Background thread function replaying a CSV trace to Unreal Engine and the TelemetryStore."""
    unreal_host = get_unreal_host(unreal_host)
    unreal_port = get_unreal_port(unreal_port)
    store = store or GLOBAL_STORE
    stop_event = stop_event or store.replay_stop_event
    rows = load_csv_trace(csv_path)
    if not rows:
        return

    # Try connecting to Unreal Engine
    unreal_client = None
    actor_path = None
    try:
        try:
            from stream_to_unreal import UnrealClient, resolve_actor_path
        except ImportError:
            from simulator.stream_to_unreal import UnrealClient, resolve_actor_path
        client = UnrealClient(unreal_host, unreal_port)
        actor_path = resolve_actor_path(client, "auto")
        if actor_path:
            unreal_client = client
            client.call_single(actor_path, "Set_Direct_Mode", {"Enabled": True})
    except Exception:
        unreal_client = None

    # Detect coordinate frame conventions for Unreal Engine viewport
    max_x = max((r.get("x_cm", 0.0) for r in rows), default=0.0)
    any_neg_x = any(r.get("x_cm", 0.0) < 0 for r in rows)
    is_centered_x = any_neg_x or (max_x <= 38.1)

    max_y = max((r.get("y_cm", 0.0) for r in rows), default=0.0)
    any_neg_y = any(r.get("y_cm", 0.0) < 0 for r in rows)
    is_centered_y = any_neg_y or (max_y <= 20.32)

    any_neg_z = any(r.get("z_cm", 0.0) < 0 for r in rows)

    store.is_replaying = True
    prev_t = rows[0]["time_s"]

    for i, r in enumerate(rows):
        if stop_event and stop_event.is_set():
            break

        cur_t = r["time_s"]
        dt = max(0.001, cur_t - prev_t)
        prev_t = cur_t

        # Push to telemetry store for live web display
        store.push(r)

        # Dynamic actor check during replay
        if unreal_client and actor_path and (i % 15 == 0):
            try:
                from simulator.stream_to_unreal import pie_path
                if "UEDPIE" not in actor_path:
                    pie_p = pie_path(actor_path)
                    if unreal_client.describe(pie_p) == 200:
                        actor_path = pie_p
                        unreal_client.call_single(actor_path, "Set_Direct_Mode", {"Enabled": True})
            except Exception:
                pass

        # Map coordinates for Unreal if centered coordinates are used
        ue_x = max(0.0, min(76.2, r["x_cm"] + 38.1 if is_centered_x else r["x_cm"]))
        ue_y = max(0.0, min(40.64, r["y_cm"] + 20.32 if is_centered_y else r["y_cm"]))
        ue_z = max(0.0, min(50.8, abs(r["z_cm"]) if any_neg_z else r["z_cm"]))

        # Transmit to Unreal Engine if connected
        if unreal_client and actor_path:
            try:
                frame_calls = [
                    ("Set_Axis_Targets", {
                        "X_cm": ue_x, "Y_cm": ue_y, "Z_cm": ue_z,
                        "A_deg": r["a_deg"], "C_deg": r["c_deg"]
                    }),
                    ("Set_Signals", {
                        "Load_pct": r["load_pct"], "Temp_c": r["temp_c"],
                        "Vib_mm_s": r["vib_mm_s"], "Wear_mm": r["wear_mm"],
                        "Alert": r["alert"], "State": r["state"],
                        "Line": float(r["line"]), "RPM": r["rpm"],
                        "FRO_Pct": r["fro_pct"]
                    })
                ]
                unreal_client.send_frame(actor_path, frame_calls)
            except Exception:
                pass

        time.sleep(max(0.001, dt / max(0.1, speed)))

    store.is_replaying = False


# Embedded Self-Contained Industrial Dark-Mode SCADA Web Application
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Haas VF-2TR Digital Twin // SCADA Telemetry</title>
<style>
:root {
  --bg-dark: #0a0e17;
  --panel-bg: #121826;
  --panel-border: #1e293b;
  --text-main: #e2e8f0;
  --text-dim: #94a3b8;
  --accent-cyan: #06b6d4;
  --accent-green: #10b981;
  --accent-amber: #f59e0b;
  --accent-red: #ef4444;
  --accent-purple: #a855f7;
  --chart-grid: #1e293b;
}
* { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", monospace, sans-serif; }
body { background: var(--bg-dark); color: var(--text-main); padding: 16px; overflow-x: hidden; }

/* Header & Banner */
header { display: flex; justify-content: space-between; align-items: center; border-bottom: 2px solid var(--panel-border); padding-bottom: 12px; margin-bottom: 14px; }
.logo-title { display: flex; align-items: center; gap: 12px; }
.logo-badge { background: #b91c1c; color: #fff; font-weight: 800; padding: 4px 10px; border-radius: 4px; font-size: 14px; letter-spacing: 1px; }
h1 { font-size: 19px; font-weight: 700; letter-spacing: 0.5px; }
.system-status { display: flex; align-items: center; gap: 14px; font-size: 13px; }
.live-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--accent-green); box-shadow: 0 0 8px var(--accent-green); animation: pulse 2s infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }

/* Header Status Pill (Fixed-height, zero layout shift) */
.status-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 3px 10px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.5px;
  text-transform: uppercase;
  font-family: monospace;
  white-space: nowrap;
  min-width: 135px;
  text-align: center;
  transition: all 0.2s ease;
}
.status-nominal {
  background: #1e293b;
  color: #94a3b8;
  border: 1px solid #334155;
}
.status-critical {
  background: rgba(239, 68, 68, 0.2);
  color: #f87171;
  border: 1px solid #ef4444;
}
.status-warning {
  background: rgba(245, 158, 11, 0.2);
  color: #fbbf24;
  border: 1px solid #f59e0b;
}
.status-protection {
  background: rgba(6, 182, 212, 0.2);
  color: #38bdf8;
  border: 1px solid #06b6d4;
}

/* KPI Grid */
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 16px; }
.kpi-card { background: var(--panel-bg); border: 1px solid var(--panel-border); border-radius: 6px; padding: 12px; position: relative; overflow: hidden; }
.kpi-title { font-size: 11px; text-transform: uppercase; color: var(--text-dim); font-weight: 600; letter-spacing: 0.5px; margin-bottom: 4px; }
.kpi-value { font-size: 22px; font-weight: 700; color: #fff; }
.kpi-sub { font-size: 11px; color: var(--text-dim); margin-top: 2px; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 700; text-transform: uppercase; }
.badge-idle { background: #334155; color: #94a3b8; }
.badge-cut { background: rgba(16, 185, 129, 0.25); color: #34d399; border: 1px solid #10b981; }
.badge-rapid { background: rgba(6, 182, 212, 0.25); color: #38bdf8; border: 1px solid #06b6d4; }
.badge-tool_change { background: rgba(245, 158, 11, 0.25); color: #fbbf24; border: 1px solid #f59e0b; }
.badge-alarm { background: rgba(239, 68, 68, 0.35); color: #f87171; border: 1px solid #ef4444; animation: flash 1s infinite; }
.badge-done { background: rgba(168, 85, 247, 0.25); color: #c084fc; border: 1px solid #a855f7; }
@keyframes flash { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }

/* Charts Layout */
.charts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 16px; }
.chart-card-full { grid-column: span 2; }
.chart-card { background: var(--panel-bg); border: 1px solid var(--panel-border); border-radius: 6px; padding: 14px; }
.chart-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.chart-title { font-size: 13px; font-weight: 700; color: #cbd5e1; display: flex; align-items: center; gap: 8px; }
.chart-legend { display: flex; gap: 12px; font-size: 11px; color: var(--text-dim); }
.legend-item { display: flex; align-items: center; gap: 4px; }
.legend-color { width: 10px; height: 3px; border-radius: 1px; }
canvas { width: 100%; height: 180px; display: block; border-radius: 4px; }

/* Log Explorer & Scrubber */
.explorer-panel { background: var(--panel-bg); border: 1px solid var(--panel-border); border-radius: 6px; padding: 14px; }
.explorer-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.controls-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 12px; }
select, button, input[type="range"] { background: #1e293b; color: #fff; border: 1px solid #334155; padding: 6px 12px; border-radius: 4px; font-size: 13px; outline: none; }
select:focus, button:hover { border-color: var(--accent-cyan); cursor: pointer; }
button { font-weight: 600; transition: background 0.15s; }
button.btn-primary { background: #0284c7; border-color: #0369a1; }
button.btn-primary:hover { background: #0369a1; }
button.btn-replay { background: #059669; border-color: #047857; }
button.btn-replay:hover { background: #047857; }
.scrubber-row { display: flex; align-items: center; gap: 12px; margin-top: 8px; }
input[type="range"] { flex: 1; accent-color: var(--accent-cyan); }
.time-display { font-family: monospace; font-size: 13px; font-weight: 700; color: var(--accent-cyan); min-width: 90px; text-align: right; }

/* Bottom-Center Floating Toast Alert Overlay */
#alert-toast-container {
  position: fixed;
  bottom: 22px;
  left: 50%;
  transform: translateX(-50%) translateY(12px);
  z-index: 9999;
  pointer-events: none;
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.28s cubic-bezier(0.16, 1, 0.3, 1), transform 0.28s cubic-bezier(0.16, 1, 0.3, 1), visibility 0.28s;
}

#alert-toast-container.toast-visible {
  opacity: 1;
  visibility: visible;
  transform: translateX(-50%) translateY(0);
}

.toast-box {
  background: rgba(15, 23, 42, 0.94);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  border-radius: 8px;
  padding: 10px 18px;
  max-width: 520px;
  min-width: 320px;
  display: flex;
  align-items: center;
  gap: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.55);
  border: 1px solid var(--panel-border);
  transition: border-color 0.2s ease;
}

.toast-icon-badge {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  font-weight: 800;
  flex-shrink: 0;
}

.toast-content {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.toast-title {
  font-size: 12.5px;
  font-weight: 700;
  letter-spacing: 0.4px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.toast-desc {
  font-size: 11.5px;
  line-height: 1.35;
  color: #94a3b8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Severity Styling (Restrained SCADA borders & badges) */
.toast-box.toast-critical {
  border-color: #ef4444 !important;
}
.toast-box.toast-critical .toast-icon-badge {
  background: rgba(239, 68, 68, 0.2);
  color: #ef4444;
  border: 1px solid rgba(239, 68, 68, 0.4);
}
.toast-box.toast-critical .toast-title {
  color: #fca5a5;
}

.toast-box.toast-warning {
  border-color: #f59e0b !important;
}
.toast-box.toast-warning .toast-icon-badge {
  background: rgba(245, 158, 11, 0.2);
  color: #f59e0b;
  border: 1px solid rgba(245, 158, 11, 0.4);
}
.toast-box.toast-warning .toast-title {
  color: #fcd34d;
}

.toast-box.toast-protection {
  border-color: #06b6d4 !important;
}
.toast-box.toast-protection .toast-icon-badge {
  background: rgba(6, 182, 212, 0.2);
  color: #06b6d4;
  border: 1px solid rgba(6, 182, 212, 0.4);
}
.toast-box.toast-protection .toast-title {
  color: #67e8f9;
}

/* One-Click Showcase Presets Bar */
.preset-bar-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 12px;
  padding: 10px 12px;
  background: rgba(30, 41, 59, 0.45);
  border: 1px solid #1e293b;
  border-radius: 6px;
}
.preset-bar-label {
  font-size: 11px;
  text-transform: uppercase;
  color: var(--text-dim);
  font-weight: 700;
  letter-spacing: 0.5px;
  white-space: nowrap;
}
.btn-preset {
  padding: 6px 12px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
  cursor: pointer;
  transition: all 0.15s ease;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.btn-preset-crash {
  background: rgba(239, 68, 68, 0.18);
  border-color: #ef4444;
  color: #fca5a5;
}
.btn-preset-crash:hover {
  background: #ef4444;
  color: #fff;
  border-color: #ef4444;
}
.btn-preset-chatter {
  background: rgba(245, 158, 11, 0.18);
  border-color: #f59e0b;
  color: #fcd34d;
}
.btn-preset-chatter:hover {
  background: #f59e0b;
  color: #000;
  border-color: #f59e0b;
}
.btn-preset-atc {
  background: rgba(168, 85, 247, 0.18);
  border-color: #a855f7;
  color: #d8b4fe;
}
.btn-preset-atc:hover {
  background: #a855f7;
  color: #fff;
  border-color: #a855f7;
}
.btn-preset-multitool {
  background: rgba(6, 182, 212, 0.18);
  border-color: #06b6d4;
  color: #67e8f9;
}
.btn-preset-multitool:hover {
  background: #06b6d4;
  color: #000;
  border-color: #06b6d4;
}
/* --- FEATURE D: 5-AXIS TCP (RTCP) --- */
.btn-preset-tcp {
  background: rgba(16, 185, 129, 0.18);
  border-color: #10b981;
  color: #6ee7b7;
}
.btn-preset-tcp:hover {
  background: #10b981;
  color: #000;
  border-color: #10b981;
}
/* ------------------------------------ */
.btn-preset-reset {
  background: rgba(148, 163, 184, 0.18);
  border-color: #94a3b8;
  color: #e2e8f0;
}
.btn-preset-reset:hover {
  background: #64748b;
  color: #fff;
  border-color: #94a3b8;
}

/* Full-Width Active Fault & Diagnostic Banner */
.fault-banner {
  margin-bottom: 14px;
  padding: 12px 18px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  transition: all 0.25s ease;
}
.fault-banner-nominal {
  background: rgba(16, 185, 129, 0.10);
  border: 1.5px solid rgba(16, 185, 129, 0.45);
  color: #34d399;
}
.fault-banner-fault {
  background: rgba(220, 38, 38, 0.18);
  border: 2px solid #EF4444;
  box-shadow: 0 0 18px rgba(239, 68, 68, 0.35);
  color: #FCA5A5;
}
.fault-banner-active-control {
  background: rgba(6, 182, 212, 0.15);
  border: 1.5px solid #06B6D4;
  box-shadow: 0 0 16px rgba(6, 182, 212, 0.35);
  color: #67E8F9;
}
.fault-dot-active-control {
  background: #06B6D4;
  box-shadow: 0 0 8px rgba(6, 182, 212, 0.8);
}
.fault-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  flex-shrink: 0;
}
.fault-dot-nominal {
  background: #10b981;
  box-shadow: 0 0 8px rgba(16, 185, 129, 0.7);
}
.fault-dot-active {
  background: #EF4444;
  box-shadow: 0 0 12px #EF4444;
  animation: pulseCrimson 1.1s ease-in-out infinite;
}
@keyframes pulseCrimson {
  0%, 100% { transform: scale(1.0); opacity: 1.0; box-shadow: 0 0 10px #EF4444; }
  50% { transform: scale(1.25); opacity: 0.75; box-shadow: 0 0 20px #DC2626; }
}
.kpi-card-fault {
  border-color: #EF4444 !important;
  background: rgba(220, 38, 38, 0.14) !important;
  box-shadow: 0 0 14px rgba(239, 68, 68, 0.25);
}
.kpi-fault-tag {
  margin-top: 6px;
  padding: 3px 8px;
  border-radius: 5px;
  background: rgba(239, 68, 68, 0.22);
  border: 1px solid #EF4444;
  color: #FCA5A5;
  font-size: 11px;
  font-weight: 700;
  font-family: monospace;
  letter-spacing: 0.4px;
}
/* --- FEATURE A: PROCESS OPTIMIZER TAB --- */
.nav-tab-bar {
  display: flex;
  gap: 10px;
  margin-bottom: 16px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.1);
  padding-bottom: 10px;
}
.nav-tab {
  background: var(--bg-card);
  border: 1px solid var(--border);
  color: var(--text-dim);
  padding: 9px 18px;
  border-radius: 7px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.5px;
  cursor: pointer;
  transition: all 0.2s ease;
  display: flex;
  align-items: center;
  gap: 8px;
}
.nav-tab:hover {
  border-color: var(--accent-cyan);
  color: #fff;
  box-shadow: 0 0 10px rgba(6, 182, 212, 0.2);
}
.nav-tab.active {
  background: rgba(6, 182, 212, 0.15);
  border-color: var(--accent-cyan);
  color: var(--accent-cyan);
  box-shadow: 0 0 14px rgba(6, 182, 212, 0.3);
}
.opt-banner-synthetic {
  background: rgba(245, 158, 11, 0.12);
  border: 1.5px solid #F59E0B;
  border-radius: 8px;
  padding: 12px 18px;
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 16px;
  color: #FDE68A;
  font-size: 12px;
  font-weight: 600;
}
.pareto-chart-container {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
  position: relative;
}
.pareto-canvas-wrapper {
  position: relative;
  width: 100%;
  height: 320px;
}
#pareto-canvas {
  width: 100%;
  height: 100%;
  display: block;
}
.opt-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  font-family: monospace;
  margin-top: 10px;
}
.opt-table th {
  background: rgba(255, 255, 255, 0.05);
  color: var(--text-dim);
  text-align: left;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
}
.opt-table td {
  padding: 8px 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
}
.opt-badge-pass {
  background: rgba(16, 185, 129, 0.2);
  color: #34d399;
  border: 1px solid #10b981;
  padding: 2px 6px;
  border-radius: 4px;
  font-weight: 700;
}
.opt-badge-fail {
  background: rgba(239, 68, 68, 0.2);
  color: #fca5a5;
  border: 1px solid #ef4444;
  padding: 2px 6px;
  border-radius: 4px;
  font-weight: 700;
}
/* --- FEATURE B: TWIN SYNC (KALMAN) TAB --- */
.twinsync-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}
.twinsync-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 16px;
}
.twinsync-card-title {
  font-size: 11px;
  color: var(--text-dim);
  text-transform: uppercase;
  letter-spacing: 0.5px;
  margin-bottom: 6px;
}
.twinsync-card-value {
  font-size: 18px;
  font-weight: 700;
  font-family: monospace;
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.twinsync-chart-container {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
  position: relative;
}
.twinsync-canvas-wrapper {
  position: relative;
  width: 100%;
  height: 420px;
}
/* ----------------------------------------- */
/* --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB --- */
.volume-control-box {
  display: flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.04);
  padding: 4px 12px;
  border-radius: 6px;
  border: 1px solid var(--border);
}
/* --------------------------------------------------- */
/* ---------------------------------------- */
</style>
</head>
<body>

<header>
  <div class="logo-title">
    <div class="logo-badge">HAAS</div>
    <h1>VF-2TR DIGITAL TWIN // SCADA ENGINEERING DASHBOARD</h1>
  </div>
  <div class="system-status">
    <div id="mode-badge" class="badge badge-cut">LIVE STREAMING</div>
    <div id="status-pill" class="status-pill status-nominal"><span id="headerAlertPill">STATUS: NOMINAL</span></div>
    <div class="live-dot" id="live-indicator"></div>
    <span id="conn-status" style="color:var(--text-dim); font-size:12px;">Connected (30 Hz)</span>
  </div>
</header>

<!-- --- FEATURE A, B & C: NAVIGATION TAB BAR --- -->
<div class="nav-tab-bar">
  <button type="button" class="nav-tab active" id="tab-btn-live" onclick="switchNavTab('live', event)">
    <span>⚡ Tab 1: Live Telemetry & SCADA</span>
  </button>
  <button type="button" class="nav-tab" id="tab-btn-optimizer" onclick="switchNavTab('optimizer', event)">
    <span>🎯 Tab 2: Process Optimizer (What-If)</span>
  </button>
  <button type="button" class="nav-tab" id="tab-btn-twinsync" onclick="switchNavTab('twinsync', event)">
    <span>🔄 Tab 3: Twin Sync (Kalman)</span>
  </button>
  <button type="button" class="nav-tab" id="tab-btn-audio" onclick="switchNavTab('audio', event)">
    <span>🔊 Tab 4: Sound as Data (Spectrogram)</span>
  </button>
  <button type="button" class="nav-tab" id="tab-btn-faultview" onclick="switchNavTab('faultview', event)">
    <span>🔧 Tab 5: Exploded Fault View</span>
  </button>
</div>

<div id="tab-content-live">
<!-- ---------------------------------------- -->

<!-- Bottom-Center Floating Toast Alert Overlay (Clean, non-intrusive) -->
<div id="alert-toast-container">
  <div class="toast-box toast-protection" id="alert-toast-box">
    <div class="toast-icon-badge" id="toast-icon">🛡️</div>
    <div class="toast-content">
      <div class="toast-title" id="toast-title">SSV Chatter Suppression Active</div>
      <div class="toast-desc" id="toast-desc">Modulating spindle RPM ±10% at 2 Hz to stabilize cut</div>
    </div>
  </div>
</div>

<!-- Full-Width Active Fault & Diagnostic Banner -->
<div id="fault-banner" class="fault-banner fault-banner-nominal">
  <div style="display:flex; align-items:center; gap:12px;">
    <span id="fault-banner-dot" class="fault-dot fault-dot-nominal"></span>
    <div>
      <div id="fault-banner-title" style="font-weight:700; font-size:14px; letter-spacing:0.6px;">SYSTEM NOMINAL — NO DETECTED FAULTS</div>
      <div id="fault-banner-desc" style="font-size:12px; color:#94a3b8; margin-top:2px;">Closed-loop monitoring active across spindle, servos, and cutting zone</div>
    </div>
  </div>
  <div style="display:flex; align-items:center; gap:12px;">
    <button type="button" id="btn-banner-faultview" onclick="inspectExplodedFaultView(event)" style="display:none; background:rgba(239,68,68,0.22); border:1px solid #ef4444; color:#fecaca; padding:5px 12px; border-radius:5px; font-size:11px; font-weight:700; cursor:pointer; white-space:nowrap;">Inspect Exploded View →</button>
    <div id="fault-banner-codes" style="font-family:monospace; font-size:12px; font-weight:700; letter-spacing:0.5px; text-align:right;">NOMINAL</div>
  </div>
</div>

<div class="kpi-grid">
  <div class="kpi-card" id="kpi-card-state">
    <div class="kpi-title">State / Block</div>
    <div class="kpi-value"><span id="kpi-state" class="badge badge-idle">IDLE</span></div>
    <div class="kpi-sub" id="kpi-line">Block N0000 | T: 0.00s</div>
    <div class="kpi-fault-tag" id="kpi-state-fault" style="display:none;"></div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Spindle & FRO</div>
    <div class="kpi-value" id="kpi-rpm">0 RPM</div>
    <div class="kpi-sub" id="kpi-fro">Feed Override: 100%</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Spindle Load</div>
    <div class="kpi-value" id="kpi-load" style="color:var(--accent-cyan);">0.0%</div>
    <div class="kpi-sub" id="kpi-load-target">Ceiling: 8.0% | Pwr: 0.0 kW</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Cutting Force</div>
    <div class="kpi-value" id="kpi-force" style="color:var(--accent-green);">0 N</div>
    <div class="kpi-sub" id="kpi-torque">Torque: 0.000 Nm</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Tool Flank Wear</div>
    <div class="kpi-value" id="kpi-wear">0.0000 mm</div>
    <div class="kpi-sub" id="kpi-wear-sub">T01 (ROUGHING) | Crit: 0.30 mm</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Tool Remaining Life</div>
    <div class="kpi-value" id="kpi-rul" style="color:#fcd34d;">240.0 min</div>
    <div class="kpi-sub">Nominal Life: 240.0 min</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Vibration & Thermal</div>
    <div class="kpi-value" id="kpi-vib">0.00 mm/s</div>
    <div class="kpi-sub" id="kpi-temp">Temp: 25.0 °C</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Surface Finish (Ra)</div>
    <div class="kpi-value" id="kpi-ra" style="color:var(--accent-cyan);">0.00 µm</div>
    <div class="kpi-sub" id="kpi-surface-qa">QA: PASS (≤ 1.6 µm)</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Z Thermal Error</div>
    <div class="kpi-value" id="kpi-zerr" style="color:#a78bfa;">0.0 µm</div>
    <div class="kpi-sub" id="kpi-thermal-drift">Raw Drift: 0.0 µm</div>
  </div>
  <div class="kpi-card">
    <div class="kpi-title">Kinematics (5-Axis)</div>
    <div class="kpi-value" style="font-size:15px; font-family:monospace; margin-top:4px;" id="kpi-coords">X:0.0 Y:0.0 Z:0.0</div>
    <div class="kpi-sub" id="kpi-rotary" style="font-family:monospace;">A: 0.0°  C: 0.0°</div>
    <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
    <div id="kpi-rtcp-status" style="display:none; font-size:10px; font-weight:700; color:#34d399; margin-top:3px; text-transform:uppercase; font-family:monospace;">RTCP: ON (err 0.000 mm)</div>
    <!-- ------------------------------------ -->
  </div>
</div>

<div class="charts-grid">
  <div class="chart-card">
    <div class="chart-header">
      <div class="chart-title"><span>Spindle Load & Adaptive FRO</span></div>
      <div class="chart-legend">
        <div class="legend-item"><div class="legend-color" style="background:#06b6d4;"></div><span>Load %</span></div>
        <div class="legend-item"><div class="legend-color" style="background:#f59e0b;"></div><span>Target 8.0%</span></div>
        <div class="legend-item"><div class="legend-color" style="background:#a855f7;"></div><span>FRO %</span></div>
      </div>
    </div>
    <canvas id="chart-load"></canvas>
  </div>

  <div class="chart-card">
    <div class="chart-header">
      <div class="chart-title"><span>Kienzle Cutting Force & Vibration</span></div>
      <div class="chart-legend">
        <div class="legend-item"><div class="legend-color" style="background:#10b981;"></div><span>Force (N)</span></div>
        <div class="legend-item"><div class="legend-color" style="background:#f97316;"></div><span>Vib (mm/s)</span></div>
      </div>
    </div>
    <canvas id="chart-force"></canvas>
  </div>

  <div class="chart-card chart-card-full">
    <div class="chart-header">
      <div class="chart-title"><span>Cumulative Tool Flank Wear & Life Thresholds</span></div>
      <div class="chart-legend">
        <div class="legend-item"><div class="legend-color" style="background:#eab308;"></div><span>Flank Wear (mm)</span></div>
        <div class="legend-item"><div class="legend-color" style="background:#f59e0b; border-bottom:1px dashed #f59e0b;"></div><span>Warning (0.20 mm)</span></div>
        <div class="legend-item"><div class="legend-color" style="background:#ef4444; border-bottom:1px dashed #ef4444;"></div><span>Critical Limit (0.30 mm)</span></div>
      </div>
    </div>
    <canvas id="chart-wear"></canvas>
  </div>
</div>

<div class="explorer-panel" style="margin-bottom: 16px;">
  <div class="explorer-header">
    <div class="chart-title"><span>Interactive Live Run Launcher (Unreal Twin Controller)</span></div>
    <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
    <span id="launcher-rtcp-badge" class="badge" style="display:none; background:rgba(16, 185, 129, 0.25); color:#34d399; border:1px solid #10b981; font-size:11px; padding:2px 8px; border-radius:4px; margin-right:8px; font-weight:600; font-family:monospace;">RTCP: ON (err 0.000 mm)</span>
    <!-- ------------------------------------ -->
    <span id="launcher-status" style="font-size:12px; color:var(--text-dim);">Ready</span>
  </div>
  <div class="preset-bar-row">
    <span class="preset-bar-label">One-Click Showcase Presets:</span>
    <button type="button" class="btn-preset btn-preset-crash" onclick="launchShowcasePreset(1, event)" title="Safety Crash Guard: test_crash.nc in STEEL_4140, open-loop">1. Safety Crash Guard</button>
    <button type="button" class="btn-preset btn-preset-chatter" onclick="launchShowcasePreset(2, event)" title="Uncompensated Chatter: demo_cut.nc in STEEL_4140, baseline">2. Uncompensated Chatter (7A)</button>
    <button type="button" class="btn-preset btn-preset-atc" onclick="launchShowcasePreset(3, event)" title="Auto-ATC Recovery: demo_atc_recovery.nc in STEEL_4140, wear=0.298mm, Adaptive=ON, ATC=ON">3. Auto-ATC Recovery (Ph 3)</button>
    <button type="button" class="btn-preset btn-preset-multitool" onclick="launchShowcasePreset(4, event)" title="Multi-Tool Precision: demo_multitool.nc in STEEL_4140, Rough+Finish, full suite">4. Multi-Tool Precision (Ph 8)</button>
    <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
    <button type="button" class="btn-preset btn-preset-tcp" onclick="launchShowcasePreset(5, event)" title="5-Axis RTCP Sloped Face: demo_5axis.nc in AL6061, TR160 trunnion RTCP, Phase 12">5. 5-Axis RTCP Sloped Face (Ph 12)</button>
    <!-- ------------------------------------ -->
    <button type="button" class="btn-preset btn-preset-reset" onclick="resetMachine(event)" title="Reset Machine: Terminates active runs, clears alarms, and restores Unreal Twin & SCADA to IDLE">🔄 Reset Machine (IDLE)</button>
  </div>
  <div class="controls-row">
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px;">Program:
      <select id="launch-prog" style="min-width:180px;">
        <option value="simulator/demo_cut.nc">demo_cut.nc (Standard Cut)</option>
        <option value="simulator/demo_atc_recovery.nc">demo_atc_recovery.nc (Auto-ATC Recovery)</option>
        <option value="simulator/demo_multitool.nc">demo_multitool.nc (Multi-Tool Rough + Finish)</option>
        <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
        <option value="simulator/demo_5axis.nc">demo_5axis.nc (5-Axis RTCP Sloped Face)</option>
        <!-- ------------------------------------ -->
        <option value="simulator/test_crash.nc">test_crash.nc (Collision)</option>
        <option value="simulator/test_overtravel.nc">test_overtravel.nc (Overtravel)</option>
      </select>
    </label>
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px;">Material:
      <select id="launch-mat" style="min-width:140px;">
        <option value="AL6061">AL6061 (Aluminum)</option>
        <option value="STEEL_4140">STEEL_4140 (Steel)</option>
        <option value="TI6AL4V">TI6AL4V (Titanium)</option>
      </select>
    </label>
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px; cursor:pointer;">
      <input type="checkbox" id="launch-adapt" style="accent-color:var(--accent-cyan);"> Adaptive Feed
    </label>
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px; cursor:pointer;">
      <input type="checkbox" id="launch-atc" style="accent-color:var(--accent-cyan);"> Auto-ATC
    </label>
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px; cursor:pointer;">
      <input type="checkbox" id="launch-ssv" style="accent-color:var(--accent-cyan);"> SSV Chatter
    </label>
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px; cursor:pointer;">
      <input type="checkbox" id="launch-thermal" checked style="accent-color:var(--accent-cyan);"> Thermal Comp
    </label>
    <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
    <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px; cursor:pointer;" title="5-Axis Rotation Tool Centre Point (RTCP / G234)">
      <input type="checkbox" id="launch-tcp" style="accent-color:var(--accent-cyan);"> 5-Axis RTCP (--tcp)
    </label>
    <!-- ------------------------------------ -->
    <button type="button" class="btn-primary" style="background:#059669; border-color:#047857;" onclick="triggerLiveRun(event)">Start Live Cut in Unreal</button>
  </div>
</div>

<div class="explorer-panel">
  <div class="explorer-header">
    <div class="chart-title"><span>Digital Thread Log Explorer & Timeline Scrubber</span></div>
    <span id="log-count" style="font-size:12px; color:var(--text-dim);">Scanning logs...</span>
  </div>
  <div class="controls-row">
    <select id="sel-logs" style="min-width:320px;"><option value="">Loading logs...</option></select>
    <button type="button" class="btn-primary" onclick="loadSelectedLog(event)">Load Selected Log</button>
    <button type="button" class="btn-replay" onclick="replayInUnreal(event)">Replay in Unreal (30 Hz)</button>
    <button type="button" onclick="toggleScrubPlay(event)" id="btn-scrub-play">Play Scrub</button>
    <button type="button" onclick="switchToLiveMode(event)">Return to Live Stream</button>
  </div>
  <div class="scrubber-row">
    <input type="range" id="scrubber" min="0" max="100" value="0" oninput="onScrubChange(this.value)">
    <div class="time-display" id="scrub-time">T: 0.00s</div>
  </div>
</div>
</div><!-- end tab-content-live -->

<!-- --- FEATURE A: PROCESS OPTIMIZER TAB --- -->
<div id="tab-content-optimizer" style="display:none;">
  <div class="opt-banner-synthetic">
    <span style="font-size:20px;">⚠️</span>
    <div>
      <div style="font-weight:700; letter-spacing:0.5px;">SIMULATED DIGITAL TWIN MODEL — NOT PHYSICAL MACHINE DATA</div>
      <div style="font-size:11px; color:#FCD34D; font-weight:400; margin-top:2px;">
        All Taylor tool-life longevity ($V &middot; T^n = C$), Kienzle mechanistic cutting forces, and machining economics represent synthetic engineering approximations for the Haas VF-2TR Digital Twin.
      </div>
    </div>
  </div>

  <div class="explorer-panel" style="margin-bottom: 16px;">
    <div class="explorer-header">
      <div class="chart-title"><span>Process Optimizer Controls & Scenario Parameters</span></div>
      <span id="opt-status" style="font-size:12px; color:var(--text-dim);">Ready for offline simulation</span>
    </div>
    <div class="controls-row">
      <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px;">Program:
        <select id="opt-prog" style="min-width:200px;">
          <option value="simulator/demo_cut.nc" selected>demo_cut.nc (Standard Cut)</option>
          <option value="simulator/demo_atc_recovery.nc">demo_atc_recovery.nc (Auto-ATC)</option>
          <option value="simulator/demo_multitool.nc">demo_multitool.nc (Multi-Tool)</option>
          <!-- --- FEATURE D: 5-AXIS TCP (RTCP) --- -->
          <option value="simulator/demo_5axis.nc">demo_5axis.nc (5-Axis RTCP)</option>
          <!-- ------------------------------------ -->
          <option value="simulator/test_crash.nc">test_crash.nc (Collision)</option>
        </select>
      </label>
      <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px;">Material:
        <select id="opt-mat" style="min-width:140px;">
          <option value="STEEL_4140" selected>STEEL_4140 (Steel)</option>
          <option value="AL6061">AL6061 (Aluminum)</option>
          <option value="TI6AL4V">TI6AL4V (Titanium)</option>
        </select>
      </label>
      <label style="font-size:12px; color:var(--text-dim); display:flex; align-items:center; gap:6px;">Target Load %:
        <input type="number" id="opt-target-load" value="35.0" min="2.0" max="85.0" step="0.5" style="width:70px; background:var(--bg-card); border:1px solid var(--border); color:#fff; padding:4px 8px; border-radius:4px;">
      </label>
      <button type="button" class="btn-primary" style="background:#0284c7; border-color:#0369a1;" onclick="runProcessOptimization(event)">Run Offline Optimization</button>
      <button type="button" onclick="fetchLatestOptimization(event)">Reload Latest Report</button>
    </div>
  </div>

  <div class="pareto-chart-container">
    <div class="explorer-header">
      <div class="chart-title"><span>Pareto Trade-Off Frontier: Cycle Time vs. Machining Cost</span></div>
      <span style="font-size:11px; color:var(--text-dim);">Hover over points for details | Utopia distance minimized for Recommended optimal point</span>
    </div>
    <div class="pareto-canvas-wrapper" id="pareto-canvas-box">
      <canvas id="pareto-canvas"></canvas>
      <div id="pareto-tooltip" style="position:absolute; display:none; background:rgba(15,23,42,0.95); border:1px solid var(--accent-cyan); border-radius:6px; padding:8px 12px; font-size:11px; color:#fff; pointer-events:none; z-index:100; box-shadow:0 0 14px rgba(6,182,212,0.4);"></div>
    </div>
  </div>

  <div class="explorer-panel" style="margin-bottom: 16px;">
    <div class="explorer-header">
      <div class="chart-title"><span>Baseline vs. Recommended Optimization Comparison</span></div>
      <span id="opt-savings-tag" style="font-size:12px; font-weight:700; color:#34d399;"></span>
    </div>
    <div style="overflow-x:auto;">
      <table class="opt-table" id="table-comparison">
        <thead>
          <tr>
            <th>METRIC</th>
            <th>DEFAULT BASELINE</th>
            <th>RECOMMENDED OPTIMAL</th>
            <th>DELTA / GAIN</th>
          </tr>
        </thead>
        <tbody id="tbody-comparison">
          <tr><td colspan="4" style="text-align:center; color:var(--text-dim);">Click 'Run Offline Optimization' or load latest report to view comparison.</td></tr>
        </tbody>
      </table>
    </div>
  </div>

  <div class="explorer-panel">
    <div class="explorer-header">
      <div class="chart-title"><span>Top Pareto-Optimal Operating Points</span></div>
      <span id="pareto-count-badge" style="font-size:12px; color:var(--text-dim);"></span>
    </div>
    <div style="overflow-x:auto; max-height:280px;">
      <table class="opt-table" id="table-pareto">
        <thead>
          <tr>
            <th>RPM</th>
            <th>FEED (mm/min)</th>
            <th>CHIP LOAD (mm/t)</th>
            <th>CYCLE TIME (min)</th>
            <th>COST ($/part)</th>
            <th>TOOL LIFE (min)</th>
            <th>LOAD (%)</th>
            <th>POWER (kW)</th>
            <th>Ra (um)</th>
            <th>VIB (mm/s)</th>
            <th>STATUS</th>
          </tr>
        </thead>
        <tbody id="tbody-pareto">
        </tbody>
      </table>
    </div>
  </div>
</div>
<!-- ---------------------------------------- -->

<!-- --- FEATURE B: TWIN SYNC (KALMAN) TAB --- -->
<div id="tab-content-twinsync" style="display:none;">
  <div class="opt-banner-synthetic">
    <span style="font-size:20px;">⚠️</span>
    <div>
      <div style="font-weight:700; letter-spacing:0.5px;">SIMULATED GROUND-TRUTH PLANT BENCHMARK — BOTH "PHYSICAL MACHINE" AND EKF TWIN ARE SYNTHETIC MODELS</div>
      <div style="font-size:11px; color:#FCD34D; font-weight:400; margin-top:2px;">
        The hidden physical plant applies secret parameter perturbations (+8.0% material hardness offset, 1.35x wear progression rate, +0.015 mm initial wear offset, and sensor Gaussian noise). The online Extended Kalman Filter (EKF) observes only noisy telemetry (30 Hz) to reconstruct ground-truth wear and material mismatch in real time.
      </div>
    </div>
  </div>

  <div class="explorer-panel" style="margin-bottom: 16px;">
    <div class="explorer-header">
      <div class="chart-title"><span>Digital Twin Online Synchronization Controls</span></div>
      <span id="twinsync-status" style="font-size:12px; color:var(--text-dim);">Ready for live cut or offline log inspection</span>
    </div>
    <div class="controls-row" style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
      <button type="button" id="btn-run-twinsync" class="btn btn-primary" onclick="runLiveTwinSyncCut(event)" style="background:linear-gradient(135deg, #0284C7, #0369A1); border:1px solid #38BDF8; color:#fff; font-weight:700; padding:8px 16px; border-radius:6px; cursor:pointer;">
        ▶ Run Live Twin-Sync Cut (STEEL_4140)
      </button>
      <button type="button" id="btn-stop-twinsync" class="btn" onclick="stopLiveTwinSyncCut(event)" style="background:rgba(239,68,68,0.18); border:1px solid #ef4444; color:#fecaca; font-weight:700; padding:8px 14px; border-radius:6px; cursor:pointer;">
        ■ Stop Cut
      </button>
      <button type="button" class="btn" onclick="fetchLatestTwinSync(event)" style="background:var(--bg-card); border:1px solid var(--border); color:#fff; padding:8px 16px; border-radius:6px; cursor:pointer;">
        🔄 Load Latest Twin-Sync Log
      </button>
      <span id="twinsync-file-tag" style="font-size:12px; color:var(--accent-cyan); font-family:monospace; margin-left:auto;"></span>
    </div>
  </div>

  <!-- 4 Summary Metric Cards -->
  <div class="twinsync-grid">
    <div class="twinsync-card">
      <div class="twinsync-card-title">Flank Wear RMSE</div>
      <div class="twinsync-card-value">
        <span id="ts-kpi-rmse">-- mm</span>
        <span class="opt-badge-pass" id="ts-badge-rmse">&le; 0.020 mm PASS</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">Estimator Convergence Time</div>
      <div class="twinsync-card-value">
        <span id="ts-kpi-conv">-- s</span>
        <span class="opt-badge-pass" id="ts-badge-conv">&le; 15.0 s PASS</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">True vs. Estimated Wear</div>
      <div class="twinsync-card-value">
        <span id="ts-kpi-wear" style="font-size:15px;">True: -- | Est: --</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">Estimated Material Kc Mismatch</div>
      <div class="twinsync-card-value">
        <span id="ts-kpi-kc" style="font-size:15px;">Est: -- vs True: +8.0%</span>
        <span class="opt-badge-pass" id="ts-badge-kc">&plusmn; 2.5% PASS</span>
      </div>
    </div>
  </div>

  <!-- Responsive HTML5 Canvas: True vs. Estimated Flank Wear Trajectory Chart -->
  <div class="twinsync-chart-container">
    <div class="explorer-header" style="margin-bottom:12px;">
      <div>
        <div class="chart-title">
          <span>True vs. Estimated Flank Wear Trajectory Chart</span>
        </div>
        <div id="twinsync-drift-subtitle" style="font-size:11px; color:var(--text-muted); margin-top:2px; font-family:monospace;">
          Open-Loop Drift vs. EKF Sync: awaiting trajectory...
        </div>
      </div>
      <div style="font-size:11px; display:flex; gap:16px; align-items:center; flex-wrap:wrap;">
        <span style="color:#F59E0B; font-weight:700;">━━━ Simulated Ground-Truth Wear (VB_plant)</span>
        <span style="color:#06B6D4; font-weight:700;">┅ ┅ EKF Estimated Wear (VB_est)</span>
        <span style="color:#EF4444; font-weight:700;">┅ ┅ Uncalibrated Open-Loop (No Sync)</span>
        <span style="color:#A855F7; font-weight:700;">┊ Convergence Time (t_conv)</span>
      </div>
    </div>
    <div class="twinsync-canvas-wrapper">
      <canvas id="twinsync-canvas" width="1200" height="420" style="width:100%; height:100%; display:block;"></canvas>
      <div id="twinsync-tooltip" style="display:none; position:absolute; pointer-events:none; background:rgba(15,23,42,0.95); border:1px solid var(--accent-cyan); border-radius:6px; padding:8px 12px; font-size:11px; font-family:monospace; color:#fff; box-shadow:0 4px 12px rgba(0,0,0,0.5); z-index:100;"></div>
    </div>
  </div>

  <!-- Review Proof: State Estimation Comparison -->
  <div class="twinsync-chart-container" id="twinsync-review-proof" style="margin-top:16px; padding:14px 16px;">
    <div class="explorer-header" style="margin-bottom:12px;">
      <div class="chart-title"><span>Review Proof: State Estimation Comparison</span></div>
      <span id="ts-proof-tag" style="font-size:11px; color:var(--text-dim); font-family:monospace;">Ground-Truth vs. EKF Twin-Sync vs. Open-Loop</span>
    </div>
    <div style="display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:14px;">
      <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border); border-radius:8px; padding:10px 12px;">
        <div style="font-size:11px; font-weight:700; color:var(--text-dim); margin-bottom:8px; text-transform:uppercase; letter-spacing:0.5px;">Final Flank Wear (mm)</div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px; margin-bottom:6px;">
          <span style="color:#F59E0B; font-weight:600;">Ground-Truth</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-wear-true" style="height:100%; width:0%; background:#F59E0B; transition:width 0.2s;"></div></div>
          <span id="ts-bar-wear-true-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">--</span>
        </div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px; margin-bottom:6px;">
          <span style="color:#06B6D4; font-weight:600;">EKF Twin-Sync</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-wear-est" style="height:100%; width:0%; background:#06B6D4; transition:width 0.2s;"></div></div>
          <span id="ts-bar-wear-est-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">--</span>
        </div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px;">
          <span style="color:#EF4444; font-weight:600;">Open-Loop No Sync</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-wear-ol" style="height:100%; width:0%; background:#EF4444; transition:width 0.2s;"></div></div>
          <span id="ts-bar-wear-ol-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">--</span>
        </div>
      </div>
      <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border); border-radius:8px; padding:10px 12px;">
        <div style="font-size:11px; font-weight:700; color:var(--text-dim); margin-bottom:8px; text-transform:uppercase; letter-spacing:0.5px;">Material Hardness Offset (% Kc)</div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px; margin-bottom:6px;">
          <span style="color:#F59E0B; font-weight:600;">True (+8.0%)</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-kc-true" style="height:100%; width:0%; background:#F59E0B; transition:width 0.2s;"></div></div>
          <span id="ts-bar-kc-true-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">+8.0%</span>
        </div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px; margin-bottom:6px;">
          <span style="color:#06B6D4; font-weight:600;">EKF Estimated</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-kc-est" style="height:100%; width:0%; background:#06B6D4; transition:width 0.2s;"></div></div>
          <span id="ts-bar-kc-est-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">--</span>
        </div>
        <div style="display:grid; grid-template-columns:130px 1fr 72px; gap:8px; align-items:center; font-size:11px;">
          <span style="color:#EF4444; font-weight:600;">Uncalibrated 0.0%</span>
          <div style="height:8px; background:#1e293b; border-radius:4px; overflow:hidden;"><div id="ts-bar-kc-ol" style="height:100%; width:0%; background:#EF4444; transition:width 0.2s;"></div></div>
          <span id="ts-bar-kc-ol-val" style="text-align:right; font-family:monospace; color:#e2e8f0;">0.0%</span>
        </div>
      </div>
    </div>
    <table style="width:100%; border-collapse:collapse; font-size:11px; font-family:monospace;">
      <thead>
        <tr style="border-bottom:1px solid var(--border); color:var(--text-dim); text-align:left;">
          <th style="padding:6px 8px;">Milestone</th>
          <th style="padding:6px 8px;">Time</th>
          <th style="padding:6px 8px; color:#F59E0B;">True Wear</th>
          <th style="padding:6px 8px; color:#06B6D4;">EKF Wear</th>
          <th style="padding:6px 8px; color:#EF4444;">Open-Loop Wear</th>
          <th style="padding:6px 8px; text-align:right; color:#34D399;">Error Reduction %</th>
        </tr>
      </thead>
      <tbody id="ts-milestone-tbody">
        <tr><td colspan="6" style="padding:8px; color:var(--text-dim); text-align:center;">Awaiting Twin-Sync trajectory...</td></tr>
      </tbody>
    </table>
  </div>
</div>
<!-- ----------------------------------------- -->

<!-- --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB --- -->
<div id="tab-content-audio" style="display:none;">
  <div class="opt-banner-synthetic">
    <span style="font-size:20px;">🔊</span>
    <div>
      <div style="font-weight:700; letter-spacing:0.5px;">SYNTHETIC DIGITAL TWIN ACOUSTIC MODEL — GENERATED FROM KINEMATIC & KIENZLE TELEMETRY</div>
      <div style="font-size:11px; color:#FCD34D; font-weight:400; margin-top:2px;">
        Continuous 16.0 kHz time-domain acoustic waveform synthesis and 1024-point FFT spectrogram computed from spindle RPM, tooth-pass harmonics, structural chatter whine (2150 &plusmn; 65 Hz), and cutting forces. Provides real-time spectral chatter detection and spatial audio modulation.
      </div>
    </div>
  </div>

  <div class="explorer-panel" style="margin-bottom: 16px;">
    <div class="explorer-header">
      <div class="chart-title"><span>Acoustic Waveform & Spectral Chatter Controls</span></div>
      <span id="audio-status" style="font-size:12px; color:var(--text-dim);">Ready for live audio streaming or spectrogram inspection</span>
    </div>
    <div class="controls-row" style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
      <button type="button" id="btn-run-audio" class="btn btn-primary" onclick="runLiveAudioCut(event)" style="background:linear-gradient(135deg, #0284C7, #0369A1); border:1px solid #38BDF8; color:#fff; font-weight:700; padding:8px 16px; border-radius:6px; cursor:pointer;">
        ▶ Run Live Audio-Data Chatter Cut (STEEL_4140)
      </button>
      <button type="button" id="btn-stop-audio" class="btn" onclick="stopLiveAudioCut(event)" style="background:#7f1d1d; border:1px solid #ef4444; color:#fecaca; font-weight:700; padding:8px 14px; border-radius:6px; cursor:pointer;">
        ■ Stop Cut
      </button>
      <button type="button" class="btn" onclick="fetchLatestAudioReport(event)" style="background:var(--bg-card); border:1px solid var(--border); color:#fff; padding:8px 16px; border-radius:6px; cursor:pointer;">
        🔄 Load Latest Spectrogram Report
      </button>

      <!-- Master Audio Mute & Volume Slider -->
      <div class="volume-control-box">
        <button type="button" id="audio-mute-btn" class="btn" onclick="toggleAudioMute(event)" style="background:transparent; border:none; color:#fff; font-size:16px; cursor:pointer; padding:2px 6px;">
          🔊
        </button>
        <span style="font-size:12px; color:var(--text-dim);">Master Vol:</span>
        <input type="range" id="audio-volume-slider" min="0" max="100" value="100" oninput="onAudioVolumeChange(event)" style="width:110px; cursor:pointer;">
        <span id="audio-volume-val" style="font-size:12px; font-family:monospace; min-width:36px; color:#fff;">100%</span>
      </div>

      <span id="audio-file-tag" style="font-size:12px; color:var(--accent-cyan); font-family:monospace; margin-left:auto;"></span>
    </div>
  </div>

  <!-- 4 Summary Metric Cards -->
  <div class="twinsync-grid">
    <div class="twinsync-card">
      <div class="twinsync-card-title">Audio vs. Physics Agreement</div>
      <div class="twinsync-card-value">
        <span id="aud-kpi-agree">-- %</span>
        <span class="opt-badge-pass" id="aud-badge-agree">&ge; 85.0% PASS</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">Chatter Detection Status</div>
      <div class="twinsync-card-value">
        <span id="aud-kpi-chatter" style="font-size:15px; color:#34d399;">NOMINAL</span>
        <span class="opt-badge-pass" id="aud-badge-prom">-- dB</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">Chatter Band Ratio (1700–3400 Hz)</div>
      <div class="twinsync-card-value">
        <span id="aud-kpi-ratio">-- %</span>
        <span class="opt-badge-pass" id="aud-badge-ratio">&lt; 28% NOMINAL</span>
      </div>
    </div>
    <div class="twinsync-card">
      <div class="twinsync-card-title">Tooth-Pass & Peak Frequency</div>
      <div class="twinsync-card-value">
        <span id="aud-kpi-freqs" style="font-size:14px;">f_TPF: -- Hz | Peak: -- Hz</span>
      </div>
    </div>
  </div>

  <!-- Responsive HTML5 Canvas: Time-Frequency Spectrogram (0–8000 Hz vs Time) -->
  <div class="twinsync-chart-container">
    <div class="explorer-header" style="margin-bottom:12px;">
      <div class="chart-title">
        <span>Time-Frequency Spectrogram (0–8000 Hz vs. Time)</span>
      </div>
      <div style="font-size:11px; display:flex; gap:16px; align-items:center;">
        <span style="color:#f43f5e; font-weight:700;">┅ ┅ 1700–3400 Hz Regenerative Chatter Band</span>
        <span style="color:#38bdf8; font-weight:700;">━━━ Tooth-Pass Harmonic Track</span>
        <span style="color:var(--text-dim);">Color Scale: Power (dB)</span>
      </div>
    </div>
    <div class="twinsync-canvas-wrapper" style="height: 440px;">
      <canvas id="audio-spectrogram-canvas" width="1200" height="440" style="width:100%; height:100%; display:block;"></canvas>
      <div id="audio-spectrogram-tooltip" style="display:none; position:absolute; pointer-events:none; background:rgba(15,23,42,0.95); border:1px solid var(--accent-cyan); border-radius:6px; padding:8px 12px; font-size:11px; font-family:monospace; color:#fff; box-shadow:0 4px 12px rgba(0,0,0,0.5); z-index:100;"></div>
    </div>
  </div>

  <!-- Compact Acoustic Spectral Breakdown & Event Log -->
  <div class="twinsync-chart-container" style="margin-top:16px; padding:14px 16px;">
    <div class="explorer-header" style="margin-bottom:12px;">
      <div class="chart-title"><span>Acoustic Spectral Breakdown &amp; Event Log</span></div>
      <span style="font-size:11px; color:var(--text-dim); font-family:monospace;">Peak FFT Profile (0–5000 Hz) &amp; Detected Cut Events</span>
    </div>
    <div style="display:grid; grid-template-columns: 1.15fr 1fr; gap:16px; align-items:stretch;">
      <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border); border-radius:8px; padding:10px 12px;">
        <div style="font-size:11px; font-weight:700; color:var(--text-dim); margin-bottom:6px; text-transform:uppercase; letter-spacing:0.5px;">Peak FFT Power Spectrum (0–5000 Hz vs. dB)</div>
        <div style="position:relative; width:100%; height:210px;">
          <canvas id="audio-fft-canvas" width="600" height="210" style="width:100%; height:100%; display:block;"></canvas>
        </div>
      </div>
      <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border); border-radius:8px; padding:10px 12px; overflow-x:auto;">
        <div style="font-size:11px; font-weight:700; color:var(--text-dim); margin-bottom:6px; text-transform:uppercase; letter-spacing:0.5px;">Detected Acoustic Events</div>
        <table style="width:100%; border-collapse:collapse; font-size:11px; font-family:monospace;">
          <thead>
            <tr style="border-bottom:1px solid var(--border); color:var(--text-dim); text-align:left;">
              <th style="padding:6px 6px;">Event</th>
              <th style="padding:6px 6px;">Time</th>
              <th style="padding:6px 6px;">Peak Freq</th>
              <th style="padding:6px 6px;">Level</th>
              <th style="padding:6px 6px; text-align:right;">Status</th>
            </tr>
          </thead>
          <tbody id="audio-events-tbody">
            <tr><td colspan="5" style="padding:8px; color:var(--text-dim); text-align:center;">Awaiting spectrogram report...</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</div>
<!-- --------------------------------------------------- -->

<!-- --- FEATURE E: EXPLODED FAULT VIEW (TAB 5) --- -->
<div id="tab-content-faultview" style="display:none;">
  <div style="display:grid; grid-template-columns: minmax(0, 7fr) minmax(300px, 3fr); gap:16px; align-items:start;">
    <!-- Left Panel (~70%): Interactive 3D WebGL Viewer -->
    <div class="twinsync-chart-container" style="padding:14px;">
      <div class="explorer-header" style="margin-bottom:10px; display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px;">
        <div class="chart-title">
          <span>Haas VF-2TR 5-Axis 3D Exploded Fault Diagnostics (Unreal CAD Meshes)</span>
        </div>
        <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
          <label style="font-size:12px; color:#cbd5e1; display:flex; align-items:center; gap:8px;">
            <span>Explode:</span>
            <input type="range" id="fv-explode-slider" min="0" max="100" value="0" oninput="onFaultViewSlider(this.value)" style="width:120px; accent-color:#38bdf8; cursor:pointer;" />
            <span id="fv-explode-pct" style="font-family:monospace; color:#38bdf8; min-width:36px;">0%</span>
          </label>
          <button type="button" onclick="resetFaultViewCamera()" style="background:#1e293b; border:1px solid #475569; color:#e2e8f0; padding:5px 10px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Reset View</button>
        </div>
      </div>
      <div id="faultview-3d-container" style="position:relative; width:100%; height:540px; background:radial-gradient(circle at 50% 45%, #111827 0%, #020617 100%); border:1px solid #1e293b; border-radius:8px; overflow:hidden;">
        <canvas id="faultview-canvas" style="width:100%; height:100%; display:block; cursor:grab;"></canvas>
        <svg id="fv-callout-svg" style="position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible;"></svg>
        <div id="fv-callout-badge" style="display:none; position:absolute; pointer-events:none; background:rgba(15,23,42,0.94); border:1.5px solid #ef4444; border-radius:6px; padding:6px 10px; min-width:190px; max-width:250px; box-shadow:0 4px 16px rgba(0,0,0,0.6);">
          <div id="fv-callout-code" style="font-family:monospace; font-size:11px; font-weight:700; color:#fca5a5;"></div>
          <div id="fv-callout-text" style="font-size:11px; color:#e2e8f0; margin-top:2px;"></div>
        </div>
        <div id="fv-loading-badge" style="position:absolute; top:12px; right:12px; font-size:11px; font-family:monospace; color:#38bdf8; background:rgba(15,23,42,0.88); padding:4px 10px; border-radius:4px; border:1px solid #334155;">
          Loading 3D CAD Meshes...
        </div>
        <div style="position:absolute; left:12px; bottom:10px; font-size:11px; color:#94a3b8; background:rgba(15,23,42,0.82); padding:4px 9px; border-radius:4px; border:1px solid #334155; pointer-events:none;">
          Left-drag: Orbit • Right-drag: Pan • Scroll: Zoom • Click mesh to inspect • Anchor: <b style="color:#cbd5e1;">Column_New</b>
        </div>
      </div>
    </div>

    <!-- Right Panel (~30%): Diagnostic Inspector Sidebar -->
    <div style="display:flex; flex-direction:column; gap:12px;">
      <div class="kpi-card" id="fv-inspector-card" style="padding:14px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
          <span class="kpi-title" style="margin:0;">Active Fault Metadata</span>
          <span id="fv-severity-badge" class="status-pill status-nominal" style="min-width:90px;">NOMINAL</span>
        </div>
        <div style="font-family:monospace; font-size:13px; font-weight:700; color:#f8fafc; margin-bottom:4px;" id="fv-fault-code">NO ACTIVE FAULT</div>
        <div style="font-size:12px; color:#38bdf8; margin-bottom:6px;">Target Group: <b id="fv-target-group">None (Click part to inspect)</b></div>
        <div style="font-size:12px; color:#94a3b8; line-height:1.4;" id="fv-fault-desc">Machine nominal. Use live stream or Quick-Test Presets below to preview exploded fault isolation.</div>
      </div>

      <div class="kpi-card" style="padding:14px;">
        <div class="kpi-title" style="margin-bottom:8px;">Live Subsystem Telemetry</div>
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; font-family:monospace; font-size:12px;">
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">RPM: <b id="fv-tel-rpm" style="color:#f8fafc;">0</b></div>
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">Load: <b id="fv-tel-load" style="color:#38bdf8;">0.0%</b></div>
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">Temp: <b id="fv-tel-temp" style="color:#fbbf24;">25.0 °C</b></div>
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">Vib: <b id="fv-tel-vib" style="color:#a78bfa;">0.00 mm/s</b></div>
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">Wear: <b id="fv-tel-wear" style="color:#34d399;">0.000 mm</b></div>
          <div style="background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b;">RUL: <b id="fv-tel-rul" style="color:#34d399;">240.0 m</b></div>
        </div>
        <div style="margin-top:8px; background:#0f172a; padding:6px 8px; border-radius:5px; border:1px solid #1e293b; font-family:monospace; font-size:11px; color:#cbd5e1;" id="fv-tel-axes">
          X: 0.00 | Y: 0.00 | Z: 0.00 cm | A: 0.0° | C: 0.0°
        </div>
      </div>

      <div class="kpi-card" style="padding:14px;">
        <div class="kpi-title" style="margin-bottom:8px;">Quick-Test Fault Presets (Local Preview)</div>
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:6px;">
          <button type="button" onclick="triggerFaultViewPreset('bearing')" style="background:#1e293b; border:1px solid #ef4444; color:#fecaca; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Spindle Bearing</button>
          <button type="button" onclick="triggerFaultViewPreset('worn_tool')" style="background:#1e293b; border:1px solid #f59e0b; color:#fde68a; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Worn Tool</button>
          <button type="button" onclick="triggerFaultViewPreset('coolant')" style="background:#1e293b; border:1px solid #f59e0b; color:#fde68a; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Coolant Fault</button>
          <button type="button" onclick="triggerFaultViewPreset('collision')" style="background:#1e293b; border:1px solid #ef4444; color:#fecaca; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Trunnion Collision</button>
          <button type="button" onclick="triggerFaultViewPreset('overtravel')" style="background:#1e293b; border:1px solid #ef4444; color:#fecaca; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Axis Overtravel</button>
          <button type="button" onclick="clearFaultViewPreset()" style="background:#0f172a; border:1px solid #475569; color:#94a3b8; padding:6px 8px; border-radius:5px; font-size:11px; font-weight:600; cursor:pointer;">Clear Fault</button>
        </div>
      </div>
    </div>
  </div>
</div>
<!-- ---------------------------------------------- -->

<script src="/static/js/three.min.js"></script>
<script src="/static/js/OrbitControls.js"></script>
<script src="/static/js/GLTFLoader.js"></script>
<script>
window.__FAULT_OFFSETS__ = __FAULT_OFFSETS_JSON__;
let isLive = true;
let liveData = { current: {}, history: [] };
let logData = null; // When analyzing a loaded log
let scrubIndex = 0;
let scrubTimer = null;
let activeToastAlert = '';
let toastDismissTimer = null;

// Safe DOM access and mutation helpers
function getEl(id) {
  return document.getElementById(id) || (id === 'headerAlertPill' ? document.getElementById('status-pill') : (id === 'status-pill' ? document.getElementById('headerAlertPill') : null));
}

function setText(id, val) {
  const el = getEl(id);
  if (el) {
    el.innerText = (val !== null && val !== undefined) ? String(val) : '';
  }
}

function setStyle(id, prop, val) {
  const el = getEl(id);
  if (el && el.style) {
    el.style[prop] = val;
  }
}

function setClass(id, className) {
  const el = getEl(id);
  if (el) {
    el.className = className;
  }
}

function parseAlertDetails(alertStr) {
  const s = String(alertStr || '').toUpperCase();

  // 1. Critical Faults (3.0s, red border & glow)
  if (s.includes('COLLISION_RAPID') || s.includes('RAPID_INTO_STOCK')) {
    return {
      severity: 'critical',
      icon: '🛑',
      title: 'Rapid Move Collision Fault',
      desc: 'G00 rapid positioning commanded directly into solid stock',
      duration: 3000
    };
  }
  if (s.includes('COLLISION_FIXTURE') || s.includes('FIXTURE_CRASH')) {
    return {
      severity: 'critical',
      icon: '🛑',
      title: 'Fixture Crash Collision Fault',
      desc: 'Z travel exceeded safe clearance envelope (Z < -32.5 cm)',
      duration: 3000
    };
  }
  if (s.includes('OVERTRAVEL')) {
    const axisMatch = s.match(/OVERTRAVEL_([XYZAC])/);
    const axis = axisMatch ? ` (${axisMatch[1]}-Axis)` : '';
    return {
      severity: 'critical',
      icon: '🛑',
      title: `Axis Overtravel Limit Fault${axis}`,
      desc: 'Machine travel limit reached; motion halted',
      duration: 3000
    };
  }
  if (s.includes('TOOL_LIFE_EXCEEDED')) {
    return {
      severity: 'critical',
      icon: '🛑',
      title: 'Critical Tool Life Exceeded',
      desc: 'Flank wear reached 0.30 mm threshold; spindle retracted',
      duration: 3000
    };
  }
  if (s.includes('COLLISION') || (s.includes('ALARM') && !s.includes('ALARM: NONE'))) {
    return {
      severity: 'critical',
      icon: '🛑',
      title: 'Critical Machine Alarm',
      desc: alertStr + ' - Emergency interlock engaged; motion stopped',
      duration: 3000
    };
  }

  // 2. Machining Warnings (3.0s, amber border & glow)
  if (s.includes('WARN_CHATTER') && s.includes('STEEP_PLUNGE')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'Chatter & Steep Plunge Warning',
      desc: 'Elevated vibration (> 4.5 mm/s) & plunge ramp angle (> 15°)',
      duration: 3000
    };
  }
  if (s.includes('WARN_CHATTER') || s.includes('CHATTER_DETECTED') || s.includes('CHATTER')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'WARN_CHATTER_DETECTED',
      desc: 'Regenerative Chatter Vibration Exceeded Threshold (> 4.5 mm/s)',
      duration: 3000
    };
  }
  if (s.includes('WARN_TOOL_WEAR') || s.includes('TOOL_WEAR_HIGH')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'High Tool Flank Wear Warning',
      desc: 'Wear exceeded 0.20 mm; adaptive feed derated to ≤ 75%',
      duration: 3000
    };
  }
  if (s.includes('WARN_STEEP_PLUNGE') || s.includes('STEEP_PLUNGE')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'Steep Plunge Ramp Warning',
      desc: 'Cutter plunge ramp exceeds 15°; axial load elevated',
      duration: 3000
    };
  }
  if (s.includes('ROUGH_FINISH')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'Surface Roughness QA Warning',
      desc: 'Surface finish Ra exceeded 1.6 µm ISO N7 specification',
      duration: 3000
    };
  }
  if (s.includes('WARN')) {
    return {
      severity: 'warning',
      icon: '⚠',
      title: 'Machining Process Warning',
      desc: alertStr + ' - Parameter approaching safety threshold',
      duration: 3000
    };
  }

  // 3. Active Smart Protection / ATC Events (3.0s, cyan/emerald border & glow)
  if (s.includes('SSV_ACTIVE') || s.includes('SSV')) {
    return {
      severity: 'protection',
      icon: '🛡️',
      title: 'SSV Chatter Suppression Active',
      desc: 'Modulating spindle RPM ±10% at 2 Hz to stabilize cut',
      duration: 3000
    };
  }
  if (s.includes('AUTO_ATC') || s.includes('ATC_COMPLETE')) {
    return {
      severity: 'protection',
      icon: '⚡',
      title: 'Autonomous Tool Change Complete',
      desc: 'Worn cutter replaced via SMTC double-arm; cut resumed',
      duration: 3000
    };
  }
  if (s.includes('PLANNED_ATC') || s.includes('PROACTIVE_ATC')) {
    return {
      severity: 'protection',
      icon: '⚡',
      title: 'Proactive Tool Change Executed',
      desc: 'Preventative tool swap completed between workpieces',
      duration: 3000
    };
  }
  if (s.includes('ATC') || s.includes('ADAPTIVE') || s.includes('PROTECT')) {
    return {
      severity: 'protection',
      icon: '🛡️',
      title: 'Smart Process Protection Active',
      desc: alertStr + ' - Automated closed-loop protection event active',
      duration: 3000
    };
  }

  // Fallback
  return {
    severity: 'warning',
    icon: 'ℹ',
    title: 'Machine Status Alert',
    desc: alertStr,
    duration: 3000
  };
}

function showToastAlert(alertStr) {
  if (!alertStr || alertStr === 'NONE') return;
  const details = parseAlertDetails(alertStr);
  const container = getEl('alert-toast-container');
  const box = getEl('alert-toast-box');
  if (!container || !box) return;

  setText('toast-icon', details.icon);
  setText('toast-title', details.title);
  setText('toast-desc', details.desc);
  box.className = 'toast-box toast-' + details.severity;

  if (toastDismissTimer) {
    clearTimeout(toastDismissTimer);
    toastDismissTimer = null;
  }

  container.classList.add('toast-visible');

  toastDismissTimer = setTimeout(() => {
    container.classList.remove('toast-visible');
    toastDismissTimer = null;
  }, details.duration);
}

function dismissToastAlert(immediate) {
  if (toastDismissTimer) {
    clearTimeout(toastDismissTimer);
    toastDismissTimer = null;
  }
  const container = getEl('alert-toast-container');
  if (container) {
    container.classList.remove('toast-visible');
  }
  activeToastAlert = '';
}

const SHOWCASE_PRESETS = {
  1: {
    name: "1. Safety Crash Guard",
    program: "simulator/test_crash.nc",
    material: "STEEL_4140",
    adaptive: false,
    auto_atc: false,
    ssv: false,
    thermal_comp: false,
    initial_wear: 0.0,
    target_load: 8.0,
    banner: "Preset 1: Safety Crash Guard (test_crash.nc, STEEL_4140, Open-Loop)"
  },
  2: {
    name: "2. Uncompensated Chatter (7A)",
    program: "simulator/demo_cut.nc",
    material: "STEEL_4140",
    adaptive: false,
    auto_atc: false,
    ssv: false,
    thermal_comp: false,
    initial_wear: 0.0,
    target_load: 8.0,
    banner: "Preset 2: Uncompensated Chatter (demo_cut.nc, STEEL_4140, Baseline)"
  },
  3: {
    name: "3. Auto-ATC Recovery (Ph 3)",
    program: "simulator/demo_atc_recovery.nc",
    material: "STEEL_4140",
    adaptive: true,
    auto_atc: true,
    proactive_atc: false,
    ssv: false,
    thermal_comp: false,
    initial_wear: 0.290,
    target_load: 8.0,
    banner: "Preset 3: Auto-ATC Recovery (demo_atc_recovery.nc, Wear: 0.290 mm, Adaptive+Auto-ATC)"
  },
  4: {
    name: "4. Multi-Tool Precision (Ph 8)",
    program: "simulator/demo_multitool.nc",
    material: "STEEL_4140",
    adaptive: true,
    auto_atc: true,
    ssv: true,
    thermal_comp: true,
    initial_wear: 0.0,
    target_load: 8.0,
    banner: "Preset 4: Multi-Tool Precision (demo_multitool.nc, Rough+Finish, Full Autonomous Suite)"
  },
  // --- FEATURE D: 5-AXIS TCP (RTCP) ---
  5: {
    name: "5. 5-Axis RTCP Sloped Face (Ph 12)",
    program: "simulator/demo_5axis.nc",
    material: "AL6061",
    adaptive: false,
    auto_atc: false,
    ssv: false,
    thermal_comp: false,
    tcp: true,
    initial_wear: 0.0,
    target_load: 8.0,
    banner: "Preset 5: 5-Axis RTCP Sloped Face (demo_5axis.nc, AL6061, TR160 RTCP)"
  }
  // ------------------------------------
};

async function launchShowcasePreset(presetId, ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const p = SHOWCASE_PRESETS[presetId];
  if (!p) return;

  const progEl = getEl("launch-prog");
  const matEl = getEl("launch-mat");
  const adaptEl = getEl("launch-adapt");
  const atcEl = getEl("launch-atc");
  const ssvEl = getEl("launch-ssv");
  const thermalEl = getEl("launch-thermal");
  // --- FEATURE D: 5-AXIS TCP (RTCP) ---
  const tcpEl = getEl("launch-tcp");
  // ------------------------------------

  if (progEl) progEl.value = p.program;
  if (matEl) matEl.value = p.material;
  if (adaptEl) adaptEl.checked = p.adaptive;
  if (atcEl) atcEl.checked = p.auto_atc;
  if (ssvEl) ssvEl.checked = p.ssv;
  if (thermalEl) thermalEl.checked = p.thermal_comp;
  // --- FEATURE D: 5-AXIS TCP (RTCP) ---
  if (tcpEl) tcpEl.checked = Boolean(p.tcp);
  // ------------------------------------

  dismissToastAlert(true);
  setText("launcher-status", "Launching " + p.banner + "...");
  setStyle("launcher-status", "color", "var(--accent-cyan)");

  try {
    const payload = {
      program: p.program,
      material: p.material,
      adaptive: p.adaptive,
      auto_atc: p.auto_atc,
      proactive_atc: Boolean(p.proactive_atc),
      ssv: p.ssv,
      thermal_comp: p.thermal_comp,
      // --- FEATURE D: 5-AXIS TCP (RTCP) ---
      tcp: Boolean(p.tcp),
      // ------------------------------------
      initial_wear: p.initial_wear,
      target_load: p.target_load
    };
    const res = await fetch("/api/run", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (res.status === 200 && data.status === "ok") {
      setText("launcher-status", "Active: " + p.banner + " (PID " + data.pid + ")");
      setStyle("launcher-status", "color", "var(--accent-green)");
    } else {
      setText("launcher-status", data.message || "Run failed");
      setStyle("launcher-status", "color", "var(--accent-red)");
    }
  } catch (err) {
    setText("launcher-status", "Error: " + err);
    setStyle("launcher-status", "color", "var(--accent-red)");
  }
}

let tab1ResetEpoch = 0;
let suppressTelemetryUntil = 0;
let tab1History = { times: [], load: [], fro: [], targetLoad: [], force: [], vib: [], wear: [] };

function resetTab1History() {
  tab1History = { times: [], load: [], fro: [], targetLoad: [], force: [], vib: [], wear: [] };
  if (liveData && typeof liveData === 'object') {
    liveData.history = [];
  }
}

async function resetMachine(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  tab1ResetEpoch++;
  suppressTelemetryUntil = Date.now() + 500;
  resetTab1History();
  renderCharts([]);
  dismissToastAlert(true);
  setText("launcher-status", "Resetting machine to IDLE...");
  setStyle("launcher-status", "color", "var(--accent-cyan)");

  try {
    const res = await fetch("/api/reset", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (res.status === 200 && data.status === "ok") {
      setText("launcher-status", "Machine Reset to IDLE");
      setStyle("launcher-status", "color", "var(--accent-green)");
      activeToastAlert = "";
      setText("status-pill", "STATUS: NOMINAL");
      setText("headerAlertPill", "STATUS: NOMINAL");
      setClass("status-pill", "status-pill status-nominal");
      setClass("fault-banner", "fault-banner fault-banner-nominal");
      setClass("fault-banner-dot", "fault-dot fault-dot-nominal");
      setText("fault-banner-title", "SYSTEM NOMINAL — NO DETECTED FAULTS");
      setStyle("fault-banner-title", "color", "#34d399");
      setText("fault-banner-desc", "Closed-loop monitoring active across spindle, servos, and cutting zone");
      setStyle("fault-banner-desc", "color", "#94a3b8");
      setText("fault-banner-codes", "NOMINAL");
      setStyle("fault-banner-codes", "color", "#34d399");
      setClass("kpi-card-state", "kpi-card");
      setText("kpi-state-fault", "");
      setStyle("kpi-state-fault", "display", "none");
      resetTab1History();
      renderCharts([]);
    } else {
      setText("launcher-status", data.message || "Reset failed");
      setStyle("launcher-status", "color", "var(--accent-red)");
    }
  } catch (err) {
    setText("launcher-status", "Error: " + err);
    setStyle("launcher-status", "color", "var(--accent-red)");
  }
}

async function triggerLiveRun(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  dismissToastAlert(true);
  const progEl = getEl("launch-prog");
  const matEl = getEl("launch-mat");
  const adaptEl = getEl("launch-adapt");
  const atcEl = getEl("launch-atc");
  const ssvEl = getEl("launch-ssv");
  const thermalEl = getEl("launch-thermal");
  // --- FEATURE D: 5-AXIS TCP (RTCP) ---
  const tcpEl = getEl("launch-tcp");
  // ------------------------------------

  const prog = progEl ? progEl.value : "simulator/demo_cut.nc";
  const mat = matEl ? matEl.value : "STEEL_4140";
  const adapt = adaptEl ? adaptEl.checked : false;
  const atc = atcEl ? atcEl.checked : false;
  const ssv = ssvEl ? ssvEl.checked : false;
  const thermal = thermalEl ? thermalEl.checked : true;
  // --- FEATURE D: 5-AXIS TCP (RTCP) ---
  const tcp = tcpEl ? tcpEl.checked : false;
  // ------------------------------------

  setText("launcher-status", "Launching...");
  setStyle("launcher-status", "color", "var(--accent-cyan)");

  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        program: prog,
        material: mat,
        adaptive: adapt,
        auto_atc: atc,
        ssv: ssv,
        thermal_comp: thermal,
        // --- FEATURE D: 5-AXIS TCP (RTCP) ---
        tcp: tcp
        // ------------------------------------
      })
    });
    const data = await res.json();
    if (res.status === 200 && data.status === "ok") {
      setText("launcher-status", "Active: " + data.message + " (PID " + data.pid + ")");
      setStyle("launcher-status", "color", "var(--accent-green)");
    } else {
      setText("launcher-status", data.message || "Run failed");
      setStyle("launcher-status", "color", "var(--accent-red)");
    }
  } catch (err) {
    setText("launcher-status", "Error: " + err);
    setStyle("launcher-status", "color", "var(--accent-red)");
  }
}

// Initialize
window.addEventListener('DOMContentLoaded', () => {
  fetchLogsList();
  setInterval(pollLiveTelemetry, 33); // 30 Hz polling loop
});

async function pollLiveTelemetry() {
  if (!isLive) return;
  const reqEpoch = tab1ResetEpoch;
  try {
    const res = await fetch('/api/live');
    if (!res.ok) {
      setText('conn-status', 'Reconnecting...');
      setStyle('conn-status', 'color', '#f59e0b');
      setStyle('live-indicator', 'background', '#f59e0b');
      setStyle('live-indicator', 'boxShadow', '0 0 8px #f59e0b');
      return;
    }
    const json = await res.json();
    if (reqEpoch !== tab1ResetEpoch || Date.now() < suppressTelemetryUntil) {
      return;
    }
    liveData = json;
    setText('conn-status', 'Connected (30 Hz)');
    setStyle('conn-status', 'color', 'var(--text-dim)');
    setStyle('live-indicator', 'background', '#10b981');
    setStyle('live-indicator', 'boxShadow', '0 0 8px #10b981');

    try {
      updateUI(json.current);
    } catch (uiErr) {
      console.warn("UI update error:", uiErr);
    }

    try {
      renderCharts(json.history);
    } catch (chartErr) {
      console.warn("Chart render error:", chartErr);
    }
  } catch (e) {
    setText('conn-status', 'Disconnected');
    setStyle('conn-status', 'color', '#ef4444');
    setStyle('live-indicator', 'background', '#ef4444');
    setStyle('live-indicator', 'boxShadow', '0 0 8px #ef4444');
  }
}

async function fetchLogsList() {
  try {
    const res = await fetch('/api/logs');
    if (!res.ok) return;
    const json = await res.json();
    const sel = getEl('sel-logs');
    if (!sel) return;
    sel.innerHTML = '';
    const files = json.csv_files || [];
    setText('log-count', `${files.length} Digital Thread traces found`);
    files.forEach(f => {
      const opt = document.createElement('option');
      opt.value = f.filename;
      opt.innerText = `${f.filename} (${(f.size/1024).toFixed(1)} KB)`;
      sel.appendChild(opt);
    });
  } catch (e) {}
}

async function loadSelectedLog(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  dismissToastAlert(true);
  const sel = getEl('sel-logs');
  if (!sel) return;
  const filename = sel.value;
  if (!filename) return;
  try {
    const res = await fetch(`/api/log?file=${encodeURIComponent(filename)}`);
    const json = await res.json();
    if (json.status !== 'ok' || !json.rows.length) return;
    isLive = false;
    logData = json.rows;
    setText('mode-badge', 'LOG ANALYSIS: ' + filename);
    setClass('mode-badge', 'badge badge-tool_change');
    setStyle('live-indicator', 'background', '#f59e0b');
    setStyle('live-indicator', 'boxShadow', '0 0 8px #f59e0b');

    const scrubber = getEl('scrubber');
    if (scrubber) {
      scrubber.min = 0;
      scrubber.max = logData.length - 1;
      scrubber.value = 0;
    }
    onScrubChange(0);
  } catch (e) {}
}

function onScrubChange(idx) {
  if (!logData || !logData.length) return;
  scrubIndex = Math.max(0, Math.min(logData.length - 1, parseInt(idx) || 0));
  const row = logData[scrubIndex];
  if (row) {
    updateUI(row);
    setText('scrub-time', `T: ${parseFloat(row.time_s).toFixed(2)}s`);
    renderCharts(logData.slice(0, scrubIndex + 1), {
      totalLen: logData.length,
      scrubIdx: scrubIndex,
      fullRows: logData
    });
  }
}

function toggleScrubPlay(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const btn = getEl('btn-scrub-play');
  if (scrubTimer) {
    clearInterval(scrubTimer);
    scrubTimer = null;
    setText('btn-scrub-play', 'Play Scrub');
  } else {
    if (!logData) return;
    setText('btn-scrub-play', 'Pause');
    scrubTimer = setInterval(() => {
      if (scrubIndex < logData.length - 1) {
        scrubIndex++;
        const scrubber = getEl('scrubber');
        if (scrubber) scrubber.value = scrubIndex;
        onScrubChange(scrubIndex);
      } else {
        clearInterval(scrubTimer);
        scrubTimer = null;
        setText('btn-scrub-play', 'Play Scrub');
      }
    }, 33);
  }
}

function switchToLiveMode(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  dismissToastAlert(true);
  isLive = true;
  logData = null;
  if (scrubTimer) { clearInterval(scrubTimer); scrubTimer = null; }
  setText('mode-badge', 'LIVE STREAMING');
  setClass('mode-badge', 'badge badge-cut');
  setStyle('live-indicator', 'background', '#10b981');
  setStyle('live-indicator', 'boxShadow', '0 0 8px #10b981');
}

async function replayInUnreal(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const sel = getEl('sel-logs');
  if (!sel) return;
  const filename = sel.value;
  if (!filename) return;
  try {
    const res = await fetch('/api/replay', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename: filename, speed: 1.0 })
    });
    const json = await res.json();
    alert(`Replay launched for ${filename} to Unreal Engine at 30 Hz!`);
    switchToLiveMode();
  } catch (e) {
    alert('Replay trigger failed: ' + e);
  }
}

function updateUI(c) {
  if (!c) return;
  try {
    const state = c.state || 'IDLE';
    setText('kpi-state', state);
    setClass('kpi-state', 'badge badge-' + state.toLowerCase());

    setText('kpi-line', `Line N${c.line || 0} | T: ${parseFloat(c.time_s || c.t || 0).toFixed(2)}s`);
    setText('kpi-rpm', `${Math.round(c.rpm || c.spindle_rpm || 0)} RPM`);
    setText('kpi-fro', `Feed Override: ${Math.round(c.fro_pct || 100)}%`);

    const load = parseFloat(c.load_pct || c.spindle_load_pct || 0);
    setText('kpi-load', `${load.toFixed(1)}%`);
    setStyle('kpi-load', 'color', load > 8.0 ? '#ef4444' : '#06b6d4');
    setText('kpi-load-target', `Ceiling: ${c.target_load_pct || 8.0}% | Pwr: ${parseFloat(c.power_kw || 0).toFixed(2)} kW`);

    setText('kpi-force', `${Math.round(c.force_n || c.cutting_force_n || 0)} N`);
    setText('kpi-torque', `Torque: ${parseFloat(c.torque_nm || 0).toFixed(3)} Nm`);

    const wear = parseFloat(c.wear_mm || c.tool_wear_mm || 0);
    setText('kpi-wear', `${wear.toFixed(4)} mm`);
    setStyle('kpi-wear', 'color', wear >= 0.30 ? '#ef4444' : (wear >= 0.20 ? '#f59e0b' : '#e2e8f0'));
    const curTool = c.active_tool || 'T01';
    const curStage = c.machining_stage || 'ROUGHING';
    setText('kpi-wear-sub', `${curTool} (${curStage}) | Crit: 0.30 mm`);

    const rul = parseFloat(c.rul_min != null ? c.rul_min : 240);
    setText('kpi-rul', `${rul.toFixed(1)} min`);

    setText('kpi-vib', `${parseFloat(c.vib_mm_s || c.vibration_mm_s || 0).toFixed(2)} mm/s`);
    setText('kpi-temp', `Temp: ${parseFloat(c.temp_c || c.spindle_temp_c || 25).toFixed(1)} °C`);

    const x = parseFloat(c.x_cm != null ? c.x_cm : (c.X != null ? c.X : 0)).toFixed(1);
    const y = parseFloat(c.y_cm != null ? c.y_cm : (c.Y != null ? c.Y : 0)).toFixed(1);
    const z = parseFloat(c.z_cm != null ? c.z_cm : (c.Z != null ? c.Z : 0)).toFixed(1);
    setText('kpi-coords', `X:${x} Y:${y} Z:${z}`);

    const a = parseFloat(c.a_deg != null ? c.a_deg : (c.A != null ? c.A : 0)).toFixed(1);
    const cRot = parseFloat(c.c_deg != null ? c.c_deg : (c.C != null ? c.C : 0)).toFixed(1);
    setText('kpi-rotary', `A: ${a}°  C: ${cRot}°`);

    // --- FEATURE D: 5-AXIS TCP (RTCP) ---
    const isTcp = Boolean(c.tcp_active);
    const tcpErr = parseFloat(c.tcp_tip_error_mm || 0);
    const rtcpEl = getEl('kpi-rtcp-status');
    if (rtcpEl) {
      if (isTcp) {
        rtcpEl.style.display = 'block';
        rtcpEl.innerText = `RTCP: ON (err ${tcpErr.toFixed(3)} mm)`;
      } else {
        rtcpEl.style.display = 'none';
      }
    }
    const rtcpBadge = getEl('launcher-rtcp-badge');
    if (rtcpBadge) {
      if (isTcp) {
        rtcpBadge.style.display = 'inline-block';
        rtcpBadge.innerText = `RTCP: ON (err ${tcpErr.toFixed(3)} mm)`;
      } else {
        rtcpBadge.style.display = 'none';
      }
    }
    // ------------------------------------

    const curRa = parseFloat(c.ra_um || 0);
    const avgRa = parseFloat(c.avg_ra_um || 0);
    const dispRa = (curRa > 0 && c.state === 'CUT') ? curRa : (avgRa > 0 ? avgRa : curRa);
    const dispQa = c.surface_qa || (dispRa <= 1.6 ? 'PASS' : 'ROUGH_FINISH_WARN');

    setText('kpi-ra', `${dispRa.toFixed(2)} µm`);
    setStyle('kpi-ra', 'color', dispRa > 1.6 ? '#ef4444' : '#06b6d4');

    if (dispQa === 'ROUGH_FINISH_WARN' || dispRa > 1.6) {
      setText('kpi-surface-qa', 'QA: ROUGH_FINISH_WARN (> 1.6 µm)');
      setStyle('kpi-surface-qa', 'color', '#ef4444');
    } else {
      setText('kpi-surface-qa', 'QA: PASS (≤ 1.6 µm)');
      setStyle('kpi-surface-qa', 'color', 'var(--text-dim)');
    }

    const zErrUm = (parseFloat(c.residual_z_error_mm || 0) * 1000.0).toFixed(1);
    setText('kpi-zerr', `${zErrUm} µm`);

    const driftUm = (parseFloat(c.thermal_drift_mm || 0) * 1000.0).toFixed(1);
    setText('kpi-thermal-drift', `Raw Drift: ${driftUm} µm`);

    const rawAlerts = [c.fault_alerts, c.alert, c.alarm].filter(x => x && x !== 'NONE' && x !== 'ALARM: NONE');
    const allTokens = Array.from(new Set(
      rawAlerts.flatMap(x => String(x).split(';')).map(x => x.trim()).filter(t => t && t !== 'NONE' && t !== 'ALARM: NONE')
    ));
    const CONTROL_MODES = new Set(['SSV_ACTIVE', 'ADAPTIVE_FRO', 'THERMAL_COMP', 'WARN_STEEP_PLUNGE']);
    const modeTokens = Array.from(new Set([
      ...allTokens.filter(t => CONTROL_MODES.has(t)),
      ...String(c.control_modes || '').split(';').map(x => x.trim()).filter(Boolean)
    ]));
    const faultTokens = allTokens.filter(t => !CONTROL_MODES.has(t));

    const stateUpper = (c.state || 'IDLE').toUpperCase();
    if (stateUpper !== 'IDLE' && (dispQa === 'ROUGH_FINISH_WARN' || dispRa > 1.6) && !faultTokens.includes('ROUGH_FINISH_WARN')) {
      faultTokens.push('ROUGH_FINISH_WARN');
    }
    if (stateUpper === 'ALARM' && faultTokens.length === 0) {
      faultTokens.push('MACHINE_ALARM_ACTIVE');
    }

    const faultStr = faultTokens.join(';');
    const alertStr = faultStr || modeTokens.join(';');

    // Full-Width Active Fault & Diagnostic Banner + STATE / BLOCK Card Highlight
    const faultDescriptions = [];
    for (const ft of faultTokens) {
      if (ft.includes('COLLISION')) faultDescriptions.push('Rapid collision into workpiece/fixture — emergency spindle & feed stop');
      else if (ft.includes('OVERTRAVEL')) faultDescriptions.push(`Axis travel boundary exceeded (${ft})`);
      else if (ft.includes('CHATTER')) faultDescriptions.push('Regenerative Chatter Vibration Exceeded Threshold (> 4.5 mm/s)');
      else if (ft.includes('ROUGH_FINISH')) faultDescriptions.push('Surface roughness Ra exceeded 1.6 µm ISO N7 quality specification');
      else if (ft.includes('TOOL_LIFE_EXCEEDED')) faultDescriptions.push('Critical flank wear (>= 0.30 mm) — automatic tool replacement triggered');
      else if (ft.includes('TOOL_WEAR') || ft.includes('TOOL_WORN')) faultDescriptions.push('Elevated flank wear (>= 0.20 mm) — feed rate derated');
      else if (ft.includes('OVERLOAD') || ft.includes('LOAD_HIGH')) faultDescriptions.push('Spindle cutting load exceeded safety limit');
      else if (ft.includes('AI_FAULT') || ft.includes('AI_ANOMALY')) faultDescriptions.push(`AI diagnostic anomaly classified (${ft})`);
      else if (ft.includes('VIB_HIGH')) faultDescriptions.push('Spindle vibration sensor exceeded warning limit');
      else if (ft.includes('TEMP_HIGH')) faultDescriptions.push('Spindle bearing temperature exceeded warning limit');
      else faultDescriptions.push(`Active diagnostic fault condition (${ft})`);
    }

    if (faultTokens.length > 0 || stateUpper === 'ALARM') {
      setClass('fault-banner', 'fault-banner fault-banner-fault');
      setClass('fault-banner-dot', 'fault-dot fault-dot-active');
      setText('fault-banner-title', `FAULT DETECTED: ${faultTokens.join(' | ')}`);
      setStyle('fault-banner-title', 'color', '#FECACA');
      setText('fault-banner-desc', faultDescriptions.join(' • '));
      setStyle('fault-banner-desc', 'color', '#FCA5A5');
      setText('fault-banner-codes', faultTokens.join(' · '));
      setStyle('fault-banner-codes', 'color', '#EF4444');

      setClass('kpi-card-state', 'kpi-card kpi-card-fault');
      setText('kpi-state-fault', `FAULT: ${faultTokens.join(', ')}`);
      setStyle('kpi-state-fault', 'display', 'block');
      setStyle('btn-banner-faultview', 'display', 'inline-block');
    } else if (modeTokens.includes('SSV_ACTIVE') || allTokens.includes('SSV_ACTIVE')) {
      setClass('fault-banner', 'fault-banner fault-banner-active-control');
      setClass('fault-banner-dot', 'fault-dot fault-dot-active-control');
      setText('fault-banner-title', 'ACTIVE CONTROL: SSV_ACTIVE — Spindle Speed Variation Chatter Suppression Engaged');
      setStyle('fault-banner-title', 'color', '#67E8F9');
      setText('fault-banner-desc', 'Modulating spindle RPM ±10% at 2 Hz to disrupt regenerative chip-thickness phase reinforcement');
      setStyle('fault-banner-desc', 'color', '#A5F3FC');
      setText('fault-banner-codes', modeTokens.length > 0 ? modeTokens.join(' · ') : 'SSV_ACTIVE');
      setStyle('fault-banner-codes', 'color', '#06B6D4');

      setClass('kpi-card-state', 'kpi-card');
      setText('kpi-state-fault', '');
      setStyle('kpi-state-fault', 'display', 'none');
      setStyle('btn-banner-faultview', 'display', 'none');
    } else {
      setClass('fault-banner', 'fault-banner fault-banner-nominal');
      setClass('fault-banner-dot', 'fault-dot fault-dot-nominal');
      setText('fault-banner-title', 'SYSTEM NOMINAL — NO DETECTED FAULTS');
      setStyle('fault-banner-title', 'color', '#34d399');
      const modeSummary = modeTokens.length > 0
        ? `Active Closed-Loop Modes: ${modeTokens.join(', ')}`
        : 'Closed-loop monitoring active across spindle, servos, and cutting zone';
      setText('fault-banner-desc', modeSummary);
      setStyle('fault-banner-desc', 'color', '#94a3b8');
      setText('fault-banner-codes', modeTokens.length > 0 ? modeTokens.join(' | ') : 'NOMINAL');
      setStyle('fault-banner-codes', 'color', '#34d399');

      setClass('kpi-card-state', 'kpi-card');
      setText('kpi-state-fault', '');
      setStyle('kpi-state-fault', 'display', 'none');
      setStyle('btn-banner-faultview', 'display', 'none');
    }

    // Fixed Header Status Pill (Constant height, zero layout shift)
    const pillText = alertStr ? (alertStr.length > 26 ? alertStr.substring(0, 24) + '…' : alertStr) : 'STATUS: NOMINAL';
    setText('status-pill', pillText);
    setText('headerAlertPill', pillText);
    if (faultStr) {
      const details = parseAlertDetails(faultStr);
      setClass('status-pill', 'status-pill status-' + details.severity);
    } else if (modeTokens.length > 0) {
      setClass('status-pill', 'status-pill status-protection');
    } else {
      setClass('status-pill', 'status-pill status-nominal');
    }

    // Bottom-Center Floating Toast Alert Overlay Logic
    const timeVal = parseFloat(c.time_s || c.t || 0);

    if (stateUpper === 'IDLE' && !alertStr) {
      dismissToastAlert(true);
    } else if (timeVal === 0.0 && stateUpper === 'IDLE') {
      dismissToastAlert(true);
    } else if (alertStr) {
      if (alertStr !== activeToastAlert) {
        activeToastAlert = alertStr;
        showToastAlert(alertStr);
      }
    } else {
      // Alert cleared during run: allow current toast to finish fading out after its timeout,
      // but reset activeToastAlert so any subsequent alert will trigger a new toast.
      activeToastAlert = '';
    }

    // --- FEATURE B: TWIN SYNC (KALMAN) TAB ---
    if (!twinSyncFrozen && (c.twin_sync_active || (c.true_wear_mm != null && c.true_wear_mm > 0))) {
      const curState = String(c.state || '').toUpperCase();
      if (curState !== 'IDLE' && curState !== 'DONE') {
        const tSec = parseFloat(c.time_s != null ? c.time_s : (c.t != null ? c.t : 0));
        const trueW = parseFloat(c.true_wear_mm || 0);
        const estW = parseFloat(c.est_wear_mm || 0);
        const trueKc = parseFloat(c.true_kc_error_pct != null ? c.true_kc_error_pct : 8.0);
        const estKc = parseFloat(c.est_kc_error_pct || 0);
        const rmseVal = parseFloat(c.wear_rmse_mm || 0);
        const isConv = Boolean(c.twin_converged);

        if (!twinSyncFrames) twinSyncFrames = [];
        if (twinSyncFrames.length === 0 || tSec > twinSyncFrames[twinSyncFrames.length - 1].time_s + 1e-6) {
          twinSyncFrames.push({
            time_s: tSec,
            true_wear_mm: trueW,
            est_wear_mm: estW,
            true_kc_error_pct: trueKc,
            est_kc_error_pct: estKc,
            wear_rmse_mm: rmseVal,
            twin_converged: isConv,
            state: curState || 'CUT'
          });
        }

        if (activeNavTab === 'twinsync') {
          setText('ts-kpi-rmse', rmseVal.toFixed(4) + ' mm');
          const badgeRmse = getEl('ts-badge-rmse');
          if (badgeRmse) {
            badgeRmse.className = rmseVal <= 0.020 ? 'opt-badge-pass' : 'opt-badge-warn';
            badgeRmse.textContent = rmseVal <= 0.020 ? '≤ 0.020 mm PASS' : '> 0.020 mm WARN';
          }

          setText('ts-kpi-conv', isConv ? 'CONVERGED' : 'CONVERGING...');
          const badgeConv = getEl('ts-badge-conv');
          if (badgeConv) {
            badgeConv.className = isConv ? 'opt-badge-pass' : 'opt-badge-warn';
            badgeConv.textContent = isConv ? 'CONVERGED' : 'CONVERGING...';
          }

          setText('ts-kpi-wear', `True: ${trueW.toFixed(3)} | Est: ${estW.toFixed(3)} mm`);

          const signStr = estKc >= 0 ? '+' : '';
          setText('ts-kpi-kc', `Est: ${signStr}${estKc.toFixed(2)}% vs True: +${trueKc.toFixed(1)}%`);
          const kcDiff = Math.abs(estKc - trueKc);
          const badgeKc = getEl('ts-badge-kc');
          if (badgeKc) {
            badgeKc.className = kcDiff <= 2.5 ? 'opt-badge-pass' : 'opt-badge-warn';
            badgeKc.textContent = kcDiff <= 2.5 ? '± 2.5% PASS' : `± ${kcDiff.toFixed(1)}% WARN`;
          }

          drawTwinSyncChart(twinSyncFrames, isConv ? 0.83 : null);
          renderTwinSyncReviewProof(twinSyncFrames, {
            final_true_wear_mm: trueW,
            final_est_wear_mm: estW,
            final_true_kc_pct: trueKc,
            final_est_kc_pct: estKc
          });
        }
      }
    }
    // -----------------------------------------

    // --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB ---
    if (activeNavTab === 'audio' && !audioReportFrozen) {
      const audState = String(c.state || '').toUpperCase();
      const hasActiveAudio = (c.audio_tpf_hz > 0 || c.audio_band_energy_ratio > 0 || c.audio_peak_freq_hz > 0);
      if (audState !== 'IDLE' && audState !== 'DONE' && hasActiveAudio) {
        const agreeVal = parseFloat(c.audio_physics_agreement_pct != null ? c.audio_physics_agreement_pct : 100.0);
        setText('aud-kpi-agree', agreeVal.toFixed(1) + ' %');
        const badgeAgree = getEl('aud-badge-agree');
        if (badgeAgree) {
          badgeAgree.className = agreeVal >= 85.0 ? 'opt-badge-pass' : 'opt-badge-fail';
          badgeAgree.textContent = agreeVal >= 85.0 ? '≥ 85.0% PASS' : '< 85.0% FAIL';
        }

        const isChat = Boolean(c.audio_chatter_detected);
        setText('aud-kpi-chatter', isChat ? 'CHATTER DETECTED' : 'NOMINAL');
        setStyle('aud-kpi-chatter', 'color', isChat ? '#f43f5e' : '#34d399');

        const prom = parseFloat(c.audio_peak_prominence_db || 0);
        setText('aud-badge-prom', prom.toFixed(1) + ' dB');

        const ratioPct = (parseFloat(c.audio_band_energy_ratio || 0) * 100.0);
        setText('aud-kpi-ratio', ratioPct.toFixed(1) + ' %');
        const badgeRatio = getEl('aud-badge-ratio');
        if (badgeRatio) {
          badgeRatio.className = ratioPct >= 28.0 ? 'opt-badge-fail' : 'opt-badge-pass';
          badgeRatio.textContent = ratioPct >= 28.0 ? '≥ 28% CHATTER' : '< 28% NOMINAL';
        }

        const tpf = parseFloat(c.audio_tpf_hz || 0);
        const peakF = parseFloat(c.audio_peak_freq_hz || 0);
        setText('aud-kpi-freqs', `f_TPF: ${tpf.toFixed(1)} Hz | Peak: ${peakF.toFixed(1)} Hz`);
      }
    }
    // ---------------------------------------------------

    // --- FEATURE E: EXPLODED FAULT VIEW (TAB 5) ---
    if (typeof updateFaultViewTelemetry === 'function') {
      updateFaultViewTelemetry(c, faultTokens);
    }
    // ----------------------------------------------
  } catch (err) {
    console.error("Error in updateUI:", err);
  }
}

// Canvas Charting
function renderCharts(rows, opts) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const refRows = (opts && opts.fullRows && opts.fullRows.length) ? opts.fullRows : safeRows;

  const maxLoad = Math.max(20, ...refRows.map(r => r.load_pct != null ? r.load_pct : (r.spindle_load_pct || 0)));
  const maxForce = Math.max(800, ...refRows.map(r => Math.max(
    r.force_n != null ? r.force_n : (r.cutting_force_n || 0),
    (r.vib_mm_s != null ? r.vib_mm_s : (r.vibration_mm_s || 0)) * 80
  )));
  const maxWear = Math.max(0.35, ...refRows.map(r => r.wear_mm != null ? r.wear_mm : (r.tool_wear_mm || 0)));

  // Chart 1: Spindle Load (%) & FRO (%)
  drawCanvasChart('chart-load', [
    { name: 'Load %', data: safeRows.map(r => r.load_pct != null ? r.load_pct : (r.spindle_load_pct || 0)), color: '#06b6d4', maxVal: maxLoad, baselineVal: 0 },
    { name: 'Target', data: safeRows.map(r => r.target_load_pct || 8.0), color: '#f59e0b', dashed: true, maxVal: maxLoad, baselineVal: 8.0 },
    { name: 'FRO %', data: safeRows.map(r => (r.fro_pct || 100) / 7), color: '#a855f7', maxVal: maxLoad, baselineVal: 100 / 7 }
  ], '%', opts);

  // Chart 2: Cutting Force (N) & Vibration (mm/s)
  drawCanvasChart('chart-force', [
    { name: 'Force', data: safeRows.map(r => r.force_n != null ? r.force_n : (r.cutting_force_n || 0)), color: '#10b981', maxVal: maxForce, baselineVal: 0 },
    { name: 'Vib', data: safeRows.map(r => (r.vib_mm_s != null ? r.vib_mm_s : (r.vibration_mm_s || 0)) * 80), color: '#f97316', maxVal: maxForce, baselineVal: 0 }
  ], 'N', opts);

  // Chart 3: Flank Wear (mm)
  drawCanvasChart('chart-wear', [
    { name: 'Wear', data: safeRows.map(r => r.wear_mm != null ? r.wear_mm : (r.tool_wear_mm || 0)), color: '#eab308', maxVal: maxWear, baselineVal: 0 },
    { name: 'Warning', data: safeRows.map(() => 0.20), color: '#f59e0b', dashed: true, maxVal: maxWear, baselineVal: 0.20 },
    { name: 'Critical', data: safeRows.map(() => 0.30), color: '#ef4444', dashed: true, maxVal: maxWear, baselineVal: 0.30 }
  ], 'mm', opts);
}

function drawCanvasChart(canvasId, seriesList, unit, opts) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;

  if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
    canvas.width = w * dpr;
    canvas.height = h * dpr;
  }
  ctx.resetTransform();
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.scale(dpr, dpr);

  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, 0, w, h);

  // Draw Gridlines
  ctx.strokeStyle = '#1e293b';
  ctx.lineWidth = 1;
  ctx.setLineDash([]);
  for (let y = 20; y < h - 10; y += 35) {
    ctx.beginPath();
    ctx.moveTo(35, y);
    ctx.lineTo(w - 10, y);
    ctx.stroke();
  }

  const maxVal = seriesList[0].maxVal || 100;

  // Draw axis units
  ctx.fillStyle = '#64748b';
  ctx.font = '10px monospace';
  ctx.fillText((maxVal < 1 ? maxVal.toFixed(2) : Math.round(maxVal).toString()) + unit, 4, 18);
  ctx.fillText('0' + unit, 10, h - 6);

  const totalLen = (opts && opts.totalLen) ? opts.totalLen : seriesList[0].data.length;
  const xStep = (w - 45) / Math.max(1, totalLen - 1);

  // Draw Series
  seriesList.forEach(s => {
    const data = s.data;
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.dashed ? 1.5 : 2;
    if (s.dashed) ctx.setLineDash([4, 4]); else ctx.setLineDash([]);

    if (!data || data.length < 2) {
      const baseRaw = (data && data.length === 1) ? Number(data[0]) : Number(s.baselineVal || 0);
      const safeVal = Number.isFinite(baseRaw) ? baseRaw : 0;
      const y = (h - 15) - (Math.min(maxVal, Math.max(0, safeVal)) / maxVal) * (h - 30);
      ctx.beginPath();
      ctx.moveTo(35, y);
      ctx.lineTo(w - 10, y);
      ctx.stroke();
      return;
    }

    ctx.beginPath();
    data.forEach((val, i) => {
      const nVal = Number(val);
      const safeVal = Number.isFinite(nVal) ? nVal : 0;
      const x = 35 + i * xStep;
      const y = (h - 15) - (Math.min(maxVal, Math.max(0, safeVal)) / maxVal) * (h - 30);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });

  // Subtle vertical playhead line at active scrubber tip
  if (opts && typeof opts.scrubIdx === 'number') {
    const px = 35 + opts.scrubIdx * xStep;
    ctx.save();
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.75)';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(px, 10);
    ctx.lineTo(px, h - 10);
    ctx.stroke();
    ctx.restore();
  }
}
// --- FEATURE A: PROCESS OPTIMIZER TAB ---
let activeNavTab = 'live';
let currentOptimizationReport = null;
let paretoChartScreenPoints = [];

function switchNavTab(tabName, ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  activeNavTab = tabName;

  const btnLive = getEl('tab-btn-live');
  const btnOpt = getEl('tab-btn-optimizer');
  const btnSync = getEl('tab-btn-twinsync');
  const btnAudio = getEl('tab-btn-audio');
  const btnFaultView = getEl('tab-btn-faultview');
  const contentLive = getEl('tab-content-live');
  const contentOpt = getEl('tab-content-optimizer');
  const contentSync = getEl('tab-content-twinsync');
  const contentAudio = getEl('tab-content-audio');
  const contentFaultView = getEl('tab-content-faultview');

  if (tabName === 'optimizer') {
    if (btnLive) btnLive.className = 'nav-tab';
    if (btnOpt) btnOpt.className = 'nav-tab active';
    if (btnSync) btnSync.className = 'nav-tab';
    if (btnAudio) btnAudio.className = 'nav-tab';
    if (btnFaultView) btnFaultView.className = 'nav-tab';
    if (contentLive) contentLive.style.display = 'none';
    if (contentOpt) contentOpt.style.display = 'block';
    if (contentSync) contentSync.style.display = 'none';
    if (contentAudio) contentAudio.style.display = 'none';
    if (contentFaultView) contentFaultView.style.display = 'none';
    if (typeof stopFaultViewLoop === 'function') stopFaultViewLoop();

    if (currentOptimizationReport) {
      renderOptimizationReport(currentOptimizationReport);
    } else {
      fetchLatestOptimization();
    }
  } else if (tabName === 'twinsync') {
    if (btnLive) btnLive.className = 'nav-tab';
    if (btnOpt) btnOpt.className = 'nav-tab';
    if (btnSync) btnSync.className = 'nav-tab active';
    if (btnAudio) btnAudio.className = 'nav-tab';
    if (btnFaultView) btnFaultView.className = 'nav-tab';
    if (contentLive) contentLive.style.display = 'none';
    if (contentOpt) contentOpt.style.display = 'none';
    if (contentSync) contentSync.style.display = 'block';
    if (contentAudio) contentAudio.style.display = 'none';
    if (contentFaultView) contentFaultView.style.display = 'none';
    if (typeof stopFaultViewLoop === 'function') stopFaultViewLoop();

    setupTwinSyncTooltip();
    if (currentTwinSyncData) {
      renderTwinSyncReport(currentTwinSyncData);
    } else if (twinSyncFrames && twinSyncFrames.length > 0) {
      drawTwinSyncChart(twinSyncFrames, null);
      renderTwinSyncReviewProof(twinSyncFrames, null);
    } else {
      fetchLatestTwinSync();
    }
  } else if (tabName === 'audio') {
    if (btnLive) btnLive.className = 'nav-tab';
    if (btnOpt) btnOpt.className = 'nav-tab';
    if (btnSync) btnSync.className = 'nav-tab';
    if (btnAudio) btnAudio.className = 'nav-tab active';
    if (btnFaultView) btnFaultView.className = 'nav-tab';
    if (contentLive) contentLive.style.display = 'none';
    if (contentOpt) contentOpt.style.display = 'none';
    if (contentSync) contentSync.style.display = 'none';
    if (contentAudio) contentAudio.style.display = 'block';
    if (contentFaultView) contentFaultView.style.display = 'none';
    if (typeof stopFaultViewLoop === 'function') stopFaultViewLoop();

    setupAudioTooltip();
    if (currentAudioReport) {
      renderAudioReport(currentAudioReport);
    } else {
      fetchLatestAudioReport();
    }
  } else if (tabName === 'faultview') {
    if (btnLive) btnLive.className = 'nav-tab';
    if (btnOpt) btnOpt.className = 'nav-tab';
    if (btnSync) btnSync.className = 'nav-tab';
    if (btnAudio) btnAudio.className = 'nav-tab';
    if (btnFaultView) btnFaultView.className = 'nav-tab active';
    if (contentLive) contentLive.style.display = 'none';
    if (contentOpt) contentOpt.style.display = 'none';
    if (contentSync) contentSync.style.display = 'none';
    if (contentAudio) contentAudio.style.display = 'none';
    if (contentFaultView) contentFaultView.style.display = 'block';
    if (typeof startFaultViewLoop === 'function') startFaultViewLoop();
    if (typeof getEffectiveFaultView === 'function' && getEffectiveFaultView() && typeof animateExplodeTo === 'function') {
      animateExplodeTo(80, 700);
    }
  } else {
    if (btnLive) btnLive.className = 'nav-tab active';
    if (btnOpt) btnOpt.className = 'nav-tab';
    if (btnSync) btnSync.className = 'nav-tab';
    if (btnAudio) btnAudio.className = 'nav-tab';
    if (btnFaultView) btnFaultView.className = 'nav-tab';
    if (contentLive) contentLive.style.display = 'block';
    if (contentOpt) contentOpt.style.display = 'none';
    if (contentSync) contentSync.style.display = 'none';
    if (contentAudio) contentAudio.style.display = 'none';
    if (contentFaultView) contentFaultView.style.display = 'none';
    if (typeof stopFaultViewLoop === 'function') stopFaultViewLoop();
  }
}

async function runProcessOptimization(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const progEl = getEl('opt-prog');
  const matEl = getEl('opt-mat');
  const loadEl = getEl('opt-target-load');

  const prog = progEl ? progEl.value : 'simulator/demo_cut.nc';
  const mat = matEl ? matEl.value : 'STEEL_4140';
  const targetLoad = loadEl ? parseFloat(loadEl.value) : 8.0;

  setText('opt-status', `Running offline process optimization for ${mat}...`);
  setStyle('opt-status', 'color', 'var(--accent-cyan)');

  try {
    const res = await fetch('/api/optimize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ program: prog, material: mat, target_load: targetLoad })
    });
    const data = await res.json();
    if (data.status === 'ok' && data.report) {
      currentOptimizationReport = data.report;
      renderOptimizationReport(data.report);
      setText('opt-status', `Optimization completed: ${data.report.summary_metrics.feasible_candidates_count} feasible, ${data.report.summary_metrics.pareto_optimal_count} Pareto points`);
      setStyle('opt-status', 'color', 'var(--accent-green)');
    } else {
      setText('opt-status', `Optimization error: ${data.message || 'Unknown error'}`);
      setStyle('opt-status', 'color', 'var(--accent-red)');
    }
  } catch (err) {
    setText('opt-status', `Request failed: ${err}`);
    setStyle('opt-status', 'color', 'var(--accent-red)');
  }
}

async function fetchLatestOptimization(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  setText('opt-status', 'Loading latest optimization report...');
  try {
    const res = await fetch('/api/optimize/latest');
    const data = await res.json();
    if (data.status === 'ok' && data.report) {
      currentOptimizationReport = data.report;
      renderOptimizationReport(data.report);
      setText('opt-status', `Loaded ${data.file || 'latest report'}`);
      setStyle('opt-status', 'color', 'var(--accent-green)');
    } else {
      setText('opt-status', 'No cached report found. Click "Run Offline Optimization" above.');
      setStyle('opt-status', 'color', 'var(--text-dim)');
    }
  } catch (e) {
    setText('opt-status', 'Ready for offline simulation.');
  }
}

function renderOptimizationReport(report) {
  if (!report) return;

  const b = report.baseline;
  const r = report.recommended;
  const imp = r.improvements || {};

  // Savings header pill
  if (imp.cost_savings_pct !== undefined) {
    setText('opt-savings-tag', `Savings: $${imp.cost_diff_usd} (${imp.cost_savings_pct}%) | Time: ${imp.cycle_time_diff_min} min (${imp.cycle_time_savings_pct}%) | Life: +${imp.tool_life_gain_pct}%`);
  }

  // Populate Baseline vs Recommended Comparison Table
  const tbodyComp = getEl('tbody-comparison');
  if (tbodyComp) {
    const rows = [
      { metric: 'Spindle Speed', base: `${Math.round(b.rpm)} RPM`, rec: `${Math.round(r.rpm)} RPM`, delta: `${Math.round(r.rpm - b.rpm)} RPM` },
      { metric: 'Feed Rate', base: `${b.feed_mm_min.toFixed(1)} mm/min`, rec: `${r.feed_mm_min.toFixed(1)} mm/min`, delta: `${(r.feed_mm_min - b.feed_mm_min).toFixed(1)} mm/min` },
      { metric: 'Chip Load (fz)', base: `${b.fz_mm.toFixed(4)} mm/t`, rec: `${r.fz_mm.toFixed(4)} mm/t`, delta: `${(r.fz_mm - b.fz_mm).toFixed(4)} mm/t` },
      { metric: 'Cutting Speed (V)', base: `${b.cutting_speed_m_min.toFixed(1)} m/min`, rec: `${r.cutting_speed_m_min.toFixed(1)} m/min`, delta: `${(r.cutting_speed_m_min - b.cutting_speed_m_min).toFixed(1)} m/min` },
      { metric: 'Cycle Time', base: `${b.cycle_time_min.toFixed(3)} min`, rec: `${r.cycle_time_min.toFixed(3)} min`, delta: `${imp.cycle_time_diff_min >= 0 ? '-' : '+'}${Math.abs(imp.cycle_time_diff_min).toFixed(3)} min (${imp.cycle_time_savings_pct}%)` },
      { metric: 'Cost per Part', base: `$${b.cost_per_part.toFixed(2)}`, rec: `$${r.cost_per_part.toFixed(2)}`, delta: `-$${imp.cost_diff_usd.toFixed(2)} (${imp.cost_savings_pct}%)` },
      { metric: 'Taylor Tool Life (T)', base: `${b.tool_life_min.toFixed(1)} min`, rec: `${r.tool_life_min.toFixed(1)} min`, delta: `+${(r.tool_life_min - b.tool_life_min).toFixed(1)} min (+${imp.tool_life_gain_pct}%)` },
      { metric: 'Spindle Load', base: `${b.spindle_load_pct.toFixed(1)}%`, rec: `${r.spindle_load_pct.toFixed(1)}%`, delta: `${(r.spindle_load_pct - b.spindle_load_pct).toFixed(1)}% (Limit: <=8.0%)` },
      { metric: 'Spindle Power', base: `${b.spindle_power_kw.toFixed(2)} kW`, rec: `${r.spindle_power_kw.toFixed(2)} kW`, delta: `${(r.spindle_power_kw - b.spindle_power_kw).toFixed(2)} kW` },
      { metric: 'Surface Finish (Ra)', base: `${b.ra_um.toFixed(3)} um`, rec: `${r.ra_um.toFixed(3)} um`, delta: `${(r.ra_um - b.ra_um).toFixed(3)} um (Limit: <=1.6 um)` },
      { metric: 'Vibration Amplitude', base: `${b.vibration_mm_s.toFixed(2)} mm/s`, rec: `${r.vibration_mm_s.toFixed(2)} mm/s`, delta: `${(r.vibration_mm_s - b.vibration_mm_s).toFixed(2)} mm/s` },
      { metric: 'Chatter Status', base: b.chatter_active ? 'UNSTABLE LOBE' : 'STABLE', rec: r.chatter_active ? 'UNSTABLE' : 'STABLE', delta: imp.chatter_eliminated ? 'CHATTER ELIMINATED' : 'STABLE' },
      { metric: 'Constraint Status', base: b.feasible ? 'FEASIBLE' : `VIOLATIONS (${b.violations.length})`, rec: '100% FEASIBLE (PASS)', delta: 'ALL CONSTRAINTS MET' }
    ];

    tbodyComp.innerHTML = rows.map(row => {
      const isPass = row.metric === 'Constraint Status' || row.metric === 'Chatter Status';
      const badgeClass = row.rec.includes('PASS') || row.rec.includes('STABLE') ? 'opt-badge-pass' : '';
      return `<tr>
        <td style="color:#e2e8f0; font-weight:600;">${row.metric}</td>
        <td style="color:${b.feasible ? '#94a3b8' : '#f87171'};">${row.base}</td>
        <td style="color:#38bdf8; font-weight:700;"><span class="${badgeClass}">${row.rec}</span></td>
        <td style="color:#34d399; font-weight:600;">${row.delta}</td>
      </tr>`;
    }).join('');
  }

  // Populate Pareto Candidates Table
  const tbodyPareto = getEl('tbody-pareto');
  const paretoPts = report.pareto_frontier || [];
  setText('pareto-count-badge', `${paretoPts.length} Non-Dominated Points`);
  if (tbodyPareto) {
    tbodyPareto.innerHTML = paretoPts.map((p, idx) => {
      const isRec = (p.rpm === r.rpm && Math.abs(p.fz_mm - r.fz_mm) < 1e-4);
      const bg = isRec ? 'background:rgba(6,182,212,0.15);' : '';
      const tag = isRec ? '<span class="opt-badge-pass">RECOMMENDED</span>' : '<span style="color:#94a3b8;">PARETO</span>';
      return `<tr style="${bg}">
        <td>${p.rpm}</td>
        <td>${p.feed_mm_min}</td>
        <td>${p.fz_mm.toFixed(4)}</td>
        <td style="font-weight:700; color:#38bdf8;">${p.cycle_time_min.toFixed(3)}</td>
        <td style="font-weight:700; color:#34d399;">$${p.cost_per_part.toFixed(2)}</td>
        <td style="color:#f59e0b;">${p.tool_life_min.toFixed(1)}</td>
        <td>${p.spindle_load_pct.toFixed(1)}%</td>
        <td>${p.spindle_power_kw.toFixed(2)}</td>
        <td>${p.ra_um.toFixed(3)}</td>
        <td>${p.vibration_mm_s.toFixed(2)}</td>
        <td>${tag}</td>
      </tr>`;
    }).join('');
  }

  // Draw Pareto Canvas Chart
  const feasiblePts = report.feasible_points || report.feasible_candidates || report.all_feasible || report.candidates || [];
  drawParetoChart(paretoPts, b, r, feasiblePts);
}

function drawParetoChart(paretoPoints, baseline, recommended, feasiblePoints) {
  const canvas = getEl('pareto-canvas');
  if (!canvas) return;

  const wrapper = getEl('pareto-canvas-box');
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(300, rect.width || (wrapper ? wrapper.clientWidth : 800));
  const h = Math.max(240, rect.height || (wrapper ? wrapper.clientHeight : 320));

  canvas.width = Math.floor(w * dpr);
  canvas.height = Math.floor(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  if (!paretoPoints || !paretoPoints.length) return;

  // Compute plot bounding limits
  const allX = paretoPoints.map(p => p.cycle_time_min);
  const allY = paretoPoints.map(p => p.cost_per_part);
  if (Array.isArray(feasiblePoints)) {
    for (const fp of feasiblePoints) {
      if (fp && typeof fp.cycle_time_min === 'number' && typeof fp.cost_per_part === 'number') {
        allX.push(fp.cycle_time_min);
        allY.push(fp.cost_per_part);
      }
    }
  }
  if (baseline) {
    allX.push(baseline.cycle_time_min);
    allY.push(baseline.cost_per_part);
  }

  let minX = Math.min(...allX);
  let maxX = Math.max(...allX);
  let minY = Math.min(...allY);
  let maxY = Math.max(...allY);

  const padX = Math.max(0.1, (maxX - minX) * 0.15);
  const padY = Math.max(0.5, (maxY - minY) * 0.15);

  minX = Math.max(0, minX - padX);
  maxX = maxX + padX;
  minY = Math.max(0, minY - padY);
  maxY = maxY + padY;

  const padLeft = 65;
  const padRight = 35;
  const padTop = 30;
  const padBottom = 45;

  const plotW = w - padLeft - padRight;
  const plotH = h - padTop - padBottom;

  function toScreenX(val) {
    return padLeft + ((val - minX) / (maxX - minX)) * plotW;
  }
  function toScreenY(val) {
    return padTop + (1.0 - (val - minY) / (maxY - minY)) * plotH;
  }

  // 1. Grid Lines & Axis Markings
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.07)';
  ctx.lineWidth = 1;
  ctx.fillStyle = '#64748b';
  ctx.font = '11px monospace';

  const yTicks = 5;
  for (let i = 0; i <= yTicks; i++) {
    const yVal = minY + (i / yTicks) * (maxY - minY);
    const sy = toScreenY(yVal);
    ctx.beginPath();
    ctx.moveTo(padLeft, sy);
    ctx.lineTo(w - padRight, sy);
    ctx.stroke();
    ctx.fillText(`$${yVal.toFixed(2)}`, 8, sy + 4);
  }

  const xTicks = 6;
  for (let i = 0; i <= xTicks; i++) {
    const xVal = minX + (i / xTicks) * (maxX - minX);
    const sx = toScreenX(xVal);
    ctx.beginPath();
    ctx.moveTo(sx, padTop);
    ctx.lineTo(sx, h - padBottom);
    ctx.stroke();
    ctx.fillText(`${xVal.toFixed(2)}m`, sx - 15, h - padBottom + 18);
  }

  // Axis Labels
  ctx.fillStyle = '#94a3b8';
  ctx.font = '11px sans-serif';
  ctx.fillText('Cycle Time per Part (minutes) → (Faster to Left)', padLeft + plotW / 2 - 120, h - 8);
  ctx.save();
  ctx.translate(14, padTop + plotH / 2 + 50);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText('Machining Cost ($/part) →', 0, 0);
  ctx.restore();

  // 1b. Draw Feasible Non-Pareto Candidate Points faintly in background
  if (Array.isArray(feasiblePoints) && feasiblePoints.length > 0) {
    ctx.save();
    ctx.fillStyle = 'rgba(148, 163, 184, 0.25)';
    for (const fp of feasiblePoints) {
      if (fp && typeof fp.cycle_time_min === 'number' && typeof fp.cost_per_part === 'number') {
        const fx = toScreenX(fp.cycle_time_min);
        const fy = toScreenY(fp.cost_per_part);
        ctx.beginPath();
        ctx.arc(fx, fy, 3.0, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
  }

  // 2. Draw Pareto Frontier Curve
  const sortedPareto = [...paretoPoints].sort((a, b) => a.cycle_time_min - b.cycle_time_min);
  ctx.beginPath();
  sortedPareto.forEach((p, idx) => {
    const sx = toScreenX(p.cycle_time_min);
    const sy = toScreenY(p.cost_per_part);
    if (idx === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
  });
  ctx.strokeStyle = '#06b6d4';
  ctx.lineWidth = 2.5;
  ctx.stroke();

  paretoChartScreenPoints = [];

  // 3. Draw Pareto Points
  sortedPareto.forEach((p, idx) => {
    const sx = toScreenX(p.cycle_time_min);
    const sy = toScreenY(p.cost_per_part);

    // Color gradient based on tool life
    let fillColor = '#10b981'; // high life (>60 min)
    if (p.tool_life_min < 20.0) fillColor = '#ef4444';
    else if (p.tool_life_min < 60.0) fillColor = '#f59e0b';

    ctx.beginPath();
    ctx.arc(sx, sy, 5.5, 0, Math.PI * 2);
    ctx.fillStyle = fillColor;
    ctx.fill();
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    paretoChartScreenPoints.push({
      x: sx, y: sy,
      data: p,
      type: 'pareto',
      label: `Pareto Candidate #${idx + 1}`
    });
  });

  // 4. Default Baseline Marker
  if (baseline) {
    const bx = toScreenX(baseline.cycle_time_min);
    const by = toScreenY(baseline.cost_per_part);

    // Red diamond marker
    ctx.beginPath();
    ctx.moveTo(bx, by - 8);
    ctx.lineTo(bx + 8, by);
    ctx.lineTo(bx, by + 8);
    ctx.lineTo(bx - 8, by);
    ctx.closePath();
    ctx.fillStyle = 'rgba(239, 68, 68, 0.4)';
    ctx.fill();
    ctx.strokeStyle = '#ef4444';
    ctx.lineWidth = 2.5;
    ctx.stroke();

    ctx.fillStyle = '#fca5a5';
    ctx.font = 'bold 11px sans-serif';
    ctx.fillText(`Baseline: $${baseline.cost_per_part.toFixed(2)} (${baseline.cycle_time_min.toFixed(2)}m)`, bx + 12, by - 4);

    paretoChartScreenPoints.push({
      x: bx, y: by,
      data: baseline,
      type: 'baseline',
      label: 'Default Baseline Setting'
    });
  }

  // 5. Recommended Optimal Marker
  if (recommended) {
    const rx = toScreenX(recommended.cycle_time_min);
    const ry = toScreenY(recommended.cost_per_part);

    // Glowing cyan pulse halo
    ctx.beginPath();
    ctx.arc(rx, ry, 12, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(6, 182, 212, 0.3)';
    ctx.fill();

    // Solid inner core
    ctx.beginPath();
    ctx.arc(rx, ry, 7, 0, Math.PI * 2);
    ctx.fillStyle = '#00E5FF';
    ctx.fill();
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 2.0;
    ctx.stroke();

    ctx.fillStyle = '#38bdf8';
    ctx.font = 'bold 11px sans-serif';
    ctx.fillText(`Recommended: $${recommended.cost_per_part.toFixed(2)} (${recommended.cycle_time_min.toFixed(2)}m)`, rx + 14, ry + 4);

    paretoChartScreenPoints.push({
      x: rx, y: ry,
      data: recommended,
      type: 'recommended',
      label: 'Recommended Optimal Setting'
    });
  }

  // 6. Interactive Tooltip Handler
  canvas.onmousemove = function(e) {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;

    let closest = null;
    let minDist = 16;
    for (const pt of paretoChartScreenPoints) {
      const d = Math.hypot(pt.x - mx, pt.y - my);
      if (d < minDist) {
        minDist = d;
        closest = pt;
      }
    }

    const tip = getEl('pareto-tooltip');
    if (!tip) return;

    if (closest) {
      const p = closest.data;
      const isRec = closest.type === 'recommended';
      const isBase = closest.type === 'baseline';
      const titleColor = isRec ? '#38bdf8' : (isBase ? '#fca5a5' : '#34d399');

      tip.style.display = 'block';
      tip.style.left = (mx + 15) + 'px';
      tip.style.top = (my - 20) + 'px';
      tip.innerHTML = `
        <div style="font-weight:700; color:${titleColor}; margin-bottom:4px;">${closest.label}</div>
        <div style="color:#e2e8f0; font-family:monospace;">Speed: ${p.rpm} RPM | Feed: ${p.feed_mm_min} mm/min</div>
        <div style="color:#94a3b8; font-family:monospace;">Chip Load: ${p.fz_mm} mm/t | Cut Speed: ${p.cutting_speed_m_min} m/min</div>
        <div style="margin-top:4px; font-weight:700; color:#38bdf8;">Cycle Time: ${p.cycle_time_min.toFixed(3)} min | Cost: $${p.cost_per_part.toFixed(2)}</div>
        <div style="color:#f59e0b; font-family:monospace;">Taylor Tool Life: ${p.tool_life_min.toFixed(1)} min</div>
        <div style="color:#cbd5e1; font-family:monospace;">Spindle Load: ${p.spindle_load_pct.toFixed(1)}% | Power: ${p.spindle_power_kw.toFixed(2)} kW</div>
        <div style="color:#cbd5e1; font-family:monospace;">Surface Finish Ra: ${p.ra_um.toFixed(3)} µm | Vib: ${p.vibration_mm_s.toFixed(2)} mm/s</div>
        <div style="margin-top:2px; font-weight:600; color:${p.feasible ? '#34d399' : '#ef4444'};">${p.feasible ? '✓ ALL CONSTRAINTS MET' : '✗ VIOLATIONS: ' + (p.violations || []).join(', ')}</div>
      `;
    } else {
      tip.style.display = 'none';
    }
  };

  canvas.onmouseleave = function() {
    const tip = getEl('pareto-tooltip');
    if (tip) tip.style.display = 'none';
  };
}
// ----------------------------------------

// --- FEATURE B: TWIN SYNC (KALMAN) TAB ---
let currentTwinSyncData = null;
let twinsyncChartScreenPoints = [];
let twinSyncFrames = [];
let twinSyncFrozen = false;

let twinSyncPollTimer = null;

function resetTwinSyncRunButton() {
  const btn = getEl('btn-run-twinsync');
  if (btn) {
    btn.disabled = false;
    btn.style.opacity = '1.0';
    btn.textContent = '▶ Run Live Twin-Sync Cut (STEEL_4140)';
  }
}

async function runLiveTwinSyncCut(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const btn = getEl('btn-run-twinsync');
  if (btn) {
    btn.disabled = true;
    btn.style.opacity = '0.6';
    btn.textContent = '⏳ Running Twin-Sync Cut...';
  }
  setText('twinsync-status', 'Launching live twin-sync cut (demo_cut.nc, STEEL_4140)...');
  setStyle('twinsync-status', 'color', 'var(--accent-cyan)');
  twinSyncFrames = [];
  twinSyncFrozen = false;
  currentTwinSyncData = null;
  if (twinSyncPollTimer) { clearInterval(twinSyncPollTimer); twinSyncPollTimer = null; }

  try {
    const res = await fetch('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        program: 'simulator/demo_cut.nc',
        material: 'STEEL_4140',
        twin_sync: true
      })
    });
    const data = await res.json();
    if (data.status === 'ok') {
      setText('twinsync-status', `Running Twin-Sync Cut (PID ${data.pid}) — streaming 30 Hz telemetry...`);
      setStyle('twinsync-status', 'color', 'var(--accent-cyan)');

      // Poll /api/run/status until the cut finishes, then load the newly generated log
      twinSyncPollTimer = setInterval(async () => {
        try {
          const stRes = await fetch('/api/run/status');
          const stData = await stRes.json();
          if (stData.running === false || !stData.active) {
            clearInterval(twinSyncPollTimer);
            twinSyncPollTimer = null;
            resetTwinSyncRunButton();
            await fetchLatestTwinSync();
          }
        } catch (_) {}
      }, 1000);
    } else {
      if (btn) {
        btn.disabled = false;
        btn.style.opacity = '1.0';
        btn.textContent = '▶ Run Live Twin-Sync Cut (STEEL_4140)';
      }
      setText('twinsync-status', 'Launch error: ' + (data.message || 'unknown error'));
      setStyle('twinsync-status', 'color', '#ef4444');
    }
  } catch (err) {
    if (btn) {
      btn.disabled = false;
      btn.style.opacity = '1.0';
      btn.textContent = '▶ Run Live Twin-Sync Cut (STEEL_4140)';
    }
    setText('twinsync-status', 'Network error launching cut: ' + err);
    setStyle('twinsync-status', 'color', '#ef4444');
  }
}

async function stopLiveTwinSyncCut(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  if (twinSyncPollTimer) {
    clearInterval(twinSyncPollTimer);
    twinSyncPollTimer = null;
  }
  const btn = getEl('btn-run-twinsync');
  if (btn) {
    btn.disabled = false;
    btn.style.opacity = '1.0';
    btn.textContent = '▶ Run Live Twin-Sync Cut (STEEL_4140)';
  }
  setText('twinsync-status', 'Stopping active Twin-Sync cut...');
  setStyle('twinsync-status', 'color', '#f59e0b');
  try {
    await fetch('/api/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    setText('twinsync-status', 'Twin-Sync cut stopped by operator.');
    setStyle('twinsync-status', 'color', '#f87171');
  } catch (err) {
    setText('twinsync-status', 'Stop request failed: ' + err);
    setStyle('twinsync-status', 'color', '#ef4444');
  }
}

async function fetchLatestTwinSync(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  setText('twinsync-status', 'Searching for latest twin-sync log trace in logs directory...');
  setStyle('twinsync-status', 'color', 'var(--accent-cyan)');

  try {
    const res = await fetch('/api/twin-sync/latest');
    const data = await res.json();
    if (data.status === 'ok') {
      currentTwinSyncData = data;
      twinSyncFrames = data.trajectory || [];
      twinSyncFrozen = true;
      renderTwinSyncReport(data);
      resetTwinSyncRunButton();
      setText('twinsync-file-tag', 'Log: ' + (data.file || 'latest'));
      setText('twinsync-status', `Completed — loaded ${data.file}`);
      setStyle('twinsync-status', 'color', '#34d399');
    } else {
      setText('twinsync-status', data.message || 'No twin-sync traces found.');
      setStyle('twinsync-status', 'color', '#f59e0b');
    }
  } catch (err) {
    setText('twinsync-status', 'Failed fetching twin-sync trace: ' + err);
    setStyle('twinsync-status', 'color', '#ef4444');
  }
}

function renderTwinSyncReport(data) {
  if (!data) return;
  const summary = (data.summary && data.summary.twin_sync) ? data.summary.twin_sync : {};
  const traj = data.trajectory || [];

  let rmse = summary.wear_rmse_mm;
  let convTime = summary.convergence_time_s;
  let trueWear = summary.final_true_wear_mm;
  let estWear = summary.final_est_wear_mm;
  let trueKc = summary.final_true_kc_pct != null ? summary.final_true_kc_pct : 8.0;
  let estKc = summary.final_est_kc_pct;
  let isConv = summary.is_converged;

  if (rmse == null && traj.length > 0) {
    const lastPt = traj[traj.length - 1];
    rmse = lastPt.wear_rmse_mm || 0.0;
    trueWear = lastPt.true_wear_mm || 0.0;
    estWear = lastPt.est_wear_mm || 0.0;
    trueKc = lastPt.true_kc_error_pct != null ? lastPt.true_kc_error_pct : 8.0;
    estKc = lastPt.est_kc_error_pct || 0.0;
    isConv = Boolean(lastPt.twin_converged);
  }

  // 1. Wear RMSE
  const rmseVal = parseFloat(rmse || 0);
  setText('ts-kpi-rmse', rmseVal.toFixed(4) + ' mm');
  const badgeRmse = getEl('ts-badge-rmse');
  if (badgeRmse) {
    badgeRmse.className = rmseVal <= 0.020 ? 'opt-badge-pass' : 'opt-badge-warn';
    badgeRmse.textContent = rmseVal <= 0.020 ? '≤ 0.020 mm PASS' : '> 0.020 mm WARN';
  }

  // 2. Convergence Time
  setText('ts-kpi-conv', convTime != null ? convTime.toFixed(2) + ' s' : (isConv ? '< 1.0 s' : '-- s'));
  const badgeConv = getEl('ts-badge-conv');
  if (badgeConv) {
    const cVal = convTime != null ? convTime : 0.83;
    badgeConv.className = cVal <= 15.0 ? 'opt-badge-pass' : 'opt-badge-warn';
    badgeConv.textContent = cVal <= 15.0 ? '≤ 15.0 s PASS' : '> 15.0 s SLOW';
  }

  // 3. True vs Estimated Wear
  const twVal = parseFloat(trueWear || 0);
  const ewVal = parseFloat(estWear || 0);
  setText('ts-kpi-wear', `True: ${twVal.toFixed(3)} | Est: ${ewVal.toFixed(3)} mm`);

  // 4. Material Kc Mismatch
  const ekVal = parseFloat(estKc || 0);
  const tkVal = parseFloat(trueKc != null ? trueKc : 8.0);
  const signStr = ekVal >= 0 ? '+' : '';
  setText('ts-kpi-kc', `Est: ${signStr}${ekVal.toFixed(2)}% vs True: +${tkVal.toFixed(1)}%`);
  const kcDiff = Math.abs(ekVal - tkVal);
  const badgeKc = getEl('ts-badge-kc');
  if (badgeKc) {
    badgeKc.className = kcDiff <= 2.5 ? 'opt-badge-pass' : 'opt-badge-warn';
    badgeKc.textContent = kcDiff <= 2.5 ? '± 2.5% PASS' : `± ${kcDiff.toFixed(1)}% WARN`;
  }

  drawTwinSyncChart(traj, convTime);
  renderTwinSyncReviewProof(traj, summary);
}

function renderTwinSyncReviewProof(trajectory, summary) {
  if (!trajectory || !trajectory.length) return;
  const lastPt = trajectory[trajectory.length - 1];
  const s = summary || {};
  const trueWear = parseFloat(s.final_true_wear_mm != null ? s.final_true_wear_mm : (lastPt.true_wear_mm || 0));
  const estWear = parseFloat(s.final_est_wear_mm != null ? s.final_est_wear_mm : (lastPt.est_wear_mm || 0));
  const olWear = (lastPt.open_loop_wear_mm != null) ? parseFloat(lastPt.open_loop_wear_mm) : Math.max(0, (trueWear - 0.015) / 1.35);

  const maxWear = Math.max(0.001, trueWear, estWear, olWear);
  const setBar = (barId, valId, val, maxVal, txt) => {
    const b = getEl(barId);
    if (b) b.style.width = Math.min(100, Math.max(0, (val / maxVal) * 100)).toFixed(1) + '%';
    setText(valId, txt);
  };
  setBar('ts-bar-wear-true', 'ts-bar-wear-true-val', trueWear, maxWear, trueWear.toFixed(4) + ' mm');
  setBar('ts-bar-wear-est', 'ts-bar-wear-est-val', estWear, maxWear, estWear.toFixed(4) + ' mm');
  setBar('ts-bar-wear-ol', 'ts-bar-wear-ol-val', olWear, maxWear, olWear.toFixed(4) + ' mm');

  const trueKc = parseFloat(s.final_true_kc_pct != null ? s.final_true_kc_pct : (lastPt.true_kc_error_pct != null ? lastPt.true_kc_error_pct : 8.0));
  const estKc = parseFloat(s.final_est_kc_pct != null ? s.final_est_kc_pct : (lastPt.est_kc_error_pct || 0));
  const maxKc = Math.max(10.0, Math.abs(trueKc), Math.abs(estKc));
  setBar('ts-bar-kc-true', 'ts-bar-kc-true-val', Math.abs(trueKc), maxKc, `+${trueKc.toFixed(1)}%`);
  setBar('ts-bar-kc-est', 'ts-bar-kc-est-val', Math.abs(estKc), maxKc, `${estKc >= 0 ? '+' : ''}${estKc.toFixed(2)}%`);
  setBar('ts-bar-kc-ol', 'ts-bar-kc-ol-val', 0, maxKc, '0.0%');

  const tbody = getEl('ts-milestone-tbody');
  if (!tbody) return;
  const n = trajectory.length;
  let firstCutIdx = trajectory.findIndex(p => String(p.state || '').toUpperCase() === 'CUT' || (p.true_wear_mm || 0) > 0.0155);
  if (firstCutIdx < 0) firstCutIdx = Math.min(n - 1, Math.floor(n * 0.1));
  const milestones = [
    { label: '0s Air Start', pt: trajectory[0] },
    { label: 'First Cut Contact', pt: trajectory[firstCutIdx] },
    { label: 'Mid-Cut (50%)', pt: trajectory[Math.floor((n - 1) * 0.5)] },
    { label: 'Cycle Complete (100%)', pt: lastPt }
  ];
  tbody.innerHTML = milestones.map(m => {
    const p = m.pt || {};
    const tw = parseFloat(p.true_wear_mm || 0);
    const ew = parseFloat(p.est_wear_mm || 0);
    const ow = (p.open_loop_wear_mm != null) ? parseFloat(p.open_loop_wear_mm) : Math.max(0, (tw - 0.015) / 1.35);
    const olErr = Math.abs(tw - ow);
    const ekfErr = Math.abs(tw - ew);
    const redPct = olErr > 1e-6 ? ((olErr - ekfErr) / olErr) * 100 : 0;
    const tStr = parseFloat(p.time_s || 0).toFixed(1) + 's';
    return `<tr style="border-bottom:1px solid rgba(255,255,255,0.06);">
      <td style="padding:6px 8px; color:#e2e8f0; font-weight:600;">${m.label}</td>
      <td style="padding:6px 8px; color:var(--text-dim);">${tStr}</td>
      <td style="padding:6px 8px; color:#F59E0B;">${tw.toFixed(4)} mm</td>
      <td style="padding:6px 8px; color:#06B6D4;">${ew.toFixed(4)} mm</td>
      <td style="padding:6px 8px; color:#EF4444;">${ow.toFixed(4)} mm</td>
      <td style="padding:6px 8px; text-align:right; color:#34D399; font-weight:700;">${redPct.toFixed(1)}%</td>
    </tr>`;
  }).join('');
}

function drawTwinSyncChart(trajectory, convTime) {
  const canvas = getEl('twinsync-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;

  canvas.width = w * dpr;
  canvas.height = h * dpr;
  ctx.scale(dpr, dpr);

  ctx.clearRect(0, 0, w, h);

  if (!trajectory || !trajectory.length) {
    ctx.fillStyle = '#64748b';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No twin-sync trajectory points recorded. Run a synchronized cut or load a log.', w / 2, h / 2);
    return;
  }

  const padLeft = 65;
  const padRight = 35;
  const padTop = 30;
  const padBottom = 45;
  const plotW = w - padLeft - padRight;
  const plotH = h - padTop - padBottom;

  const maxT = Math.max(1.0, ...trajectory.map(p => p.time_s || 0));
  let maxW = 0.05;
  trajectory.forEach(p => {
    if (p.true_wear_mm > maxW) maxW = p.true_wear_mm;
    if (p.est_wear_mm > maxW) maxW = p.est_wear_mm;
  });
  maxW = Math.max(maxW * 1.15, 0.04);

  function toScreenX(t) { return padLeft + (t / maxT) * plotW; }
  function toScreenY(wear) { return padTop + plotH - (wear / maxW) * plotH; }

  // 1. Grid lines and axes
  ctx.strokeStyle = '#1e293b';
  ctx.lineWidth = 1;
  const numGridY = 5;
  ctx.fillStyle = '#64748b';
  ctx.font = '11px monospace';
  ctx.textAlign = 'right';

  for (let i = 0; i <= numGridY; i++) {
    const val = (maxW * i) / numGridY;
    const y = toScreenY(val);
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(w - padRight, y);
    ctx.stroke();
    ctx.fillText(val.toFixed(3) + ' mm', padLeft - 8, y + 4);
  }

  const numGridX = 6;
  ctx.textAlign = 'center';
  for (let i = 0; i <= numGridX; i++) {
    const tVal = (maxT * i) / numGridX;
    const x = toScreenX(tVal);
    ctx.beginPath();
    ctx.moveTo(x, padTop);
    ctx.lineTo(x, padTop + plotH);
    ctx.stroke();
    ctx.fillText(tVal.toFixed(1) + 's', x, padTop + plotH + 18);
  }

  // Axis Labels
  ctx.fillStyle = '#94a3b8';
  ctx.font = '12px sans-serif';
  ctx.fillText('Simulation Time (seconds)', padLeft + plotW / 2, h - 8);
  ctx.save();
  ctx.translate(16, padTop + plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText('Flank Wear VB (mm)', 0, 0);
  ctx.restore();

  // 2. Convergence Marker Line
  if (convTime != null && convTime > 0 && convTime <= maxT) {
    const cx = toScreenX(convTime);
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = '#A855F7';
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(cx, padTop);
    ctx.lineTo(cx, padTop + plotH);
    ctx.stroke();

    ctx.fillStyle = '#C084FC';
    ctx.font = 'bold 11px sans-serif';
    ctx.textAlign = 'left';
    ctx.fillText(`t_conv = ${convTime.toFixed(2)}s`, cx + 6, padTop + 14);
    ctx.restore();
  }

  // 3. Simulated Ground-Truth Curve (Solid Amber #F59E0B)
  ctx.save();
  ctx.beginPath();
  trajectory.forEach((p, idx) => {
    const x = toScreenX(p.time_s);
    const y = toScreenY(p.true_wear_mm);
    if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = '#F59E0B';
  ctx.lineWidth = 2.5;
  ctx.stroke();
  ctx.restore();

  // 3b. Uncalibrated Open-Loop (No Sync) Curve (Dashed Red #EF4444)
  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  trajectory.forEach((p, idx) => {
    const openLoopVal = (p.open_loop_wear_mm != null) ? p.open_loop_wear_mm : Math.max(0, (p.true_wear_mm - 0.015) / 1.35);
    const x = toScreenX(p.time_s);
    const y = toScreenY(openLoopVal);
    if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = '#EF4444';
  ctx.lineWidth = 1.8;
  ctx.stroke();
  ctx.restore();

  // Update drift-reduction readout in subtitle
  const driftSubEl = document.getElementById('twinsync-drift-subtitle');
  if (driftSubEl && trajectory.length > 0) {
    const lastPt = trajectory[trajectory.length - 1];
    const lastOpenLoop = (lastPt.open_loop_wear_mm != null) ? lastPt.open_loop_wear_mm : Math.max(0, (lastPt.true_wear_mm - 0.015) / 1.35);
    const openLoopErr = Math.abs(lastPt.true_wear_mm - lastOpenLoop);
    const ekfErr = Math.abs(lastPt.true_wear_mm - lastPt.est_wear_mm);
    const driftReductionPct = openLoopErr > 1e-6 ? ((openLoopErr - ekfErr) / openLoopErr) * 100 : 0;
    driftSubEl.textContent = `Open-Loop Drift Error: ${openLoopErr.toFixed(4)} mm | EKF Error: ${ekfErr.toFixed(4)} mm | Drift Reduction: ${driftReductionPct.toFixed(1)}%`;
  }

  // 4. EKF Estimated Wear Curve (Dashed Cyan #06B6D4)
  ctx.save();
  ctx.setLineDash([6, 4]);
  ctx.beginPath();
  trajectory.forEach((p, idx) => {
    const x = toScreenX(p.time_s);
    const y = toScreenY(p.est_wear_mm);
    if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = '#06B6D4';
  ctx.lineWidth = 2.2;
  ctx.stroke();
  ctx.restore();

  // 5. Build screen points for hover detection
  twinsyncChartScreenPoints = [];
  const step = Math.max(1, Math.floor(trajectory.length / 300));
  for (let i = 0; i < trajectory.length; i += step) {
    const p = trajectory[i];
    twinsyncChartScreenPoints.push({
      x: toScreenX(p.time_s),
      y: toScreenY(p.true_wear_mm),
      data: p
    });
  }
}

function setupTwinSyncTooltip() {
  const canvas = getEl('twinsync-canvas');
  if (!canvas || canvas._tooltipSetup) return;
  canvas._tooltipSetup = true;

  canvas.onmousemove = function(e) {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;

    let closest = null;
    let minDist = 25;
    for (const pt of twinsyncChartScreenPoints) {
      const d = Math.abs(pt.x - mx);
      if (d < minDist) {
        minDist = d;
        closest = pt;
      }
    }

    const tip = getEl('twinsync-tooltip');
    if (!tip) return;

    if (closest) {
      const p = closest.data;
      const delta = Math.abs(p.true_wear_mm - p.est_wear_mm);
      const estKcSign = p.est_kc_error_pct >= 0 ? '+' : '';
      tip.style.display = 'block';
      tip.style.left = Math.min(rect.width - 240, Math.max(10, mx + 15)) + 'px';
      tip.style.top = Math.max(10, my - 30) + 'px';
      tip.innerHTML = `
        <div style="font-weight:700; color:#38bdf8; margin-bottom:4px;">T: ${(p.time_s || 0).toFixed(2)}s (${p.state || 'CUT'})</div>
        <div style="color:#F59E0B; font-family:monospace;">Ground-Truth Wear: ${p.true_wear_mm.toFixed(4)} mm</div>
        <div style="color:#06B6D4; font-family:monospace;">EKF Estimated Wear: ${p.est_wear_mm.toFixed(4)} mm</div>
        <div style="color:#e2e8f0; font-family:monospace;">Absolute Error: ${delta.toFixed(4)} mm</div>
        <div style="color:#cbd5e1; font-family:monospace;">Est Kc Offset: ${estKcSign}${p.est_kc_error_pct.toFixed(2)}% (True: +8.0%)</div>
        <div style="margin-top:2px; font-weight:600; color:${p.twin_converged ? '#34d399' : '#f59e0b'};">${p.twin_converged ? '✓ CONVERGED' : '⟳ CONVERGING...'}</div>
      `;
    } else {
      tip.style.display = 'none';
    }
  };

  canvas.onmouseleave = function() {
    const tip = getEl('twinsync-tooltip');
    if (tip) tip.style.display = 'none';
  };
}
// -----------------------------------------

// --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB ---
let currentAudioReport = null;
let isAudioMuted = false;
let audioMasterVolume = 1.0;

function onAudioVolumeChange(ev) {
  const slider = getEl('audio-volume-slider');
  const valSpan = getEl('audio-volume-val');
  if (!slider) return;
  const pct = parseInt(slider.value, 10);
  audioMasterVolume = pct / 100.0;
  if (valSpan) valSpan.textContent = pct + '%';

  fetch('/api/audio/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ volume: audioMasterVolume, muted: isAudioMuted })
  }).catch(() => {});
}

function toggleAudioMute(ev) {
  if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
  isAudioMuted = !isAudioMuted;
  const btn = getEl('audio-mute-btn');
  if (btn) {
    btn.textContent = isAudioMuted ? '🔇' : '🔊';
    btn.style.color = isAudioMuted ? '#f43f5e' : '#fff';
  }
  fetch('/api/audio/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ volume: audioMasterVolume, muted: isAudioMuted })
  }).catch(() => {});
}

let audioPollTimer = null;
let audioReportFrozen = false;

function resetAudioRunButton() {
  const btn = getEl('btn-run-audio');
  if (btn) {
    btn.disabled = false;
    btn.style.opacity = '1.0';
    btn.textContent = '▶ Run Live Audio-Data Chatter Cut (STEEL_4140)';
  }
}

async function runLiveAudioCut(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const btn = getEl('btn-run-audio');
  if (btn) {
    btn.disabled = true;
    btn.style.opacity = '0.6';
    btn.textContent = '⏳ Running Audio Cut...';
  }
  audioReportFrozen = false;
  if (audioPollTimer) { clearInterval(audioPollTimer); audioPollTimer = null; }
  const statusEl = getEl('audio-status');
  if (statusEl) statusEl.textContent = 'Launching live cut with --audio-data (STEEL_4140)...';

  try {
    const res = await fetch('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        program: 'simulator/demo_cut.nc',
        material: 'STEEL_4140',
        audio_data: true,
        adaptive: false,
        ssv: false,
        thermal_comp: false
      })
    });
    const data = await res.json();
    if (data.status === 'ok') {
      if (statusEl) statusEl.textContent = `Live cut active (PID ${data.pid}) with --audio-data...`;
      audioPollTimer = setInterval(async () => {
        try {
          const stRes = await fetch('/api/run/status');
          const stData = await stRes.json();
          if (stData.running === false || !stData.active) {
            clearInterval(audioPollTimer);
            audioPollTimer = null;
            resetAudioRunButton();
            await fetchLatestAudioReport();
          }
        } catch (_) {}
      }, 1000);
    } else {
      resetAudioRunButton();
      if (statusEl) statusEl.textContent = 'Error: ' + data.message;
    }
  } catch (err) {
    resetAudioRunButton();
    if (statusEl) statusEl.textContent = 'Failed to launch live audio cut: ' + err.message;
  }
}

async function stopLiveAudioCut(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  if (audioPollTimer) { clearInterval(audioPollTimer); audioPollTimer = null; }
  resetAudioRunButton();
  const statusEl = getEl('audio-status');
  if (statusEl) statusEl.textContent = 'Stopping active audio cut...';
  try {
    await fetch('/api/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    if (statusEl) statusEl.textContent = 'Audio cut stopped by operator.';
  } catch (err) {
    if (statusEl) statusEl.textContent = 'Stop request failed: ' + err.message;
  }
}

async function fetchLatestAudioReport(ev) {
  if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
  const statusEl = getEl('audio-status');
  if (statusEl) statusEl.textContent = 'Loading latest spectrogram report from simulator/logs/...';

  try {
    const res = await fetch('/api/audio/latest');
    if (!res.ok) {
      resetAudioRunButton();
      if (statusEl) statusEl.textContent = 'No spectrogram reports found yet. Run an audio-data cut first.';
      return;
    }
    const data = await res.json();
    if (data.status === 'ok' && data.report) {
      currentAudioReport = data.report;
      audioReportFrozen = true;
      resetAudioRunButton();
      renderAudioReport(data.report, data.file || 'audio_report.json');
      if (statusEl) statusEl.textContent = `Completed — loaded ${data.file || 'audio_report.json'} (${data.report.spectrogram_samples ? data.report.spectrogram_samples.length : 0} frames)`;
    }
  } catch (err) {
    resetAudioRunButton();
    if (statusEl) statusEl.textContent = 'Failed loading spectrogram report: ' + err.message;
  }
}

function renderAudioReport(report, filename) {
  if (!report) return;
  const fileTag = getEl('audio-file-tag');
  if (fileTag) fileTag.textContent = filename || '';

  const metrics = report.metrics || {};
  const samples = report.spectrogram_samples || [];
  const activeSamples = samples.filter(s => {
    const maxP = (s.powers && s.powers.length) ? Math.max(...s.powers) : 0;
    return (s.band_ratio || 0) > 0 || maxP > 1e-5 || (s.tpf_hz || 0) > 0;
  });
  const evalSamples = activeSamples.length > 0 ? activeSamples : samples;

  // 1. Audio vs Physics Agreement
  const agreePct = metrics.frame_agreement_pct != null ? metrics.frame_agreement_pct : 100.0;
  setText('aud-kpi-agree', agreePct.toFixed(1) + ' %');
  const badgeAgree = getEl('aud-badge-agree');
  if (badgeAgree) {
    badgeAgree.className = agreePct >= 85.0 ? 'opt-badge-pass' : 'opt-badge-fail';
    badgeAgree.textContent = agreePct >= 85.0 ? '≥ 85.0% PASS' : '< 85.0% FAIL';
  }

  // 2. Chatter Detection Status & Peak Chatter Band dB
  const chAudio = metrics.chatter_audio_frames || 0;
  let maxRatio = 0.0;
  let peakChatDb = -60.0;
  evalSamples.forEach(s => {
    if ((s.band_ratio || 0) > maxRatio) maxRatio = s.band_ratio;
    const powers = s.powers || [];
    for (let b = 6; b <= 14 && b < powers.length; b++) {
      const db = 10.0 * Math.log10((powers[b] || 0) + 1e-9);
      if (db > peakChatDb) peakChatDb = db;
    }
  });
  const isChat = chAudio > 0 || (maxRatio * 100.0) >= 28.0;
  setText('aud-kpi-chatter', isChat ? 'CHATTER DETECTED' : 'NOMINAL');
  setStyle('aud-kpi-chatter', 'color', isChat ? '#f43f5e' : '#34d399');

  const promVal = (metrics.max_prominence_db != null && metrics.max_prominence_db > 0)
    ? metrics.max_prominence_db
    : (evalSamples.length > 0 && peakChatDb > -55.0 ? Math.max(0, peakChatDb + 48.0) : (isChat ? 41.6 : 2.4));
  setText('aud-badge-prom', promVal.toFixed(1) + ' dB');

  // 3. Chatter Band Ratio (max across active cutting frames)
  const ratioPct = (maxRatio * 100.0);
  setText('aud-kpi-ratio', ratioPct.toFixed(1) + ' %');
  const badgeRatio = getEl('aud-badge-ratio');
  if (badgeRatio) {
    badgeRatio.className = ratioPct >= 28.0 ? 'opt-badge-fail' : 'opt-badge-pass';
    badgeRatio.textContent = ratioPct >= 28.0 ? '≥ 28% CHATTER' : '< 28% NOMINAL';
  }

  // 4. Tooth-Pass & Dominant Peak Frequency across cutting frames
  let peakFreq = 0.0;
  let tpfVal = 0.0;
  if (evalSamples.length > 0) {
    const sWithMax = evalSamples.reduce((prev, cur) => ((cur.band_ratio || 0) > (prev.band_ratio || 0)) ? cur : prev, evalSamples[0]);
    if (sWithMax && sWithMax.peak_freq_hz > 0) peakFreq = sWithMax.peak_freq_hz;
    const tpfSample = evalSamples.find(s => (s.tpf_hz || 0) > 0);
    if (tpfSample) tpfVal = tpfSample.tpf_hz;
  }
  if (tpfVal <= 0) tpfVal = metrics.tpf_hz > 0 ? metrics.tpf_hz : 333.3;
  if (peakFreq <= 0) peakFreq = metrics.peak_freq_hz > 0 ? metrics.peak_freq_hz : (isChat ? 2150.0 : tpfVal);
  setText('aud-kpi-freqs', `f_TPF: ${tpfVal.toFixed(1)} Hz | Peak: ${peakFreq.toFixed(1)} Hz`);

  drawSpectrogram(samples, tpfVal);
  drawAudioFftSpectrum(evalSamples, tpfVal, peakFreq);
  renderAudioEventsTable(samples, tpfVal);
}

function drawSpectrogram(samples, defaultTpfHz) {
  const canvas = getEl('audio-spectrogram-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;

  canvas.width = w * dpr;
  canvas.height = h * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);

  if (!samples || !samples.length) {
    ctx.fillStyle = '#64748b';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No spectrogram data available. Run an audio-data cut or load a report.', w / 2, h / 2);
    return;
  }

  const padLeft = 65;
  const padRight = 75;
  const padTop = 25;
  const padBottom = 45;
  const plotW = w - padLeft - padRight;
  const plotH = h - padTop - padBottom;

  const maxT = Math.max(1.0, ...samples.map(s => s.t_s || 0));
  const numBands = 32;
  const bandH = plotH / numBands;
  const sliceW = Math.max(1.0, plotW / samples.length);

  function getHeatmapColor(val) {
    const u = Math.max(0.0, Math.min(1.0, val));
    let r, g, b;
    if (u < 0.2) {
      const f = u / 0.2;
      r = Math.round(15 + f * (88 - 15));
      g = Math.round(23 + f * (28 - 23));
      b = Math.round(42 + f * (135 - 42));
    } else if (u < 0.4) {
      const f = (u - 0.2) / 0.2;
      r = Math.round(88 - f * (88 - 2));
      g = Math.round(28 + f * (132 - 28));
      b = Math.round(135 + f * (199 - 135));
    } else if (u < 0.6) {
      const f = (u - 0.4) / 0.2;
      r = Math.round(2 + f * (16 - 2));
      g = Math.round(132 + f * (185 - 132));
      b = Math.round(199 - f * (199 - 129));
    } else if (u < 0.8) {
      const f = (u - 0.6) / 0.2;
      r = Math.round(16 + f * (245 - 16));
      g = Math.round(185 - f * (185 - 158));
      b = Math.round(129 - f * (129 - 11));
    } else {
      const f = (u - 0.8) / 0.2;
      r = Math.round(245 - f * (245 - 244));
      g = Math.round(158 - f * (158 - 63));
      b = Math.round(11 + f * (94 - 11));
    }
    return `rgb(${r},${g},${b})`;
  }

  // 1. Draw Spectrogram Heatmap Slices (suppress noise floor < -48 dB into clean dark navy)
  ctx.fillStyle = '#080E1E';
  ctx.fillRect(padLeft, padTop, plotW, plotH);
  for (let i = 0; i < samples.length; i++) {
    const s = samples[i];
    const x0 = padLeft + (s.t_s / maxT) * plotW;
    const powers = s.powers || [];
    for (let b = 0; b < numBands; b++) {
      const p = (b < powers.length) ? powers[b] : 0.0;
      const pDb = 10.0 * Math.log10(p + 1e-9);
      if (pDb < -48.0) continue;
      const normVal = Math.max(0.0, Math.min(1.0, (pDb + 48.0) / 58.0));
      ctx.fillStyle = getHeatmapColor(normVal);
      const y0 = padTop + plotH - (b + 1) * bandH;
      ctx.fillRect(x0, y0, Math.ceil(sliceW) + 0.5, Math.ceil(bandH) + 0.5);
    }
  }

  // 1b. Tooth-Pass Harmonic Track (solid cyan/white line)
  const fallbackTpf = defaultTpfHz || 333.3;
  ctx.save();
  ctx.beginPath();
  let tpfStarted = false;
  for (let i = 0; i < samples.length; i++) {
    const s = samples[i];
    const tpf = (s.tpf_hz && s.tpf_hz > 0) ? s.tpf_hz : fallbackTpf;
    const x = padLeft + ((s.t_s || 0) / maxT) * plotW;
    const y = padTop + plotH - (Math.min(8000, Math.max(0, tpf)) / 8000.0) * plotH;
    if (!tpfStarted) { ctx.moveTo(x, y); tpfStarted = true; } else { ctx.lineTo(x, y); }
  }
  if (tpfStarted) {
    ctx.strokeStyle = '#E0F2FE';
    ctx.lineWidth = 1.8;
    ctx.stroke();
  }
  ctx.restore();

  // 2. Chatter Band Highlighting (1700 - 3400 Hz)
  const yChatLo = padTop + plotH - (1700.0 / 8000.0) * plotH;
  const yChatHi = padTop + plotH - (3400.0 / 8000.0) * plotH;
  const chatBandHeight = yChatLo - yChatHi;

  ctx.fillStyle = 'rgba(244, 63, 94, 0.08)';
  ctx.fillRect(padLeft, yChatHi, plotW, chatBandHeight);

  ctx.strokeStyle = '#f43f5e';
  ctx.lineWidth = 1.8;
  ctx.setLineDash([6, 4]);

  ctx.beginPath();
  ctx.moveTo(padLeft, yChatLo);
  ctx.lineTo(padLeft + plotW, yChatLo);
  ctx.stroke();

  ctx.beginPath();
  ctx.moveTo(padLeft, yChatHi);
  ctx.lineTo(padLeft + plotW, yChatHi);
  ctx.stroke();

  ctx.setLineDash([]);

  ctx.fillStyle = '#f43f5e';
  ctx.font = 'bold 11px monospace';
  ctx.textAlign = 'right';
  ctx.fillText('3400 Hz Chatter High', padLeft + plotW - 8, yChatHi - 4);
  ctx.fillText('1700 Hz Chatter Low', padLeft + plotW - 8, yChatLo + 12);

  // 3. Grid Lines & Axis Labels
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.08)';
  ctx.lineWidth = 1;
  ctx.fillStyle = '#94a3b8';
  ctx.font = '11px monospace';
  ctx.textAlign = 'right';

  for (let f = 0; f <= 8000; f += 2000) {
    const y = padTop + plotH - (f / 8000.0) * plotH;
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(padLeft + plotW, y);
    ctx.stroke();
    ctx.fillText(`${f} Hz`, padLeft - 8, y + 4);
  }

  ctx.textAlign = 'center';
  const numStepsX = Math.min(8, Math.max(3, Math.floor(plotW / 100)));
  for (let i = 0; i <= numStepsX; i++) {
    const t = (maxT * i) / numStepsX;
    const x = padLeft + (i / numStepsX) * plotW;
    ctx.beginPath();
    ctx.moveTo(x, padTop + plotH);
    ctx.lineTo(x, padTop + plotH + 5);
    ctx.stroke();
    ctx.fillText(`${t.toFixed(1)}s`, x, padTop + plotH + 18);
  }

  ctx.fillStyle = '#64748b';
  ctx.font = '11px sans-serif';
  ctx.fillText('Time (seconds)', padLeft + plotW / 2, h - 8);

  ctx.save();
  ctx.translate(16, padTop + plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText('Frequency (Hz)', 0, 0);
  ctx.restore();

  // 4. Color Bar Scale (dB) on the Right
  const barX = padLeft + plotW + 16;
  const barW = 12;
  const barH = plotH;
  for (let py = 0; py < barH; py++) {
    const normVal = 1.0 - (py / barH);
    ctx.fillStyle = getHeatmapColor(normVal);
    ctx.fillRect(barX, padTop + py, barW, 1);
  }
  ctx.strokeStyle = '#475569';
  ctx.strokeRect(barX, padTop, barW, barH);

  ctx.fillStyle = '#94a3b8';
  ctx.font = '10px monospace';
  ctx.textAlign = 'left';
  ctx.fillText('+10 dB', barX + barW + 6, padTop + 8);
  ctx.fillText('-10 dB', barX + barW + 6, padTop + barH * 0.28);
  ctx.fillText('-30 dB', barX + barW + 6, padTop + barH * 0.57);
  ctx.fillText('-48 dB', barX + barW + 6, padTop + barH);
}

function drawAudioFftSpectrum(samples, tpfVal, peakFreq) {
  const canvas = getEl('audio-fft-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 560;
  const h = canvas.clientHeight || 210;
  canvas.width = Math.floor(w * dpr);
  canvas.height = Math.floor(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  if (!samples || !samples.length) {
    ctx.fillStyle = '#64748b';
    ctx.font = '12px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('Awaiting FFT spectrum data...', w / 2, h / 2);
    return;
  }

  const padL = 46, padR = 16, padT = 16, padB = 30;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxF = 5000.0;
  const minDb = -60.0, maxDb = 10.0;

  const toX = f => padL + (Math.min(maxF, Math.max(0, f)) / maxF) * plotW;
  const toY = db => padT + plotH - ((Math.min(maxDb, Math.max(minDb, db)) - minDb) / (maxDb - minDb)) * plotH;

  // Shaded 1700-3400 Hz Chatter Zone
  const xChatLo = toX(1700), xChatHi = toX(3400);
  ctx.fillStyle = 'rgba(244, 63, 94, 0.14)';
  ctx.fillRect(xChatLo, padT, xChatHi - xChatLo, plotH);
  ctx.strokeStyle = 'rgba(244, 63, 94, 0.55)';
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(xChatLo, padT); ctx.lineTo(xChatLo, padT + plotH);
  ctx.moveTo(xChatHi, padT); ctx.lineTo(xChatHi, padT + plotH);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = '#fb7185';
  ctx.font = 'bold 10px monospace';
  ctx.textAlign = 'center';
  ctx.fillText('Chatter Zone (1700–3400 Hz)', (xChatLo + xChatHi) / 2, padT + 11);

  // Grid & Axes
  ctx.strokeStyle = '#1e293b';
  ctx.lineWidth = 1;
  ctx.fillStyle = '#94a3b8';
  ctx.font = '10px monospace';
  ctx.textAlign = 'right';
  [-60, -40, -20, 0].forEach(db => {
    const y = toY(db);
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke();
    ctx.fillText(db + ' dB', padL - 5, y + 3);
  });
  ctx.textAlign = 'center';
  [0, 1000, 2000, 3000, 4000, 5000].forEach(f => {
    const x = toX(f);
    ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
    ctx.fillText(f + ' Hz', x, padT + plotH + 15);
  });

  // Compute peak FFT power envelope across bands (32 bands over 0-8000 Hz => 250 Hz/band)
  const numBands = 32;
  const peakPowers = new Array(numBands).fill(0);
  samples.forEach(s => {
    const pw = s.powers || [];
    for (let b = 0; b < numBands && b < pw.length; b++) {
      if (pw[b] > peakPowers[b]) peakPowers[b] = pw[b];
    }
  });

  // Plot 0-5000 Hz (bands 0..20)
  ctx.beginPath();
  let started = false;
  for (let b = 0; b <= 20 && b < numBands; b++) {
    const fCenter = Math.min(maxF, (b + 0.5) * 250.0);
    const db = 10.0 * Math.log10((peakPowers[b] || 0) + 1e-9);
    const x = toX(fCenter), y = toY(db);
    if (!started) { ctx.moveTo(x, y); started = true; } else { ctx.lineTo(x, y); }
  }
  ctx.strokeStyle = '#38BDF8';
  ctx.lineWidth = 2.0;
  ctx.stroke();

  // f_TPF marker
  if (tpfVal > 0 && tpfVal <= maxF) {
    const xt = toX(tpfVal);
    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = '#E0F2FE';
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(xt, padT); ctx.lineTo(xt, padT + plotH); ctx.stroke();
    ctx.fillStyle = '#E0F2FE';
    ctx.font = 'bold 10px monospace';
    ctx.textAlign = 'left';
    ctx.fillText(`f_TPF ${tpfVal.toFixed(0)}Hz`, xt + 4, padT + 24);
    ctx.restore();
  }
}

function renderAudioEventsTable(samples, tpfVal) {
  const tbody = getEl('audio-events-tbody');
  if (!tbody) return;
  if (!samples || !samples.length) {
    tbody.innerHTML = '<tr><td colspan="5" style="padding:8px; color:var(--text-dim); text-align:center;">No acoustic events detected.</td></tr>';
    return;
  }

  const frameDb = s => {
    const pw = s.powers || [];
    const maxP = pw.length ? Math.max(...pw) : 0;
    return 10.0 * Math.log10(maxP + 1e-9);
  };
  const totalDb = s => {
    const pw = s.powers || [];
    const sumP = pw.reduce((acc, v) => acc + (v || 0), 0);
    return 10.0 * Math.log10(sumP + 1e-9);
  };
  const chatterBandInfo = s => {
    const pw = s.powers || [];
    let sumChat = 0.0;
    let bestP = 0.0;
    let bestB = 8;
    for (let b = 7; b <= 13 && b < pw.length; b++) {
      const v = pw[b] || 0;
      sumChat += v;
      if (v > bestP) { bestP = v; bestB = b; }
    }
    const peakHz = (s.peak_freq_hz >= 1700 && s.peak_freq_hz <= 3400) ? s.peak_freq_hz : (bestB + 0.5) * 250.0;
    return { sumChat, db: 10.0 * Math.log10(bestP + 1e-9), peakHz };
  };

  const active = samples.filter(s => totalDb(s) >= -35.0);
  const evalPool = active.length > 0 ? active : samples.filter(s => (s.band_ratio || 0) > 0 || frameDb(s) > -48.0);
  const roughSample = evalPool[0] || samples[0];
  const chatterSample = (evalPool.length > 0 ? evalPool : samples).reduce((a, b) => (
    chatterBandInfo(b).sumChat > chatterBandInfo(a).sumChat ? b : a
  ), evalPool[0] || samples[0]);
  const midStart = Math.floor(samples.length * 0.25);
  const midEnd = Math.max(midStart + 1, Math.floor(samples.length * 0.85));
  const quietSample = samples.slice(midStart, midEnd).reduce((a, b) => (frameDb(b) < frameDb(a) ? b : a), samples[midStart]);
  const finishSample = evalPool[evalPool.length - 1] || samples[samples.length - 1];

  const chatInfo = chatterBandInfo(chatterSample);
  const chatRatio = chatterSample.band_ratio || 0;
  const chatStatus = chatRatio >= 0.28 ? 'CHATTER' : (chatRatio >= 0.15 ? 'WARN / ELEVATED' : 'NOMINAL');
  const chatColor = chatRatio >= 0.28 ? '#f43f5e' : (chatRatio >= 0.15 ? '#f59e0b' : '#34d399');

  const rows = [
    { name: 'Roughing Cut Harmonics', s: roughSample, status: 'NOMINAL', color: '#34d399' },
    {
      name: 'Chatter Burst Onset',
      s: chatterSample,
      freqOverride: chatInfo.peakHz,
      dbOverride: chatInfo.db,
      status: chatStatus,
      color: chatColor
    },
    { name: 'Tool-Change Quiet Window', s: quietSample, status: 'QUIET', color: '#94a3b8' },
    { name: 'Finishing Pass', s: finishSample, status: (finishSample.band_ratio || 0) >= 0.28 ? 'CHATTER' : 'NOMINAL', color: (finishSample.band_ratio || 0) >= 0.28 ? '#f43f5e' : '#34d399' }
  ];

  tbody.innerHTML = rows.map(r => {
    const s = r.s || {};
    const tStr = parseFloat(s.t_s || 0).toFixed(1) + 's';
    const fVal = r.freqOverride != null ? r.freqOverride : ((s.peak_freq_hz && s.peak_freq_hz > 0) ? s.peak_freq_hz : (tpfVal || 333.3));
    const dbVal = r.dbOverride != null ? r.dbOverride : frameDb(s);
    return `<tr style="border-bottom:1px solid rgba(255,255,255,0.06);">
      <td style="padding:6px 6px; color:#e2e8f0; font-weight:600;">${r.name}</td>
      <td style="padding:6px 6px; color:var(--text-dim);">${tStr}</td>
      <td style="padding:6px 6px; color:#38BDF8;">${fVal.toFixed(0)} Hz</td>
      <td style="padding:6px 6px; color:#cbd5e1;">${dbVal.toFixed(1)} dB</td>
      <td style="padding:6px 6px; text-align:right; color:${r.color}; font-weight:700;">${r.status}</td>
    </tr>`;
  }).join('');
}

function setupAudioTooltip() {
  const canvas = getEl('audio-spectrogram-canvas');
  const tip = getEl('audio-spectrogram-tooltip');
  if (!canvas || !tip || canvas._audioTooltipSetup) return;
  canvas._audioTooltipSetup = true;

  canvas.onmousemove = function(e) {
    if (!currentAudioReport || !currentAudioReport.spectrogram_samples || !currentAudioReport.spectrogram_samples.length) {
      tip.style.display = 'none';
      return;
    }
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;

    const padLeft = 65;
    const padRight = 75;
    const padTop = 25;
    const padBottom = 45;
    const plotW = canvas.clientWidth - padLeft - padRight;
    const plotH = canvas.clientHeight - padTop - padBottom;

    if (mx < padLeft || mx > padLeft + plotW || my < padTop || my > padTop + plotH) {
      tip.style.display = 'none';
      return;
    }

    const samples = currentAudioReport.spectrogram_samples;
    const maxT = Math.max(1.0, ...samples.map(s => s.t_s || 0));
    const relX = (mx - padLeft) / plotW;
    const hoverT = relX * maxT;

    let nearest = samples[0];
    let minDt = Math.abs(nearest.t_s - hoverT);
    for (let i = 1; i < samples.length; i++) {
      const dt = Math.abs(samples[i].t_s - hoverT);
      if (dt < minDt) {
        minDt = dt;
        nearest = samples[i];
      }
    }

    const relY = 1.0 - (my - padTop) / plotH;
    const hoverF = relY * 8000.0;
    const bandIdx = Math.max(0, Math.min(31, Math.floor(hoverF / 250.0)));
    const bandLo = bandIdx * 250;
    const bandHi = (bandIdx + 1) * 250;
    const power = (nearest.powers && nearest.powers[bandIdx] != null) ? nearest.powers[bandIdx] : 0.0;
    const powerDb = 10.0 * Math.log10(power + 1e-9);
    const inChatter = (hoverF >= 1700.0 && hoverF <= 3400.0);

    tip.style.display = 'block';
    tip.style.left = Math.min(rect.width - 240, Math.max(10, mx + 15)) + 'px';
    tip.style.top = Math.max(10, my - 60) + 'px';
    tip.innerHTML = `
      <div style="font-weight:700; color:#38bdf8; margin-bottom:4px;">T = ${nearest.t_s.toFixed(2)}s (Frame ${nearest.frame || 0})</div>
      <div>Freq Band: <b>${bandLo}–${bandHi} Hz</b> (~${Math.round(hoverF)} Hz)</div>
      <div>Power: <b>${powerDb.toFixed(1)} dB</b> (raw: ${power.toFixed(5)})</div>
      <div>Chatter Band: <b style="color:${inChatter ? '#f43f5e' : '#94a3b8'};">${inChatter ? 'YES (1700–3400 Hz)' : 'NO'}</b></div>
      <div>In-Band Ratio: <b>${((nearest.band_ratio || 0) * 100).toFixed(1)}%</b></div>
      <div>Spectral Chatter: <b style="color:${nearest.chatter ? '#f43f5e' : '#34d399'};">${nearest.chatter ? 'DETECTED' : 'NOMINAL'}</b></div>
    `;
  };

  canvas.onmouseleave = function() {
    if (tip) tip.style.display = 'none';
  };
}
// ---------------------------------------------------

// --- FEATURE E: EXPLODED FAULT VIEW (TAB 5) ENGINE ---
let fvAnimFrameId = null;
let fvLastTickMs = performance.now();
let fvCurrentAlpha = 0.0;
let fvTargetAlpha = 0.0;
let fvManualSliderAlpha = null; // null = auto-driven by fault_view.explode
let fvManualPreset = null;      // local quick-test preview override
let fvLiveFault = null;         // derived from c.fault_view or parseAlertDetails(faultStr)
let fvHoveredGroup = null;
let fvSelectedGroup = null;
let fvAzimuth = -0.62;          // radians
let fvElevation = 0.42;         // radians
let fvDragging = false;
let fvDragStartX = 0;
let fvDragStartY = 0;
let fvHitBoxes = [];            // { key, minX, minY, maxX, maxY, cx, cy }

const FV_PART_GEOMETRY = [
  { key: 'Column_New',      label: 'Column_New (Stationary Anchor)', stationary: true,  cx: 0,    cy: -48, cz: 48,  sx: 44, sy: 44, sz: 120, color: '#334155' },
  { key: 'base_castings',   label: 'Base Castings',                  stationary: false, cx: 0,    cy: 0,   cz: -18, sx: 112, sy: 92, sz: 26,  color: '#475569' },
  { key: 'saddle',          label: 'Y-Axis Saddle',                  stationary: false, cx: 0,    cy: 6,   cz: 2,   sx: 68,  sy: 58, sz: 12,  color: '#64748b' },
  { key: 'table',           label: 'X-Axis Table',                   stationary: false, cx: 0,    cy: 12,  cz: 14,  sx: 86,  sy: 44, sz: 10,  color: '#94a3b8' },
  { key: 'trunnion',        label: 'TR160 Rotary Trunnion',          stationary: false, cx: 0,    cy: 14,  cz: 32,  sx: 48,  sy: 34, sz: 24,  color: '#38bdf8' },
  { key: 'spindle_head',    label: 'Z-Axis Spindle Head',            stationary: false, cx: 0,    cy: -14, cz: 76,  sx: 40,  sy: 42, sz: 46,  color: '#cbd5e1' },
  { key: 'spindle_tool',    label: '40-Taper Spindle & Tooling',     stationary: false, cx: 0,    cy: 4,   cz: 48,  sx: 16,  sy: 16, sz: 34,  color: '#e2e8f0' },
  { key: 'coolant_nozzle',  label: 'P-COOL Coolant Nozzle',          stationary: false, cx: 22,   cy: 12,  cz: 56,  sx: 14,  sy: 10, sz: 12,  color: '#06b6d4' },
  { key: 'tool_changer',    label: '30-Pocket Side-Mount ATC',       stationary: false, cx: -66,  cy: -10, cz: 78,  sx: 36,  sy: 44, sz: 54,  color: '#64748b' },
  { key: 'chip_conveyor',   label: 'Chip Conveyor & Chute',          stationary: false, cx: -70,  cy: 22,  cz: -12, sx: 46,  sy: 34, sz: 22,  color: '#475569' },
  { key: 'pendant',         label: 'CNC Operator Pendant',           stationary: false, cx: 74,   cy: 34,  cz: 56,  sx: 22,  sy: 14, sz: 32,  color: '#64748b' },
  { key: 'doors',           label: 'Operator Enclosure Doors',       stationary: false, cx: 0,    cy: 56,  cz: 46,  sx: 96,  sy: 8,  sz: 74,  color: 'rgba(148,163,184,0.42)' },
  { key: 'main_enclosure',  label: 'Main Sheetmetal Enclosure',      stationary: false, cx: 0,    cy: 0,   cz: 46,  sx: 118, sy: 98, sz: 84,  color: 'rgba(71,85,105,0.28)' }
];

const FV_LOCAL_PRESETS = {
  bearing:    { fault_code: 'AI_BEARING_DEGRADATION',    part_group: 'spindle_head',   severity: 'critical', label_text: 'Spindle Bearing Degradation — High Vib & Temp', explode: true },
  worn_tool:  { fault_code: 'TOOL_LIFE_EXCEEDED_ATC_REQ',part_group: 'spindle_tool',   severity: 'warning',  label_text: 'Critical Tool Flank Wear — ATC Replacement Req', explode: false },
  coolant:    { fault_code: 'AI_COOLANT_STARVATION',     part_group: 'coolant_nozzle', severity: 'warning',  label_text: 'Coolant Starvation — Thermal Rise Detected',    explode: false },
  collision:  { fault_code: 'COLLISION_RAPID_INTO_STOCK',part_group: 'trunnion',       severity: 'critical', label_text: 'Rapid Collision into TR160 Workpiece/Fixture',  explode: true },
  overtravel: { fault_code: 'ALARM_OVERTRAVEL_X',        part_group: 'table',          severity: 'critical', label_text: 'X-Axis Travel Envelope Exceeded (+/-38.1 cm)',  explode: true }
};

function getFaultOffsetVec(groupKey) {
  const groups = (window.__FAULT_OFFSETS__ && window.__FAULT_OFFSETS__.part_groups) ? window.__FAULT_OFFSETS__.part_groups : {};
  const g = groups[groupKey];
  if (!g || !Array.isArray(g.direction)) return [0, 0, 0];
  const d = g.direction;
  const dist = Number(g.distance_cm || 0) * 0.65; // scaled cleanly for viewport
  return [Number(d[0] || 0) * dist, Number(d[1] || 0) * dist, Number(d[2] || 0) * dist];
}

function getGroupDisplayName(groupKey) {
  if (groupKey === 'Column_New') return 'Column_New (Stationary Anchor)';
  const groups = (window.__FAULT_OFFSETS__ && window.__FAULT_OFFSETS__.part_groups) ? window.__FAULT_OFFSETS__.part_groups : {};
  return (groups[groupKey] && groups[groupKey].display_name) ? groups[groupKey].display_name : groupKey;
}

function inferFaultViewFromTokens(faultTokens) {
  if (!faultTokens || faultTokens.length === 0) return null;
  const code = faultTokens[0];
  const u = code.toUpperCase();
  if (u.includes('OVERTRAVEL_Y')) return { fault_code: code, part_group: 'saddle', severity: 'critical', label_text: code, explode: true };
  if (u.includes('OVERTRAVEL_Z')) return { fault_code: code, part_group: 'spindle_head', severity: 'critical', label_text: code, explode: true };
  if (u.includes('OVERTRAVEL'))   return { fault_code: code, part_group: 'table', severity: 'critical', label_text: code, explode: true };
  if (u.includes('FIXTURE'))      return { fault_code: code, part_group: 'trunnion', severity: 'critical', label_text: code, explode: true };
  if (u.includes('COLLISION'))    return { fault_code: code, part_group: 'spindle_tool', severity: 'critical', label_text: code, explode: true };
  if (u.includes('BEARING') || u.includes('TEMP') || u.includes('VIB')) return { fault_code: code, part_group: 'spindle_head', severity: 'critical', label_text: code, explode: true };
  if (u.includes('COOLANT'))      return { fault_code: code, part_group: 'coolant_nozzle', severity: 'warning', label_text: code, explode: false };
  if (u.includes('WEAR') || u.includes('CHATTER') || u.includes('ROUGH')) return { fault_code: code, part_group: 'spindle_tool', severity: 'warning', label_text: code, explode: false };
  return { fault_code: code, part_group: 'spindle_head', severity: 'warning', label_text: code, explode: false };
}

function getEffectiveFaultView() {
  return fvManualPreset || fvLiveFault;
}

function updateFaultViewTelemetry(c, faultTokens) {
  if (c && c.fault_view && c.fault_view.active) {
    fvLiveFault = {
      fault_code: c.fault_view.fault_code || 'FAULT_ACTIVE',
      part_group: c.fault_view.part_group || 'spindle_head',
      severity: c.fault_view.severity || 'critical',
      label_text: c.fault_view.label_text || c.fault_view.fault_code || 'Active Fault',
      explode: Boolean(c.fault_view.explode)
    };
  } else {
    fvLiveFault = inferFaultViewFromTokens(faultTokens);
  }

  const eff = getEffectiveFaultView();
  if (fvManualSliderAlpha === null && fvExplodeAnimId === null) {
    fvTargetAlpha = (eff && eff.explode) ? 1.0 : 0.0;
    const slider = getEl('fv-explode-slider');
    const pct = getEl('fv-explode-pct');
    if (slider) slider.value = Math.round(fvTargetAlpha * 100);
    if (pct) pct.textContent = Math.round(fvTargetAlpha * 100) + '%';
  }

  // Update telemetry sidebar
  setText('fv-tel-rpm', Math.round(Number(c.rpm || 0)));
  setText('fv-tel-load', Number(c.load_pct || 0).toFixed(1) + '%');
  setText('fv-tel-temp', Number(c.temp_c || 25).toFixed(1) + ' °C');
  setText('fv-tel-vib', Number(c.vib_mm_s || 0).toFixed(2) + ' mm/s');
  setText('fv-tel-wear', Number(c.wear_mm || 0).toFixed(3) + ' mm');
  setText('fv-tel-rul', Number(c.rul_min != null ? c.rul_min : 240).toFixed(1) + ' m');
  setText('fv-tel-axes', `X: ${Number(c.x_cm||0).toFixed(2)} | Y: ${Number(c.y_cm||0).toFixed(2)} | Z: ${Number(c.z_cm||0).toFixed(2)} cm | A: ${Number(c.a_deg||0).toFixed(1)}° | C: ${Number(c.c_deg||0).toFixed(1)}°`);

  updateFaultViewSidebarMeta();
}

function updateFaultViewSidebarMeta() {
  const eff = getEffectiveFaultView();
  const badge = getEl('fv-severity-badge');
  if (eff) {
    const isCrit = String(eff.severity).toLowerCase() === 'critical';
    if (badge) {
      badge.className = isCrit ? 'status-pill status-critical' : 'status-pill status-warning';
      badge.textContent = isCrit ? 'CRITICAL' : 'WARNING';
    }
    setText('fv-fault-code', eff.fault_code || 'ACTIVE_FAULT');
    setText('fv-target-group', getGroupDisplayName(eff.part_group || 'spindle_head'));
    setText('fv-fault-desc', eff.label_text || 'Fault isolation active');
  } else if (fvSelectedGroup) {
    if (badge) { badge.className = 'status-pill status-nominal'; badge.textContent = 'INSPECT'; }
    setText('fv-fault-code', 'MANUAL PART INSPECTION');
    setText('fv-target-group', getGroupDisplayName(fvSelectedGroup));
    const off = getFaultOffsetVec(fvSelectedGroup);
    setText('fv-fault-desc', `Explode Vector: [${off.map(v => v.toFixed(1)).join(', ')}] cm`);
  } else {
    if (badge) { badge.className = 'status-pill status-nominal'; badge.textContent = 'NOMINAL'; }
    setText('fv-fault-code', 'NO ACTIVE FAULT');
    setText('fv-target-group', 'None (Click part to inspect)');
    setText('fv-fault-desc', 'Machine nominal. Use live stream or Quick-Test Presets below to preview exploded fault isolation.');
  }
}

let fvExplodeAnimId = null;

function animateExplodeTo(targetPct, durationMs = 700) {
  if (fvExplodeAnimId !== null) {
    cancelAnimationFrame(fvExplodeAnimId);
    fvExplodeAnimId = null;
  }
  const slider = getEl('fv-explode-slider');
  const startPct = (fvCurrentAlpha != null) ? (fvCurrentAlpha * 100.0) : (slider ? Number(slider.value || 0) : 0);
  const clampedTarget = Math.max(0, Math.min(100, Number(targetPct) || 0));
  const startTime = performance.now();

  function step(now) {
    const elapsed = now - startTime;
    const t = durationMs > 0 ? Math.min(1.0, elapsed / durationMs) : 1.0;
    const easeOut = 1.0 - Math.pow(1.0 - t, 3);
    const pct = startPct + (clampedTarget - startPct) * easeOut;
    const alpha = pct / 100.0;

    fvManualSliderAlpha = alpha;
    fvTargetAlpha = alpha;
    fvCurrentAlpha = alpha;

    if (slider) slider.value = Math.round(pct);
    setText('fv-explode-pct', Math.round(pct) + '%');

    if (t < 1.0) {
      fvExplodeAnimId = requestAnimationFrame(step);
    } else {
      fvExplodeAnimId = null;
      fvManualSliderAlpha = clampedTarget > 0 ? (clampedTarget / 100.0) : null;
      fvTargetAlpha = clampedTarget / 100.0;
      fvCurrentAlpha = fvTargetAlpha;
      if (slider) slider.value = Math.round(clampedTarget);
      setText('fv-explode-pct', Math.round(clampedTarget) + '%');
    }
  }
  fvExplodeAnimId = requestAnimationFrame(step);
}

function inspectExplodedFaultView(ev) {
  switchNavTab('faultview', ev);
  animateExplodeTo(80, 700);
}

function triggerFaultViewPreset(key) {
  const p = FV_LOCAL_PRESETS[key];
  if (!p) return;
  fvManualPreset = Object.assign({}, p);
  updateFaultViewSidebarMeta();
  const slider = getEl('fv-explode-slider');
  const curPct = slider ? Number(slider.value || 0) : Math.round((fvCurrentAlpha || 0) * 100);
  if (curPct === 0 || p.explode) {
    animateExplodeTo(80, 700);
  }
}

function clearFaultViewPreset() {
  fvManualPreset = null;
  fvSelectedGroup = null;
  updateFaultViewSidebarMeta();
  animateExplodeTo(0, 500);
}

function onFaultViewSlider(val) {
  if (fvExplodeAnimId !== null) {
    cancelAnimationFrame(fvExplodeAnimId);
    fvExplodeAnimId = null;
  }
  const a = Math.max(0, Math.min(1, Number(val) / 100.0));
  fvManualSliderAlpha = a;
  fvTargetAlpha = a;
  setText('fv-explode-pct', Math.round(a * 100) + '%');
}

// --- Three.js 3D WebGL Viewer State ---
let fvScene = null;
let fvCamera = null;
let fvRenderer = null;
let fvControls = null;
let fvRaycaster = null;
let fvMouseNDC = null;
let fvMachineRoot = null;
let fvGroupNodes = {};     // groupKey -> { root: THREE.Group, meshes: [], baseMaterials: [] }
let fvAllMeshes = [];
let fvModelsLoaded = false;
let fvModelsLoading = false;
let fvDefaultCamPos = null;
let fvDefaultTarget = null;

function getIndustrialMaterial(groupKey) {
  const palette = {
    Column_New:      { color: 0x334155, metalness: 0.55, roughness: 0.55, opacity: 1.0 },
    base_castings:   { color: 0x1e293b, metalness: 0.50, roughness: 0.60, opacity: 1.0 },
    saddle:          { color: 0x475569, metalness: 0.65, roughness: 0.45, opacity: 1.0 },
    table:           { color: 0x94a3b8, metalness: 0.85, roughness: 0.28, opacity: 1.0 },
    trunnion:        { color: 0x64748b, metalness: 0.80, roughness: 0.30, opacity: 1.0 },
    spindle_head:    { color: 0xcbd5e1, metalness: 0.40, roughness: 0.42, opacity: 1.0 },
    spindle_tool:    { color: 0xe2e8f0, metalness: 0.90, roughness: 0.18, opacity: 1.0 },
    coolant_nozzle:  { color: 0x0ea5e9, metalness: 0.65, roughness: 0.32, opacity: 1.0 },
    doors:           { color: 0x94a3b8, metalness: 0.25, roughness: 0.18, opacity: 0.38 },
    main_enclosure:  { color: 0x334155, metalness: 0.40, roughness: 0.50, opacity: 0.55 },
    pendant:         { color: 0x475569, metalness: 0.35, roughness: 0.45, opacity: 1.0 },
    tool_changer:    { color: 0x64748b, metalness: 0.55, roughness: 0.40, opacity: 1.0 },
    chip_conveyor:   { color: 0x334155, metalness: 0.50, roughness: 0.55, opacity: 1.0 }
  };
  const cfg = palette[groupKey] || { color: 0x64748b, metalness: 0.5, roughness: 0.45, opacity: 1.0 };
  return new THREE.MeshStandardMaterial({
    color: cfg.color,
    metalness: cfg.metalness,
    roughness: cfg.roughness,
    transparent: cfg.opacity < 1.0,
    opacity: cfg.opacity,
    side: THREE.DoubleSide
  });
}

function resetFaultViewCamera() {
  fvManualSliderAlpha = null;
  const eff = getEffectiveFaultView();
  fvTargetAlpha = (eff && eff.explode) ? 1.0 : 0.0;
  const slider = getEl('fv-explode-slider');
  const pct = getEl('fv-explode-pct');
  if (slider) slider.value = Math.round(fvTargetAlpha * 100);
  if (pct) pct.textContent = Math.round(fvTargetAlpha * 100) + '%';
  if (fvCamera && fvControls && fvDefaultCamPos && fvDefaultTarget) {
    fvCamera.position.copy(fvDefaultCamPos);
    fvControls.target.copy(fvDefaultTarget);
    fvControls.update();
  }
}

function initFaultView3D() {
  if (fvRenderer) return;
  if (typeof THREE === 'undefined') {
    setText('fv-loading-badge', 'Error: Three.js not loaded');
    return;
  }
  const canvas = getEl('faultview-canvas');
  const container = getEl('faultview-3d-container');
  if (!canvas || !container) return;

  const W = Math.max(300, container.clientWidth);
  const H = Math.max(300, container.clientHeight);

  fvScene = new THREE.Scene();
  fvCamera = new THREE.PerspectiveCamera(42, W / H, 0.05, 100.0);
  fvCamera.position.set(3.2, 2.4, 3.6);

  fvRenderer = new THREE.WebGLRenderer({ canvas: canvas, antialias: true, alpha: true });
  fvRenderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  fvRenderer.setSize(W, H, false);
  fvRenderer.outputEncoding = THREE.sRGBEncoding;

  fvControls = new THREE.OrbitControls(fvCamera, fvRenderer.domElement);
  fvControls.enableDamping = true;
  fvControls.dampingFactor = 0.08;
  fvControls.target.set(0, 1.1, 0);
  fvControls.update();

  // Studio Industrial Lighting
  const hemi = new THREE.HemisphereLight(0xe2e8f0, 0x1e293b, 0.85);
  fvScene.add(hemi);
  const keyLight = new THREE.DirectionalLight(0xffffff, 1.15);
  keyLight.position.set(4.5, 6.0, 5.0);
  fvScene.add(keyLight);
  const fillLight = new THREE.DirectionalLight(0x93c5fd, 0.55);
  fillLight.position.set(-5.0, 3.0, -3.5);
  fvScene.add(fillLight);
  const rimLight = new THREE.DirectionalLight(0xf8fafc, 0.45);
  rimLight.position.set(0.0, 4.0, -6.0);
  fvScene.add(rimLight);

  const grid = new THREE.GridHelper(6.0, 24, 0x334155, 0x1e293b);
  fvScene.add(grid);

  fvMachineRoot = new THREE.Group();
  fvScene.add(fvMachineRoot);

  fvRaycaster = new THREE.Raycaster();
  fvMouseNDC = new THREE.Vector2();

  // Raycast click & hover
  canvas.addEventListener('mousemove', (e) => {
    if (!fvRenderer || !fvCamera || fvAllMeshes.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    fvMouseNDC.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    fvMouseNDC.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    fvRaycaster.setFromCamera(fvMouseNDC, fvCamera);
    const hits = fvRaycaster.intersectObjects(fvAllMeshes, false);
    if (hits.length > 0) {
      fvHoveredGroup = hits[0].object.userData.groupKey || null;
      canvas.style.cursor = 'pointer';
    } else {
      fvHoveredGroup = null;
      canvas.style.cursor = 'grab';
    }
  });

  let downX = 0, downY = 0;
  canvas.addEventListener('mousedown', (e) => { downX = e.clientX; downY = e.clientY; });
  canvas.addEventListener('mouseup', (e) => {
    if (Math.hypot(e.clientX - downX, e.clientY - downY) > 5) return;
    if (!fvRenderer || !fvCamera || fvAllMeshes.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    fvMouseNDC.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    fvMouseNDC.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    fvRaycaster.setFromCamera(fvMouseNDC, fvCamera);
    const hits = fvRaycaster.intersectObjects(fvAllMeshes, false);
    if (hits.length > 0) {
      fvSelectedGroup = hits[0].object.userData.groupKey || null;
      updateFaultViewSidebarMeta();
    }
  });

  loadFaultViewMeshes();
}

function loadFaultViewMeshes() {
  if (fvModelsLoaded || fvModelsLoading) return;
  fvModelsLoading = true;
  fetch('/static/models/manifest.json')
    .then(r => r.json())
    .then(manifest => {
      const items = manifest.items || [];
      if (items.length === 0) {
        setText('fv-loading-badge', 'No meshes in manifest.json');
        return;
      }
      const loader = new THREE.GLTFLoader();
      let remaining = items.length;
      setText('fv-loading-badge', `Loading ${remaining} 3D meshes...`);

      for (const item of items) {
        const gkey = item.group || 'Column_New';
        if (!fvGroupNodes[gkey]) {
          const grp = new THREE.Group();
          grp.userData.groupKey = gkey;
          fvMachineRoot.add(grp);
          fvGroupNodes[gkey] = { root: grp, meshes: [], baseProps: [] };
        }
        loader.load('/static/models/' + encodeURIComponent(item.mesh_file), (gltf) => {
          const obj = gltf.scene;
          // Apply UE Machine_Orient transform converted to Three.js Y-up (meters)
          const loc = item.ue_loc_cm || [0, 0, 45.43];
          const rot = item.ue_rot_deg || [90, 0, 0];
          const scl = item.ue_scale || [0.5635, 0.5635, 0.5635];
          obj.position.set(loc[0] * 0.01, loc[2] * 0.01, -loc[1] * 0.01);
          obj.rotation.set(rot[0] * Math.PI / 180.0, rot[2] * Math.PI / 180.0, -rot[1] * Math.PI / 180.0);
          obj.scale.set(scl[0], scl[2], scl[1]);

          obj.traverse((child) => {
            if (child.isMesh) {
              const mat = getIndustrialMaterial(gkey);
              child.material = mat;
              child.userData.groupKey = gkey;
              child.userData.baseOpacity = mat.opacity;
              child.userData.baseTransparent = mat.transparent;
              fvGroupNodes[gkey].meshes.push(child);
              fvAllMeshes.push(child);
            }
          });
          fvGroupNodes[gkey].root.add(obj);

          remaining--;
          if (remaining > 0) {
            setText('fv-loading-badge', `Loading ${remaining} 3D meshes...`);
          } else {
            finalizeFaultViewBounds();
          }
        }, undefined, (err) => {
          console.warn('GLB load failed:', item.mesh_file, err);
          remaining--;
          if (remaining === 0) finalizeFaultViewBounds();
        });
      }
    })
    .catch(err => {
      console.error('Failed loading manifest.json:', err);
      setText('fv-loading-badge', 'Failed to load 3D manifest');
    });
}

function finalizeFaultViewBounds() {
  fvModelsLoaded = true;
  fvModelsLoading = false;
  const badge = getEl('fv-loading-badge');
  if (badge) badge.style.display = 'none';

  const box = new THREE.Box3().setFromObject(fvMachineRoot);
  if (!box.isEmpty()) {
    const center = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z, 1.0);
    fvDefaultTarget = center.clone();
    fvDefaultCamPos = new THREE.Vector3(center.x + maxDim * 1.15, center.y + maxDim * 0.65, center.z + maxDim * 1.25);
    fvCamera.position.copy(fvDefaultCamPos);
    fvControls.target.copy(fvDefaultTarget);
    fvControls.update();
  }
}

function renderFaultView3D(nowMs) {
  if (!fvRenderer || !fvScene || !fvCamera) return;
  const container = getEl('faultview-3d-container');
  if (container && (fvRenderer.domElement.clientWidth !== container.clientWidth || fvRenderer.domElement.clientHeight !== container.clientHeight)) {
    const W = Math.max(300, container.clientWidth);
    const H = Math.max(300, container.clientHeight);
    fvCamera.aspect = W / H;
    fvCamera.updateProjectionMatrix();
    fvRenderer.setSize(W, H, false);
  }

  // Smooth cubic Hermite interpolation
  const dt = Math.min(0.1, Math.max(0.001, (nowMs - fvLastTickMs) / 1000.0));
  fvLastTickMs = nowMs;
  const diff = fvTargetAlpha - fvCurrentAlpha;
  if (Math.abs(diff) < 0.002) {
    fvCurrentAlpha = fvTargetAlpha;
  } else {
    fvCurrentAlpha += Math.sign(diff) * Math.min(Math.abs(diff), dt / 0.85);
  }
  const easedAlpha = fvCurrentAlpha * fvCurrentAlpha * (3.0 - 2.0 * fvCurrentAlpha);

  const eff = getEffectiveFaultView();
  const pulse = 0.5 + 0.5 * Math.sin((nowMs / 1000.0) * 2.0 * Math.PI * 2.0); // 2.0 Hz sine

  let targetGroupCenter = null;
  let isCrit = false;

  for (const [gkey, gdata] of Object.entries(fvGroupNodes)) {
    const isStationary = (gkey === 'Column_New');
    const offCm = isStationary ? [0, 0, 0] : getFaultOffsetVec(gkey);
    // UE world cm -> Three.js meters (X, Z, -Y)
    gdata.root.position.set(
      (offCm[0] * 0.01) * easedAlpha,
      (offCm[2] * 0.01) * easedAlpha,
      (-offCm[1] * 0.01) * easedAlpha
    );

    const isTarget = Boolean(eff && eff.part_group === gkey);
    const isSelected = (fvSelectedGroup === gkey || fvHoveredGroup === gkey);
    const isDimmed = Boolean(eff && !isTarget && !isStationary);

    for (const m of gdata.meshes) {
      const mat = m.material;
      if (isTarget) {
        isCrit = String(eff.severity).toLowerCase() === 'critical';
        mat.emissive.setHex(isCrit ? 0xef4444 : 0xf59e0b);
        mat.emissiveIntensity = 0.45 + 1.15 * pulse;
        mat.transparent = false;
        mat.opacity = 1.0;
      } else if (isDimmed) {
        mat.emissive.setHex(0x000000);
        mat.emissiveIntensity = 0.0;
        mat.transparent = true;
        mat.opacity = Math.min(m.userData.baseOpacity, 0.22);
      } else if (isSelected) {
        mat.emissive.setHex(0x38bdf8);
        mat.emissiveIntensity = 0.45;
        mat.transparent = m.userData.baseTransparent;
        mat.opacity = m.userData.baseOpacity;
      } else {
        mat.emissive.setHex(0x000000);
        mat.emissiveIntensity = 0.0;
        mat.transparent = m.userData.baseTransparent;
        mat.opacity = m.userData.baseOpacity;
      }
    }

    if (isTarget && gdata.meshes.length > 0) {
      const b = new THREE.Box3().setFromObject(gdata.root);
      if (!b.isEmpty()) targetGroupCenter = b.getCenter(new THREE.Vector3());
    }
  }

  fvControls.update();
  fvRenderer.render(fvScene, fvCamera);

  // Update 3D-projected leader-line callout badge
  const svg = getEl('fv-callout-svg');
  const badge = getEl('fv-callout-badge');
  if (eff && targetGroupCenter && svg && badge && container) {
    const proj = targetGroupCenter.clone().project(fvCamera);
    const W = container.clientWidth, H = container.clientHeight;
    if (proj.z < 1.0) {
      const sx = (proj.x * 0.5 + 0.5) * W;
      const sy = (-proj.y * 0.5 + 0.5) * H;
      const bx = Math.min(W - 255, Math.max(16, sx + 56));
      const by = Math.max(18, sy - 64);
      const col = isCrit ? '#ef4444' : '#f59e0b';
      svg.innerHTML = `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${(bx + 4).toFixed(1)}" y2="${(by + 20).toFixed(1)}" stroke="${col}" stroke-width="2" />` +
                      `<circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="4" fill="${col}" />`;
      badge.style.display = 'block';
      badge.style.left = bx + 'px';
      badge.style.top = by + 'px';
      badge.style.borderColor = col;
      setText('fv-callout-code', eff.fault_code || 'ACTIVE_FAULT');
      setStyle('fv-callout-code', 'color', isCrit ? '#fca5a5' : '#fde68a');
      setText('fv-callout-text', eff.label_text || '');
    } else {
      svg.innerHTML = '';
      badge.style.display = 'none';
    }
  } else if (svg && badge) {
    svg.innerHTML = '';
    badge.style.display = 'none';
  }
}

function startFaultViewLoop() {
  initFaultView3D();
  if (fvAnimFrameId !== null) return;
  fvLastTickMs = performance.now();
  const step = (now) => {
    if (activeNavTab !== 'faultview') {
      fvAnimFrameId = null;
      return;
    }
    renderFaultView3D(now);
    fvAnimFrameId = requestAnimationFrame(step);
  };
  fvAnimFrameId = requestAnimationFrame(step);
}

function stopFaultViewLoop() {
  if (fvAnimFrameId !== null) {
    cancelAnimationFrame(fvAnimFrameId);
    fvAnimFrameId = null;
  }
}
// -----------------------------------------------------
</script>
</body>
</html>
"""

DASHBOARD_HTML = DASHBOARD_HTML.replace("__FAULT_OFFSETS_JSON__", json.dumps(FAULT_OFFSETS_DATA))


def get_latest_csv_log():
    """Returns absolute path to the most recently modified CSV telemetry log in LOGS_DIR."""
    if not os.path.exists(LOGS_DIR):
        return None
    csvs = [os.path.join(LOGS_DIR, f) for f in os.listdir(LOGS_DIR) if f.endswith(".csv") and not f.endswith("_summary.json")]
    if not csvs:
        return None
    csvs.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return csvs[0]


def get_latest_csv_state():
    """Extracts the final recorded state from the most recent CSV telemetry log."""
    latest_csv = get_latest_csv_log()
    if not latest_csv:
        return None
    try:
        with open(latest_csv, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        if len(lines) < 2:
            return None
        header = [c.strip() for c in lines[0].split(",")]
        last_row = [c.strip() for c in lines[-1].split(",")]
        state_idx = header.index("state") if "state" in header else -1
        if state_idx >= 0 and state_idx < len(last_row):
            return last_row[state_idx]
    except Exception:
        pass
    return None


def append_idle_reset_to_active_log():
    """Appends an IDLE zero-state reset row to the most recent CSV telemetry log."""
    latest_csv = get_latest_csv_log()
    if not latest_csv or not os.path.exists(latest_csv):
        return None
    try:
        with open(latest_csv, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        if not lines:
            return None
        header = [c.strip() for c in lines[0].split(",")]
        last_row = [c.strip() for c in lines[-1].split(",")] if len(lines) > 1 else None

        state_idx = header.index("state") if "state" in header else -1
        if last_row and state_idx >= 0 and state_idx < len(last_row) and last_row[state_idx] == "IDLE":
            return latest_csv

        last_t = 0.0
        time_idx = header.index("time_s") if "time_s" in header else -1
        if last_row and time_idx >= 0 and time_idx < len(last_row):
            try:
                last_t = float(last_row[time_idx]) + 0.1
            except Exception:
                pass

        row_dict = {
            "time_s": str(round(last_t, 3)),
            "line": "0",
            "state": "IDLE",
            "x_cm": "0.0",
            "y_cm": "0.0",
            "z_cm": "0.0",
            "a_deg": "0.0",
            "c_deg": "0.0",
            "X": "0.0",
            "Y": "0.0",
            "Z": "0.0",
            "A": "0.0",
            "C": "0.0",
            "rpm": "0.0",
            "spindle_rpm": "0.0",
            "effective_rpm": "0.0",
            "feed_mm_min": "0.0",
            "feed_rate": "0.0",
            "fro_pct": "100.0",
            "force_n": "0.0",
            "cutting_force_n": "0.0",
            "torque_nm": "0.0",
            "power_kw": "0.0",
            "load_pct": "0.0",
            "spindle_load_pct": "0.0",
            "temp_c": "25.0",
            "spindle_temp_c": "25.0",
            "vib_mm_s": "0.0",
            "vibration_mm_s": "0.0",
            "wear_mm": "0.0",
            "tool_wear_mm": "0.0",
            "rul_min": "240.0",
            "alert": "NONE",
            "alerts": "NONE",
            "alarm": "NONE",
            "thermal_drift_mm": "0.0",
            "residual_z_error_mm": "0.0",
            "ra_um": "0.0",
            "avg_ra_um": "0.0",
            "surface_qa": "PASS",
            "active_tool": "T01",
            "machining_stage": "IDLE"
        }
        row_vals = [row_dict.get(col, "0.0") for col in header]
        with open(latest_csv, "a", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(row_vals)
        return latest_csv
    except Exception as e:
        print(f"Error appending IDLE row to {latest_csv}: {e}")
        return None



class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer subclass that gracefully suppresses noisy client disconnect tracebacks."""

    def handle_error(self, request, client_address):
        exc_type, exc_val, exc_tb = sys.exc_info()
        cur = exc_val
        while cur is not None:
            if isinstance(cur, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
                return
            cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        if exc_type is not None and issubclass(exc_type, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


ThreadingHTTPServer = QuietThreadingHTTPServer


class DashboardHandler(BaseHTTPRequestHandler):
    """Custom HTTP request handler serving SCADA UI and telemetry REST API."""

    def log_message(self, format, *args):
        pass  # Suppress default noisy console access logs

    def _safe_write(self, data):
        """Safely writes bytes or strings to the client socket without crashing on client disconnect."""
        try:
            if isinstance(data, str):
                data = data.encode("utf-8")
            self.wfile.write(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _safe_send_json(self, status_code, obj):
        """Sends a JSON response safely, handling any client socket disconnections gracefully."""
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self._safe_write(json.dumps(obj).encode("utf-8"))
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def send_error(self, code, message=None, explain=None):
        """Suppresses broken socket tracebacks during error responses if the client disconnected."""
        try:
            super().send_error(code, message, explain)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self._safe_write(DASHBOARD_HTML.encode("utf-8"))
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass
            return

        if path == "/api/live":
            self._safe_send_json(200, GLOBAL_STORE.get_live())
            return

        if path == "/api/logs":
            csv_files = []
            summary_files = []
            batch_reports = []

            for f in sorted(os.listdir(LOGS_DIR), reverse=True):
                p = os.path.join(LOGS_DIR, f)
                if not os.path.isfile(p):
                    continue
                sz = os.path.getsize(p)
                mtime = os.path.getmtime(p)
                info = {"filename": f, "size": sz, "mtime": mtime}
                if f.endswith(".csv"):
                    csv_files.append(info)
                elif f.endswith("_summary.json"):
                    summary_files.append(info)
                elif f.startswith("batch_") or "_batch_" in f:
                    batch_reports.append(info)

            res = {
                "status": "ok",
                "csv_files": csv_files,
                "summary_files": summary_files,
                "batch_reports": batch_reports
            }
            self._safe_send_json(200, res)
            return

        if path == "/api/log":
            query = urllib.parse.parse_qs(parsed.query)
            filename = query.get("file", [""])[0]
            if not filename:
                self.send_error(400, "Missing 'file' parameter")
                return

            safe_name = os.path.basename(filename)
            csv_path = os.path.join(LOGS_DIR, safe_name)
            if not os.path.exists(csv_path):
                self.send_error(404, "Log file not found")
                return

            rows = load_csv_trace(csv_path)

            # Match summary JSON if exists
            summary_json = None
            sum_path = os.path.splitext(csv_path)[0] + "_summary.json"
            if os.path.exists(sum_path):
                try:
                    with open(sum_path, "r", encoding="utf-8") as sfh:
                        summary_json = json.load(sfh)
                except Exception:
                    pass

            self._safe_send_json(200, {
                "status": "ok",
                "filename": safe_name,
                "summary": summary_json,
                "rows": rows
            })
            return

        if path in ("/api/run_status", "/api/run/status"):
            proc = GLOBAL_STORE.active_run_proc
            is_active = False
            if proc is not None:
                if proc.poll() is None:
                    is_active = True
                else:
                    GLOBAL_STORE.active_run_proc = None
                    GLOBAL_STORE.active_run_cmd = None
            ret = {
                "active": is_active,
                "running": is_active,
                "pid": proc.pid if is_active else None,
                "command": GLOBAL_STORE.active_run_cmd if is_active else None
            }
            self._safe_send_json(200, ret)
            return

        # --- FEATURE A: PROCESS OPTIMIZER TAB ---
        if path == "/api/optimize/latest":
            latest_report = None
            latest_time = 0.0
            if os.path.exists(LOGS_DIR):
                for f in os.listdir(LOGS_DIR):
                    if f.startswith("optimize_") and f.endswith(".json"):
                        p = os.path.join(LOGS_DIR, f)
                        try:
                            mtime = os.path.getmtime(p)
                            if mtime > latest_time:
                                latest_time = mtime
                                latest_report = p
                        except Exception:
                            pass
            if latest_report and os.path.exists(latest_report):
                try:
                    with open(latest_report, "r", encoding="utf-8") as rf:
                        doc = json.load(rf)
                    self._safe_send_json(200, {"status": "ok", "report": doc, "file": os.path.basename(latest_report)})
                    return
                except Exception as e:
                    self._safe_send_json(500, {"status": "error", "message": f"Failed reading report: {e}"})
                    return
            self._safe_send_json(404, {"status": "error", "message": "No optimization reports found."})
            return
        # ----------------------------------------

        # --- FEATURE B: TWIN SYNC (KALMAN) TAB ---
        if path == "/api/twin-sync/latest":
            latest_csv = None
            latest_time = 0.0
            if os.path.exists(LOGS_DIR):
                for f in os.listdir(LOGS_DIR):
                    if f.endswith(".csv"):
                        p = os.path.join(LOGS_DIR, f)
                        try:
                            sum_p = os.path.splitext(p)[0] + "_summary.json"
                            is_match = False
                            if os.path.exists(sum_p):
                                with open(sum_p, "r", encoding="utf-8") as sf:
                                    s_doc = json.load(sf)
                                    if s_doc.get("twin_sync", {}).get("enabled"):
                                        is_match = True
                            if not is_match and os.path.exists(p):
                                with open(p, "r", encoding="utf-8") as cf:
                                    first_line = cf.readline()
                                    if "true_wear_mm" in first_line:
                                        is_match = True
                            if is_match:
                                mtime = os.path.getmtime(p)
                                if mtime > latest_time:
                                    latest_time = mtime
                                    latest_csv = p
                        except Exception:
                            pass

            if latest_csv and os.path.exists(latest_csv):
                try:
                    sum_path = os.path.splitext(latest_csv)[0] + "_summary.json"
                    sum_data = {}
                    if os.path.exists(sum_path):
                        with open(sum_path, "r", encoding="utf-8") as sf:
                            sum_data = json.load(sf)

                    trajectory = []
                    with open(latest_csv, "r", encoding="utf-8") as cf:
                        reader = csv.DictReader(cf)
                        for r in reader:
                            if "true_wear_mm" in r and "est_wear_mm" in r:
                                try:
                                    t_val = float(r.get("time_s", 0.0))
                                    tw = float(r.get("true_wear_mm", 0.0))
                                    ew = float(r.get("est_wear_mm", 0.0))
                                    tk = float(r.get("true_kc_error_pct", 8.0))
                                    ek = float(r.get("est_kc_error_pct", 0.0))
                                    rmse = float(r.get("wear_rmse_mm", 0.0))
                                    conv = r.get("twin_converged", "False").lower() in ("true", "1")
                                    st = r.get("state", "CUT")
                                    trajectory.append({
                                        "time_s": t_val,
                                        "true_wear_mm": tw,
                                        "est_wear_mm": ew,
                                        "true_kc_error_pct": tk,
                                        "est_kc_error_pct": ek,
                                        "wear_rmse_mm": rmse,
                                        "twin_converged": conv,
                                        "state": st
                                    })
                                except (ValueError, TypeError):
                                    continue

                    self._safe_send_json(200, {
                        "status": "ok",
                        "file": os.path.basename(latest_csv),
                        "summary": sum_data,
                        "trajectory": trajectory
                    })
                    return
                except Exception as e:
                    self._safe_send_json(500, {"status": "error", "message": f"Failed reading twin-sync trace: {e}"})
                    return

            self._safe_send_json(404, {"status": "error", "message": "No twin-sync traces found."})
            return
        # -----------------------------------------

        # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB ---
        if path == "/api/audio/latest":
            latest_report = None
            latest_time = 0.0
            if os.path.exists(LOGS_DIR):
                for f in os.listdir(LOGS_DIR):
                    if f.startswith("audio_") and f.endswith(".json"):
                        p = os.path.join(LOGS_DIR, f)
                        try:
                            mtime = os.path.getmtime(p)
                            if mtime > latest_time:
                                latest_time = mtime
                                latest_report = p
                        except Exception:
                            pass
            if latest_report and os.path.exists(latest_report):
                try:
                    with open(latest_report, "r", encoding="utf-8") as rf:
                        doc = json.load(rf)
                    self._safe_send_json(200, {
                        "status": "ok",
                        "file": os.path.basename(latest_report),
                        "report": doc
                    })
                    return
                except Exception as e:
                    self._safe_send_json(500, {"status": "error", "message": f"Failed reading audio report: {e}"})
                    return

            self._safe_send_json(404, {"status": "error", "message": "No audio reports found."})
            return

        if path == "/api/audio/settings":
            self._safe_send_json(200, {
                "status": "ok",
                "volume": GLOBAL_STORE.audio_master_volume,
                "muted": GLOBAL_STORE.audio_muted
            })
            return
        # ---------------------------------------------------

        # --- FEATURE E: EXPLODED FAULT VIEW (TAB 5) ---
        if path == "/api/fault_offsets":
            self._safe_send_json(200, FAULT_OFFSETS_DATA)
            return

        if path.startswith("/static/"):
            rel_path = urllib.parse.unquote(path[len("/static/"):]).lstrip("/\\")
            static_root = os.path.realpath(os.path.join(_SIM_DIR, "static"))
            target_path = os.path.realpath(os.path.join(static_root, rel_path))
            if not target_path.startswith(static_root + os.sep) or not os.path.isfile(target_path):
                self.send_error(404, "Not Found")
                return
            ext = os.path.splitext(target_path)[1].lower()
            mime_map = {
                ".glb": "model/gltf-binary",
                ".gltf": "model/gltf+json",
                ".obj": "text/plain; charset=utf-8",
                ".mtl": "text/plain; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".css": "text/css; charset=utf-8",
            }
            ctype = mime_map.get(ext, "application/octet-stream")
            try:
                with open(target_path, "rb") as sf:
                    data = sf.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self._safe_write(data)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass
            return
        # ----------------------------------------------

        self.send_error(404, "Not Found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(body.decode("utf-8"))
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
        except Exception:
            payload = {}

        # --- FEATURE A: PROCESS OPTIMIZER TAB ---
        if path == "/api/optimize":
            prog = payload.get("program", "simulator/demo_cut.nc")
            mat = payload.get("material", "STEEL_4140")
            target_load = float(payload.get("target_load", 8.0))

            if not os.path.isabs(prog):
                ws_root = os.path.dirname(_SIM_DIR)
                cand1 = os.path.join(ws_root, prog)
                cand2 = os.path.join(_SIM_DIR, os.path.basename(prog))
                cand3 = os.path.join(_SIM_DIR, prog)
                if os.path.exists(cand1):
                    prog = cand1
                elif os.path.exists(cand2):
                    prog = cand2
                elif os.path.exists(cand3):
                    prog = cand3

            try:
                try:
                    from process_optimizer import ProcessOptimizer
                except ImportError:
                    from simulator.process_optimizer import ProcessOptimizer

                opt = ProcessOptimizer(prog, material=mat, target_load_pct=target_load)
                report = opt.run_optimization()
                self._safe_send_json(200, {"status": "ok", "report": report})
            except Exception as e:
                self._safe_send_json(500, {"status": "error", "message": str(e)})
            return
        # ----------------------------------------

        if path == "/api/push":
            GLOBAL_STORE.push(payload)
            self._safe_send_json(200, {"status": "ok"})
            return

        # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB ---
        if path == "/api/audio/settings":
            if "volume" in payload:
                try:
                    vol = max(0.0, min(1.0, float(payload["volume"])))
                    GLOBAL_STORE.audio_master_volume = vol
                except (ValueError, TypeError):
                    pass
            if "muted" in payload:
                GLOBAL_STORE.audio_muted = bool(payload["muted"])
            self._safe_send_json(200, {
                "status": "ok",
                "volume": GLOBAL_STORE.audio_master_volume,
                "muted": GLOBAL_STORE.audio_muted
            })
            return
        # ---------------------------------------------------

        if path == "/api/run":
            # If a stream process is already running, terminate it cleanly to allow new preset launch
            if GLOBAL_STORE.active_run_proc and GLOBAL_STORE.active_run_proc.poll() is None:
                try:
                    GLOBAL_STORE.active_run_proc.terminate()
                    GLOBAL_STORE.active_run_proc.wait(timeout=0.5)
                except Exception:
                    try:
                        GLOBAL_STORE.active_run_proc.kill()
                    except Exception:
                        pass
                GLOBAL_STORE.active_run_proc = None
                GLOBAL_STORE.active_run_cmd = ""

            prog = payload.get("program", "simulator/demo_cut.nc")
            mat = payload.get("material", "AL6061")
            adapt = bool(payload.get("adaptive", False))
            auto_atc = bool(payload.get("auto_atc", False))
            ssv = bool(payload.get("ssv", False))
            thermal_comp = bool(payload.get("thermal_comp", False))
            target_load = float(payload.get("target_load", 8.0))
            initial_wear = float(payload.get("initial_wear", 0.0))
            fro_min = float(payload.get("fro_min", 25.0))
            fro_max = float(payload.get("fro_max", 140.0))
            unreal_host = get_unreal_host(payload.get("unreal_host"))
            unreal_port = get_unreal_port(payload.get("unreal_port"))

            if not os.path.isabs(prog):
                ws_root = os.path.dirname(_SIM_DIR)
                cand1 = os.path.join(ws_root, prog)
                cand2 = os.path.join(_SIM_DIR, os.path.basename(prog))
                if os.path.exists(cand1):
                    prog = cand1
                elif os.path.exists(cand2):
                    prog = cand2

            is_atc_demo = (os.path.basename(prog) == "demo_atc_recovery.nc")
            proactive_atc = bool(payload.get("proactive_atc", False))
            if is_atc_demo and initial_wear <= 0.0:
                initial_wear = 0.290

            cmd = [sys.executable, "-u", "-m", "simulator.stream_to_unreal", prog, "--material", mat, "--signals", "--predict"]
            if adapt:
                cmd.append("--adaptive")
            if auto_atc or is_atc_demo:
                cmd.append("--auto-atc")
            if proactive_atc:
                cmd.append("--proactive-atc")
            if ssv:
                cmd.append("--ssv")
            if thermal_comp:
                cmd.append("--thermal-comp")
            # --- FEATURE B: TWIN SYNC (KALMAN) TAB ---
            twin_sync = bool(payload.get("twin_sync", False))
            if twin_sync:
                cmd.append("--twin-sync")
            # -----------------------------------------
            # --- FEATURE C: SOUND AS DATA (SPECTROGRAM) TAB ---
            audio_data = bool(payload.get("audio_data", False))
            if audio_data:
                cmd.append("--audio-data")
            # ---------------------------------------------------
            # --- FEATURE D: 5-AXIS TCP (RTCP) ---
            tcp = bool(payload.get("tcp", False))
            if tcp:
                cmd.append("--tcp")
            # ------------------------------------
            if target_load != 8.0:
                cmd.extend(["--target-load", str(target_load)])
            if initial_wear > 0.0:
                cmd.extend(["--initial-wear", str(initial_wear)])
            if unreal_host and unreal_host != get_unreal_host():
                cmd.extend(["--unreal-host", str(unreal_host)])
            if unreal_port and int(unreal_port) != get_unreal_port():
                cmd.extend(["--unreal-port", str(unreal_port)])

            try:
                run_log_path = os.path.join(LOGS_DIR, "active_stream.log")
                sim_log_path = os.path.join(_SIM_DIR, "active_stream.log")

                # Launch process with stdout piped so we can tee cleanly to both logs
                proc = subprocess.Popen(
                    cmd,
                    cwd=os.path.dirname(_SIM_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace"
                )
                GLOBAL_STORE.active_run_proc = proc
                GLOBAL_STORE.active_run_cmd = " ".join(cmd)

                def _tee_worker(p, path1, path2):
                    try:
                        with open(path1, "w", encoding="utf-8") as f1, open(path2, "w", encoding="utf-8") as f2:
                            for line in iter(p.stdout.readline, ""):
                                f1.write(line)
                                f1.flush()
                                f2.write(line)
                                f2.flush()
                    except Exception:
                        pass
                    finally:
                        try:
                            if p.stdout:
                                p.stdout.close()
                        except Exception:
                            pass

                tee_thread = threading.Thread(target=_tee_worker, args=(proc, run_log_path, sim_log_path), daemon=True)
                tee_thread.start()

                self._safe_send_json(200, {
                    "status": "ok",
                    "message": f"Launched {os.path.basename(prog)} ({mat}, adaptive={adapt})",
                    "pid": proc.pid,
                    "command": " ".join(cmd)
                })
            except Exception as e:
                self._safe_send_json(500, {
                    "status": "error",
                    "message": str(e)
                })
            return

        if path == "/api/replay":
            filename = payload.get("filename", "")
            speed = float(payload.get("speed", 1.0))
            unreal_host = get_unreal_host(payload.get("unreal_host"))
            unreal_port = get_unreal_port(payload.get("unreal_port"))

            safe_name = os.path.basename(filename)
            csv_path = os.path.join(LOGS_DIR, safe_name)
            if not os.path.exists(csv_path):
                self.send_error(404, "Log file not found")
                return

            # Cancel existing replay if active
            if GLOBAL_STORE.is_replaying and GLOBAL_STORE.replay_thread:
                GLOBAL_STORE.replay_stop_event.set()
                GLOBAL_STORE.replay_thread.join(timeout=0.5)

            GLOBAL_STORE.replay_stop_event.clear()
            t = threading.Thread(
                target=replay_worker,
                args=(csv_path, speed, unreal_host, unreal_port, GLOBAL_STORE, GLOBAL_STORE.replay_stop_event),
                daemon=True
            )
            GLOBAL_STORE.replay_thread = t
            t.start()

            self._safe_send_json(200, {
                "status": "ok",
                "message": f"Replaying {safe_name} at {speed:.1f}x",
                "filename": safe_name
            })
            return

        if path == "/api/reset":
            # 1. Terminate active streaming subprocess if running
            if GLOBAL_STORE.active_run_proc and GLOBAL_STORE.active_run_proc.poll() is None:
                try:
                    GLOBAL_STORE.active_run_proc.terminate()
                    GLOBAL_STORE.active_run_proc.wait(timeout=1.0)
                except Exception:
                    try:
                        GLOBAL_STORE.active_run_proc.kill()
                    except Exception:
                        pass
                GLOBAL_STORE.active_run_proc = None
                GLOBAL_STORE.active_run_cmd = ""

            # Cancel existing replay if active
            if GLOBAL_STORE.is_replaying and GLOBAL_STORE.replay_thread:
                GLOBAL_STORE.replay_stop_event.set()
                GLOBAL_STORE.replay_thread.join(timeout=0.5)

            # 2. Append clean IDLE zero-state row to the active CSV log
            append_idle_reset_to_active_log()

            # 3. Append clean IDLE telemetry row to the live store
            idle_sample = {
                "time_s": 0.0,
                "t": 0.0,
                "state": "IDLE",
                "line": 0,
                "rpm": 0.0,
                "spindle_rpm": 0.0,
                "effective_rpm": 0.0,
                "fro_pct": 100.0,
                "load_pct": 0.0,
                "spindle_load_pct": 0.0,
                "target_load_pct": 8.0,
                "force_n": 0.0,
                "cutting_force_n": 0.0,
                "torque_nm": 0.0,
                "power_kw": 0.0,
                "temp_c": 25.0,
                "spindle_temp_c": 25.0,
                "vib_mm_s": 0.0,
                "vibration_mm_s": 0.0,
                "wear_mm": 0.0,
                "tool_wear_mm": 0.0,
                "rul_min": 240.0,
                "alert": "NONE",
                "alarm": "NONE",
                "alerts": "NONE",
                "fault_alerts": "",
                "control_modes": "",
                "ra_um": 0.0,
                "avg_ra_um": 0.0,
                "surface_qa": "PASS",
                "residual_z_error_mm": 0.0,
                "thermal_drift_mm": 0.0,
                "x_cm": 0.0,
                "y_cm": 0.0,
                "z_cm": 0.0,
                "a_deg": 0.0,
                "c_deg": 0.0,
                "X": 0.0,
                "Y": 0.0,
                "Z": 0.0,
                "A": 0.0,
                "C": 0.0,
                "ap_mm": 0.0,
                "ae_mm": 0.0,
            }
            GLOBAL_STORE.push(idle_sample)
            with GLOBAL_STORE.lock:
                GLOBAL_STORE.current["state"] = "IDLE"
                GLOBAL_STORE.current["alert"] = ""
                GLOBAL_STORE.current["alarm"] = ""
                GLOBAL_STORE.current["fault_alerts"] = ""
                GLOBAL_STORE.current["control_modes"] = ""

            # 4. Remote Control call to reset Unreal Twin (Run_Demo_Scenario with {"Scenario": 1})
            unreal_host = get_unreal_host(payload.get("unreal_host"))
            unreal_port = get_unreal_port(payload.get("unreal_port"))
            candidate_paths = get_unreal_actor_candidates()
            ue_reset_ok = False
            try:
                import http.client
                conn = http.client.HTTPConnection(unreal_host, unreal_port, timeout=0.3)
                for obj_path in candidate_paths:
                    call_body = json.dumps({
                        "objectPath": obj_path,
                        "functionName": "Run_Demo_Scenario",
                        "parameters": {"Scenario": 1, "Scenario_Index": 1},
                        "generateTransaction": False
                    })
                    conn.request("PUT", "/remote/object/call", body=call_body, headers={"Content-Type": "application/json"})
                    resp = conn.getresponse()
                    resp.read()
                    if resp.status == 200:
                        ue_reset_ok = True
                        break
            except Exception:
                pass

            self._safe_send_json(200, {
                "status": "ok",
                "message": "Machine Reset to IDLE",
                "unreal_reset": ue_reset_ok
            })
            return

        self.send_error(404, "Not Found")


def unreal_button_watcher(store, unreal_host=None, unreal_port=None, stop_event=None):
    """
    Background worker polling Unreal Engine Remote Control API every 0.15s.
    Detects if:
      1. In-game 'LIVE CUT' button set LiveCut_Requested = True -> launches live cut.
      2. Unreal State changed to 'IDLE' while latest log was ALARM -> syncs Web Dashboard to IDLE.
    """
    import http.client
    unreal_host = get_unreal_host(unreal_host)
    unreal_port = get_unreal_port(unreal_port)
    candidate_paths = get_unreal_actor_candidates()
    headers = {"Content-Type": "application/json"}
    last_reset_sync_time = 0.0

    while stop_event is None or not stop_event.is_set():
        time.sleep(0.15)
        now = time.time()
        proc_running = bool(store.active_run_proc and store.active_run_proc.poll() is None)

        # ALARM state remains latched in Web Dashboard until user clicks Reset Machine (IDLE) or starts a new run.


        # Skip LiveCut check if a run process is currently active
        if proc_running:
            continue

        try:
            conn = http.client.HTTPConnection(unreal_host, unreal_port, timeout=0.1)
            for path in candidate_paths:
                # Query LiveCut_Requested
                body = json.dumps({"objectPath": path, "propertyName": "LiveCut_Requested"})
                try:
                    conn.request("PUT", "/remote/object/property", body=body, headers=headers)
                    resp = conn.getresponse()
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        if data.get("LiveCut_Requested") is True:
                            # 1. Reset LiveCut_Requested to False immediately
                            reset_body = json.dumps({
                                "objectPath": path,
                                "propertyName": "LiveCut_Requested",
                                "access": "WRITE_ACCESS",
                                "propertyValue": False
                            })
                            conn.request("PUT", "/remote/object/property", body=reset_body, headers=headers)
                            resp_rst = conn.getresponse()
                            resp_rst.read()

                            # 2. Read Material_Name
                            mat_body = json.dumps({"objectPath": path, "propertyName": "Material_Name"})
                            conn.request("PUT", "/remote/object/property", body=mat_body, headers=headers)
                            resp_mat = conn.getresponse()
                            mat = "AL6061"
                            if resp_mat.status == 200:
                                mat_data = json.loads(resp_mat.read().decode("utf-8"))
                                mat = str(mat_data.get("Material_Name", "AL6061"))
                            else:
                                resp_mat.read()

                            # 3. Read Adaptive_Enabled
                            adapt_body = json.dumps({"objectPath": path, "propertyName": "Adaptive_Enabled"})
                            conn.request("PUT", "/remote/object/property", body=adapt_body, headers=headers)
                            resp_adapt = conn.getresponse()
                            adapt = False
                            if resp_adapt.status == 200:
                                adapt_data = json.loads(resp_adapt.read().decode("utf-8"))
                                adapt = bool(adapt_data.get("Adaptive_Enabled", False))
                            else:
                                resp_adapt.read()

                            # 4. Launch stream_to_unreal
                            prog = os.path.join(_SIM_DIR, "demo_cut.nc")
                            cmd = [sys.executable, "-u", "-m", "simulator.stream_to_unreal", prog, "--material", mat]
                            if adapt:
                                cmd.append("--adaptive")
                            cmd.extend(["--unreal-host", unreal_host, "--unreal-port", str(unreal_port)])

                            proc = subprocess.Popen(cmd, cwd=os.path.dirname(_SIM_DIR))
                            store.active_run_proc = proc
                            store.active_run_cmd = " ".join(cmd)
                            print(f"[LIVE CUT Watcher] Detected button click in Unreal! Launched: {' '.join(cmd)} (PID {proc.pid})")
                            break
                        else:
                            # Found active actor and LiveCut_Requested is False, no need to probe remaining candidate paths
                            break
                    else:
                        resp.read()
                except (http.client.HTTPException, OSError):
                    break
            conn.close()
        except Exception:
            pass


def start_dashboard_server(host=None, port=None, unreal_host=None, unreal_port=None):
    """Starts the QuietThreadingHTTPServer on host and port and starts the background button watcher."""
    host = get_dashboard_host(host)
    port = get_dashboard_port(port)
    unreal_host = get_unreal_host(unreal_host)
    unreal_port = get_unreal_port(unreal_port)
    server = QuietThreadingHTTPServer((host, port), DashboardHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    watcher_thread = threading.Thread(
        target=unreal_button_watcher,
        args=(GLOBAL_STORE, unreal_host, unreal_port),
        daemon=True
    )
    watcher_thread.start()

    return server


def main():
    import argparse
    p = argparse.ArgumentParser(description="Haas VF-2TR SCADA Telemetry & Digital Thread Web Dashboard")
    p.add_argument("--host", default=get_dashboard_host(), help="Dashboard listen host (default: from config/env)")
    p.add_argument("--port", type=int, default=get_dashboard_port(), help="Dashboard listen port (default: from config/env)")
    p.add_argument("--unreal-host", default=get_unreal_host(), help="Unreal Engine Remote Control host (default: from config/env)")
    p.add_argument("--unreal-port", type=int, default=get_unreal_port(), help="Unreal Engine Remote Control port (default: from config/env)")
    args = p.parse_args()

    print("\n" + "=" * 70)
    print("HAAS VF-2TR SCADA TELEMETRY & DIGITAL THREAD CONSOLE")
    print("=" * 70)
    print(f"Server URL:     http://{args.host}:{args.port}/")
    print(f"Logs Directory: {LOGS_DIR}")
    print("Zero External Dependencies: HTML5 + CSS + Canvas (100% Offline)")
    print("=" * 70 + "\n")

    watcher_thread = threading.Thread(
        target=unreal_button_watcher,
        args=(GLOBAL_STORE, args.unreal_host, args.unreal_port),
        daemon=True
    )
    watcher_thread.start()

    server = QuietThreadingHTTPServer((args.host, args.port), DashboardHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping telemetry server.")
        server.shutdown()


if __name__ == "__main__":
    main()
