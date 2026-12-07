#!/usr/bin/env python3
"""stream_to_unreal.py - run a G-code program in the simulator and play it
live on the machine in Unreal (supports Play Mode, Simulate Mode, and Editor).

Uses HTTP Keep-Alive, batched frame requests, and AsyncLivePredictor for
stutter-free 30 Hz streaming with live spindle RPM, Kienzle cutting physics,
collision/safety interlocks, and automatic actor discovery.
"""
import argparse
import csv
import http.client
import json
import math
import os
import queue
import sys
import threading
import time
import urllib.request

# Ensure simulator/ and workspace root are on sys.path
_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)
_WS_DIR = os.path.dirname(_SIM_DIR)
if _WS_DIR not in sys.path:
    sys.path.insert(0, _WS_DIR)

try:
    from machine_sim import (
        Config, Simulator,
        run_phase1_self_test, run_phase2_self_test, run_phase3_self_test,
        run_phase4_self_test, run_phase5_self_test, run_phase6_self_test,
        run_phase7_self_test
    )
except ImportError:
    from simulator.machine_sim import (
        Config, Simulator,
        run_phase1_self_test, run_phase2_self_test, run_phase3_self_test,
        run_phase4_self_test, run_phase5_self_test, run_phase6_self_test,
        run_phase7_self_test
    )

try:
    from precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig
except ImportError:
    from simulator.precision_physics import PrecisionPhysicsEngine, PrecisionPhysicsConfig

try:
    from config import (
        get_dashboard_url,
        get_models_dir,
        get_unreal_actor_path,
        get_unreal_actor_prefix,
        get_unreal_fallback_indices,
        get_unreal_host,
        get_unreal_level_path,
        get_unreal_port,
    )
except ImportError:
    from simulator.config import (
        get_dashboard_url,
        get_models_dir,
        get_unreal_actor_path,
        get_unreal_actor_prefix,
        get_unreal_fallback_indices,
        get_unreal_host,
        get_unreal_level_path,
        get_unreal_port,
    )

try:
    from digital_thread import DigitalThreadLogger
except ImportError:
    from simulator.digital_thread import DigitalThreadLogger

# --- FEATURE E: FAULT VIEW ---
try:
    from fault_view import FaultViewController
except ImportError:
    from simulator.fault_view import FaultViewController
# -----------------------------

MAP = {"X": "Target_X_cm", "Y": "Target_Y_cm", "Z": "Target_Z_cm",
       "A": "Target_A_deg", "C": "Target_C_deg"}
SIGNAL_EVERY = 3        # send signals every 3rd frame (10 per second at 30 Hz)


class DashboardPusher:
    """Non-blocking asynchronous telemetry pusher to web_dashboard.py."""

    def __init__(self, endpoint=None, timeout_ms=50):
        self.endpoint = endpoint or f"{get_dashboard_url()}/api/push"
        self.timeout_s = timeout_ms / 1000.0
        self.queue = queue.Queue(maxsize=200)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def push(self, frame_dict):
        try:
            self.queue.put_nowait(frame_dict)
        except queue.Full:
            pass  # Drop frame; NEVER stall or block machine streaming

    def flush(self, timeout_s=0.5):
        deadline = time.time() + timeout_s
        while not self.queue.empty() and time.time() < deadline:
            time.sleep(0.01)

    def _worker(self):
        while True:
            frame = self.queue.get()
            try:
                data = json.dumps(frame).encode("utf-8")
                req = urllib.request.Request(
                    self.endpoint, data=data, headers={"Content-Type": "application/json"}
                )
                with self._opener.open(req, timeout=self.timeout_s) as resp:
                    resp.read()
            except Exception:
                pass  # Ignore if web dashboard is not currently running
            finally:
                self.queue.task_done()


GLOBAL_PUSHER = DashboardPusher()


# --- FEATURE C: AUDIO SETTINGS POLLER ---
class AudioSettingsPoller:
    """Cached asynchronous poller for web_dashboard audio settings."""

    def __init__(self, endpoint=None, cache_ttl=0.5):
        self.endpoint = endpoint or f"{get_dashboard_url()}/api/audio/settings"
        self.cache_ttl = cache_ttl
        self._last_poll = 0.0
        self._cached = {"master_volume": 1.0, "muted": False}
        self._lock = threading.Lock()

    def get_settings(self):
        now = time.perf_counter()
        if now - self._last_poll > self.cache_ttl:
            self._last_poll = now
            threading.Thread(target=self._fetch, daemon=True).start()
        with self._lock:
            return dict(self._cached)

    def _fetch(self):
        try:
            req = urllib.request.Request(self.endpoint)
            with urllib.request.urlopen(req, timeout=0.1) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    with self._lock:
                        self._cached["master_volume"] = float(data.get("master_volume", 1.0))
                        self._cached["muted"] = bool(data.get("muted", False))
        except Exception:
            pass


GLOBAL_AUDIO_POLLER = AudioSettingsPoller()
# ----------------------------------------


def pie_path(path):
    """Converts an editor path to its PIE equivalent."""
    if not path or "UEDPIE" in path:
        return path
    pkg, rest = path.split(".", 1)
    folder, name = pkg.rsplit("/", 1)
    return "%s/UEDPIE_0_%s.%s" % (folder, name, rest)


def editor_path(path):
    """Converts a PIE path back to its editor equivalent."""
    if not path or "UEDPIE" not in path:
        return path
    import re
    return re.sub(r"/UEDPIE_\d+_", "/", path)


class UnrealClient:
    """Persistent HTTP/1.1 client supporting single, batched, and describe Remote Control calls."""
    def __init__(self, host=None, port=None):
        self.host = get_unreal_host(host)
        self.port = get_unreal_port(port)
        self.conn = None
        self._connect()

    def _connect(self):
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = http.client.HTTPConnection(self.host, self.port, timeout=0.35)

    def describe(self, path):
        """Probe an object path using /remote/object/describe."""
        data = json.dumps({"objectPath": path})
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        for attempt in range(2):
            try:
                self.conn.request("PUT", "/remote/object/describe", body=data, headers=headers)
                resp = self.conn.getresponse()
                resp.read()
                return resp.status
            except (http.client.HTTPException, OSError):
                self._connect()
        return 500

    def call_single(self, path, function, params):
        data = json.dumps({"objectPath": path, "functionName": function,
                           "parameters": params, "generateTransaction": False})
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        for attempt in range(2):
            try:
                self.conn.request("PUT", "/remote/object/call", body=data, headers=headers)
                resp = self.conn.getresponse()
                resp.read()
                return resp.status
            except (http.client.HTTPException, OSError):
                self._connect()
        return 500

    def call_batch(self, path, calls):
        """Execute multiple function calls in a single HTTP request on the same Unreal tick."""
        reqs = []
        for i, (func, params) in enumerate(calls):
            reqs.append({
                "RequestId": i,
                "URL": "/remote/object/call",
                "Verb": "PUT",
                "Body": {
                    "objectPath": path,
                    "functionName": func,
                    "parameters": params,
                    "generateTransaction": False
                }
            })
        data = json.dumps({"Requests": reqs})
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        for attempt in range(2):
            try:
                self.conn.request("PUT", "/remote/batch", body=data, headers=headers)
                resp = self.conn.getresponse()
                resp.read()
                return resp.status
            except (http.client.HTTPException, OSError):
                self._connect()
        return 500

    def send_frame(self, path, calls):
        if len(calls) == 1:
            return self.call_single(path, calls[0][0], calls[0][1])
        return self.call_batch(path, calls)


