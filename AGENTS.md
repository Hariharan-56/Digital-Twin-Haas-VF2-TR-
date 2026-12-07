# Haas VF-2TR Digital Twin (Unreal Engine)

READ THIS FILE AND PROGRESS.md AT THE START OF EVERY SESSION.
After finishing a task, append what you did and the final values to PROGRESS.md.

## Goal
Software-only digital twin of a Haas VF-2TR 5-axis CNC mill. No hardware.
Planned features: simulation, live monitoring (from simulated data),
predictive maintenance, other AI features. Modeling in Blender,
functionality in Unreal Engine (Blueprints + editor Python).
Data plan: Python machine simulator -> WebSocket/MQTT (MTConnect-style
schema) -> Unreal dashboard and animation.
The user is a student and a beginner with CNC machines: explain what each
change does in plain words, one step at a time.

## Workflow rules (important)
1. One small change per request. Compile Blueprints and report errors.
2. Report the final values you set (locations, rotations, variables).
3. Never guess a pivot, axis, size or direction. Get it from the CAD with
   tools/cad_inspect.py (see below), or ask the user. Bounding boxes are NOT
   reliable for pivots: an early wrong A pivot came from that.
4. After each change the user tests it in the editor (move the value, play,
   look). Ask for a screenshot or a description of the result before the next step.
5. Do not rename, delete or move imported meshes or their origins without asking.
6. Do not change values marked VERIFIED without the user's confirmation.
7. If something is marked UNCONFIRMED, say so and ask, do not assume.

## CAD ground truth tool
Files (the user places them in the project folder):
- Reference/CAD/VF-2TR_STEP__1_2023.STEP  (Haas VF-2TR model, from the zip)
- tools/cad_inspect.py  (needs Python and numpy; the STEP takes ~1 min to load)
Commands:
  python tools/cad_inspect.py Reference/CAD/VF-2TR_STEP__1_2023.STEP tree
  python tools/cad_inspect.py <step> bbox "<part name>"
  python tools/cad_inspect.py <step> axes "<part name>" --top 12
CAD units are INCHES (cm = in x 2.54). CAD Y is up. 'axes' prints cylinder
radius, axis direction and a point on the axis line; bores and bearings that
share one line reveal the rotation axes.

## Real machine facts (from the Haas CAD)
- Linear travels: X 30 in (76.2 cm), Y 16 in (40.64 cm), Z 20 in (50.8 cm).
  Rapids about 1000 in/min = 42.3 cm/s (listings; varies).
- Chain (standard VF design): Saddle moves Y, Table rides on the saddle and
  moves X, trunnion sits on the table. Spindle head moves Z. Base and column fixed.
- TR160 trunnion: A tilts about X, -120..+120 deg, A = 0 platter flat.
  C is the platter spin, continuous, no limit. About 80 deg/s (listings; varies).
- C axis is vertical through the platter center and crosses the A axis.
  The A axis is 0.127 in (3.2 mm real) above the platter top face. VERIFIED from CAD.
- Platter 160 mm standard (250 mm optional). Spindle 40-taper, about 8,100 RPM (listings).
- CAD has two tool changers: 20-pocket umbrella (37-2104-DEF) and 30-pocket
  side-mount (37-3531-DEF + two 37-3531-ARM-DEF). VF-2TR normally uses side-mount.
- UNCONFIRMED: direction of positive A on the real machine.

## Unreal coordinate conventions (imported meshes keep CAD axes)
- Not Z-up. Local Y is the machine's vertical axis, MIRRORED versus CAD:
  machine up = local -Y (platter top face is on the -Y side). Roll +90 (not -90)
  on Machine_Root made it upright (local -Y points to world +Z). Local X = CAD X.
  Local Z = CAD Z (machine front-back; direction UNCONFIRMED).
  (Inferred from numbers, confirmed by the A = 90 deg test.)
- A tilt = Roll on Pivot_A_Rotary. C spin = Pitch on Pivot_C_Rotary. VERIFIED.
- Scale: meshes are about 1.77x real size (4.5075 cm per CAD inch, not 2.54).
  DONE and VERIFIED: Root fix applied via Machine_Orient (scale 0.5635, Roll +90, Z +45.43 cm).
  Machine_Root clean at (0,0,0), rot (0,0,0), scale (1,1,1).
- The Y mirror means the model may be a mirror image of the real machine
  left-to-right. UNCONFIRMED: check against photos of the real VF-2TR.

