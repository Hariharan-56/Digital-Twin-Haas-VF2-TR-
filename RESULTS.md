# Benchmark & Verification Results

> **Scope & Verification Note:**
> All metrics recorded in this document are **Verified in simulation** on the Haas VF-2TR 5-axis CNC Digital Twin. No physical Haas VF-2TR machine telemetry was used.
> The external Phases 1–8 PDF guide was not present in the repository; therefore, every quantitative result below comes directly from live simulator/test suite re-runs and the repository's existing model evaluation reports (`simulator/models/report.txt`, `simulator/models/meta.json`), cross-checked against [ASSUMPTIONS.md](ASSUMPTIONS.md), [CNC_PROJECT_SPEC.md](CNC_PROJECT_SPEC.md), and [PROGRESS.md](PROGRESS.md).

---

## 1. Automated Verification Suite Summary (Phases 7–13)

Executed via `python -m simulator.run_all_tests` (`SUMMARY: 8 / 8 PASSED | Total Elapsed: 5.570s`, exit code `0`):

| Suite | Exact Run Command | Key Verified Metrics | Status | Note |
| :--- | :--- | :--- | :--- | :--- |
| Phase 7 (Chatter, Thermal, Ra) | `python -m simulator.machine_sim --test-phase7` | SSV vib `6.91 -> 1.75 mm/s`; Ra `2.340 -> 0.657 um`; thermal residual `1.32 um` (`< 5.0 um`) | `PASS` | Verified in simulation |
| Phase 8 (Multi-Tool & ATC) | `python -m simulator.machine_sim --test-phase8` | 5575 samples; 69 ATC frames (`1.8 s` swap); `T01` roughing `0.754 um`, `T02` finishing `0.569 um` (`<= 0.8 um`) | `PASS` | Verified in simulation |
| Phase 9 (Process Optimizer) | `python -m simulator.machine_sim --test-phase9` | 2 non-dominated Pareto candidates; Cost `$15.40 -> $4.64` (`-69.9%`); Time `4.295 -> 3.689 min` (`-14.1%`) | `PASS` | Verified in simulation |
| Phase 10 (EKF Twin Sync) | `python -m simulator.machine_sim --test-phase10` | 1584 cut samples (`52.80 s`); Wear RMSE `0.0050 mm`; `Kc` delta `1.19%`; convergence `0.83 s` | `PASS` | Verified in simulation |
| Phase 11 (Audio & FFT Chatter) | `python -m simulator.machine_sim --test-phase11` | `STEEL_4140` agreement `99.9%`; `AL6061` false-positive rate `0.00%`; mean latency `0.718 ms/frame` (`p95 = 0.939 ms`) | `PASS` | Verified in simulation |
| Phase 12 (5-Axis RTCP) | `python -m simulator.machine_sim --test-phase12` | 1000-pose roundtrip max error `5.86e-14 mm`; `demo_5axis.nc` max/RMS tip error `0.0000000 mm`; `A=0` singularity stable | `PASS` | Verified in simulation |
| Phase 13 (3D Fault View) | `python -m simulator.machine_sim --test-phase13` | All 5 fault presets (`bearing`, `worn_tool`, `coolant`, `collision`, `overtravel`); warning vs. critical explode rule; transition-only emission | `PASS` | Verified in simulation |
| Streamer Phase 7 | `python -m simulator.stream_to_unreal --test-phase7` | Matches `machine_sim --test-phase7` end-to-end (`PASS`, 0 errors) | `PASS` | Verified in simulation |

---

## 2. Detailed Physics, Kinematics, Control, Audio & ML Benchmarks

### A. Physics, Adaptive Control & Kinematics (Live CLI Verification)