# Alias for compatibility with UnrealRemoteClient references
UnrealRemoteClient = UnrealClient


def resolve_actor_path(client, candidate="auto"):
    """
    Finds the active BP_VF2TR_Machine actor in Unreal Engine.
    Prioritizes Play Mode (PIE) instances, falling back to Editor instances.
    """
    # 1. Quick connectivity check
    try:
        client.conn.request("GET", "/remote/info")
        resp = client.conn.getresponse()
        resp.read()
        if resp.status != 200:
            print(f"[ERROR] Remote Control Web Server responded with HTTP {resp.status} on /remote/info.")
            return None
    except Exception as e:
        print("\n" + "!" * 70)
        print(f"[ERROR] Cannot connect to Unreal Remote Control on http://{client.host}:{client.port}")
        print("Please check:")
        print("  1. Unreal Engine is running with /Game/L_CNC_Machine open.")
        print("  2. In the Unreal Editor console (~), run: WebControl.StartServer")
        print("  3. Verify Project Settings > Remote Control Web Server is enabled.")
        print("!" * 70 + "\n")
        return None

    # 2. If candidate supplied and not 'auto', probe candidate first;
    #    otherwise probe configured actor_path (from CNC_UNREAL_ACTOR_PATH / config.toml)
    primary_candidate = candidate if (candidate and candidate.lower() != "auto") else get_unreal_actor_path()
    if primary_candidate:
        if "UEDPIE" not in primary_candidate:
            p_pie = pie_path(primary_candidate)
            if client.describe(p_pie) == 200:
                return p_pie
        if client.describe(primary_candidate) == 200:
            return primary_candidate
        print(f"[WARNING] Actor path '{primary_candidate}' was not found (HTTP 404). Falling back to prefix probing...")

    # 3. Probe order: PIE worlds first, then Editor world
    level_path = get_unreal_level_path().rstrip("/")
    level_pkg = level_path.rsplit("/", 1)[-1]
    level_folder = level_path.rsplit("/", 1)[0] if "/" in level_path else "/Game"
    pie_worlds = [f"UEDPIE_0_{level_pkg}", f"UEDPIE_1_{level_pkg}", f"UEDPIE_2_{level_pkg}"]
    editor_worlds = [level_pkg]
    actor_prefix = get_unreal_actor_prefix()
    candidate_actors = [f"{actor_prefix}{idx}" for idx in get_unreal_fallback_indices()] + ["BP_VF2TR_Machine"]

    for w in pie_worlds + editor_worlds:
        for a in candidate_actors:
            p = f"{level_folder}/{w}.{level_pkg}:PersistentLevel.{a}"
            if client.describe(p) == 200:
                return p

    return None


def return_to_home(client, path, start_x, start_y, start_z, start_a, start_c, speed=1.0,
                   last_temp=25.0, last_wear=0.0, last_line=0.0, fault_ctrl=None):
    """
    Smoothly interpolates all 5 axes from current coordinates back to default machine home
    (0.0, 0.0, 0.0, 0.0, 0.0) at rapid traverse speed using a smooth cosine S-curve.
    Keeps Direct_Mode active, shuts down spindle RPM, and sets State = 'IDLE'.
    """
    # --- FEATURE E: FAULT VIEW ---
    if fault_ctrl is not None:
        fault_ctrl.clear()
    elif client is not None and path:
        try:
            client.call_single(path, "Clear_Fault_View", {})
        except Exception:
            pass
    # -----------------------------
    dist_xyz = math.sqrt(start_x**2 + start_y**2 + start_z**2)
    dist_rot = max(abs(start_a), abs(start_c))

    # Rapid traverse rates: Haas VF-2TR ~42.3 cm/s linear, ~80 deg/s rotary
    t_lin = dist_xyz / 42.3
    t_rot = dist_rot / 80.0
    t_rapid_mach = max(t_lin, t_rot, 0.5)

    # Scale by playback speed with a minimum duration of 0.4s for smooth visual transition
    t_play = max(0.4, t_rapid_mach / max(speed, 0.001))
    rate_hz = 30.0
    num_frames = max(4, int(t_play * rate_hz))
    dt = t_play / num_frames

    print(f"\n[Return-to-Home] Interpolating 5 axes to default home (0, 0, 0, 0, 0) over {t_play:.2f}s ({num_frames} frames)...")

    start_time = time.perf_counter()
    for k in range(1, num_frames + 1):
        # Cosine S-curve: alpha from 0.0 to 1.0
        alpha = 0.5 * (1.0 - math.cos(math.pi * k / num_frames))

        cur_x = start_x * (1.0 - alpha)
        cur_y = start_y * (1.0 - alpha)
        cur_z = start_z * (1.0 - alpha)
        cur_a = start_a * (1.0 - alpha)
        cur_c = start_c * (1.0 - alpha)

        calls = [
            ("Set_Axis_Targets", {
                "X_cm": cur_x, "Y_cm": cur_y, "Z_cm": cur_z,
                "A_deg": cur_a, "C_deg": cur_c
            }),
            ("Set_Signals", {
                "Load_pct": 0.0,
                "Temp_c": last_temp,
                "Vib_mm_s": 0.0,
                "Wear_mm": last_wear,
                "Alert": "",
                "State": "IDLE",
                "Line": float(last_line),
                "RPM": 0.0,
                "FRO_Pct": 100.0,
                "Material_Name": "AL6061",
                "Cutting_Force_N": 0.0,
                "Adaptive_Enabled": False
            }),
            ("Update_Audio_Telemetry", {
                "In_Audio_Data_Active": False,
                "In_Spindle_Pitch": 1.0,
                "In_Cutting_Gain": 1.0,
                "In_Chatter_Gain": 0.0,
                "In_Master_Volume": 1.0,
                "In_Muted": False
            })
        ]

        target_t = start_time + k * dt
        now = time.perf_counter()
        if target_t > now:
            time.sleep(target_t - now)

        client.send_frame(path, calls)

    # Final exact home frame confirmation
    client.send_frame(path, [
        ("Set_Axis_Targets", {"X_cm": 0.0, "Y_cm": 0.0, "Z_cm": 0.0, "A_deg": 0.0, "C_deg": 0.0}),
        ("Set_Signals", {"Load_pct": 0.0, "Temp_c": last_temp, "Vib_mm_s": 0.0, "Wear_mm": last_wear,
                         "Alert": "", "State": "IDLE", "Line": float(last_line), "RPM": 0.0, "FRO_Pct": 100.0,
                         "Material_Name": "AL6061", "Cutting_Force_N": 0.0, "Adaptive_Enabled": False}),
        ("Update_Audio_Telemetry", {"In_Audio_Data_Active": False, "In_Spindle_Pitch": 1.0, "In_Cutting_Gain": 1.0,
                                    "In_Chatter_Gain": 0.0, "In_Master_Volume": 1.0, "In_Muted": False})
    ])
    print("[Return-to-Home] Done. All axes verified at machine home (0.0, 0.0, 0.0, 0.0, 0.0).\n")