## BP_VF2TR_RotaryAssembly (VERIFIED, working)
DefaultSceneRoot -> SM_RotaryBody; Pivot_A_Rotary -> SM_Trunnion ->
Pivot_C_Rotary -> SM_160mmPlatter.
Each pivot sits on its true axis; the mesh under it has the exact inverse
relative location so it does not move. Relative locations (cm, current scale):
- Pivot_A_Rotary:  X -67.6115, Y -104.53,  Z 122.8448
- SM_Trunnion:     X  67.6115, Y  104.53,  Z -122.8448
- Pivot_C_Rotary:  X -67.6115, Y -100.5732, Z 122.8448
- SM_160mmPlatter: X  67.6115, Y  100.5732, Z -122.8448
Variables: Target_A_Angle, Target_C_Angle, A_Current, C_Current, A_Sign (1),
C_Sign (1), Max_Speed_Deg_Per_Sec (80), Is_In_Position. (Rotation_Speed unused.)
Tick: A_Current/C_Current move to targets at constant speed (FInterpConstantTo).
Target A clamped -120..120. C not clamped, not wrapped, no shortest path.
Is_In_Position true when both axes are within 0.01 deg.

## BP_VF2TR_Machine (VERIFIED)
Root fix, floor offset, and linear axes X/Y/Z are DONE and VERIFIED in Simulate mode.
Hierarchy:
Machine_Root (relative Loc 0,0,0, Rot 0,0,0, Scale 1,1,1)
  -> Machine_Orient (relative Loc 0, 0, +45.43, Rot Roll +90, Pitch 0, Yaw 0, Scale 0.5635)
       -> Axis_Y (relative 0,0,0)
            -> 37-0059-DEF (Saddle)
            -> Axis_X (relative 0,0,0)
                 -> 37-0281-DEF (Table)
                 -> Child Actor Component of BP_VF2TR_RotaryAssembly (at 0,0,0)
       -> Axis_Z (relative 0,0,0)
            -> 37-2091-DEF-4 (Spindle Head)
            -> Pivot_Spindle (relative -0.000015, -180.405273, 85.303169)
                 -> 40T_Spindle_37-4212 (Spindle, relative 0.000015, 180.405273, -85.303169)
            -> Pivot_Coolant_Nozzle (relative 41.08589, -203.53082, 98.24547)
                 -> HAAS-P-COOL (Coolant Nozzle, relative -41.08589, 203.53082, -98.24547)
       -> Pivot_ATC_Arm (relative -45.3815, -207.7787, 73.1207)
            -> 37-3531-ARM-DEF_001 (ATC Double-Arm, relative 45.3815, 207.7787, -73.1207)
       -> Pivot_Electrical_Door (relative 81.1338, -162.4326, -80.9164)
            -> ELECTIRCAL_CABINET_DOOR_CLOSED (Rear Cabinet Door, relative -81.1338, 162.4326, 80.9164)
       -> Column_New (37-4938-DEF at 0,0,0, VERIFIED aligned by the user)
       -> All fixed meshes at relative 0,0,0 (VF2_01_Base, enclosure, cabinets, etc.)

Variables (all editable in level):
- Target_X_cm (default 0.0), Target_Y_cm (default 0.0), Target_Z_cm (default 0.0)
- X_Current_cm (default 0.0), Y_Current_cm (default 0.0), Z_Current_cm (default 0.0)
- X_Sign (default 1.0), Y_Sign (default 1.0), Z_Sign (default 1.0)
- X_Max_cm (default 76.2), Y_Max_cm (default 40.64), Z_Max_cm (default 50.8)
- Linear_Speed_cm_s (default 42.3), Unit_Scale (default 1.7746)
- Axes_In_Position (bool, default False)
- Spindle_RPM (default 0.0), Spindle_Angle_Deg (default 0.0)
- Dashboard_Widget (WBP_CNC_Dashboard object reference)
- Overview_Camera, Spindle_Camera, Trunnion_Camera (CameraActor object references)
- Cabin_Visible (bool, default True)
- Door_Open_Alpha (Float, default 0.0), Side_Doors_Open (Boolean, default False), Side_Door_Open_Alpha (Float, default 0.0)
- ATC_Active (Boolean, default False), ATC_Timer (Float, default 0.0), Plunge_Offset (Float, default 0.0), Swing_Pitch (Float, default 0.0)
- Nozzle_Manual_Aim (Boolean, default False), Nozzle_Current_Yaw (Float, default 0.0)
- Electrical_Door_Open (Boolean, default False), Electrical_Door_Current_Pitch (Float, default 0.0)
- Spindle_MID (MaterialInstanceDynamic object reference)
- Last_Fault_Active (bool, default False)

