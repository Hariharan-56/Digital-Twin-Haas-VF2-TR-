# Haas VF-2TR 5-Axis CNC Digital Twin Specification

## 1. Project Overview & Environment
- **Project Name:** CNC_DigitalTwin
- **Engine:** Unreal Engine 5
- **Communication Protocol:** Web Remote Control REST API over `http://127.0.0.1:8080`
- **Execution Target:** `/Engine/PythonEngine/PythonScriptLibrary.Default__PythonScriptLibrary` via `ExecutePythonCommand`
- **Active Level:** `L_CNC_Machine`

## 2. Machine Kinematics & Coordinate System
The machine modeled is a Haas VF-2TR 5-axis vertical machining center featuring a trunnion-mounted rotary table:
- **X, Y, Z Axes:** Linear motion (Cartesian workspace).
- **A-Axis (Trunnion Cradle Tilt):**
  - Controlled by component: `Pivot_A_Rotary`
  - Motion type: Rotational tilt around the X-axis (maps to Unreal **Pitch**)
  - Limits: -120.0° to +30.0°
- **C-Axis (Platter Table Rotation):**
  - Controlled by component: `Pivot_C_Rotary`
  - Motion type: 360° continuous rotation around local Z-axis (maps to Unreal **Yaw**)

## 3. Asset Hierarchy & Blueprint Structure
- **Master Blueprint Asset:** `/Game/CNC_Components/BP_VF2TR_RotaryAssembly`
- **Component Tree:**
  DefaultSceneRoot
  └── SM_RotaryBody (Base casing mounted to the machine floor)
      └── Pivot_A_Rotary (SceneComponent: Tilt Axis Origin)
          └── SM_Trunnion (StaticMeshComponent: Cradle body)
              └── Pivot_C_Rotary (SceneComponent: Table Axis Origin)
                  └── SM_160mmPlatter (StaticMeshComponent: 160mm slotted platter)

## 4. Validated Mesh & Pivot Offsets
- `Pivot_A_Rotary` Relative Location:
  X = -67.6115, Y = -96.8926, Z = 122.8448
- `SM_Trunnion` Relative Location (Exact Inverse):
  X = 67.6115, Y = 96.8926, Z = -122.8448
- `Pivot_C_Rotary` Relative Location:
  X = -67.6115, Y = -100.5732, Z = 122.8448
- `SM_160mmPlatter` Relative Location (Exact Inverse):
  X = 67.6115, Y = 100.5732, Z = -122.8448

## 5. Execution Rules for Autonomous Python Scripts
1. **Target Live World Actors:** Never operate on assets in `/Game/` directly during runtime checks; query the active editor level (`L_CNC_Machine`) for the spawned `BP_VF2TR_RotaryAssembly` instance.
2. **Filter Garbage Collection Artifacts:** Always ignore components whose names begin with `TRASH_`.
3. **Preserve Hierarchy Mobility:** Ensure `Pivot_A_Rotary`, `Pivot_C_Rotary`, `SM_Trunnion`, and `SM_160mmPlatter` retain `Movable` mobility.
4. **Immediate Viewport Redraw:** Conclude world transform operations with `unreal.EditorLevelLibrary.editor_invalidate_viewports()`.