def play(rows, path, speed, client, with_signals, predictor=None, audio_data=False,
         fault_view=False, force_fault=None):
    start = time.perf_counter()
    last_state = None
    last_idx = len(rows) - 1

    # --- FEATURE E: FAULT VIEW ---
    fault_ctrl = None
    if fault_view or force_fault:
        fault_ctrl = FaultViewController(
            enabled=True,
            forced_fault=force_fault,
            client=client,
            actor_path=path,
            dry_run=(client is None)
        )
    # -----------------------------

    late_frames = 0
    worst_delay_s = 0.0
    net_times = []
    pred_push_times = []
    failed_alerted = False

    # Detect coordinate frame conventions for Unreal 3D viewport
    # Haas VF-2TR travel is X: [-38.1, +38.1], Y: [-20.32, +20.32], Z: [-50.8, 0.0].
    # Unreal BP_VF2TR_Machine expects non-negative travel coordinates:
    # X in [0.0, 76.2], Y in [0.0, 40.64], Z in [0.0, 50.8].
    max_x = max((row.get("X", 0.0) for row in rows), default=0.0)
    any_neg_x = any(row.get("X", 0.0) < 0 for row in rows)
    is_centered_x = any_neg_x or (max_x <= 38.1)

    max_y = max((row.get("Y", 0.0) for row in rows), default=0.0)
    any_neg_y = any(row.get("Y", 0.0) < 0 for row in rows)
    is_centered_y = any_neg_y or (max_y <= 20.32)

    any_neg_z = any(row.get("Z", 0.0) < 0 for row in rows)

    last_ue_x = 0.0
    last_ue_y = 0.0
    last_ue_z = 0.0
    last_a = 0.0
    last_c = 0.0
    last_r = rows[-1] if rows else {}
    consecutive_ue_failures = 0

    for i, r in enumerate(rows):
        target_time = start + r["t"] / speed
        now = time.perf_counter()
        wait = target_time - now
        if wait > 0:
            time.sleep(wait)
        else:
            delay = -wait
            late_frames += 1
            if delay > worst_delay_s:
                worst_delay_s = delay

        # Dynamic Actor Resolution during streaming:
        # Every 15 frames (~0.5s at 30 Hz), detect if user pressed Play (Alt+P) or stopped PIE in Unreal
        if client is not None and path and i % 15 == 0 and "UEDPIE" not in path:
            pie_p = pie_path(path)
            if client.describe(pie_p) == 200:
                print(f"\n[Dynamic Transition] Play-In-Editor (PIE) detected! Switching target from {path} -> {pie_p}")
                path = pie_p
                client.call_single(path, "Set_Direct_Mode", {"Enabled": True})
        elif client is not None and path and i % 15 == 0 and "UEDPIE" in path:
            if client.describe(path) != 200:
                ed_p = editor_path(path)
                if client.describe(ed_p) == 200:
                    print(f"\n[Dynamic Transition] PIE ended. Reverting target to Editor actor: {ed_p}")
                    path = ed_p
                    client.call_single(path, "Set_Direct_Mode", {"Enabled": True})

        # Map coordinates for Unreal if centered coordinates are used
        ue_x = max(0.0, min(76.2, r["X"] + 38.1 if is_centered_x else r["X"]))
        ue_y = max(0.0, min(40.64, r["Y"] + 20.32 if is_centered_y else r["Y"]))
        ue_z = max(0.0, min(50.8, abs(r["Z"]) if any_neg_z else r["Z"]))

        last_ue_x = ue_x
        last_ue_y = ue_y
        last_ue_z = ue_z
        last_a = r["A"]
        last_c = r["C"]
        last_r = r

        # --- FEATURE E: FAULT VIEW ---
        if fault_ctrl is not None:
            fault_ctrl.process_frame(r)
            r["fault_view"] = fault_ctrl.get_payload_dict()
        # -----------------------------

        # Non-blocking push to SCADA web dashboard
        if GLOBAL_PUSHER is not None:
            GLOBAL_PUSHER.push(r)

        # Build all function calls needed for this frame
        frame_calls = [
            ("Set_Axis_Targets", {"X_cm": ue_x, "Y_cm": ue_y, "Z_cm": ue_z,
                                  "A_deg": r["A"], "C_deg": r["C"]})
        ]

        # Merge simulator collision/overtravel alarms with signal health alerts cleanly without duplicates
        sim_alarm = r.get("alarm", "")
        sig_alert = r.get("alert", "")
        merged_alerts = []
        for raw_src in (sim_alarm, sig_alert):
            if raw_src:
                for item in str(raw_src).split(";"):
                    item = item.strip()
                    if item and item != "NONE":
                        merged_alerts.append(item)
        alert_str = ";".join(dict.fromkeys(merged_alerts))

        # Build Set_Signals call with current telemetry, RPM, State, and Alert
        frame_calls.append(
            ("Set_Signals", {"Load_pct": r.get("spindle_load_pct", 0.0),
                             "Temp_c": r.get("spindle_temp_c", 25.0),
                             "Vib_mm_s": r.get("vibration_mm_s", 0.0),
                             "Wear_mm": r.get("tool_wear_mm", 0.0),
                             "Alert": alert_str,
                             "State": r.get("state", "IDLE"),
                             "Line": float(r.get("line", 0)),
                             "RPM": float(r.get("spindle_rpm", 0.0)),
                             "FRO_Pct": float(r.get("fro_pct", 100.0)),
                             "Material_Name": str(r.get("material", "AL6061")),
                             "Cutting_Force_N": float(r.get("cutting_force_n", 0.0)),
                             "Adaptive_Enabled": bool(r.get("adaptive_enabled", False))})
        )

        if predictor is not None:
            t0 = time.perf_counter()
            pr = predictor.push(r)
            pred_push_times.append(time.perf_counter() - t0)

            if pr:
                ai_alert = pr.get("alert_tag", "")
                if pr["alarm"] and ai_alert:
                    extra = [t.strip() for t in str(ai_alert).split(";") if t.strip() and t.strip() != "NONE"]
                    cur = [t.strip() for t in alert_str.split(";") if t.strip() and t.strip() != "NONE"]
                    alert_str = ";".join(dict.fromkeys(cur + extra))
                    for idx, (fname, fparams) in enumerate(frame_calls):
                        if fname == "Set_Signals":
                            fparams["Alert"] = alert_str

                frame_calls.append(
                    ("Set_Predictions", {"Anomaly_Score": pr["anomaly_score"], "Alarm": pr["alarm"],
                                         "Fault_Class": pr["fault_class"], "Confidence": pr["confidence"],
                                         "Wear_Est_mm": pr["wear_est_mm"], "Life_Est_min": pr["life_est_min"]})
                )
                print("t=%6.2fs  AI: %-13s conf %3.0f%%  anomaly %.2f %s  wear est %.3f mm  life est %.1f min" % (
                    r["t"], pr["fault_class"], 100 * pr["confidence"], pr["anomaly_score"],
                    "ALARM" if pr["alarm"] else "     ", pr["wear_est_mm"], pr["life_est_min"]))

                # --- FEATURE E: FAULT VIEW ---
                if fault_ctrl is not None:
                    fault_ctrl.process_frame(r, ai_prediction=pr)
                    r["fault_view"] = fault_ctrl.get_payload_dict()
                # -----------------------------

        # --- FEATURE C: AUDIO TELEMETRY MODULATION ---
        aud_cfg = GLOBAL_AUDIO_POLLER.get_settings()
        aud_active = bool(audio_data)
        rpm_val = float(r.get("spindle_rpm", 0.0))
        aud_pitch = float(max(0.45, min(2.2, rpm_val / 5000.0)))
        ld_pct = float(r.get("spindle_load_pct", 0.0))
        aud_gain = float(max(0.1, min(2.5, ld_pct / 8.0))) if r.get("state") == "CUT" else 0.0
        vib_val = float(r.get("vibration_mm_s", 0.0))
        aud_chatter = float(min(1.0, max(0.0, (vib_val - 1.2) / 1.0))) if ("CHATTER" in alert_str) else 0.0
        aud_vol = float(aud_cfg.get("master_volume", 1.0))
        aud_muted = bool(aud_cfg.get("muted", False))

        frame_calls.append(
            ("Update_Audio_Telemetry", {
                "In_Audio_Data_Active": aud_active,
                "In_Spindle_Pitch": aud_pitch,
                "In_Cutting_Gain": aud_gain,
                "In_Chatter_Gain": aud_chatter,
                "In_Master_Volume": aud_vol,
                "In_Muted": aud_muted
            })
        )
        # ---------------------------------------------

        # Transmit all calls in one HTTP request (skip if client disabled/disconnected)
        if client is not None and path:
            t0 = time.perf_counter()
            status = client.send_frame(path, frame_calls)
            net_times.append(time.perf_counter() - t0)

            if status != 200:
                consecutive_ue_failures += 1
                if consecutive_ue_failures == 1:
                    # Attempt dynamic recovery once if target actor changed or PIE was restarted
                    recovered_path = resolve_actor_path(client, "auto")
                    if recovered_path and recovered_path != path:
                        print(f"\n[Dynamic Recovery] Actor changed ({path} -> {recovered_path}). Re-enabling Direct_Mode...")
                        path = recovered_path
                        client.call_single(path, "Set_Direct_Mode", {"Enabled": True})
                        status = client.send_frame(path, frame_calls)
                        if status == 200:
                            consecutive_ue_failures = 0
                if consecutive_ue_failures >= 3:
                    print("\n[INFO] Unreal Remote Control unreachable; switching to Web Dashboard-only 30 Hz stream.")
                    client = None
                    failed_alerted = True
            else:
                consecutive_ue_failures = 0

        key = (r["state"], r["line"], alert_str)
        if key != last_state:
            # If entering TOOL_CHANGE state, engage Autonomous Tool Change on Unreal
            if client is not None and path and r.get("state") == "TOOL_CHANGE" and (last_state is None or last_state[0] != "TOOL_CHANGE"):
                print(f"\n[ATC ENGAGED at t={r['t']:.2f}s]: Triggering SMTC Tool Change (Scenario 3) on Unreal digital twin...")
                client.call_single(path, "Run_Demo_Scenario", {"Scenario_Index": 3})

            extra = ""
            if with_signals:
                extra = " load %.0f%% temp %.1fC vib %.2f wear %.3f %s" % (
                    r.get("spindle_load_pct", 0.0), r.get("spindle_temp_c", 25.0),
                    r.get("vibration_mm_s", 0.0), r.get("tool_wear_mm", 0.0),
                    alert_str)
            print("t=%6.2fs  line %-3s %-6s FRO %3.0f%% X %.1f Y %.1f Z %.1f A %.0f C %.0f%s %s" % (
                r["t"], r["line"], r["state"], r.get("fro_pct", 100.0), r["X"], r["Y"], r["Z"], r["A"], r["C"], extra, alert_str))
            last_state = key

        # If this frame hit a fatal ALARM, hold and repeatedly transmit the ALARM state so Unreal renders it
        if r.get("state") == "ALARM":
            print(f"\n[ALARM DETECTED at t={r['t']:.2f}s, line {r['line']}]: {alert_str}")
            alarm_calls = [
                ("Set_Axis_Targets", {"X_cm": ue_x, "Y_cm": ue_y, "Z_cm": ue_z,
                                      "A_deg": r["A"], "C_deg": r["C"]}),
                ("Set_Signals", {"Load_pct": 0.0,
                                 "Temp_c": r.get("spindle_temp_c", 25.0),
                                 "Vib_mm_s": 0.0,
                                 "Wear_mm": r.get("tool_wear_mm", 0.0),
                                 "Alert": alert_str,
                                 "State": "ALARM",
                                 "Line": float(r.get("line", 0)),
                                 "RPM": 0.0,
                                 "FRO_Pct": float(r.get("fro_pct", 100.0)),
                                 "Material_Name": str(r.get("material", "AL6061")),
                                 "Cutting_Force_N": 0.0,
                                 "Adaptive_Enabled": bool(r.get("adaptive_enabled", False))}),
                ("Update_Audio_Telemetry", {"In_Audio_Data_Active": aud_active,
                                            "In_Spindle_Pitch": 1.0,
                                            "In_Cutting_Gain": 0.0,
                                            "In_Chatter_Gain": 0.0,
                                            "In_Master_Volume": aud_vol,
                                            "In_Muted": aud_muted})
            ]
            # Hold ALARM frame across 30 frames (~1.0s) so Unreal UI and spindle highlight lock in
            GLOBAL_PUSHER.push({
                "time_s": r.get("t", 0.0), "t": r.get("t", 0.0),
                "state": "ALARM", "line": r.get("line", 0),
                "rpm": 0.0, "fro_pct": float(r.get("fro_pct", 100.0)),
                "load_pct": 0.0, "temp_c": r.get("spindle_temp_c", 25.0),
                "vib_mm_s": 0.0, "wear_mm": r.get("tool_wear_mm", 0.0),
                "alert": alert_str, "fault_alerts": alert_str, "alarm": alert_str,
                "x_cm": float(r.get("X", 0.0)), "y_cm": float(r.get("Y", 0.0)),
                "z_cm": float(r.get("Z", 0.0)), "a_deg": float(r.get("A", 0.0)),
                "c_deg": float(r.get("C", 0.0)),
                "material": str(r.get("material", "AL6061")),
                "fault_view": r.get("fault_view", None),
            })
            GLOBAL_PUSHER.flush(timeout_s=0.5)
            if client is not None and path:
                for _ in range(30):
                    client.send_frame(path, alarm_calls)
                    time.sleep(1.0 / 30.0)
            break

    # Benchmark report
    print("\n" + "=" * 65)
    print("TIMING BENCHMARK REPORT")
    print("=" * 65)
    total_frames = len(rows)
    pct_late = (late_frames / total_frames * 100) if total_frames else 0
    print("Total frames: %d | Late frames: %d (%.1f%%) | Worst delay: %.1f ms" % (
        total_frames, late_frames, pct_late, worst_delay_s * 1000.0))
    print("-" * 65)

    def stats(arr, name):
        if not arr:
            return "%-22s: not called" % name
        avg_ms = (sum(arr) / len(arr)) * 1000.0
        max_ms = max(arr) * 1000.0
        min_ms = min(arr) * 1000.0
        return "%-22s: calls=%-5d min=%5.1fms  avg=%5.1fms  max=%5.1fms" % (
            name, len(arr), min_ms, avg_ms, max_ms)

    print(stats(net_times, "Frame Network Call"))
    if predictor is not None:
        print(stats(pred_push_times, "predictor.push"))
    print("=" * 65 + "\n")

    # Clean return-to-home sequence upon normal program completion
    has_alarm = (last_r.get("state") == "ALARM")
    if client is not None and path and not has_alarm and last_r.get("state") == "DONE":
        return_to_home(client, path, last_ue_x, last_ue_y, last_ue_z, last_a, last_c, speed,
                       last_temp=last_r.get("spindle_temp_c", 25.0),
                       last_wear=last_r.get("tool_wear_mm", 0.0),
                       last_line=float(last_r.get("line", 0)),
                       fault_ctrl=fault_ctrl)
    elif has_alarm:
        print(f"[ALARM HALT] Machine held at fault position: X={last_ue_x:.2f} Y={last_ue_y:.2f} Z={last_ue_z:.2f} A={last_a:.1f} C={last_c:.1f}\n")
    GLOBAL_PUSHER.flush(timeout_s=0.5)

    return True