Motion on Event Tick:
- Targets clamped to 0..Max via FClamp.
- Current values interpolate toward clamped targets at Linear_Speed_cm_s using FInterpConstantTo with Delta Time.
- Relative locations set:
  - Axis_X = (X_Current_cm * Unit_Scale * X_Sign, 0, 0)  [local X]
  - Axis_Y = (0, 0, -Y_Current_cm * Unit_Scale * Y_Sign) [local -Z]
  - Axis_Z = (0, Z_Current_cm * Unit_Scale * Z_Sign, 0)  [local +Y]
- Axes_In_Position = true when all three current values are within 0.01 cm of their clamped targets.
- Spindle continuous Pitch rotation on Pivot_Spindle.
- HUD execution: At the very end of Event Tick, WBP_CNC_Dashboard->Update_Dashboard executes (guarded by IsValid(Dashboard_Widget)) passing live kinematics, telemetry, and AI predictions instead of the legacy Print String.
- Fault Highlighting on Event Tick: Right after Update_Dashboard, evaluates whether a fault is active: Fault_Now = ((Alert_Text != "") OR AI_Alarm) AND (Machine_State != "DONE") AND (Machine_State != "IDLE"). If State is "DONE" or "IDLE", AI_Alarm is automatically reset to False so stale alarms do not persist. When Fault_Now != Last_Fault_Active, an IsValid(Spindle_MID) guard executes before updating parameters on 40T_Spindle_37-4212 via M_Spindle_Fault: Active fault sets BaseColor to glowing red (0.85, 0.08, 0.05, 1.0) and EmissiveStrength to 8.0; normal or stopped resets BaseColor to machined steel (0.35, 0.37, 0.40, 1.0) and EmissiveStrength to 0.0.

Camera Views, Doors & Interactive Controls:
- Set_Camera_View(View_Index, Blend_Time): routes View_Index (1 = Overview_Camera, 2 = Spindle_Camera, 3 = Trunnion_Camera) and calls Set View Target with Blend on Get Player Controller (0) with VTBlend_EaseInOut. In Event BeginPlay, snaps to Cam_Overview (Player 0) after a 0.1s delay.
- Toggle_Cabin(): inverts Cabin_Visible and sets visibility (Propagate to Children = false) on AIR-CABIN_CLOSED, 37-0400-LEFT_DOOR, 37-0400-RIGHT_DOOR, and 37-0400-SIDE_DOORS-main. Front sliding doors smoothly translate by +/-78 cm in local X via Door_Open_Alpha.
- Toggle_Side_Doors(): inverts Side_Doors_Open. In Event Tick, 37-0400-SIDE_DOORS-main smoothly slides +115 cm in local +Y (world -Z downward) via Side_Door_Open_Alpha, clearing the side windows.
- Trigger_Tool_Change(): triggers 3-phase 1.8s ATC tool swap on Pivot_ATC_Arm (Phase 1: plunge +35.0 cm down; Phase 2: 180° swing swap; Phase 3: retract up; resets to 0°).
- Toggle_Coolant_Nozzle(): inverts Nozzle_Manual_Aim. In Event Tick, Pivot_Coolant_Nozzle smoothly tilts to -18° Yaw (aimed at cutter tip) whenever Machine_State == "CUT" OR Nozzle_Manual_Aim is True; returns to 0° rest pose otherwise.
- Toggle_Electrical_Door(): inverts Electrical_Door_Open. In Event Tick, Pivot_Electrical_Door smoothly swings outward by +90° Pitch into the room behind the machine via Electrical_Door_Current_Pitch.
- Run_Demo_Scenario(Scenario_Index): public function coordinating machine states, targets, kinematics, cameras, and telemetry across 5 preset scenarios (1 = IDLE / RESET, 2 = 5-AXIS CUT, 3 = ATC TOOL CHANGE, 4 = SPINDLE FAULT, 5 = MAINTENANCE). Invokes Update_Dashboard on WBP_CNC_Dashboard immediately.
- 1-Click Demo Scenario Launcher: bottom-left bar on WBP_CNC_Dashboard with 5 styled buttons (Btn_Scenario_Idle, Btn_Scenario_Cut, Btn_Scenario_ATC, Btn_Scenario_Fault, Btn_Scenario_Maint) bound to Run_Demo_Scenario(1..5) via GetActorOfClass(BP_VF2TR_Machine). Mouse cursor and Game+UI input mode are enabled in Event BeginPlay so buttons can be clicked without losing hotkey control.
- Play mode (Alt + P) hotkeys: keys 1, 2, 3 call Set_Camera_View with Blend_Time = 0.75; key C calls Toggle_Cabin; key V calls Toggle_Side_Doors; key T calls Trigger_Tool_Change; key N calls Toggle_Coolant_Nozzle; key E calls Toggle_Electrical_Door. AutoReceiveInput is set to Player 0.

