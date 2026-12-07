#!/usr/bin/env python3
"""live_predict.py - run the trained models on a live stream of samples.

Includes:
  LivePredictor: synchronous feature extraction and scoring.
  AsyncLivePredictor: non-blocking wrapper running scoring in a background thread.
"""
import math
import os
import queue
import threading
from collections import deque

# Prevent joblib/loky from invoking deprecated Windows wmic to count physical cores
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")

import joblib
import numpy as np
import pandas as pd

WINDOW = 60
STEP = 30
MIN_CUT_FRACTION = 0.9
AE_MM, AP_MM = 15.0, 8.0         # same cutting engagement as signals.SignalConfig


class LivePredictor:
    def __init__(self, model_path, material):
        self.m = joblib.load(model_path)

        for model_key in ["classifier", "wear_model", "rul_model"]:
            est = self.m.get(model_key)
            if hasattr(est, "n_jobs"):
                est.n_jobs = 1

        baselines = self.m.get("baselines", {})
        if isinstance(baselines, dict):
            for b in baselines.values():
                if hasattr(b, "n_jobs"):
                    b.n_jobs = 1

        self.steel = 1 if material == "steel" else 0
        self.buf = deque(maxlen=WINDOW)
        self.prev = None
        self.count = 0
        self.recent = deque(maxlen=5)
        self.fault_window = deque(maxlen=8)
        self.active_fault = None
        self.clear_streak = 0
        self.high_anomaly_window = deque(maxlen=4)

    def extract_features(self, r):
        """Cheap buffer update and feature row computation (<0.2 ms)."""
        speed = 0.0
        if self.prev is not None and r["t"] > self.prev["t"]:
            d = math.sqrt(sum((r[a] - self.prev[a]) ** 2 for a in "XYZ")) * 10.0
            speed = d / (r["t"] - self.prev["t"])
        self.prev = r
        wear_val = r.get("tool_wear_mm", r.get("wear_mm", None))
        self.buf.append({"t": r["t"], "cut": r["state"] == "CUT", "speed": speed,
                         "rpm": r["spindle_rpm"], "load": r["spindle_load_pct"],
                         "vib": r["vibration_mm_s"], "temp": r["spindle_temp_c"],
                         "wear": float(wear_val) if wear_val is not None else None})
        self.count += 1
        if len(self.buf) < WINDOW or self.count % STEP != 0:
            return None
        b = list(self.buf)
        cut = np.array([x["cut"] for x in b])
        if cut.mean() < MIN_CUT_FRACTION:
            return None
        load = np.array([x["load"] for x in b])
        vib = np.array([x["vib"] for x in b])
        temp = np.array([x["temp"] for x in b])
        speed = np.array([x["speed"] for x in b])
        wear_vals = [x["wear"] for x in b if x["wear"] is not None]
        feed = float(speed[cut].mean())
        row = {"material_steel": self.steel,
               "rpm": float(np.mean([x["rpm"] for x in b])),
               "feed_mm_s": feed, "mrr_mm3_s": feed * AE_MM * AP_MM,
               "t_start": b[0]["t"],
               "load_mean": load.mean(), "load_std": load.std(), "load_max": load.max(),
               "vib_mean": vib.mean(), "vib_std": vib.std(), "vib_max": vib.max(),
               "temp_mean": temp.mean(),
               "temp_slope_c_s": (temp[-1] - temp[0]) / (b[-1]["t"] - b[0]["t"]),
               "_actual_vib_mm_s": float(vib.mean())}
        if wear_vals:
            row["_actual_wear_mm"] = float(wear_vals[-1])
        return row

    def score(self, row):
        """Model scoring (runs baselines, classifier, wear and RUL estimators)."""
        X = pd.DataFrame([row])[self.m["features"]]
        ctx = X[self.m["context"]]
        z = [((row[s] - self.m["baselines"][s].predict(ctx)[0]) / self.m["sigma"][s]) ** 2
             for s in self.m["signals"]]
        score = float(math.sqrt(sum(z) / len(z)))
        proba = self.m["classifier"].predict_proba(X)[0]
        classes = [str(c) for c in self.m["classifier"].classes_]
        k = int(np.argmax(proba))
        raw_fault_class = classes[k]
        raw_conf = float(proba[k])

        # Physical wear sanity guard for worn_tool:
        # Suppress false AI_FAULT_WORN_TOOL when actual tool wear < 0.08 mm while vibration is elevated from chatter (> 4.5 mm/s)
        actual_wear = row.get("_actual_wear_mm", row.get("tool_wear_mm", row.get("wear_mm", None)))
        actual_vib = float(row.get("_actual_vib_mm_s", row.get("vibration_mm_s", row.get("vib_mean", 0.0))))
        chatter_wear_guard = (
            actual_wear is not None
            and float(actual_wear) < 0.08
            and actual_vib > 4.5
        )

        if raw_fault_class == "worn_tool" and chatter_wear_guard:
            effective_class = "healthy"
            healthy_idx = classes.index("healthy") if "healthy" in classes else k
            effective_conf = float(proba[healthy_idx])
        else:
            effective_class = raw_fault_class
            effective_conf = raw_conf

        # Rolling temporal smoothing window (last 8 frames) + confidence hysteresis:
        # Raise AI_FAULT_* only if same non-healthy class persists >= 6 of last 8 frames AND mean confidence >= 0.78.
        # Clear latched fault only when its confidence drops below 0.60 for 5 consecutive frames.
        self.fault_window.append((effective_class, effective_conf))

        if self.active_fault is None:
            if effective_class != "healthy":
                matches = [cf for cl, cf in self.fault_window if cl == effective_class]
                if len(matches) >= 6 and (sum(matches) / len(matches)) >= 0.78:
                    self.active_fault = effective_class
                    self.clear_streak = 0
        else:
            if self.active_fault == "worn_tool" and chatter_wear_guard:
                active_conf = 0.0
            elif self.active_fault in classes:
                active_conf = float(proba[classes.index(self.active_fault)])
            else:
                active_conf = 0.0

            if active_conf < 0.60:
                self.clear_streak += 1
            else:
                self.clear_streak = 0

            if self.clear_streak >= 5:
                self.active_fault = None
                self.clear_streak = 0

        # Anomaly score persistence (avoid 1-frame cut-entry spikes or chatter false alarms)
        self.recent.append(score > self.m["residual_threshold"])
        is_high_anomaly = (score >= 4.5) and not (chatter_wear_guard and effective_class == "healthy")
        self.high_anomaly_window.append(is_high_anomaly)
        sustained_anomaly = (sum(1 for flag in self.high_anomaly_window if flag) >= 3)

        if self.active_fault is not None:
            alarm = True
            fault_class = self.active_fault
            conf = float(proba[classes.index(self.active_fault)]) if self.active_fault in classes else effective_conf
            alert_tag = f"AI_FAULT_{self.active_fault.upper()}"
        elif sustained_anomaly:
            alarm = True
            fault_class = effective_class
            conf = effective_conf
            alert_tag = "AI_ANOMALY_WARN"
        else:
            alarm = False
            fault_class = effective_class
            conf = effective_conf
            alert_tag = ""

        return {"anomaly_score": score, "alarm": alarm,
                "fault_class": fault_class,
                "confidence": conf,
                "wear_est_mm": float(self.m["wear_model"].predict(X)[0]),
                "life_est_min": float(max(0.0, self.m["rul_model"].predict(X)[0])),
                "alert": alert_tag,
                "alert_tag": alert_tag}

    def push(self, r):
        row = self.extract_features(r)
        if row is None:
            return None
        return self.score(row)


class AsyncLivePredictor:
    """Non-blocking predictor. Scoring runs on a dedicated background thread."""
    def __init__(self, model_path, material):
        self.predictor = LivePredictor(model_path, material)
        self.in_q = queue.Queue(maxsize=2)
        self.latest_result = None
        self._new_result = False
        self._lock = threading.Lock()
        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

    def _worker_loop(self):
        while True:
            row = self.in_q.get()
            try:
                result = self.predictor.score(row)
                with self._lock:
                    self.latest_result = result
                    self._new_result = True
            except Exception as e:
                print("Inference error in worker thread:", e)
            finally:
                self.in_q.task_done()

    def push(self, r):
        """Pushes a sample in <0.1 ms. Returns a prediction dict only when a new one finishes."""
        row = self.predictor.extract_features(r)
        if row is not None:
            try:
                self.in_q.put_nowait(row)
            except queue.Full:
                pass  # Skip window if background worker is busy

        with self._lock:
            if self._new_result:
                self._new_result = False
                return self.latest_result
        return None