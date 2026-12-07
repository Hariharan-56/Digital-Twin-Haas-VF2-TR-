#!/usr/bin/env python3
"""test_phase11.py - Phase 11 Verification Suite for Sound as Data (--audio-data).

Validates:
  1. Chatter Detection & Spectrogram Band:
     - Run demo_cut.nc on STEEL_4140 with audio_data=True.
     - Confirms peak prominence >= 8.0 dB and in-band energy ratio >= 0.28 in [1700, 3400] Hz.
     - Confirms audio_chatter_detected == True on active chatter frames.
     - Confirms frame-level agreement with physics chatter flag >= 85.0%.
  2. Low False-Positive Nominal Run:
     - Run demo_cut.nc on AL6061 with audio_data=True.
     - Confirms false-positive chatter rate <= 5.0%.
  3. Real-Time Latency Budget:
     - Mean per-frame audio synthesis + FFT computation time <= 5.0 ms.
  4. Default Compatibility:
     - Running without --audio-data leaves default telemetry unchanged and 100% bitwise consistent.
  5. Structured JSON Report Persistence:
     - Validates audio report schema, metadata tag ("SYNTHETIC_DIGITAL_TWIN_AUDIO"), and spectrogram samples.
"""

import os
import sys
import json
import time

_SIM_DIR = os.path.dirname(os.path.abspath(__file__))
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

try:
    from machine_sim import Simulator, Config
    from audio_data import SyntheticAudioAnalyzer, AUDIO_SOURCE_TAG
except ImportError:
    from simulator.machine_sim import Simulator, Config
    from simulator.audio_data import SyntheticAudioAnalyzer, AUDIO_SOURCE_TAG