### Interactive Hotkey Reference Table (Play Mode / Alt + P)
AutoReceiveInput is enabled for Player 0 in BP_VF2TR_Machine. All functions are public Blueprint functions callable via Remote Control or in-game interaction:

| Hotkey | Blueprint Function | Target Component / Pivot | Animation / Kinematics Logic | Key Variables |
| :--- | :--- | :--- | :--- | :--- |
| **`1`** | `Set_Camera_View(1, 0.75)` | `Overview_Camera` (`Cam_Overview`) | Smooth 0.75s ease-in/out blend to wide front view of entire machine | `Overview_Camera` |
| **`2`** | `Set_Camera_View(2, 0.75)` | `Spindle_Camera` (`Cam_Spindle`) | Smooth 0.75s blend to close-up view of spindle head and cutting zone | `Spindle_Camera` |
| **`3`** | `Set_Camera_View(3, 0.75)` | `Trunnion_Camera` (`Cam_Trunnion`) | Smooth 0.75s blend to close-up view of rotary trunnion platter | `Trunnion_Camera` |
| **`C`** | `Toggle_Cabin()` | Front Operator Doors | Inverts `Cabin_Visible`; toggles `AIR-CABIN_CLOSED` visibility. Smoothly slides `37-0400-LEFT_DOOR` and `37-0400-RIGHT_DOOR` by ±78.0 cm along Local X | `Cabin_Visible`, `Door_Open_Alpha` |
| **`V`** | `Toggle_Side_Doors()` | Side Maintenance Doors | Inverts `Side_Doors_Open`. Smoothly slides `37-0400-SIDE_DOORS-main` downward by +115.0 cm along Local Y (world -Z) | `Side_Doors_Open`, `Side_Door_Open_Alpha` |
| **`T`** | `Trigger_Tool_Change()` | 30-Pocket SMTC Double-Arm (`Pivot_ATC_Arm`) | Executes 1.8s 3-phase swap: Phase 1 (0–0.5s) plunges down +35.0 cm; Phase 2 (0.5–1.3s) rotates 180.0° Pitch; Phase 3 (1.3–1.8s) retracts up; resets to 0° | `ATC_Active`, `ATC_Timer`, `Plunge_Offset`, `Swing_Pitch` |
| **`N`** | `Toggle_Coolant_Nozzle()` | Programmable Coolant Nozzle (`Pivot_Coolant_Nozzle`) | Inverts `Nozzle_Manual_Aim`. Automatically aims when `Machine_State == "CUT"` or manual toggle is active, interpolating Yaw to -18.0° toward cutter tip; returns to 0.0° at rest | `Nozzle_Manual_Aim`, `Nozzle_Current_Yaw` |
| **`E`** | `Toggle_Electrical_Door()` | Rear Electrical Cabinet Door (`Pivot_Electrical_Door`) | Inverts `Electrical_Door_Open`. Smoothly swings door outward into rear room by +90.0° Pitch around inner column hinge edge | `Electrical_Door_Open`, `Electrical_Door_Current_Pitch` |

Excluded on purpose: TR_Body_PositionTest, TR_Body_Working_LowPoly,
TR_Trunnion_Working_LowPoly, both 160mm platter meshes, 250mm_Optional_Platter,
37-2104-DEF (conflicting 20-pocket umbrella carousel), 37-3531-ARM-DEF (duplicate lower-stroke arm mesh; 37-3531-ARM-DEF_001 is active).
The standalone BP_VF2TR_RotaryAssembly in the level must stay hidden or be removed.
Machine_Orient Z offset +45.43 cm puts the base bottom on the floor (CAD base bottom is 17.885 in below the CAD origin). Leveling pads are not imported; the real pads would add 5.08 cm (2 in) of height.

## Imported assets in /Game/CNC_Components
- Moving: Saddle (Y) 37-0059-DEF, Table (X) 37-0281-DEF, Spindle head (Z)
  37-2091-DEF-4, Spindle 40T_Spindle_37-4212.
