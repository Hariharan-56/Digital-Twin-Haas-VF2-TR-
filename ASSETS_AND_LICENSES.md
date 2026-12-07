# Third-Party Assets, Dependencies & Licenses

## 1. Repository License Status

- **Repository License**: None currently included (`"to be filled in by the owner"`). No `LICENSE` file is bundled in this repository.
- **Unreal Engine Content Exclusion**: All Unreal Engine `.uasset` and `.umap` files (`Content/`, `*.uasset`, `*.umap`) are excluded via `.gitignore` so third-party Marketplace/Fab and engine content are never redistributed in Git.

---

## 2. Original Project Levels & Assets (Owner-Created)

The following Unreal Engine levels, Blueprints, widgets, and Python simulator modules are original project work created for the Haas VF-2TR Digital Twin:

- **Persistent Level**: `/Game/L_CNC_Machine` (`UnrealProject/Content/L_CNC_Machine.umap`)
- **Look A Sublevel (Clean Smart-Factory Hall)**: `/Game/SmartFactoryEnv/Maps/L_SmartFactory_Env` (`UnrealProject/Content/SmartFactoryEnv/Maps/L_SmartFactory_Env.umap`) — **owner's original Unreal level** (architecture, lighting, epoxy floor `M_Hall_Floor`, and safety markings under `UnrealProject/Content/SmartFactoryEnv/Materials/`).
- **Machine Blueprints & HUD**:
  - `BP_VF2TR_Machine`
  - `BP_VF2TR_RotaryAssembly`
  - `BP_SmartFactoryController`
  - `WBP_CNC_Dashboard`
- **Python Simulator, Physics, ML & Web SCADA**: All Python modules, G-code programs (`simulator/*.nc`), configuration (`simulator/config.toml`), and launcher/test scripts (`start_demo.ps1`, `run_all_tests.ps1`) in this repository.

---

## 3. External Unreal Engine 5.8 Assets (Not Committed to Git)

The following external assets exist inside the companion Unreal Engine project (`UnrealProject/Content/...`) and are **not** committed to this repository:

| Asset / Pack Name | Source / Platform | Verified License | Local Relative Path | Notes / Attribution URL |
| :--- | :--- | :--- | :--- | :--- |
| **Industrial Warehouse** (Omar Worlds) | Fab | `"to be filled in by the owner"` | `UnrealProject/Content/IndustrialWarehouse/` | Used as Look B sublevel (`L_Env_IndustrialWarehouse`); URL `"to be filled in by the owner"` |
| **Barrel_01** | Poly Haven | `"to be filled in by the owner"` | `UnrealProject/Content/SmartFactoryEnv/Props/Barrel_01/` | Imported prop inside `L_SmartFactory_Env`; creator/URL `"to be filled in by the owner"` |
| **drawer_cabinet** | Poly Haven | `"to be filled in by the owner"` | `UnrealProject/Content/SmartFactoryEnv/Props/drawer_cabinet/` | Imported prop inside `L_SmartFactory_Env`; creator/URL `"to be filled in by the owner"` |
| **drill_press_01** | Poly Haven | `"to be filled in by the owner"` | `UnrealProject/Content/SmartFactoryEnv/Props/drill_press_01/` | Imported prop inside `L_SmartFactory_Env`; creator/URL `"to be filled in by the owner"` |
| **Shelf_01** | Poly Haven | `"to be filled in by the owner"` | `UnrealProject/Content/SmartFactoryEnv/Props/Shelf_01/` | Imported prop inside `L_SmartFactory_Env`; creator/URL `"to be filled in by the owner"` |
| **StarterContent** | Epic Games (Unreal Engine) | `"to be filled in by the owner"` | `UnrealProject/Content/StarterContent/` | Standard Unreal Engine starter pack; governed by Unreal Engine EULA |
| **CNC Sound Effects (`CNC_SFX`)** | `"to be filled in by the owner"` | `"to be filled in by the owner"` | `UnrealProject/Content/Audio/CNC_SFX/` | 7 `.wav` sound assets (`SFX_ATC_Swap`, `SFX_Alarm_Buzzer`, `SFX_Coolant_Loop`, `SFX_Cutting_Loop`, `SFX_Door_Slide`, `SFX_Servo_Loop`, `SA_CNC_Machine`) |

---

## 4. Python Third-Party Dependencies (`requirements.txt`)

All licenses below were verified directly from installed Python package metadata (`importlib.metadata` on Python 3.13.3):

| Package | Pinned Version | Verified License (from Package Metadata) | Simulator Usage |
| :--- | :--- | :--- | :--- |
| `joblib` | `1.3.2` | `BSD 3-Clause` | Model serialization & loading (`simulator/train_models.py`, `simulator/live_predict.py`) |
| `matplotlib` | `3.11.2` | `License agreement for matplotlib versions 1.3.0 and later` (PSF-style / matplotlib license) | Evaluation plots (`simulator/train_models.py`) |
| `numpy` | `2.5.4` | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Numerics, FFT audio processing, EKF, dataset & CAD inspection (`simulator/audio_data.py`, `simulator/make_dataset.py`, `simulator/train_models.py`, `simulator/live_predict.py`, `tools/cad_inspect.py`) |
| `pandas` | `3.1.1` | `BSD-3-Clause` | Tabular dataset handling & feature windows (`simulator/train_models.py`, `simulator/live_predict.py`) |
| `scikit-learn` | `1.6.1` | `BSD 3-Clause License` *(binary wheel also bundles Microsoft Visual C++ Runtime DLLs)* | Anomaly detection, fault classification & RUL regression (`simulator/train_models.py`) |

---

## 5. Bundled Web SCADA Assets & Reference CAD

| Asset | Relative Path | Size | Verified License / Source | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Three.js (`three.min.js`)** | `simulator/static/js/three.min.js` | `603,445` bytes | `Copyright 2010-2021 Three.js Authors`, `SPDX-License-Identifier: MIT` | Bundled for 100% offline 3D Fault View rendering |
| **Three.js `GLTFLoader.js`** | `simulator/static/js/GLTFLoader.js` | `96,550` bytes | Three.js example loader (no separate license header in file; `"to be filled in by the owner"` if separate attribution needed) | Loads `.glb` machine sub-assemblies in Web SCADA |
| **Three.js `OrbitControls.js`** | `simulator/static/js/OrbitControls.js` | `26,375` bytes | Three.js example controls (no separate license header in file; `"to be filled in by the owner"` if separate attribution needed) | Interactive 3D camera orbit in Web SCADA |
| **Exported Machine Meshes (`*.glb`)** | `simulator/static/models/*.glb` (24 files) | `< 0.30 MB` each | Derived from the Haas VF-2TR CAD/Unreal scene; redistribution terms `"to be filled in by the owner"` | Required for Phase 13 3D exploded fault diagnostics |
| **Haas VF-2TR CAD Model (`VF-2TR_STEP__1_2023.STEP`)** | `Reference/CAD/VF-2TR_STEP__1_2023.STEP` | `91,648,752` bytes (`87.40 MB`) | Excluded via `.gitignore`; source/license `"to be filled in by the owner"` | Optional geometry reference for `tools/cad_inspect.py` |