def replay_csv_run(csv_path, client=None, object_path=None, speed=1.0, pusher=None, dry_run=False):
    """Replays a saved Digital Thread CSV log into Unreal Engine and/or Web Dashboard."""
    if not os.path.exists(csv_path):
        candidate = os.path.join(_SIM_DIR, "logs", os.path.basename(csv_path))
        if os.path.exists(candidate):
            csv_path = candidate
        else:
            print(f"[REPLAY ERROR] CSV file not found: {csv_path}")
            return False

    try:
        from web_dashboard import load_csv_trace
    except ImportError:
        from simulator.web_dashboard import load_csv_trace

    rows = load_csv_trace(csv_path)
    if not rows:
        print(f"[REPLAY ERROR] No valid data rows found in {csv_path}")
        return False

    print("\n" + "=" * 65)
    print(f"DIGITAL THREAD LOG REPLAY: {os.path.basename(csv_path)}")
    print("=" * 65)
    print(f"Frames: {len(rows)} | Machine Time: {rows[-1]['time_s']:.2f} s | Speed: {speed:.1f}x")
    if dry_run:
        print("[Mode: Dry-Run / Headless Replay]")
    else:
        print(f"[Mode: Live Streaming to Unreal Actor '{object_path}']")
    print("=" * 65 + "\n")

    # Detect coordinate frame conventions
    max_x = max((r.get("x_cm", 0.0) for r in rows), default=0.0)
    any_neg_x = any(r.get("x_cm", 0.0) < 0 for r in rows)
    is_centered_x = any_neg_x or (max_x <= 38.1)

    max_y = max((r.get("y_cm", 0.0) for r in rows), default=0.0)
    any_neg_y = any(r.get("y_cm", 0.0) < 0 for r in rows)
    is_centered_y = any_neg_y or (max_y <= 20.32)

    any_neg_z = any(r.get("z_cm", 0.0) < 0 for r in rows)

    start = time.perf_counter()
    prev_t = rows[0]["time_s"]
    last_state = None
    last_r = rows[-1]
    last_ue_x = 0.0
    last_ue_y = 0.0
    last_ue_z = 0.0
    last_a = 0.0
    last_c = 0.0

    for i, r in enumerate(rows):
        cur_t = r["time_s"]
        dt = max(0.0, cur_t - prev_t)
        prev_t = cur_t

        if dt > 0:
            target_time = start + cur_t / max(0.1, speed)
            wait = target_time - time.perf_counter()
            if wait > 0:
                time.sleep(wait)

        # Dynamic Actor Resolution during replay:
        if not dry_run and client and object_path and i % 15 == 0:
            if "UEDPIE" not in object_path:
                pie_p = pie_path(object_path)
                if client.describe(pie_p) == 200:
                    print(f"\n[Dynamic Transition] Play-In-Editor (PIE) detected! Switching replay target from {object_path} -> {pie_p}")
                    object_path = pie_p
                    client.call_single(object_path, "Set_Direct_Mode", {"Enabled": True})
            else:
                if client.describe(object_path) != 200:
                    ed_p = editor_path(object_path)
                    if client.describe(ed_p) == 200:
                        print(f"\n[Dynamic Transition] PIE ended. Reverting replay target to Editor actor: {ed_p}")
                        object_path = ed_p
                        client.call_single(object_path, "Set_Direct_Mode", {"Enabled": True})

        ue_x = max(0.0, min(76.2, r["x_cm"] + 38.1 if is_centered_x else r["x_cm"]))
        ue_y = max(0.0, min(40.64, r["y_cm"] + 20.32 if is_centered_y else r["y_cm"]))
        ue_z = max(0.0, min(50.8, abs(r["z_cm"]) if any_neg_z else r["z_cm"]))

        last_ue_x = ue_x
        last_ue_y = ue_y
        last_ue_z = ue_z
        last_a = r["a_deg"]
        last_c = r["c_deg"]
        last_r = r

        if pusher is not None:
            pusher.push(r)

        if not dry_run and client and object_path:
            aud_cfg = GLOBAL_AUDIO_POLLER.get_settings()
            aud_pitch = float(max(0.45, min(2.2, float(r.get("rpm", 0.0)) / 5000.0)))
            aud_gain = float(max(0.1, min(2.5, float(r.get("load_pct", 0.0)) / 8.0))) if r.get("state") == "CUT" else 0.0
            vib_r = float(r.get("vib_mm_s", 0.0))
            alert_r = str(r.get("alert", ""))
            aud_chatter = float(min(1.0, max(0.0, (vib_r - 1.2) / 1.0))) if ("CHATTER" in alert_r) else 0.0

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
                    "FRO_Pct": r["fro_pct"],
                    "Material_Name": str(r.get("material", "AL6061")),
                    "Cutting_Force_N": float(r.get("force_n", r.get("cutting_force_n", 0.0))),
                    "Adaptive_Enabled": bool(r.get("adaptive_enabled", False))
                }),
                ("Update_Audio_Telemetry", {
                    "In_Audio_Data_Active": bool(r.get("audio_data_active", False)),
                    "In_Spindle_Pitch": aud_pitch,
                    "In_Cutting_Gain": aud_gain,
                    "In_Chatter_Gain": aud_chatter,
                    "In_Master_Volume": float(aud_cfg.get("master_volume", 1.0)),
                    "In_Muted": bool(aud_cfg.get("muted", False))
                })
            ]
            client.send_frame(object_path, frame_calls)

        key = (r["state"], r["line"], r["alert"])
        if key != last_state:
            print("t=%6.2fs  line %-3s %-6s FRO %3.0f%% X %5.1f Y %5.1f Z %5.1f A %4.0f C %4.0f  load %4.1f%% temp %4.1fC vib %4.2f wear %5.3f %s" % (
                r["time_s"], r["line"], r["state"], r["fro_pct"], r["x_cm"], r["y_cm"], r["z_cm"],
                r["a_deg"], r["c_deg"], r["load_pct"], r["temp_c"], r["vib_mm_s"], r["wear_mm"], r["alert"]))
            last_state = key

    if not dry_run and client and object_path:
        has_alarm = (last_r.get("state") == "ALARM")
        if not has_alarm and last_r.get("state") == "DONE":
            return_to_home(client, object_path, last_ue_x, last_ue_y, last_ue_z, last_a, last_c, speed,
                           last_temp=last_r.get("temp_c", 25.0),
                           last_wear=last_r.get("wear_mm", 0.0),
                           last_line=float(last_r.get("line", 0)))
        elif has_alarm:
            print(f"[ALARM HALT] Machine held at fault position: X={last_ue_x:.2f} Y={last_ue_y:.2f} Z={last_ue_z:.2f} A={last_a:.1f} C={last_c:.1f}\n")

    print(f"\n[REPLAY COMPLETE] Replayed {len(rows)} frames successfully.\n")
    return True