- Fixed: VF2_01_Base is the base only (verified: Y range -35.04..80.62 cm).
  37-4938-DEF is the one and only column, added to BP_VF2TR_Machine as Column_New
  at 0,0,0, and VERIFIED aligned by the user. Note: the column's foot overlaps
  the base by 12.56 cm, which matches the CAD and is correct.
- Tool changers: 37-2104-DEF, 37-3531-DEF, 37-3531-ARM-DEF, 37-3531-ARM-DEF_001.
- Enclosure and others: 37-0400-DEF-main, 37-0400-SIDE_DOORS-main,
  37-0400-LEFT_DOOR, 37-0400-RIGHT_DOOR, 10000064525_defeature,
  ELECTRICAL_CABINET_DOOR_CLOSED, AIR-CABIN_CLOSED, ENCLOSURE_EXHAUST_SYSTEM,
  CONV-HOLDER-VF-SM, CONV-SHELF-VF-SM, 10000095056_defeature (chip chute), HAAS-P-COOL.
- Missing (cosmetic): pendant, leveling pads.

## Simulator and Unreal link (VERIFIED)
- Remote Control web server on http://127.0.0.1:30010.
- Level actor path: /Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2
  (while Simulate runs, use the UEDPIE_0_ variant:
  /Game/UEDPIE_0_L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2).
- The simulator calls the Blueprint functions Set_Direct_Mode(Enabled)
  and Set_Axis_Targets(X_cm, Y_cm, Z_cm, A_deg, C_deg) on
  BP_VF2TR_Machine, one call per frame. Direct_Mode makes both
  Blueprints show the positions directly instead of interpolating.
- These two functions are allowed in Project Settings > Remote
  Control > Custom Allowed Remote Function Calls.
- IMPORTANT: never write Blueprint properties through Remote
  Control at high rate. Each write makes Unreal rebuild the actor,
  so the machine vanishes and the editor lags. Always use function calls.
- Do not enable "Allow Any Remote Function Call".
- Simulator units: X/Y/Z cm in real Haas VF-2TR travel coordinates (X: [-38.1, +38.1] cm,
  Y: [-25.4, +25.4] cm, Z: [-50.8, 0.0] cm, A: [-120.0, +35.0] deg, C: continuous).
  G02/G03 circular arc interpolation is supported in XY plane.
  Collision and safety engine enforces table/fixture clearance (Z < -32.5 cm -> COLLISION_FIXTURE_CRASH),
  rapid move into stock (G00 ap > 0.2 mm -> COLLISION_RAPID_INTO_STOCK), and steep plunge warnings
  (plunge > 15 deg ramp -> WARN_STEEP_PLUNGE). Over-travel triggers ALARM_OVERTRAVEL_<AXIS>.
- signals.py uses the Mechanistic Kienzle cutting force model (Fc = kc1.1 * b * h^(1-mc))
  to calculate tangential cutting force, torque, mechanical spindle power, and spindle load %
  across materials (AL6061, STEEL_4140, TI6AL4V). Adds spindle_load_pct, spindle_temp_c,
  vibration_mm_s, tool_wear_mm, cutting_force_n, torque_nm, and alert to each sample.
  Faults are set with --wear-start, --bearing, --coolant; --accel compresses slow effects.
- BP_VF2TR_Machine has a third remote function Set_Signals
  (Load_pct, Temp_c, Vib_mm_s, Wear_mm, Alert, State, Line, RPM),
  allowed in Remote Control settings. Telemetry and AI predictions
  are displayed on-screen via WBP_CNC_Dashboard.
- IMPORTANT Tick rule: in BP_VF2TR_Machine Event Tick the
  movement (Set Relative Location on Axis_X/Y/Z) must run in
  both modes, and the HUD update (WBP_CNC_Dashboard->Update_Dashboard)
  must come last, so a display change can never stop the machine from moving.
- Always stream via persistent HTTP Keep-Alive and batch all simultaneous
  function calls (Set_Axis_Targets, Set_Signals, Set_Predictions) into a
  single /remote/batch request per frame to stay within the 33.3 ms (30 Hz)
  tick window. Live model inference must run asynchronously in
  AsyncLivePredictor on a background worker thread.

## Next tasks, in order
1. Spindle spin visual and mechanical sub-assemblies (doors, ATC tool changer, coolant nozzle, electrical cabinet) — COMPLETED and VERIFIED.
2. AI features: dataset generation from the simulator with healthy and faulty runs, anomaly detection, remaining useful life, then a proper dashboard.