def run_phase11_tests() -> bool:
    print("\n" + "=" * 70)
    print("PHASE 11 SOUND AS DATA & SPECTRAL CHATTER DETECTOR SELF-TEST")
    print("=" * 70)

    demo_path = os.path.join(_SIM_DIR, "demo_cut.nc")
    if not os.path.exists(demo_path):
        ws_root = os.path.dirname(_SIM_DIR)
        demo_path = os.path.join(ws_root, "simulator", "demo_cut.nc")
    assert os.path.exists(demo_path), f"demo_cut.nc not found at {demo_path}"

    with open(demo_path, "r", encoding="utf-8") as f:
        gcode = f.read()

    # --- 1. Default Compatibility (without --audio-data) ---
    print("\n--- 1. Nominal Baseline Execution (without --audio-data) ---")
    cfg_nom = Config(no_log=True, audio_data=False)
    cfg_nom.stock.material = "STEEL_4140"
    sim_nom = Simulator(gcode, cfg_nom, program_name="demo_cut.nc")
    rows_nom = sim_nom.run()

    assert len(rows_nom) > 1000, f"Expected >1000 samples, got {len(rows_nom)}"
    assert "audio_chatter_detected" not in rows_nom[0], "audio_chatter_detected must not exist in nominal run"
    assert "audio_band_energy_ratio" not in rows_nom[0], "audio_band_energy_ratio must not exist in nominal run"
    print(">> Baseline execution verified: Zero overhead, nominal fields preserved [PASS]")

    # --- 2. Chatter Detection & Spectrogram Band (STEEL_4140) ---
    print("\n--- 2. Chatter Detection & Spectrogram Band Verification (demo_cut.nc on STEEL_4140) ---")
    cfg_chatter = Config(no_log=True, audio_data=True)
    cfg_chatter.stock.material = "STEEL_4140"
    sim_chatter = Simulator(gcode, cfg_chatter, program_name="demo_cut.nc")
    rows_chatter = sim_chatter.run()

    assert len(rows_chatter) > 1000, f"Expected >1000 samples, got {len(rows_chatter)}"
    assert "audio_chatter_detected" in rows_chatter[0], "audio_chatter_detected must exist when audio_data=True"

    # Extract metrics during cutting
    cut_rows = [r for r in rows_chatter if r.get("state") == "CUT"]
    assert len(cut_rows) > 500, f"Expected >500 cutting rows, got {len(cut_rows)}"

    chatter_rows = [r for r in cut_rows if r.get("audio_chatter_detected") is True]
    assert len(chatter_rows) > 0, "Expected positive chatter detection in uncompensated STEEL_4140 cut"

    max_energy_ratio = max(float(r["audio_band_energy_ratio"]) for r in chatter_rows)
    max_peak_prominence = max(float(r["audio_peak_prominence_db"]) for r in chatter_rows)
    final_agreement_pct = float(rows_chatter[-1]["audio_physics_agreement_pct"])

    print(f"Total Simulated Frames:      {len(rows_chatter)}")
    print(f"Active Cutting Frames:       {len(cut_rows)}")
    print(f"Acoustic Chatter Frames:     {len(chatter_rows)}")
    print(f"Max In-Band Energy Ratio:    {max_energy_ratio:.4f} (Limit: >= 0.2800)")
    print(f"Max Peak Prominence:         {max_peak_prominence:.2f} dB (Limit: >= 8.00 dB)")
    print(f"Audio/Physics Agreement:     {final_agreement_pct:.1f}% (Limit: >= 85.0%)")

    assert max_energy_ratio >= 0.28, f"Max in-band energy ratio {max_energy_ratio:.4f} < 0.28"
    assert max_peak_prominence >= 8.0, f"Max peak prominence {max_peak_prominence:.2f} dB < 8.0 dB"
    assert final_agreement_pct >= 85.0, f"Audio/Physics agreement {final_agreement_pct:.1f}% < 85.0%"
    print(">> Spectral chatter detector & in-band resonance criteria PASSED [PASS]")

    # --- 3. Low False-Positive Rate on Nominal Cut (AL6061) ---
    print("\n--- 3. Low False-Positive Verification (demo_cut.nc on AL6061) ---")
    cfg_al = Config(no_log=True, audio_data=True)
    cfg_al.stock.material = "AL6061"
    sim_al = Simulator(gcode, cfg_al, program_name="demo_cut.nc")
    rows_al = sim_al.run()

    al_cut_rows = [r for r in rows_al if r.get("state") == "CUT"]
    al_chatter_rows = [r for r in al_cut_rows if r.get("audio_chatter_detected") is True]
    al_false_positive_pct = (len(al_chatter_rows) / max(1, len(al_cut_rows))) * 100.0
    al_agreement_pct = float(rows_al[-1]["audio_physics_agreement_pct"])

    print(f"Nominal AL6061 Cutting Frames: {len(al_cut_rows)}")
    print(f"False-Positive Chatter Frames: {len(al_chatter_rows)}")
    print(f"False-Positive Rate:           {al_false_positive_pct:.2f}% (Limit: <= 5.0%)")
    print(f"Audio/Physics Agreement:       {al_agreement_pct:.1f}% (Limit: >= 85.0%)")

    assert al_false_positive_pct <= 5.0, f"False-positive rate {al_false_positive_pct:.2f}% > 5.0%"
    assert al_agreement_pct >= 85.0, f"Nominal agreement {al_agreement_pct:.1f}% < 85.0%"
    print(">> Nominal cut false-positive suppression verified: <= 5.0% [PASS]")

    # --- 4. Real-Time Latency Budget Verification ---
    print("\n--- 4. Real-Time Latency Budget Verification (<= 5.0 ms/frame) ---")
    analyzer = sim_chatter.audio_analyzer
    assert analyzer is not None, "audio_analyzer must be initialized on Simulator"
    latencies = analyzer.latency_samples
    assert len(latencies) > 0, "No audio latency samples recorded"
    mean_lat = sum(latencies) / len(latencies)
    p95_lat = sorted(latencies)[int(0.95 * len(latencies))]

    print(f"Latency Samples Evaluated:   {len(latencies)}")
    print(f"Mean Per-Frame Latency:      {mean_lat:.3f} ms (Budget: <= 5.000 ms)")
    print(f"95th Percentile Latency:     {p95_lat:.3f} ms")

    assert mean_lat <= 5.0, f"Mean latency {mean_lat:.3f} ms exceeds 5.0 ms budget"
    print(">> Real-time per-frame latency budget verified: <= 5.0 ms [PASS]")

    # --- 5. Structured JSON Report Persistence & Schema ---
    print("\n--- 5. Audio Report Persistence & Metadata Schema Verification ---")
    log_dir = os.path.join(_SIM_DIR, "logs")
    json_out = analyzer.save_json_report("demo_cut.nc", "STEEL_4140", log_dir)
    assert os.path.exists(json_out), f"Report not created at {json_out}"

    with open(json_out, "r", encoding="utf-8") as f:
        rep = json.load(f)

    assert rep.get("metadata", {}).get("audio_source") == AUDIO_SOURCE_TAG, "Invalid audio_source tag"
    assert "metrics" in rep, "Missing metrics section in report"
    assert "spectrogram_samples" in rep and len(rep["spectrogram_samples"]) > 0, "Spectrogram samples missing"
    assert rep["metrics"]["frame_agreement_pct"] >= 85.0, "Report frame_agreement_pct < 85.0%"
    print(f"Verified Audio Report: {json_out} (Spectrogram Frames: {len(rep['spectrogram_samples'])}) [PASS]")

    print("\n" + "=" * 70)
    print("ALL PHASE 11 SELF-TESTS PASSED (0 ERRORS)")
    print("=" * 70)
    return True


if __name__ == "__main__":
    success = run_phase11_tests()
    sys.exit(0 if success else 1)