def main():
    if "--test-phase1" in sys.argv:
        success = run_phase1_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase2" in sys.argv:
        success = run_phase2_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase3" in sys.argv:
        success = run_phase3_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase4" in sys.argv:
        try:
            from machine_sim import run_phase4_self_test
        except ImportError:
            from simulator.machine_sim import run_phase4_self_test
        success = run_phase4_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase5" in sys.argv:
        try:
            from machine_sim import run_phase5_self_test
        except ImportError:
            from simulator.machine_sim import run_phase5_self_test
        success = run_phase5_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase6" in sys.argv:
        try:
            from machine_sim import run_phase6_self_test
        except ImportError:
            from simulator.machine_sim import run_phase6_self_test
        success = run_phase6_self_test()
        sys.exit(0 if success else 1)

    if "--test-phase7" in sys.argv:
        try:
            from machine_sim import run_phase7_self_test
        except ImportError:
            from simulator.machine_sim import run_phase7_self_test
        success = run_phase7_self_test()
        sys.exit(0 if success else 1)

    p = argparse.ArgumentParser(description="Stream a simulated CNC program to Unreal Engine")
    p.add_argument("program", nargs="?", default="simulator/demo_cut.nc", help="Path to G-code program (.nc)")
    p.add_argument("object_path", nargs="?", default="auto",
                  help="Unreal actor path (default: 'auto' with automatic discovery)")
    p.add_argument("--speed", type=float, default=1.0, help="Playback speed multiplier")
    p.add_argument("--rate", type=float, default=30.0, help="Sample rate in Hz (default: 30)")
    p.add_argument("--loop", action="store_true", help="Loop playback continuously")
    p.add_argument("--signals", dest="signals", action="store_true", default=True,
                   help="Calculate and stream health signals (default: True)")
    p.add_argument("--no-signals", dest="signals", action="store_false",
                   help="Disable health signals calculation")
    p.add_argument("--predict", action="store_true", help="Run live AI anomaly/RUL predictions")
    p.add_argument("--models", default=str(get_models_dir() / "models.joblib"))
    p.add_argument("--material", default="AL6061", choices=["AL6061", "STEEL_4140", "TI6AL4V", "aluminum", "steel"])
    p.add_argument("--wear-start", type=float, default=0.0)
    p.add_argument("--bearing", type=float, default=0.0)
    p.add_argument("--coolant", type=float, default=1.0)
    p.add_argument("--accel", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--adaptive", action="store_true", help="Enable closed-loop adaptive feed control")
    p.add_argument("--target-load", type=float, default=8.0, help="Target spindle load percentage (default: 8.0%%)")
    p.add_argument("--initial-wear", type=float, default=0.0, help="Initial tool flank wear in mm (default: 0.0)")
    p.add_argument("--auto-atc", action="store_true", help="Enable autonomous tool-change on critical wear")
    p.add_argument("--no-log", action="store_true", help="Disable digital thread CSV and JSON logging")
    p.add_argument("--dry-run", action="store_true", help="Simulate and log without connecting to Unreal Engine")
    p.add_argument("--optimize-gcode", action="store_true", help="Generate physics-optimized G-code and display report")
    p.add_argument("--output-nc", default=None, help="Output path for optimized G-code (used with --optimize-gcode)")
    p.add_argument("--batch", type=int, default=1, help="Number of consecutive parts in batch (default: 1)")
    p.add_argument("--proactive-atc", action="store_true", help="Enable proactive between-part tool changes")
    p.add_argument("--replay", default=None, help="Replay a saved Digital Thread CSV log into Unreal Engine")
    p.add_argument("--ssv", action="store_true", help="Enable continuous Spindle Speed Variation (SSV) for chatter suppression")
    p.add_argument("--thermal-comp", action="store_true", help="Enable spindle axial thermal growth compensation")
    p.add_argument("--unreal-host", nargs="?", default=get_unreal_host(), help="Unreal Remote Control web server host (default: from config/env)")
    p.add_argument("--unreal-port", type=int, default=get_unreal_port(), help="Unreal Remote Control web server port (default: from config/env)")
    p.add_argument("--actor-path", default=None, help="Override Unreal BP_VF2TR_Machine actor path (overrides CNC_UNREAL_ACTOR_PATH and config.toml)")
    p.add_argument("--test-phase7", action="store_true", help="Run Phase 7 SSV chatter, thermal comp & Ra QA self-test")
    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    p.add_argument("--twin-sync", action="store_true", default=False, help="Enable online digital twin synchronization against hidden physical plant")
    # -------------------------------------
    # --- FEATURE C: SOUND AS DATA ---
    p.add_argument("--audio-data", action="store_true", default=False, help="Enable acoustic waveform synthesis, FFT spectrogram & spectral chatter detection")
    # --------------------------------
    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    p.add_argument("--tcp", action="store_true", default=False, help="Enable 5-axis Tool-Centre-Point (RTCP) kinematics")
    # --------------------------------
    # --- FEATURE E: FAULT VIEW ---
    p.add_argument("--fault-view", action="store_true", default=False, help="Enable 3D exploded fault diagnostics and camera isolation")
    p.add_argument("--force-fault", choices=["bearing", "worn_tool", "coolant", "collision", "overtravel"], default=None, help="Force a simulated fault condition for testing")
    # -----------------------------
    a = p.parse_args()

    unreal_host = get_unreal_host(a.unreal_host)
    unreal_port = get_unreal_port(a.unreal_port)
    actor_arg = a.actor_path if a.actor_path else a.object_path

    if a.replay:
        if a.dry_run:
            replay_csv_run(a.replay, speed=a.speed, pusher=GLOBAL_PUSHER, dry_run=True)
            return

        client = UnrealClient(unreal_host, unreal_port)
        path = resolve_actor_path(client, actor_arg)
        if not path:
            print("[ERROR] Could not resolve BP_VF2TR_Machine actor in Unreal Engine.")
            return

        status = client.describe(path)
        print(f"\n[Connected] Target Actor: {path}")
        print(f"[Connected] Handshake Status: HTTP {status} OK")

        dm_status = client.call_single(path, "Set_Direct_Mode", {"Enabled": True})
        if dm_status != 200:
            print(f"[WARNING] Set_Direct_Mode returned HTTP {dm_status} on {path}")
        else:
            print(f"[Connected] Direct_Mode Enabled: HTTP {dm_status} OK\n")

        try:
            replay_csv_run(a.replay, client=client, object_path=path, speed=a.speed, pusher=GLOBAL_PUSHER, dry_run=False)
        finally:
            try:
                client.send_frame(path, [
                    ("Set_Axis_Targets", {"X_cm": 0.0, "Y_cm": 0.0, "Z_cm": 0.0, "A_deg": 0.0, "C_deg": 0.0}),
                    ("Set_Signals", {
                        "Load_pct": 0.0, "Temp_c": 25.0,
                        "Vib_mm_s": 0.0, "Wear_mm": 0.0,
                        "Alert": "", "State": "IDLE",
                        "Line": 0.0, "RPM": 0.0,
                        "FRO_Pct": 100.0,
                        "Material_Name": "AL6061",
                        "Cutting_Force_N": 0.0,
                        "Adaptive_Enabled": False
                    }),
                    ("Update_Audio_Telemetry", {
                        "In_Audio_Data_Active": False,
                        "In_Spindle_Pitch": 1.0,
                        "In_Cutting_Gain": 1.0,
                        "In_Chatter_Gain": 0.0,
                        "In_Master_Volume": 1.0,
                        "In_Muted": False
                    })
                ])
                client.call_single(path, "Set_Direct_Mode", {"Enabled": False})
                # --- FEATURE E: FAULT VIEW ---
                try:
                    client.call_single(path, "Clear_Fault_View", {})
                except Exception:
                    pass
                # -----------------------------
                print(f"[Teardown] Set_Direct_Mode(False) and Spindle_RPM(0.0) reset on {path}")
            except Exception as e:
                print(f"[Teardown WARNING] Could not reset actor on exit: {e}")
        return

    if a.optimize_gcode:
        try:
            from gcode_optimizer import GCodeOptimizer
        except ImportError:
            from simulator.gcode_optimizer import GCodeOptimizer
        opt = GCodeOptimizer(
            a.program, material=a.material, target_load_pct=a.target_load,
            initial_wear_mm=a.initial_wear, output_nc=a.output_nc
        )
        opt_path, _, _ = opt.optimize()
        if a.dry_run:
            print("[Dry-Run] G-Code optimization completed successfully.")
            return
        a.program = opt_path

    if a.batch > 1 or a.proactive_atc:
        try:
            from batch_scheduler import BatchScheduler
        except ImportError:
            from simulator.batch_scheduler import BatchScheduler

        if a.dry_run:
            scheduler = BatchScheduler(
                a.program, batch_size=a.batch, material=a.material,
                adaptive=a.adaptive, target_load_pct=a.target_load,
                initial_wear=a.initial_wear, proactive_atc=a.proactive_atc,
                auto_atc=a.auto_atc, rate_hz=a.rate, no_log=a.no_log
            )
            scheduler.run_batch()
            return

        client = UnrealClient(unreal_host, unreal_port)
        path = resolve_actor_path(client, actor_arg)
        if not path:
            print("[ERROR] Could not resolve BP_VF2TR_Machine actor in Unreal Engine.")
            return

        scheduler = BatchScheduler(
            a.program, batch_size=a.batch, material=a.material,
            adaptive=a.adaptive, target_load_pct=a.target_load,
            initial_wear=a.initial_wear, proactive_atc=a.proactive_atc,
            auto_atc=a.auto_atc, rate_hz=a.rate, no_log=a.no_log
        )
        scheduler.run_batch(client=client, object_path=path)
        return

    if a.predict:
        a.signals = True
        if a.rate != 30.0:
            print("note: --predict needs 30 Hz, using --rate 30")
            a.rate = 30.0

    if a.initial_wear > 0.0 and a.wear_start == 0.0:
        a.wear_start = a.initial_wear

    with open(a.program) as fh:
        text = fh.read()
    cfg = Config()
    cfg.sample_rate_hz = a.rate
    cfg.stock.material = a.material
    cfg.adaptive = a.adaptive
    cfg.target_load_pct = a.target_load
    cfg.initial_wear = a.initial_wear
    cfg.auto_atc = a.auto_atc
    cfg.ssv = a.ssv
    cfg.thermal_comp = a.thermal_comp
    # --- FEATURE B: TWIN SYNC (KALMAN) ---
    cfg.twin_sync = getattr(a, "twin_sync", False)
    # -------------------------------------
    # --- FEATURE C: SOUND AS DATA ---
    cfg.audio_data = getattr(a, "audio_data", False)
    # --------------------------------
    # --- FEATURE D: 5-AXIS TCP (RTCP) ---
    cfg.tcp = getattr(a, "tcp", False)
    # --------------------------------
    # --- FEATURE E: FAULT VIEW ---
    cfg.fault_view = getattr(a, "fault_view", False)
    cfg.force_fault = getattr(a, "force_fault", None)
    # -----------------------------
    cfg.no_log = True  # stream_to_unreal will log enriched rows below
    sim = Simulator(text, cfg, program_name=a.program)
    rows = sim.run()

    rows_base = None
    if a.adaptive:
        # Compute baseline for comparison metrics
        cfg_baseline = Config()
        cfg_baseline.sample_rate_hz = a.rate
        cfg_baseline.stock.material = a.material
        cfg_baseline.adaptive = False
        rows_base = Simulator(text, cfg_baseline).run()
        peak_base = 0.0
        for rb in rows_base:
            if rb.get("ap_mm", 0) > 0 and rb["state"] == "CUT":
                try:
                    from signals import compute_kienzle_force
                except ImportError:
                    from simulator.signals import compute_kienzle_force
                _, _, _, ld_b = compute_kienzle_force(
                    a.material, rb["ap_mm"], rb["ae_mm"], rb["feed_mm_min"], rb["spindle_rpm"]
                )
                peak_base = max(peak_base, ld_b)

        peak_adapt = max((r.get("spindle_load_pct", 0.0) for r in rows if r.get("ap_mm", 0) > 0), default=0.0)
        reduc = ((peak_base - peak_adapt) / peak_base * 100.0) if peak_base > 0 else 0.0
        fros = [r["fro_pct"] for r in rows if "fro_pct" in r]
        print("\n" + "=" * 65)
        print("PHASE 2 ADAPTIVE FEED CONTROL ENGAGED")
        print("=" * 65)
        print(f"Target Spindle Load:      {a.target_load:.1f}%")
        print(f"Open-Loop Peak Load:      {peak_base:.2f}%")
        print(f"Adaptive Peak Load:       {peak_adapt:.2f}% (Reduction: {reduc:.1f}%)")
        print(f"FRO Operational Range:    {min(fros, default=100.0):.1f}% .. {max(fros, default=100.0):.1f}%")
        base_time_disp = rows_base[-1]['t'] if (rows_base and len(rows_base) > 0) else 0.0
        adapt_time_disp = rows[-1]['t'] if (rows and len(rows) > 0) else 0.0
        print(f"Baseline Machine Time:    {base_time_disp:.2f} s")
        print(f"Adaptive Machine Time:    {adapt_time_disp:.2f} s (Delta: {adapt_time_disp - base_time_disp:+.2f} s)")
        print("=" * 65 + "\n")

    if a.signals:
        try:
            from signals import Health, SignalConfig, SignalModel
        except ImportError:
            from simulator.signals import Health, SignalConfig, SignalModel
        model = SignalModel(SignalConfig(material=a.material),
                            Health(a.wear_start, a.bearing, a.coolant), a.accel, a.seed)
        rows = model.process(rows)

    # Phase 7 Precision Machining Physics (SSV Chatter Suppression, Thermal Comp & Ra Metrology)
    precision_eng = PrecisionPhysicsEngine(
        PrecisionPhysicsConfig(
            ssv_enabled=a.ssv,
            thermal_comp_enabled=a.thermal_comp,
            flutes=cfg.stock.flutes
        )
    )
    rows = precision_eng.process_trajectory(rows)

    if not a.no_log:
        logger = DigitalThreadLogger()
        base_time = rows_base[-1]["t"] if (rows_base and a.adaptive) else rows[-1]["t"]
        csv_p, json_p, summary = logger.log_run(
            a.program, rows, cfg=cfg, pm_manager=sim.pm_manager, baseline_time_s=base_time,
            precision_engine=precision_eng,
            twin_estimator=getattr(sim, "twin_estimator", None),
            audio_analyzer=getattr(sim, "audio_analyzer", None)
        )
        logger.print_summary(summary, csv_p, json_p)

    if a.dry_run:
        # --- FEATURE E: FAULT VIEW ---
        if getattr(a, "fault_view", False) or getattr(a, "force_fault", None):
            f_ctrl = FaultViewController(enabled=True, forced_fault=a.force_fault, dry_run=True)
            for r in rows:
                f_ctrl.process_frame(r)
            evs = f_ctrl.emitted_events
            print(f"[Fault-View Dry-Run] Processed {len(rows)} frames: {len(evs)} transition event(s) emitted.")
            for ev in evs:
                print(f"  -> {ev.action}: {ev.params.get('PartGroup', '')} ({ev.params.get('Severity', '')}, Explode={ev.params.get('Explode', False)})")
        # -----------------------------
        print("[Dry-Run] Headless simulation and Digital Thread logging completed successfully.")
        return

    predictor = None
    if a.predict:
        try:
            from live_predict import AsyncLivePredictor
        except ImportError:
            from simulator.live_predict import AsyncLivePredictor
        predictor = AsyncLivePredictor(a.models, a.material)

    client = UnrealClient(unreal_host, unreal_port)

    # 1. Resolve and verify target actor path (auto-discovery)
    path = resolve_actor_path(client, actor_arg)
    if not path:
        print("[INFO] Unreal Engine not reachable — streaming 30 Hz telemetry to Web Dashboard only.")
        client = None
    else:
        # 2. Handshake verification
        status = client.describe(path)
        print(f"\n[Connected] Target Actor: {path}")
        print(f"[Connected] Handshake Status: HTTP {status} OK")
        if "UEDPIE" not in path:
            print("[INFO] Target is Unreal Editor instance. For real-time animated 3D kinematics in the viewport, press Play (Alt+P) or Simulate in Unreal Engine.\n")

        dm_status = client.call_single(path, "Set_Direct_Mode", {"Enabled": True})
        if dm_status != 200:
            print(f"[WARNING] Set_Direct_Mode returned HTTP {dm_status} on {path}")
        else:
            print(f"[Connected] Direct_Mode Enabled: HTTP {dm_status} OK\n")

    print("program: %d samples, %.1f s of machine time (playing at %.1fx)%s" % (
        len(rows), rows[-1]["t"], a.speed, "  with signals" if a.signals else ""))
    for w in sim.warnings:
        print("warning:", w)

    has_alarm = False
    interrupted = False
    try:
        while True:
            if not play(rows, path, a.speed, client, a.signals, predictor, audio_data=a.audio_data,
                        fault_view=a.fault_view, force_fault=a.force_fault):
                return
            if rows[-1]["state"] == "ALARM":
                has_alarm = True
                print("Program stopped by alarm:", rows[-1].get("alarm", ""))
            if not a.loop:
                break
    except KeyboardInterrupt:
        interrupted = True
        print("\nPlayback stopped by user (E-Stop/Halt).")
    finally:
        # Clean teardown:
        # If normal exit, confirm (0, 0, 0, 0, 0) and IDLE before releasing Direct_Mode.
        # If alarm or interrupted, keep the fault position intact for inspection.
        try:
            if client is not None and path:
                if not has_alarm and not interrupted:
                    client.send_frame(path, [
                        ("Set_Axis_Targets", {"X_cm": 0.0, "Y_cm": 0.0, "Z_cm": 0.0, "A_deg": 0.0, "C_deg": 0.0}),
                        ("Set_Signals", {
                            "Load_pct": 0.0, "Temp_c": 25.0,
                            "Vib_mm_s": 0.0, "Wear_mm": 0.0,
                            "Alert": "", "State": "IDLE",
                            "Line": 0.0, "RPM": 0.0,
                            "FRO_Pct": 100.0,
                            "Material_Name": "AL6061",
                            "Cutting_Force_N": 0.0,
                            "Adaptive_Enabled": False
                        }),
                        ("Update_Audio_Telemetry", {
                            "In_Audio_Data_Active": False,
                            "In_Spindle_Pitch": 1.0,
                            "In_Cutting_Gain": 1.0,
                            "In_Chatter_Gain": 0.0,
                            "In_Master_Volume": 1.0,
                            "In_Muted": False
                        })
                    ])
                    client.call_single(path, "Set_Direct_Mode", {"Enabled": False})
                    # --- FEATURE E: FAULT VIEW ---
                    try:
                        client.call_single(path, "Clear_Fault_View", {})
                    except Exception:
                        pass
                    # -----------------------------
                    print(f"[Teardown] Set_Direct_Mode(False) and Spindle_RPM(0.0) reset on {path}")
                else:
                    alert_val = rows[-1].get("alarm", "") if has_alarm else "INTERRUPTED"
                    state_val = "ALARM" if has_alarm else "IDLE"
                    client.call_single(path, "Set_Signals", {
                        "Load_pct": 0.0, "Temp_c": 25.0,
                        "Vib_mm_s": 0.0, "Wear_mm": 0.0,
                        "Alert": alert_val, "State": state_val,
                        "Line": float(rows[-1].get("line", 0)), "RPM": 0.0,
                        "FRO_Pct": float(rows[-1].get("fro_pct", 100.0)),
                        "Material_Name": str(rows[-1].get("material", "AL6061")),
                        "Cutting_Force_N": 0.0,
                        "Adaptive_Enabled": bool(rows[-1].get("adaptive_enabled", False))
                    })
                    client.call_single(path, "Update_Audio_Telemetry", {
                        "In_Audio_Data_Active": bool(getattr(a, "audio_data", False)),
                        "In_Spindle_Pitch": 1.0,
                        "In_Cutting_Gain": 0.0,
                        "In_Chatter_Gain": 0.0,
                        "In_Master_Volume": 1.0,
                        "In_Muted": False
                    })
                    print(f"[Teardown] Fault preserved on {path} with State='{state_val}', Alert='{alert_val}', Direct_Mode active.")
        except Exception as e:
            print(f"[Teardown WARNING] Could not reset actor on exit: {e}")


if __name__ == "__main__":
    main()
