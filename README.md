# Haas VF-2TR 5-Axis CNC Digital Twin

A software-only digital twin of a **Haas VF-2TR 5-axis vertical machining center** (with TR160 dual-axis rotary trunnion) combining real-time G-code execution, mechanistic cutting physics, predictive maintenance & Remaining Useful Life (RUL) estimation, a zero-dependency **5-tab Web SCADA console** (with Three.js 3D exploded fault diagnostics), Digital Thread logging, and a **30 Hz Remote Control bridge** to **Unreal Engine 5.8**.

---

## 1. Project Overview

This repository provides the Python simulation, physics, AI/estimation, and Web SCADA control plane for the Haas VF-2TR Digital Twin:

- **5-Axis Kinematics & RTCP (`simulator/kinematics_5axis.py`, `simulator/machine_sim.py`)**: Real Haas VF-2TR travel limits (`X: [-38.1, +38.1] cm`, `Y: [-25.4, +25.4] cm`, `Z: [-50.8, 0.0] cm`, `A: [-120.0, +35.0] deg`, `C: continuous`), G02/G03 circular arc interpolation, 5-axis Tool-Center-Point (`--tcp`) kinematics, and collision/overtravel interlocks.
- **Mechanistic Cutting & Precision Physics (`simulator/signals.py`, `simulator/precision_physics.py`, `simulator/multi_tool.py`)**: Kienzle cutting force model ($F_c = k_{c1.1} \cdot b \cdot h^{1 - m_c}$) across `AL6061`, `STEEL_4140`, and `TI6AL4V`; regenerative chatter detection and Spindle Speed Variation (`--ssv`); spindle axial thermal growth compensation (`--thermal-comp`); ISO N7 surface roughness ($R_a$) metrology; and multi-tool (`T01`/`T02`, `M06`) ATC wear isolation.
- **Closed-Loop Control, State Estimation & ML (`simulator/adaptive_feed.py`, `simulator/twin_estimator.py`, `simulator/live_predict.py`)**: Adaptive feed-rate override (`--adaptive`), Extended Kalman Filter online flank-wear & $K_c$ estimation (`--twin-sync`), and asynchronous `scikit-learn` / `joblib` anomaly detection + RUL prediction (`--predict`).
- **Acoustic Synthesis & Spectral Chatter (`simulator/audio_data.py`)**: Real-time synthetic audio waveform generation, FFT spectrogram streaming, and spectral chatter detection (`--audio-data`).
- **Zero-Dependency 5-Tab Web SCADA Dashboard (`simulator/web_dashboard.py`)**: Served on `http://127.0.0.1:8050/` using Python's built-in `ThreadingHTTPServer`, featuring live telemetry charts, Digital Thread log replay, process optimization (`--optimize-process`), EKF twin synchronization, audio spectrogram view, and Three.js 3D exploded fault diagnostics (`--fault-view`).
- **Digital Thread Persistence (`simulator/digital_thread.py`)**: Structured `.csv` telemetry traces and `_summary.json` / optimization / audio reports saved under `simulator/logs/`.
- **30 Hz Unreal Engine 5.8 Bridge (`simulator/stream_to_unreal.py`)**: Persistent HTTP Keep-Alive `/remote/batch` streaming on port `30010` to `BP_VF2TR_Machine` in Unreal Engine 5.8.

---

## 2. System Architecture Diagram

### Mermaid Architecture Flow