| Domain / Feature | Exact Run Command | Verified Metrics | Note |
| :--- | :--- | :--- | :--- |
| Adaptive Feed Load Limiting | `python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140 --adaptive --target-load 8.0 --ssv --thermal-comp --dry-run --no-log` | Target Load `8.0%`; Open-Loop Peak `12.91%` -> Adaptive Peak `8.00%` (`-38.0%`); FRO range `37.7% .. 130.0%`; Machine time `66.91 s -> 140.33 s` (`+73.42 s`) | Verified in simulation |
| SSV Chatter Suppression (`STEEL_4140`, 6000 RPM) | `python -m simulator.machine_sim --test-phase7` | Without SSV: peak vib `6.91 mm/s` (`WARN_CHATTER_DETECTED`), `Ra = 2.340 um`; With SSV (`+-10%` RPM `[5405..6600]`): peak vib `1.75 mm/s`, `Ra = 0.657 um` | Verified in simulation |
| SSV Chatter Suppression (`demo_cut.nc`, 5000 RPM) | `python -m simulator.machine_sim --test-phase7` | Without SSV: `6.63 mm/s`; With SSV: `1.75 mm/s`, DONE `Ra` hold `0.675 um` | Verified in simulation |
| Spindle Thermal Growth Compensation (`55.0 C`) | `python -m simulator.machine_sim --test-phase7` | Raw uncompensated drift `87.8 um` (`0.08775 mm`); Compensated residual Z error `1.32 um` (`< 5.0 um` limit) | Verified in simulation |
| Multi-Tool Roughing & Finishing (`demo_multitool.nc`) | `python -m simulator.machine_sim --test-phase8` | `T01` (`r_eps=0.8 mm`) avg `Ra = 0.754 um` (1430 samples, wear `0.0172 mm`); `T02` (`r_eps=4.0 mm`) avg `Ra = 0.569 um` (3877 samples, wear `0.0033 mm`) | Verified in simulation |
| Pareto Process Optimization (`demo_cut.nc`) | `python -m simulator.machine_sim --test-phase9` | Baseline (`5000 RPM`, `600 mm/min`, chatter=YES, infeasible): `$15.40`, `4.295 min`, tool life `3.6 min`, load `10.9%`, `Ra = 2.209 um` -> Optimal (`1250 RPM`, `750 mm/min`, chatter=NO, feasible): `$4.64`, `3.689 min`, tool life `926.7 min`, load `7.5%`, `Ra = 1.590 um` | Verified in simulation |
| EKF Online Twin Sync (`--twin-sync`) | `python -m simulator.machine_sim --test-phase10` | Final true flank wear `0.0339 mm`, EKF estimate `0.0280 mm`, steady-state error `0.0057 mm` (`<= 0.015 mm`), overall RMSE `0.0050 mm` (`<= 0.020 mm`); `Kc` true `+8.00%` vs. est `+9.19%` (delta `1.19% <= 2.50%`); convergence `0.83 s` | Verified in simulation |
| Acoustic Chatter & FFT Latency (`--audio-data`) | `python -m simulator.machine_sim --test-phase11` | `STEEL_4140`: 1586/1965 chatter frames, max in-band ratio `0.4143`, peak prominence `42.98 dB`, `99.9%` agreement; `AL6061`: `0/1965` false positives (`0.00%`), `100.0%` agreement; latency mean `0.718 ms`, p95 `0.939 ms` (`<= 5.0 ms` budget) | Verified in simulation |
| 5-Axis RTCP Kinematics (`--tcp`) | `python -m simulator.machine_sim --test-phase12` | 1000 random pose roundtrip max error `5.86e-14 mm`; `demo_5axis.nc` (1132 frames) max/RMS/mean tip error `0.0000000 mm`; 17-step `A = 0.0 deg` singularity max tip error `0.0000000 mm`; 100% overtravel alarm detection (`+X/-X/+Y/-Y/+Z/-Z/A`) | Verified in simulation |

### B. Offline-Trained ML Anomaly, Fault Classification & RUL Models

Source: `simulator/models/report.txt` and `simulator/models/meta.json` (regenerable via `python -m simulator.make_dataset` followed by `python -m simulator.train_models`; dataset split: `15,289` train windows from `225` runs, `5,057` unseen test windows from `75` runs, `13` features across `4` classes: `healthy`, `worn_tool`, `bearing_fault`, `coolant_fault`):