```mermaid
flowchart LR
    NC["G-Code Programs<br/>(simulator/*.nc)"] --> SIM["Physics, RTCP, Thermal,<br/>Multi-Tool & Wear Engine<br/>(machine_sim.py / signals.py)"]
    SIM --> EKF["EKF State Estimation<br/>(--twin-sync / twin_estimator.py)"]
    SIM --> ML["Offline-Trained ML<br/>RUL & Anomaly Predictors<br/>(--predict / live_predict.py)"]
    SIM --> AUD["Audio & FFT Chatter<br/>(--audio-data / audio_data.py)"]
    SIM --> LOG["Digital Thread Logs<br/>(simulator/logs/*.csv, *.json)"]
    SIM -->|"30 Hz HTTP Keep-Alive<br/>/remote/batch :30010"| UE["Unreal Engine 5.8<br/>(BP_VF2TR_Machine + HUD)"]
    EKF -->|"30 Hz Telemetry Push<br/>/api/push :8050"| SCADA["5-Tab Web SCADA Console<br/>(web_dashboard.py :8050)"]
    ML --> SCADA
    AUD --> SCADA
    LOG <-->|"Replay & Log Explorer"| SCADA
```

### ASCII Fallback Diagram

```text
  +---------------------------+
  | G-Code Programs           |
  | (simulator/*.nc)          |
  +-------------+-------------+
                |
                v
  +-------------------------------------------------------+
  | Physics, RTCP, Thermal, Multi-Tool & Wear Engine      |
  | (machine_sim.py, signals.py, precision_physics.py)    |
  +------+--------------------+--------------------+------+
         |                    |                    |
         v                    v                    v
  +-------------+      +-------------+      +-------------+
  | EKF State   |      | ML RUL &    |      | Audio & FFT |
  | Estimation  |      | Anomaly     |      | Chatter     |
  | --twin-sync |      | --predict   |      | --audio-data|
  +------+------+      +------+------+      +------+------+
         |                    |                    |
         +--------------------+--------------------+
                              |
         +--------------------+--------------------+
         |                    |                    |
         v                    v                    v
  +---------------+    +---------------+    +------------------+
  | Unreal Engine |    | Web SCADA     |    | Digital Thread   |
  | 5.8 (:30010)  |    | Console       |    | Logs             |
  | /remote/batch |    | (:8050)       |    | simulator/logs/  |
  +---------------+    +---------------+    +------------------+
```

---

## 3. System & Software Requirements

- **Operating System**: Windows (PowerShell 5.1+ or PowerShell 7+)
- **Python**: `Python >= 3.13` (verified on `Python 3.13.3`)
- **Pinned Python Dependencies** (`requirements.txt`):
  - `joblib==1.3.2`
  - `matplotlib==3.11.2`
  - `numpy==2.5.4`
  - `pandas==3.1.1`
  - `scikit-learn==1.6.1`
  - *(Note: `simulator/web_dashboard.py` and the core HTTP streaming loop rely on the Python standard library; ML, signal, dataset, and training utilities use the pinned packages above.)*
- **Unreal Engine 5.8** *(optional for offline/SCADA-only runs)*: Required for live 3D machine kinematics, HUD telemetry, and Look A / Look B environment rendering. Offline (`-Offline` / `--dry-run`) and Web SCADA modes run standalone without Unreal Engine.

---

## 4. Quick Start in 5 Steps (~10 Minutes)

1. **Clone or copy the repository** and open PowerShell in the project root directory.
2. **Create and activate a virtual environment**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
3. **Install pinned dependencies**:
   ```powershell
   pip install -r requirements.txt
   ```
4. **Run the full automated verification suite**:
   ```powershell
   .\run_all_tests.ps1
   ```
   *(Or `python -m simulator.run_all_tests` — all 8 suites should report `PASS` with exit code `0`.)*
5. **Launch a demo**:
   - With Unreal Engine 5.8 open and Remote Control started (see Section 6):
     ```powershell
     .\start_demo.ps1 -Preset healthy
     ```
   - Without Unreal Engine running (offline simulation + Web SCADA):
     ```powershell
     .\start_demo.ps1 -Preset healthy -Offline
     ```
   - Open **`http://127.0.0.1:8050/`** in your browser to view the 5-tab Web SCADA dashboard.

---

## 5. Demo Presets & Direct CLI Commands

### One-Command Launcher Presets

Run via `.\start_demo.ps1 -Preset <name>` or `python -m simulator.launch_demo --preset <name>` (add `-Offline` / `--offline` when Unreal Engine is not running, or `--dry-run` / `-DryRun` to inspect commands without starting servers):

| Preset | Description | Underlying Stream Command |
| :--- | :--- | :--- |
| `healthy` *(default)* | Healthy cut baseline (`STEEL_4140`) | `python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140` |
| `adaptive` | Chatter & steel with adaptive feed, SSV, and thermal compensation | `python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140 --adaptive --target-load 8.0 --ssv --thermal-comp` |
| `worn-atc` | Worn tool progression with automatic tool change (ATC) | `python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140 --initial-wear 0.298 --auto-atc` |
| `multitool` | Multi-tool roughing and finishing sequence | `python simulator/stream_to_unreal.py simulator/demo_multitool.nc --signals --predict --material STEEL_4140` |
| `fault` | Fault injection & 3D exploded fault view demo (`bearing`) | `python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140 --fault-view --force-fault bearing` |

List all presets at any time:
```powershell
python -m simulator.launch_demo --list-presets
```

### Direct CLI Commands

Start the Web SCADA server independently:
```powershell
python simulator/web_dashboard.py
```

Stream a custom G-code program directly to Unreal Engine (30 Hz):
```powershell
python simulator/stream_to_unreal.py simulator/demo_cut.nc --signals --predict --material STEEL_4140
```

Run 5-axis RTCP kinematics (`demo_5axis.nc`) with EKF Twin Sync and Audio Data:
```powershell
python simulator/stream_to_unreal.py simulator/demo_5axis.nc --signals --predict --tcp --twin-sync --audio-data
```

---

## 6. Unreal Engine 5.8 Setup Checklist & Actor Path Resolution

### Required Unreal Configuration
- **Plugin**: Enable **Remote Control API** (Web Remote Control server).
- **Persistent Level**: `/Game/L_CNC_Machine`
  - **Look A Sublevel**: `/Game/SmartFactoryEnv/Maps/L_SmartFactory_Env` (Clean Smart-Factory Hall)
  - **Look B Sublevel**: `/Game/IndustrialWarehouse/Levels/L_Env_IndustrialWarehouse` (Industrial Warehouse)
- **Allowed Remote Functions on `BP_VF2TR_Machine`** (*Project Settings > Remote Control > Custom Allowed Remote Function Calls*):
  - `Set_Direct_Mode`
  - `Set_Axis_Targets`
  - `Set_Signals`
  - `Set_Predictions`
  - `Update_Audio_Telemetry`
  - `Set_Fault_View`
  - `Clear_Fault_View`

### Pre-Play Startup Sequence
1. Open **`/Game/L_CNC_Machine`** in Unreal Engine 5.8.
2. Open the Unreal console (`~` or bottom `Cmd` bar) and run:
   ```text
   WebControl.StartServer
   ```
3. Press **`Alt + P`** to enter Play mode (PIE).

### Runtime Keyboard Controls (Unreal Play Mode)
- **`1`**: Switch to `Cam_Overview` (wide front view)
- **`2`**: Switch to `Cam_Spindle` (spindle head & cutting zone)
- **`3`**: Switch to `Cam_Trunnion` (rotary trunnion platter)
- **`F9`**: Toggle Quality / Fast rendering mode
- **`F10`**: Switch between Look A (Smart Factory) and Look B (Industrial Warehouse)
- **`C` / `V` / `T` / `N` / `E`**: Toggle front cabin doors, side doors, ATC double-arm swap, coolant nozzle aim, and rear electrical cabinet door

### How to Find & Override the `BP_VF2TR_Machine_C_*` Actor Path
In Unreal Engine, duplicating or re-saving a actor in a level can increment its instance suffix (for example, `BP_VF2TR_Machine_C_2` vs. `BP_VF2TR_Machine_C_0` or `BP_VF2TR_Machine_C_3`).

1. **Find the exact actor path**:
   - In the Unreal **World Outliner**, select `BP_VF2TR_Machine`, hover over it or copy its reference, **or**
   - Query `http://127.0.0.1:30010/remote/info` while `WebControl.StartServer` is active.