| Model / Task | Source File | Verified Test-Set Metrics | Note |
| :--- | :--- | :--- | :--- |
| Anomaly Detection (Raw IsolationForest) | `simulator/models/report.txt` | AUROC `0.715`; false alarms on healthy `10.0%`; detection rates: `worn_tool` `47.2%`, `bearing_fault` `42.6%`, `coolant_fault` `20.7%` | Verified in simulation |
| Anomaly Detection (Context-Aware Residual) | `simulator/models/report.txt` | AUROC `0.806`; false alarms on healthy `20.6%`; detection rates: `worn_tool` `77.8%`, `bearing_fault` `69.1%`, `coolant_fault` `52.0%` | Verified in simulation |
| 4-Class Fault Classifier | `simulator/models/report.txt` | Unseen-run accuracy `81.2%` (macro F1 `0.808`, weighted F1 `0.813` across `5,057` windows); per-class F1: `healthy` `0.796`, `worn_tool` `0.790`, `bearing_fault` `0.796`, `coolant_fault` `0.852` | Verified in simulation |
| Tool Flank Wear Regressor | `simulator/models/report.txt` | MAE `0.0350 mm`, $R^2$ `0.602` (test wear range `0.00..0.35 mm`) | Verified in simulation |
| Remaining Useful Life (RUL) Regressor | `simulator/models/report.txt` | MAE `4.33 min`, $R^2$ `0.781` (test RUL range `0.0..77.1 min`) | Verified in simulation |

---

## 3. Metric Discrepancies & Cross-Document Conflicts (Flagged for Review)

Where multiple values or thresholds appear across repository documents and live test outputs, **all observed values** are preserved below without choosing one over another:

1. **Thermal Axial Compensation Pass Threshold (`[CONFLICT FLAGGED]`)**:
   - `python -m simulator.machine_sim --test-phase7` (and `--test-phase7` on `stream_to_unreal`): reports `Residual Z Error = 1.32 um (Limit: < 5.0 um / 0.005 mm)`.
   - `PROGRESS.md` (line 625): states `residual uncompensated Z error to 1.32 um (0.00132 mm <= 0.002 mm)`.
   - *Observed value is `1.32 um` in both, while the documented pass limit differs (`< 5.0 um` vs. `<= 2.0 um`).*

2. **Surface Roughness ($R_a$) Pass Threshold (`[CONFLICT FLAGGED]`)**:
   - `ASSUMPTIONS.md` (lines 83 & 96) and `python -m simulator.machine_sim --test-phase9`: enforce general ISO N7 QA limit `Ra <= 1.6 um` (Pareto optimal `Ra = 1.590 um`).
   - `python -m simulator.machine_sim --test-phase8` and `PROGRESS.md` (lines 689, 745, 1127): enforce finishing pass QA limit `Ra <= 0.8 um` (`T02` ball-nose finishing `Avg = 0.569 um <= 0.8 um -> QA: PASS`).
   - `python -m simulator.machine_sim --test-phase7`: reports SSV `Ra = 0.657 um (QA: PASS)` and `demo_cut.nc` DONE `Ra Hold = 0.675 um`.

3. **Phase 10 Final True Flank Wear (`[CONFLICT FLAGGED]`)**:
   - `python -m simulator.machine_sim --test-phase10` (live run): reports `Final True Flank Wear: 0.0339 mm`.
   - `PROGRESS.md` (line 1217): reports `Final True Wear = 0.0340 mm`.

4. **A-Axis Positive Travel Limit, Pivot Axis Mapping & Remote Control Port (`[CONFLICT FLAGGED]`)**:
   - `CNC_PROJECT_SPEC.md` (early Phase 1 doc): lists `Limits: -120.0° to +30.0°`, `Pitch` for A / `Yaw` for C, and port `8080`.
   - `AGENTS.md` and `PROGRESS.md` (lines 233, 1339): list simulator travel limits `A: [-120.0, +35.0] deg` (TR160 hardware spec `-120..+120 deg`), `A tilt = Roll on Pivot_A_Rotary`, `C spin = Pitch on Pivot_C_Rotary` (verified after `Machine_Orient` Roll `+90`), and Remote Control port `30010`.