2. **Override precedence (`CLI > Env Var > simulator/config.toml > Built-in Default`)**:
   - **CLI flag**: `python simulator/stream_to_unreal.py simulator/demo_cut.nc --actor-path /Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_0`
   - **Environment variable**: `$env:CNC_UNREAL_ACTOR_PATH = "/Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_0"`
   - **Config file (`simulator/config.toml`)**: Edit `actor_path` under `[unreal]`.
3. **Automatic fallback**: Even if the configured suffix does not match, `resolve_actor_path()` logs a clear `[WARNING]` and automatically probes PIE and Editor worlds across `fallback_indices = [2, 0, 1, 3, 4, 5]`.

---

## 7. Running the Automated Test Suite

Run all 8 verified simulator test suites with one command:
```powershell
.\run_all_tests.ps1
```
or:
```powershell
python -m simulator.run_all_tests
```

Individual phase test commands:
- `python -m simulator.machine_sim --test-phase7` — SSV chatter suppression, thermal growth compensation, Ra metrology QA
- `python -m simulator.machine_sim --test-phase8` — Multi-tool registry, M06 swap, corner radius Ra scaling
- `python -m simulator.machine_sim --test-phase9` — 3-objective Pareto process optimization engine
- `python -m simulator.machine_sim --test-phase10` — Online EKF Twin Sync wear & $K_c$ estimation
- `python -m simulator.machine_sim --test-phase11` — Synthetic audio & FFT spectral chatter detector
- `python -m simulator.machine_sim --test-phase12` — 5-axis RTCP kinematics, singularity & overtravel checks
- `python -m simulator.machine_sim --test-phase13` — 3D exploded fault view presets & transition-only emission
- `python -m simulator.stream_to_unreal --test-phase7` — Streamer Phase 7 verification

---

## 8. Repository Folder & Module Map

```text
.
├── AGENTS.md                        # Project engineering rules & Unreal conventions
├── ASSUMPTIONS.md                   # Physics, Taylor tool-life, cost & constraint assumptions
├── CNC_PROJECT_SPEC.md              # Rotary assembly & Unreal coordinate specification
├── PROGRESS.md                      # Chronological build & verification log
├── README.md                        # Project guide (this file)
├── requirements.txt                 # Pinned Python dependencies (Python >= 3.13)
├── run_all_tests.ps1                # PowerShell wrapper for unified test suite
├── start_demo.ps1                   # PowerShell one-command demo launcher
├── Reference/
│   └── CAD/                         # Haas VF-2TR STEP reference model
├── tools/
│   └── cad_inspect.py               # STEP geometry & axis inspector (uses numpy)
└── simulator/
    ├── config.toml                  # Centralized Unreal, dashboard, and path defaults
    ├── config.py                    # Precedence loader (CLI > Env > TOML > Default)
    ├── launch_demo.py               # Preset demo orchestrator (dashboard + streamer)
    ├── run_all_tests.py             # Auto-discovering test suite runner
    ├── stream_to_unreal.py          # 30 Hz Remote Control streamer & actor discovery
    ├── web_dashboard.py             # Zero-dependency 5-tab Web SCADA server (:8050)
    ├── machine_sim.py               # Core G-code interpreter, motion & phase self-tests
    ├── signals.py                   # Kienzle cutting force, torque, load & fault signals
    ├── precision_physics.py         # Chatter lobes, SSV, thermal drift & Ra metrology
    ├── multi_tool.py                # Multi-tool registry & flank wear isolation
    ├── kinematics_5axis.py          # Analytical 5-axis RTCP forward/inverse kinematics
    ├── adaptive_feed.py             # Closed-loop adaptive feed-rate override controller
    ├── predictive_maintenance.py    # Tool wear thresholds & ATC recovery manager
    ├── process_optimizer.py         # Pareto machining parameter optimizer
    ├── twin_estimator.py            # Recursive Extended Kalman Filter (EKF) estimator
    ├── hidden_physical_machine.py   # Stochastic plant model for Twin Sync testing
    ├── audio_data.py                # Acoustic synthesis & FFT spectral chatter detector
    ├── fault_map.py                 # Fault severity & part-group mapping
    ├── fault_view.py                # Transition-only 3D exploded fault view controller
    ├── fault_offsets.json           # Exploded component offsets & material overrides
    ├── digital_thread.py            # CSV trace & JSON summary persistence
    ├── batch_scheduler.py           # Multi-part batch & proactive ATC scheduler
    ├── gcode_optimizer.py           # Physics-optimized G-code emitter
    ├── make_dataset.py              # Synthetic healthy/faulty dataset generator
    ├── train_models.py              # Offline scikit-learn RUL & anomaly trainer
    ├── live_predict.py              # Async background ML predictor (--predict)
    ├── demo_*.nc                    # Sample G-code programs (cut, 5axis, multitool, atc)
    ├── static/                      # Local static assets for Web SCADA (Three.js)
    ├── models/                      # Trained models.joblib, meta.json, report.txt
    └── logs/                        # Digital Thread CSV traces & JSON reports
```

---

## 9. Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **`Cannot connect to Unreal Remote Control on http://127.0.0.1:30010`** | Unreal Engine is not running, `/Game/L_CNC_Machine` is not open, or `WebControl.StartServer` was not executed. | Open `/Game/L_CNC_Machine` in Unreal 5.8, run `WebControl.StartServer` in the `Cmd` console, and press `Alt + P`. Or run with `-Offline` / `--dry-run`. |
| **`Actor path '...BP_VF2TR_Machine_C_2' was not found (HTTP 404)`** | Map edits incremented the actor instance suffix (e.g., `_C_0` or `_C_3`). | Automatic fallback probing will search `[2, 0, 1, 3, 4, 5]`. To pin the exact path, set `--actor-path`, `CNC_UNREAL_ACTOR_PATH`, or `actor_path` in `simulator/config.toml`. |
| **`Address already in use` on port `8050`** | Another `web_dashboard.py` instance or local service is bound to port `8050`. | Stop the existing process or override the port via `$env:CNC_DASHBOARD_PORT = "8055"` (or edit `[dashboard] port` in `simulator/config.toml`). |
| **Missing `models.joblib` warning when using `--predict`** | Trained model bundle is absent or `CNC_MODELS_DIR` points elsewhere. | Verify `simulator/models/models.joblib` exists, or regenerate it with `python -m simulator.make_dataset` followed by `python -m simulator.train_models`. |
| **PowerShell blocks `.\start_demo.ps1` or `.\run_all_tests.ps1`** | Windows PowerShell execution policy restricts local `.ps1` scripts. | Run `Set-ExecutionPolicy -Scope Process Bypass` in your PowerShell session, or invoke `powershell -ExecutionPolicy Bypass -File .\start_demo.ps1`. |

---

## 10. Honest Limitations & Engineering Notes

- **Synthetic Simulation Only (No Physical Machine Validation)**: All sensor streams, Kienzle cutting forces, vibration spectra, audio signals, thermal drift curves, and fault progressions are physics/stochastic simulations driven by assumed material and cutting parameters (documented in `ASSUMPTIONS.md`). They have **not** been calibrated or validated against empirical telemetry from a physical Haas VF-2TR CNC machine.
- **Milling Tool-Life Standard**: Tool-life modeling references **ISO 8688** (tool-life testing in **milling**), rather than ISO 3685 (which applies to single-point turning).
- **EKF vs. Machine Learning Scope**: The online Twin Sync estimator (`--twin-sync`, `simulator/twin_estimator.py`) performs **recursive model-based Extended Kalman Filter (EKF) state and parameter estimation** (flank wear $VB$ and $K_c$ offset), not machine learning. Supervised ML (`scikit-learn` / `joblib`) is confined to the offline-trained RUL and anomaly predictors loaded by `--predict` (`simulator/train_models.py`, `simulator/live_predict.py`).
