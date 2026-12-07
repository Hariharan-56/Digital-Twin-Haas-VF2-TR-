Created At: 2026-11-14T15:44:26+05:30
Completed At: 2026-11-14T15:44:27+05:30
Created At: 2026-11-14T15:44:26+05:30
Completed At: 2026-11-14T15:44:27+05:30
Showing lines 1-197 of 197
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
- Trigger_Tool_Change(): triggers 3-phase 1.8s ATC tool swap on Pivot_ATC_Arm (Phase 1: plunge +20.554 cm down; Phase 2: 180° swing swap; Phase 3: retract up; resets to 0°).
- Toggle_Coolant_Nozzle(): inverts Nozzle_Manual_Aim. In Event Tick, Pivot_Coolant_Nozzle smoothly tilts to -18° Yaw (aimed at cutter tip) whenever Machine_State == "CUT" OR Nozzle_Manual_Aim is True; returns to 0° rest pose otherwise.
- Toggle_Electrical_Door(): inverts Electrical_Door_Open. In Event Tick, Pivot_Electrical_Door smoothly swings outward by +90° Pitch into the room behind the machine via Electrical_Door_Current_Pitch.
- Play mode (Alt + P) hotkeys: keys 1, 2, 3 call Set_Camera_View with Blend_Time = 0.75; key C calls Toggle_Cabin; key V calls Toggle_Side_Doors; key T calls Trigger_Tool_Change; key N calls Toggle_Coolant_Nozzle; key E calls Toggle_Electrical_Door. AutoReceiveInput is set to Player 0.

Excluded on purpose: TR_Body_PositionTest, TR_Body_Working_LowPoly,
TR_Trunnion_Working_LowPoly, both 160mm platter meshes, 250mm_Optional_Platter,
37-2104-DEF.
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
- Simulator units: X/Y/Z cm from home (0..76.2, 40.64, 50.8), A -120..120,
  C unlimited; program coordinates are treated as distance from home
  (no work offsets yet).
- signals.py adds spindle_load_pct, spindle_temp_c,
  vibration_mm_s, tool_wear_mm and alert to each sample. All
  model numbers are assumptions, not Haas data. Faults are set with
  --wear-start, --bearing, --coolant; --accel compresses slow
  effects.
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
1. Spindle spin visual, then tool changer if wanted.
2. AI features: dataset generation from the simulator with healthy and faulty runs, anomaly detection, remaining useful life, then a proper dashboard.
- 2026-11-14: 5-Button 1-Click Demo Scenario Launcher implemented and verified in BP_VF2TR_Machine and WBP_CNC_Dashboard:
  1. Mouse Cursor & Input Mode: Updated Event BeginPlay in BP_VF2TR_Machine to set bShowMouseCursor = True and SetInputModeGameAndUI (MouseLockMode = DoNotLock, HideCursorDuringCapture = False) on PlayerController(0), allowing simultaneous HUD button clicks and hotkey navigation without loss of focus.
  2. Public Function Run_Demo_Scenario(Scenario_Index: Integer): Added Switch on Int (1..5) in BP_VF2TR_Machine coordinating machine states, doors, cameras, and telemetry:
     - Case 1 (IDLE / RESET): Cabin visible, all doors closed, nozzle 0°, State "IDLE", Spindle 0 RPM, targets (0,0,0,0,0), healthy telemetry, Set_Camera_View(1, 0.75).
     - Case 2 (5-AXIS CUTTING): Cabin hidden, doors closed, State "CUT" (auto nozzle aim), Spindle 12,000 RPM, targets (18,-12,-14,-25,45), cutting telemetry, Set_Camera_View(3, 0.75).
     - Case 3 (ATC TOOL CHANGE): Cabin hidden, doors closed, State "TOOL_CHANGE", Spindle 0 RPM, Z target 0, Set_Camera_View(2, 0.75), Trigger_Tool_Change().
     - Case 4 (SPINDLE FAULT): Cabin hidden, doors closed, State "FAULT", Spindle 14,500 RPM, high load (96.4%), high temp (89.5°C), high vib (6.85 mm/s), wear 0.340 mm, AI_Alarm = True (triggers glowing red spindle fault highlight), Set_Camera_View(2, 0.75).
     - Case 5 (MAINTENANCE): Cabin hidden, side doors open (+115 cm Y), electrical cabinet open (+90° Pitch), State "MAINT", Spindle 0 RPM, Set_Camera_View(1, 0.75).
     - In all cases, Update_Dashboard on WBP_CNC_Dashboard updates synchronously via IsValid check.
  3. Bottom-Left Scenario Bar: Added Border_ScenarioBar (Anchors Min=(0,1), Max=(0,1), Align=(0,1), Pos=(24,-24), AutoSize=True) with 5 styled buttons inside HBox_Scenarios:
     - Btn_Scenario_Idle ("IDLE / RESET") -> GetActorOfClass(BP_VF2TR_Machine) -> Run_Demo_Scenario(1)
     - Btn_Scenario_Cut ("5-AXIS CUT") -> GetActorOfClass(BP_VF2TR_Machine) -> Run_Demo_Scenario(2)
     - Btn_Scenario_ATC ("TOOL CHANGE") -> GetActorOfClass(BP_VF2TR_Machine) -> Run_Demo_Scenario(3)
     - Btn_Scenario_Fault ("SPINDLE FAULT") -> GetActorOfClass(BP_VF2TR_Machine) -> Run_Demo_Scenario(4)
     - Btn_Scenario_Maint ("MAINTENANCE") -> GetActorOfClass(BP_VF2TR_Machine) -> Run_Demo_Scenario(5)
  4. Test result: Compiled cleanly with 0 errors and 0 warnings on both BP_VF2TR_Machine and WBP_CNC_Dashboard; saved to disk and level synchronized.
- 2026-11-14: Updated ATC Tool Changer plunge distance in BP_VF2TR_Machine Event Tick:
  1. Geometry & Clearance Analysis:
     - 37-2104-DEF (20-pocket carousel) lowest point in Local Y: -140.556 cm.
     - Table 37-0281-DEF top surface in Local Y: -61.706 cm.
     - 37-3531-ARM-DEF_001 swinging arm body top face at rest: Local Y = -169.044 cm.
     - With original Plunge_Offset = 20.554 cm, the swinging arm top reached Local Y = -148.490 cm, which remained 7.934 cm above the bottom of 37-2104-DEF, colliding during rotation.
     - Increased Plunge_Offset to 35.0 cm: lowers the swinging arm body top to Local Y = -134.044 cm, providing a verified 6.51 cm vertical clearance margin below 37-2104-DEF and maintaining 62.39 cm clearance above the machine table.
  2. Blueprint Implementation:
     - Phase 1 (0.0s <= ATC_Timer < 0.5s): FInterpEaseInOut node K2Node_CallFunction_73 pin B updated from 20.554 to 35.0 cm.
     - Phase 2 (0.5s <= ATC_Timer < 1.3s): Variable set node K2Node_VariableSet_16 pin Plunge_Offset updated from 20.554 to 35.0 cm during 180° swing.
     - Phase 3 (1.3s <= ATC_Timer < 1.8s): FInterpEaseInOut node K2Node_CallFunction_77 pin A updated from 20.554 to 35.0 cm.
  3. Test result: Compiled cleanly with 0 errors and 0 warnings (BS_UP_TO_DATE); saved to disk.
- 2026-11-14: Implemented Phase 1 (Mechanistic Kienzle Physics + G02/G03 Arcs, Limits & Collision Engine):
  1. Kinematics & Arcs (machine_sim.py):
     - Haas VF-2TR Travel Bounds: Enforced X: [-38.1, +38.1] cm, Y: [-25.4, +25.4] cm, Z: [-50.8, 0.0] cm, A: [-120.0, +35.0] deg, C: continuous. Limit violations trigger alarm = "ALARM_OVERTRAVEL_<AXIS>" and state = "ALARM".
     - G02 (CW) & G03 (CCW) circular arc interpolation in XY plane using I, J center offsets and R radius, discretized smoothly at commanded feed rate.
     - Stock & Collision Engine: Configurable workpiece box (default AL6061 billet X in [-10, 10] cm, Y in [-10, 10] cm, Z_top = -25.0 cm, Z_bottom = -32.0 cm) and table no-go zone (Z < -32.5 cm). Computes dynamic axial depth ap_mm and radial engagement ae_mm.
     - Safety Interlocks: Fixture crash (Z < -32.5 cm -> "COLLISION_FIXTURE_CRASH"), rapid into stock (G00 ap > 0.2 mm -> "COLLISION_RAPID_INTO_STOCK"), and steep plunge warning (G01 plunge > 15 deg inside stock -> "WARN_STEEP_PLUNGE").
     - State Dictionary Context: Exposes ap_mm, ae_mm, feed_mm_min, material, tool_diameter_mm, flutes, collision_type.
  2. Mechanistic Kienzle Cutting Model (signals.py):
     - Material Database: AL6061 (kc1.1=790.0, mc=0.23), STEEL_4140 (kc1.1=2100.0, mc=0.25), TI6AL4V (kc1.1=1650.0, mc=0.22).
     - Physics Equations: Mean uncut chip thickness h = max(0.005, fz * sqrt(ae/D)), Fc = kc1.1 * b * h^(1-mc) * (1 + 0.65*min(wear/0.3, 1.5)), Torque_Nm = Fc * (D/2)/1000, P_cut = Torque_Nm * 2*pi*RPM/60000, Load_pct = min(150, 100*(P_cut + P_idle)/22.4).
     - Preserved thermal ODE, idle power, wear integration, and vibration equations. Added cutting_force_n and torque_nm to telemetry outputs.
  3. Unreal Streaming Integration (stream_to_unreal.py):
     - Merges simulator collision/overtravel alarms with signal health alerts into Set_Signals["Alert"].
     - Maps centered coordinates for Unreal 3D viewport (Z <= 0 mapped to positive depth).
     - Added self-test CLI mode (--test-phase1) verifying Kienzle mechanics, G02/G03 arcs, and collision interlocks with 0 errors.


- 2026-11-14: Diagnosed and resolved stream_to_unreal.py Play Mode live-link connectivity:
   1. Root Cause Analysis:
      - stream_to_unreal.py previously had a mandatory object_path argument and unconditionally called pie_path(), defaulting or forcing users to provide /Game/L_CNC_Machine...BP_VF2TR_Machine_C_0.
      - The placed actor in L_CNC_Machine is actually named BP_VF2TR_Machine_C_2 (not _C_0). When addressing _C_0, Unreal Remote Control returned HTTP 404 (Object Not Found).
      - Previous send_frame calls did not check HTTP status codes, continuing the simulation loop silently while all network updates were rejected.
   2. stream_to_unreal.py Upgrades:
      - Sys.path bootstrap: Automatically prepends workspace root and simulator/ directory to sys.path at startup, supporting both standalone execution and package execution without ModuleNotFoundError.
      - Automatic Actor Discovery: Made object_path optional (default: "auto"). Implemented resolve_actor_path() which probes /remote/info, checks candidate PIE worlds (UEDPIE_0_L_CNC_Machine..UEDPIE_2_L_CNC_Machine) first, and falls back to editor world L_CNC_Machine across actor instances (_C_2, _C_0, _C_1, etc.).
      - Handshake & Error Reporting: Added pre-flight /remote/object/describe check and Set_Direct_Mode handshake with explicit HTTP status reporting. Added clear console guidance if port 30010 or WebControl.StartServer is inactive. Added frame-level HTTP status checking to detect and warn on dropped frames.
   3. Verification:
      - Handshake status verified: HTTP 200 OK on both PIE path (/Game/UEDPIE_0_L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2) during Play Mode and editor path (/Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2).
      - Both Set_Axis_Targets and Set_Signals responded with HTTP 200 OK.
      - Full demo_cut.nc simulation (2080 frames) completed with 100% successful Remote Control HTTP calls (avg 16.7 ms latency).
- 2026-11-14: Resolved Spindle Startup Rotation & Stream Synchronization in BP_VF2TR_Machine and stream_to_unreal.py:
   1. Root Cause Analysis:
      - Issue 1 (Spindle spinning at Alt+P): Level actor BP_VF2TR_Machine_C_2 was saved with Spindle_RPM = 6000.0, Machine_State = "DONE", and Direct_Mode = True, and BP_VF2TR_Machine BeginPlay lacked initialization logic, causing the spindle (Pivot_Spindle / 40T_Spindle_37-4212) to spin immediately at 6000 RPM on Play start. Note: 37-2091-DEF-4 is the static cast iron spindle head casting mounted to Axis_Z, while Pivot_Spindle holds the rotating spindle cartridge.
      - Issue 2 (No axis/spindle motion on stream): stream_to_unreal.py previously required --signals on CLI to send Set_Signals (without which Spindle_RPM remained 0), only transmitted Set_Signals every 3rd frame, and never reset Direct_Mode = False or RPM = 0 on exit. Furthermore, BP_VF2TR_Machine Event Tick lacked guards to halt spindle rotation immediately upon ALARM state or RPM <= 0.
   2. Blueprint Fixes (BP_VF2TR_Machine):
      - ReceiveBeginPlay Initialization: Added variable set nodes explicitly resetting Spindle_RPM = 0.0, Machine_State = "IDLE", Direct_Mode = False, and Spindle_Angle_Deg = 0.0 before widget creation, guaranteeing stationary spindle on every Play start (Alt + P).
      - Event Tick Rotation Guard: Wired two branches between Set Axes_In_Position and Update_Dashboard: Branch 1 evaluates Machine_State == "ALARM" (if true: sets Spindle_RPM = 0.0 and skips rotation); Branch 2 evaluates Spindle_RPM <= 0.0 (if true: skips rotation). Spindle rotation on Pivot_Spindle executes only when Spindle_RPM > 0.0 and State != "ALARM".
      - CDO & Level Actor Synchronization: Set CDO defaults and reset level actor BP_VF2TR_Machine_C_2 to Spindle_RPM = 0.0, Machine_State = "IDLE", Direct_Mode = False, Target_X/Y/Z/A/C = 0.0, and Axis_X/Y/Z relative locations to (0,0,0). Compiled cleanly with 0 errors and 0 warnings; saved both Blueprint and /Game/L_CNC_Machine.
   3. Stream Teardown & Batching Fixes (stream_to_unreal.py):
      - Defaulted --signals to True with optional --no-signals override.
      - Batched Set_Axis_Targets and Set_Signals synchronously in every frame call so X_cm, Y_cm, Z_cm, A_deg, C_deg, RPM, State, and Alert are updated on the exact same tick.
      - Added try...finally teardown executing Set_Signals (RPM=0.0, State="IDLE") and Set_Direct_Mode(False) upon completion, alarm, or Ctrl+C interruption.
   4. Verification:
      - BP_VF2TR_Machine compiled with 0 errors and 0 warnings.
      - Remote Control endpoints verified via HTTP 200: Initial state confirmed Spindle_RPM = 0.0 (no rotation). Under test command, Set_Direct_Mode(True), Set_Axis_Targets, and Set_Signals(RPM=6000) verified properties live. Teardown cleanly reset Direct_Mode = False, Spindle_RPM = 0.0, and State = "IDLE".
- 2026-11-17: Implemented & Verified End-of-Program Smooth Return-to-Home in stream_to_unreal.py & demo_cut.nc:
   1. Root Cause Analysis:
      - Coordinate offset mapping in stream_to_unreal.py adds +38.1 cm to X and +20.32 cm to Y when negative G-code coordinates exist, translating centered Haas travels into Unreal's positive coordinate space.
      - At program completion (work origin X=0.0, Y=0.0), mapped coordinates sent to Unreal were X=38.1 cm and Y=20.32 cm.
      - Previous stream teardown only called Set_Signals(State="IDLE", RPM=0) and Set_Direct_Mode(False) without commanding the axes back to machine home (0, 0, 0, 0, 0), leaving the machine parked at (38.1, 20.32, 0.0).
   2. G-Code Clean Retract & Return (demo_cut.nc):
      - Added feed retract above stock (G1 Z-249 F600), clean retract to safe clearance plane (G00 Z0.0), and rapid return to work origin (G00 X0.0 Y0.0 A0.0 C0.0) before M5 and M30.
   3. Smooth S-Curve Return-to-Home (stream_to_unreal.py):
      - Implemented return_to_home() executing a smooth cosine S-curve interpolation (alpha = 0.5 * (1 - cos(pi * k / N))) from the final worked coordinates back to default machine home (0.0, 0.0, 0.0, 0.0, 0.0) at rapid traverse speed (42.3 cm/s linear, 80 deg/s rotary) with 30 Hz batched frames.
      - Keeps Direct_Mode = True during the transition, sending Spindle_RPM = 0.0 and State = "IDLE".
      - Safety Interlock: If execution halts due to an active ALARM (overtravel or collision) or user interruption (Ctrl+C), return-to-home is bypassed to preserve the exact fault position for post-mortem analysis.
      - Teardown Confirmation: Finally block sends final Set_Axis_Targets(0, 0, 0, 0, 0) and releases Direct_Mode (Set_Direct_Mode(False)).
   4. Verification:
      - Streamed demo_cut.nc (2085 samples) to BP_VF2TR_Machine_C_2 via Remote Control web server.
      - S-curve return-to-home interpolated smoothly over 12 frames to (0.0, 0.0, 0.0, 0.0, 0.0).
      - Queried actor properties via /remote/object/property: Target_X_cm = 0.0, Target_Y_cm = 0.0, Target_Z_cm = 0.0, Target_A_deg = 0.0, Target_C_deg = 0.0, X_Current_cm = 0.0, Y_Current_cm = 0.0, Z_Current_cm = 0.0, Spindle_RPM = 0.0, Machine_State = "IDLE", Direct_Mode = False.
- 2026-11-17: Resolved Collision/Over-Travel ALARM Rendering & Streaming Interlocks:
   1. Root Cause Analysis:
      - In test_crash.nc: G21 mode scaled coordinates 10x smaller (-28.0 mm = -2.8 cm), so the tool never reached stock (-25.0 cm); machine_sim finished as DONE with no alarm, while feed F60 (1 mm/s) moved axes imperceptibly.
      - In stream_to_unreal.py: When machine_sim hit ALARM, the script sent a single frame and immediately exited in under 450 ms, disabling Direct_Mode before Unreal Engine could display the fault. Non-fatal warnings (e.g. WARN_STEEP_PLUNGE) were also erroneously treated as fatal alarms.
      - In WBP_CNC_Dashboard: SelectString Pin A was accidentally wired to Append, outputting "ALERT: " instead of "ALERT: NONE" when empty. Color selection only checked IsEmpty(Alert) and AI_Alarm, missing State == "ALARM".
      - In BP_VF2TR_Machine: Set_Signals did not directly call Update_Dashboard on Dashboard_Widget, and Fault_Now in Event Tick did not include Machine_State == "ALARM".
   2. Blueprint Fixes (BP_VF2TR_Machine & WBP_CNC_Dashboard):
      - WBP_CNC_Dashboard: Disconnected Pin A on SelectString (defaulting cleanly to "ALERT: NONE") and chained State == "ALARM" into SelectColor bPickA to guarantee red text on alarms.
      - BP_VF2TR_Machine Set_Signals: Added IsValid(Dashboard_Widget) -> Update_Dashboard(...) execution so all incoming telemetry and alerts update the HUD synchronously upon arrival.
      - BP_VF2TR_Machine Event Tick: Chained Machine_State == "ALARM" into Fault_Now raw fault check, triggering glowing red spindle (M_Spindle_Fault) whenever an alarm is active.
   3. Stream & G-Code Fixes (stream_to_unreal.py, test_crash.nc, test_overtravel.nc):
      - stream_to_unreal.py: When state == "ALARM", repeats and holds the ALARM frame for 30 frames (~1.0s at 30 Hz) with Spindle_RPM = 0.0 and frozen fault coordinates. In teardown, preserves Direct_Mode = True, State = "ALARM", and Alert text on ALARM.
      - Fixed test_crash.nc with realistic millimetric dimensions (-120mm approach, -200mm feed at F600, -280mm rapid plunge into stock) and created test_overtravel.nc.
   4. Verification:
      - BP_VF2TR_Machine and WBP_CNC_Dashboard both compiled with 0 errors and 0 warnings (BS_UP_TO_DATE).
      - Streamed test_overtravel.nc: Halted at X=12.70 cm, State='ALARM', Alert='ALARM_OVERTRAVEL_X', Direct_Mode=True, RPM=0.0.
      - Streamed test_crash.nc: Halted at Z=25.27 cm (into stock), State='ALARM', Alert='COLLISION_RAPID_INTO_STOCK', Direct_Mode=True, RPM=0.0.
      - Streamed demo_cut.nc: Full cut completed, non-fatal plunge warning displayed cleanly, return-to-home executed smoothly to (0,0,0,0,0).

- 2026-11-17: Resolved Leftover Startup Fault State & Enforced Clean Startup Reset:
   1. Root Cause:
      - Previous crash testing streamed fault coordinates (X=38.1, Y=20.32, Z=25.27, Line=11, State="ALARM", Alert="COLLISION_RAPID_INTO_STOCK", Direct_Mode=True) to placed actor BP_VF2TR_Machine_C_2 in /Game/L_CNC_Machine.
      - The level was saved with these serialized instance properties, causing Play (Alt + P) to start immediately with the leftover collision fault active.
   2. Placed Actor Reset (L_CNC_Machine):
      - Reset all serialized instance properties on BP_VF2TR_Machine_C_2: Target_X/Y/Z/A/C = 0.0, X/Y/Z_Current_cm = 0.0, Spindle_RPM = 0.0, Program_Line = 0.0, Machine_State = "IDLE", Alert_Text = "", AI_Alarm = False, Direct_Mode = False, Last_Fault_Active = False, Spindle_Load_Pct = 0.0, Spindle_Temp_C = 25.0, Vibration_mm_s = 0.0, Tool_Wear_mm = 0.0, Spindle_Angle_Deg = 0.0.
      - Reset component relative locations on Axis_X, Axis_Y, Axis_Z to (0.0, 0.0, 0.0).
      - Saved /Game/L_CNC_Machine clean to disk.
   3. Blueprint Clean Startup Reset (BP_VF2TR_Machine):
      - Event BeginPlay: Wired full startup reset sequence right after ReceiveBeginPlay setting Target_X/Y/Z/A/C = 0.0, X/Y/Z_Current_cm = 0.0, Spindle_RPM = 0.0, Program_Line = 0.0, Machine_State = "IDLE", Alert_Text = "", AI_Alarm = False, Direct_Mode = False, Last_Fault_Active = False, Spindle_Angle_Deg = 0.0, Spindle_Load_Pct = 0.0, Spindle_Temp_C = 25.0, Vibration_mm_s = 0.0, Tool_Wear_mm = 0.0.
      - After SetMaterial Slot 5: Added Spindle_MID material parameter clear (BaseColor = (0.35, 0.37, 0.40, 1.0), EmissiveStrength = 0.0) and pushed immediate Update_Dashboard call to WBP_CNC_Dashboard so Play mode always starts at (0,0,0,0,0) with "ALERT: NONE".
      - Run_Demo_Scenario Case 1 (IDLE / RESET): Added explicit resets for Program_Line = 0.0, Direct_Mode = False, and Last_Fault_Active = False.
   4. Verification:
      - BP_VF2TR_Machine and WBP_CNC_Dashboard compiled with 0 errors and 0 warnings (status: BS_UP_TO_DATE).
      - Placed actor verified clean; level package saved cleanly without leftover crash state.

- 2026-11-17: Fixed Spindle Material Color Reset in Run_Demo_Scenario(1) (IDLE / RESET):
   1. Root Cause:
      - The red fault highlight operates exclusively via dynamic material instance parameters on Spindle_MID (BaseColor=(0.85, 0.08, 0.05, 1.0) and EmissiveStrength=8.0). SetMaterial is only called once in BeginPlay to assign Spindle_MID to slots 0..5 of 40T_Spindle_37-4212.
      - In Event Tick, clearing the red highlight required detecting a state change: (Fault_Now != Last_Fault_Active). When Case 1 (IDLE / RESET) previously reset Last_Fault_Active = false, subsequent ticks evaluated (false != false) -> False, skipping the Event Tick material reset branch and leaving the spindle stuck on red.
   2. Blueprint Fix (BP_VF2TR_Machine -> Run_Demo_Scenario):
      - In Case 1 (IDLE / RESET), right after Set Last_Fault_Active = false, added:
        * IsValid(Spindle_MID) branch guard.
        * SetVectorParameterValue on Spindle_MID: ParameterName = "BaseColor", Value = (R=0.35, G=0.37, B=0.40, A=1.0) (machined steel).
        * SetScalarParameterValue on Spindle_MID: ParameterName = "EmissiveStrength", Value = 0.0 (extinguishes glow).
        * Chained into Set_Camera_View(1) -> Update_Dashboard.
   3. Verification:
      - BP_VF2TR_Machine compiled cleanly with 0 errors and 0 warnings (BS_UP_TO_DATE).
      - Placed actor and /Game/L_CNC_Machine level package verified clean with zero leftover test state.

- 2026-11-17: Implemented Phase 2 (Closed-Loop Adaptive Feed Control):
   1. Closed-Loop Adaptive Controller (simulator/adaptive_feed.py):
      - Implemented AdaptiveFeedController with parameters: target_load_pct=8.0%, fro_min=25.0%, fro_max=140.0%, air_boost_fro=130.0%, slew_rate_pct_s=150.0%/s, kp=3.0, ki=5.0, vib_threshold=4.5 mm/s, wear_threshold=0.25 mm.
      - Discrete PI feedback loop regulating spindle load to target_load_pct (8.0%).
      - Safe feedforward ceiling (compute_safe_fro) on stock plunge/engagement preventing cutting force and spindle load overshoot.
      - Vibration & wear penalty guard capping maximum permissible FRO near warning limits.
      - Slew-rate limiting enforcing physically smooth machine acceleration.
   2. Motion Simulation & Physics Coupling (simulator/machine_sim.py & simulator/signals.py):
      - Added --adaptive and --target-load CLI flags, and integrated adaptive stepping into linear moves (_move) and circular arcs (_move_arc).
      - Scaled effective feed rate v_eff = v_cmd * (FRO/100) so chip thickness h, Kienzle cutting force Fc, spindle load %, and time displacement physically respond to dynamic feed override.
      - Preserved Phase 1 open-loop kinematics, Kienzle force models, and collision/interlock checks when --adaptive is not passed.
   3. Live Streaming & Terminal Telemetry (simulator/stream_to_unreal.py):
      - Added --adaptive and --target-load CLI flags, reporting Baseline vs. Adaptive summary (peak load reduction % and cycle time delta).
      - Live console telemetry outputs FRO: XXX%.
      - Transmits FRO_Pct in Set_Signals batched Remote Control requests.
   4. Unreal Engine Blueprint & HUD Integration (BP_VF2TR_Machine & WBP_CNC_Dashboard):
      - Added FRO_Pct member variable (Float, default 100.0) and parameter to Set_Signals in BP_VF2TR_Machine.
      - Updated Update_Dashboard on WBP_CNC_Dashboard with FRO_pct parameter, formatting and appending " | FRO: XXX%" to Txt_StateLine without altering HUD layout or scenario buttons.
      - Spliced FRO_Pct into all Update_Dashboard callers (EventGraph Tick, BeginPlay, Set_Signals, Run_Demo_Scenario).
      - Both Blueprints compiled with 0 errors and 0 warnings (BS_UP_TO_DATE), and /Game/L_CNC_Machine saved clean in IDLE state (FRO_Pct = 100.0).
   5. Verification & Self-Tests:
      - python -m simulator.machine_sim --test-phase1: Passed with 0 errors.
      - python -m simulator.machine_sim --test-phase2: Passed with 0 errors (STEEL_4140 peak load dropped from 12.91% to 8.00%, air-cut accelerated to 130.0% FRO, stock plunge held load to 8.00% <= 8.5%, and all collision/overtravel interlocks verified).
      - python -m simulator.stream_to_unreal --test-phase2: Passed with 0 errors.


- 2026-11-17: Resolved Missing "FRO: XXX%" HUD Telemetry Display in Play Mode (Alt + P):
   1. Root Cause:
      - In WBP_CNC_Dashboard, Update_Dashboard previously omitted FRO_pct from its function input signature and string concatenation chain for Txt_StateLine.
      - In BP_VF2TR_Machine, all 4 Update_Dashboard callers (EventGraph Tick, BeginPlay, Set_Signals, Run_Demo_Scenario) lacked the FRO_pct pin link, leaving feed rate override unrendered on screen.
   2. Blueprint Fixes:
      - WBP_CNC_Dashboard: Added FRO_pct input parameter (Float) to Update_Dashboard, formatted as integer percentage via Conv_DoubleToText (0 decimals, grouping=false), and concatenated as " | FRO: " + FRO_str + "%" to Txt_StateLine. AutoSize enabled on Border_0.
      - BP_VF2TR_Machine: Spliced Set FRO_Pct = 100.0 into BeginPlay reset chain and Run_Demo_Scenario Case 1 (IDLE / RESET). Wired Get FRO_Pct into all 4 Update_Dashboard call nodes.
      - Level /Game/L_CNC_Machine: Placed actor instance BP_VF2TR_Machine_C_2 verified clean with FRO_Pct = 100.0, Machine_State = 'IDLE', Spindle_RPM = 0.0, Alert_Text = '', and saved cleanly to disk.
   3. Verification:
      - WBP_CNC_Dashboard: Compiled and saved with 0 errors, 0 warnings (BS_UP_TO_DATE).
      - BP_VF2TR_Machine: Compiled and saved with 0 errors, 0 warnings (BS_UP_TO_DATE).
      - Self-Tests: python -m simulator.machine_sim --test-phase1 (0 errors) and python -m simulator.machine_sim --test-phase2 (0 errors) both PASSED.


- 2026-11-17: Implemented Phase 3 (AI Predictive Maintenance, Autonomous Tool-Change Scheduling & Digital Thread Logging):
   1. Predictive Maintenance & Tool Management (simulator/predictive_maintenance.py):
      - Implemented PredictiveMaintenanceManager tracking tool flank wear and Remaining Useful Life (RUL_min).
      - HEALTHY: wear < 0.20 mm and RUL > 45 min (100% adaptive FRO ceiling allowed).
      - WARNING: 0.20 <= wear < 0.30 mm or 15 < RUL <= 45 min -> emits "WARN_TOOL_WEAR_HIGH" alert and derates max allowable FRO to <= 75.0% to preserve tool life.
      - CRITICAL: wear >= 0.30 mm or RUL <= 15 min -> safely retracts spindle to Z = 0.0 cm, shuts down spindle (0 RPM), and:
        * Without --auto-atc: halts cleanly in state="ALARM" with Alert="TOOL_LIFE_EXCEEDED_ATC_REQ".
        * With --auto-atc: executes automated 1.8s SMTC tool swap (triggers Run_Demo_Scenario(3) when streaming to Unreal), resets wear = 0.000 mm and RUL = 240.0 min, restores commanded RPM, returns to the cut coordinate, and resumes cutting to completion.
   2. Digital Thread Telemetry Logger (simulator/digital_thread.py):
      - Logs every run to simulator/logs/<timestamp>_<program_name>.csv (20 fields: time_s, line, state, x_cm, y_cm, z_cm, a_deg, c_deg, rpm, feed_mm_min, fro_pct, force_n, torque_nm, power_kw, load_pct, temp_c, vib_mm_s, wear_mm, rul_min, alert).
      - Generates QA process summary to simulator/logs/<timestamp>_<program_name>_summary.json (14 fields: material, adaptive_enabled, auto_atc_enabled, total_cycle_time_s, baseline_time_s, time_saved_s, total_energy_wh, peak_force_n, peak_load_pct, start_wear_mm, end_wear_mm, tool_changes_count, final_state, qa_status).
      - Prints formatted Digital Thread QA Summary block to console at end of run.
   3. CLI Integration & Streaming (simulator/machine_sim.py & simulator/stream_to_unreal.py):
      - Added CLI flags --initial-wear (float, default 0.0), --auto-atc (flag), and --no-log (flag) to both scripts.
      - stream_to_unreal.py invokes Run_Demo_Scenario(3) on BP_VF2TR_Machine upon encountering TOOL_CHANGE frames.
      - Added --test-phase3 self-test suite to both scripts.
   4. Verification:
      - python -m simulator.machine_sim --test-phase1: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase2: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase3: PASSED (0 errors).

- 2026-11-17: Fixed ValueError Empty Iterable Max() in simulator/stream_to_unreal.py:
   1. Root Cause:
      - When a run halted early on an alarm (e.g., initial wear 0.298 mm triggering TOOL_LIFE_EXCEEDED_ATC_REQ during safe plunge before any cutting engagement ap_mm > 0), the generator expression in `max(r.get("spindle_load_pct", 0.0) for r in rows if r.get("ap_mm", 0) > 0)` yielded no elements, raising `ValueError: max() iterable argument is empty`.
   2. Fix:
      - Line 507: Added `default=0.0`: `peak_adapt = max((r.get("spindle_load_pct", 0.0) for r in rows if r.get("ap_mm", 0) > 0), default=0.0)`.
      - Line 516: Added `default=100.0`: `min(fros, default=100.0)` and `max(fros, default=100.0)`.
      - Line 517-518: Guarded baseline and adaptive summary time lookups against empty row slices.
      - Added `--dry-run` CLI flag allowing headless simulation & logging verification without Unreal socket handshake.
   3. Verification:
      - python -m simulator.machine_sim --test-phase3: PASSED (0 errors).
      - Headless run `python simulator/stream_to_unreal.py simulator/demo_cut.nc --material STEEL_4140 --adaptive --initial-wear 0.298 --dry-run`: Exited code 0 with clean summary table.
      - python -m simulator.machine_sim simulator/demo_cut.nc --material STEEL_4140 --adaptive --initial-wear 0.298: Exited code 0 with clean summary table.

- 2026-11-22: Implemented Phase 4 (Physics-Informed G-Code Optimization & Multi-Part Batch Scheduling):
   1. Physics-Informed G-Code Post-Processor Optimizer (simulator/gcode_optimizer.py):
      - Analyzes programs block-by-block using Mechanistic Kienzle cutting force models, axial depth calculations, and workpiece stock boundaries.
      - Air-Cut Acceleration: Boosts non-cutting G01 positioning moves above the workpiece (ap == 0) by 1.35x and steps feed down smoothly before stock entry with zero entry shock.
      - Feed-Forward Load Clamping: Automatically clamps cutting feeds (ap > 0) where open-loop load exceeds target_load_pct (8.0%), guaranteeing open-loop execution (FRO = 100%, adaptive=False) holds peak spindle load <= 8.2% (clamped from 13.24% down to 8.10%).
      - Preserves all safety retracts, table/work origins, and M30 program terminations.
      - Prints side-by-side Optimization Comparison Table (Original vs. Optimized: blocks rewritten, estimated cycle time, peak load, output path).
   2. Multi-Part Batch Production Scheduler (simulator/batch_scheduler.py):
      - Orchestrates consecutive production runs of N parts, carrying cumulative flank wear and RUL forward across workpieces.
      - Proactive Tool Management: Predicts whether the upcoming part will breach the 0.30 mm / 15-min critical threshold; if so, executes a planned between-part ATC tool swap (Run_Demo_Scenario(3) when streaming live, resetting wear = 0.000 mm and RUL = 240 min) before the part begins, achieving 0 mid-cut alarm halts.
      - Digital Thread Batch Reporting: Writes structured JSON batch reports to simulator/logs/<timestamp>_batch_<N>_report.json tracking per-part metrics and batch-wide KPIs (completed parts, total cycle time, total energy Wh, planned vs. mid-cut tool changes, unplanned stops = 0).
   3. CLI Integration & Phase 4 Self-Tests (machine_sim.py & stream_to_unreal.py):
      - Added --optimize-gcode and --output-nc to generate optimized G-code programs.
      - Added --batch <N> and --proactive-atc to run batch production both offline and live in Unreal Engine.
      - Added --test-phase4 self-test suite covering G-code load clamping, proactive ATC batching, and JSON report persistence.
   4. Verification:
      - python -m simulator.machine_sim --test-phase1: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase2: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase3: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase4: PASSED (0 errors).
      - python -m simulator.stream_to_unreal --test-phase4: PASSED (0 errors).

- 2026-11-22: Implemented Phase 5 (Live Engineering Telemetry Dashboard & Digital Thread Log Replay):
   1. Zero-Dependency SCADA Web Dashboard & REST API (simulator/web_dashboard.py):
      - Built using Python standard library `http.server.ThreadingHTTPServer` (default host `127.0.0.1`, port `8050`, configurable via `--port`). Zero pip or external CDN dependencies.
      - SCADA UI (`GET /`): Dark-mode responsive interface with 8 live KPI cards (Spindle Load, FRO, Cutting Force, Power, Vibration, Temp, Wear, RUL), Haas safety alert banner, 3 responsive HTML5 Canvas timeseries charts (Spindle Load vs Target, Cutting Force vs Feed, Health/Wear vs Vibration), and Digital Thread Log Explorer with interactive timeline scrubber.
      - REST API Endpoints:
        * `POST /api/push`: Ingests live telemetry frames from `stream_to_unreal.py` into a rolling buffer.
        * `GET /api/live`: Returns latest telemetry snapshot and rolling window for charts.
        * `GET /api/logs`: Discovers and lists all `.csv`, `_summary.json`, and `_batch_*_report.json` files in `simulator/logs/`.
        * `GET /api/log?file=<name>`: Loads parsed CSV rows and matching JSON summary for timeline scrubbing.
        * `POST /api/replay`: Launches background replay thread streaming historical logs to Unreal Engine and the web dashboard.
   2. Non-Blocking Telemetry Hook & CSV Replay Engine (simulator/stream_to_unreal.py):
      - `DashboardPusher`: Non-blocking daemon worker with bounded queue (maxsize=200, 50 ms HTTP timeout) to push frames to `127.0.0.1:8050/api/push` without ever stalling 30 Hz machine streaming if the dashboard is inactive.
      - `replay_csv_run`: Replays any saved Digital Thread CSV log into Unreal Engine (mapping machine travel to Unreal positive axes) and/or Web Dashboard at configurable speed multipliers (`--speed`).
      - Added CLI flags: `--replay <csv_path>` (optional program argument) and `--test-phase5`.
   3. Phase 5 Self-Test Suite (simulator/machine_sim.py & simulator/stream_to_unreal.py):
      - Added `run_phase5_self_test()` validating live REST push/query, log explorer file discovery and CSV parsing, and replay payload generation for Unreal Remote Control.
   4. Verification:
      - python -m simulator.machine_sim --test-phase1: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase2: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase3: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase4: PASSED (0 errors).
      - python -m simulator.machine_sim --test-phase5: PASSED (0 errors).
      - python -m simulator.stream_to_unreal --test-phase5: PASSED (0 errors).
      - Replay dry-run (2085 frames): PASSED (0 errors).


- 2026-11-22: Implemented Phase 6 (Unreal Engine 3D Cutting FX & One-Click Interactive Demo Controls):
   1. Unreal Engine 3D Physics-Driven Cutting FX (BP_VF2TR_Machine):
      - Components: Added `ChipSpark_FX` (ParticleSystemComponent, TutorialParticleSystem) and `Coolant_FX` (StaticMeshComponent, Cylinder with WaterMaterial, scale 0.04, 0.04, 0.15) under `Axis_Z` at cutter tip position (0.0, -168.0, 85.3). Both default to visible=False and auto_activate=False.
      - Variables: Added `Material_Name` (String, default "AL6061"), `Cutting_Force_N` (Float, default 0.0), `Adaptive_Enabled` (Boolean, default False).
      - Public Functions:
        * `Toggle_Material`: Toggles `Material_Name` between "AL6061" and "STEEL_4140" and returns `New_Material` (String).
        * `Toggle_Adaptive`: Toggles `Adaptive_Enabled` and returns `New_Adaptive` (Boolean).
        * `Deactivate_Cutting_FX`: Deactivates and hides both `ChipSpark_FX` and `Coolant_FX`, and resets cutting force to 0.0. Called on BeginPlay and IDLE / RESET (Scenario 1).
        * `Update_Coolant_FX`: Activates / shows coolant spray cylinder when `Machine_State == "CUT"`; deactivates / hides otherwise.
        * `Update_Sparks_FX`: Activates and colors particle sparks when `Machine_State == "CUT"`, `Spindle_Load_Pct > 0.1%`, and `Spindle_RPM > 100.0`. Dynamically sets particle color via `SetColorParameter`: bright silver-white `(0.85, 0.90, 0.95, 1.0)` for `AL6061`, incandescent orange-amber `(1.0, 0.45, 0.08, 1.0)` for `STEEL_4140`.
        * `Update_Cutting_FX`: Chains `Update_Coolant_FX()` -> `Update_Sparks_FX()`. Executed at the end of Event Tick.
        * `Trigger_Live_Cut`: Checks web dashboard `/api/live` status and triggers `POST /api/run` asynchronously in Python; falls back to Scenario 2 (5-AXIS CUT) if server is offline.
      - Extended `Set_Signals`: Accepts `Material_Name`, `Cutting_Force_N`, and `Adaptive_Enabled` and updates variables.
   2. One-Click Interactive Demo Controls (WBP_CNC_Dashboard):
      - Added `Border_ControlsBar` directly above `Border_ScenarioBar` containing:
        * `Btn_ToggleMaterial`: Toggles material in `BP_VF2TR_Machine` and dynamically updates label and button color ("MAT: AL6061" in slate blue `(0.18, 0.24, 0.35, 0.95)` vs "MAT: STEEL_4140" in steel brown `(0.45, 0.22, 0.12, 0.95)`).
        * `Btn_ToggleAdaptive`: Toggles adaptive feed in `BP_VF2TR_Machine` and dynamically updates label and button color ("ADAPTIVE: OFF" in dark charcoal `(0.18, 0.18, 0.20, 0.95)` vs "ADAPTIVE: ON" in emerald green `(0.10, 0.35, 0.18, 0.95)`).
        * `Btn_LiveCut`: One-click button calling `Trigger_Live_Cut()`.
      - Both Blueprints compiled with 0 errors, 0 warnings.
   3. Web Dashboard Live Run Controller & Telemetry Integration:
      - `simulator/web_dashboard.py`: Added `POST /api/run` background process launcher executing `stream_to_unreal.py` with selected parameters, and added Live Run Launcher UI section to SCADA dashboard HTML.
      - `simulator/signals.py` & `simulator/stream_to_unreal.py`: Extended telemetry and frame payloads to transmit `Material_Name`, `Cutting_Force_N`, and `Adaptive_Enabled` across all streaming frames.
   4. Phase 6 Self-Test Suite & Verification:
      - Added `run_phase6_self_test()` and `--test-phase6` flag to `machine_sim.py` and `stream_to_unreal.py`.
      - Validates physics force scaling, telemetry row FX parameters, 12-parameter Unreal `Set_Signals` schema, and Web Dashboard `POST /api/run` process orchestration.
      - Verification:
        * python -m simulator.machine_sim --test-phase1: PASSED (0 errors).
        * python -m simulator.machine_sim --test-phase2: PASSED (0 errors).
        * python -m simulator.machine_sim --test-phase3: PASSED (0 errors).
        * python -m simulator.machine_sim --test-phase4: PASSED (0 errors).
        * python -m simulator.machine_sim --test-phase5: PASSED (0 errors).
        * python -m simulator.machine_sim --test-phase6: PASSED (0 errors).
        * python -m simulator.stream_to_unreal --test-phase6: PASSED (0 errors).

- 22-11-2026: Fixed LIVE CUT button interaction across standalone Unreal and Web Dashboard streaming:
   1. Root Causes:
      - `Border_ControlsBar` in `WBP_CNC_Dashboard` had `Visibility = Visible`, intercepting mouse clicks and preventing `Btn_LiveCut`, `Btn_ToggleMaterial`, and `Btn_ToggleAdaptive` from receiving click events.
      - `Trigger_Live_Cut` in `BP_VF2TR_Machine` relied on `ExecutePythonCommand` raising an unhandled exception to trigger the fallback branch, which failed in runtime/PIE without launching fallback motion.
      - `simulator/web_dashboard.py` had no watcher mechanism to detect when the Unreal in-game button was clicked.
   2. Blueprint Fixes:
      - `WBP_CNC_Dashboard`: Set `Border_ControlsBar` to `SlateVisibility.SELF_HIT_TEST_INVISIBLE`; set `Btn_ToggleMaterial`, `Btn_ToggleAdaptive`, `Btn_LiveCut` to `SlateVisibility.VISIBLE` and `is_focusable = True`.
      - `BP_VF2TR_Machine`:
        * Added `LiveCut_Requested` (Boolean, default False, instance editable True).
        * Reset `LiveCut_Requested = False` in `Event BeginPlay` and `Run_Demo_Scenario` Case 1 (IDLE / RESET).
        * Created custom event `CE_TriggerLiveCutFallback` in EventGraph: `Delay(0.35s)` -> `Branch(LiveCut_Requested)`: if True, sets `LiveCut_Requested = False` and executes `Run_Demo_Scenario(2)`.
        * Updated `Trigger_Live_Cut`: Sets `LiveCut_Requested = True` and calls `CE_TriggerLiveCutFallback`.
        * Updated `Run_Demo_Scenario(2)` (5-AXIS CUT): Sets `Spindle_RPM = 6000.0`. Evaluates `Material_Name`: if "STEEL_4140", sets `Spindle_Load_Pct = 12.9` and `Cutting_Force_N = 850.0`; else sets `Spindle_Load_Pct = 8.0` and `Cutting_Force_N = 350.0`.
        * Verified compilation status: `<BlueprintStatus.BS_UP_TO_DATE: 3>` (0 errors, 0 warnings).
   3. Web Dashboard Button Watcher:
      - `simulator/web_dashboard.py`: Added `unreal_button_watcher` daemon thread polling every 0.15s via Remote Control API.
      - When `LiveCut_Requested == True`, immediately clears `LiveCut_Requested = False`, reads `Material_Name` and `Adaptive_Enabled`, and spawns `stream_to_unreal.py demo_cut.nc --signals --predict --material <mat> [--adaptive]`.
      - Started watcher thread in both `start_dashboard_server` and `main()`.
   4. Level & Tests Verification:
      - Reset placed actor `/Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2` clean to defaults (`LiveCut_Requested = False`, `Material_Name = "AL6061"`, `Adaptive_Enabled = False`, `Cutting_Force_N = 0.0`, `Machine_State = "IDLE"`, `Spindle_RPM = 0.0`, `Alert_Text = ""`).
      - All self-tests passed: `--test-phase1` through `--test-phase6` with 0 errors.

- 22-11-2026: Fixed localized CNC sparks/chips and adaptive fallback telemetry:
   1. Localized CNC Sparks/Chips on BP_VF2TR_Machine:
      - Switched `ChipSpark_FX` template to `/Game/StarterContent/Particles/P_Sparks`.
      - Set `ChipSpark_FX` `RelativeScale3D` to `(0.08, 0.08, 0.08)` positioned cleanly at the cutter tip `(0.0, -168.0, 85.3)` to eliminate oversized smoke billowing.
      - Updated `Update_Sparks_FX` condition with `NOT(AI_Alarm)` interlock so sparks only fire when `Machine_State == "CUT"`, `Spindle_Load_Pct > 0.1`, and not in alarm.
      - Preserved dynamic material color tinting: silver-white `(0.85, 0.90, 0.95)` for `AL6061` and bright orange-gold `(1.0, 0.45, 0.08)` for `STEEL_4140`.
   2. Adaptive Fallback in Run_Demo_Scenario(2):
      - Rebuilt Case 2 branching on `Adaptive_Enabled`:
        * `Adaptive_Enabled == True`: `STEEL_4140` -> `FRO_Pct = 41.0`, `Spindle_Load_Pct = 8.0`, `Cutting_Force_N = 850.0`; `AL6061` -> `FRO_Pct = 115.0`, `Spindle_Load_Pct = 6.3`, `Cutting_Force_N = 350.0`.
        * `Adaptive_Enabled == False`: `STEEL_4140` -> `FRO_Pct = 100.0`, `Spindle_Load_Pct = 12.9`, `Cutting_Force_N = 850.0`; `AL6061` -> `FRO_Pct = 100.0`, `Spindle_Load_Pct = 6.3`, `Cutting_Force_N = 350.0`.
      - Reset `FRO_Pct = 100.0` on completion in Scenario 1 (IDLE / RESET) and BeginPlay.
   3. Web Dashboard Watcher & Fallback Timing:
      - Increased `CE_TriggerLiveCutFallback` Delay duration from 0.35s to 0.50s in `BP_VF2TR_Machine` EventGraph.
      - Verified Remote Control watcher polling candidate list in `simulator/web_dashboard.py` targeting `/Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2` (and `/Game/UEDPIE_0_L_CNC_Machine...`).
   4. Status:
      - `BP_VF2TR_Machine` & `WBP_CNC_Dashboard`: UP_TO_DATE (0 errors, 0 warnings).
      - Level `/Game/L_CNC_Machine` saved clean in IDLE with FX deactivated.
      - `--test-phase1` through `--test-phase6`: ALL PASSED (0 errors).

- 22-11-2026: Fixed startup auto-activation and flowing particle coloration on BP_VF2TR_Machine:
   1. Startup Auto-Activation & FX Interlock Fix:
      - Root Cause: In `Update_Sparks_FX`, the main `Branch` node `Condition` pin was disconnected and defaulting to `true`, causing `ChipSpark_FX` to activate and show on every `Event Tick` regardless of state (even at startup in IDLE).
      - Component Defaults: Set `bAutoActivate = False` and `bVisible = False` on BOTH `ChipSpark_FX` and `Coolant_FX` in `BP_VF2TR_Machine` subobject defaults and on placed actor `BP_VF2TR_Machine_C_2` in `/Game/L_CNC_Machine`.
      - `Deactivate_Cutting_FX`: Inserted explicit calls to `SetActive(bNewActive=False, bReset=True)` and `SetVisibility(False)` for both `ChipSpark_FX` and `Coolant_FX`.
      - `Update_Coolant_FX`: Chained `NOT(AI_Alarm)` into the condition: `(Machine_State == "CUT") AND NOT(AI_Alarm)`. Toggles both `SetActive(True, Reset=False)` + `SetVisibility(True)` on True, and `SetActive(False, Reset=True)` + `SetVisibility(False)` on False.
      - `Update_Sparks_FX`: Connected complete condition: `(Machine_State == "CUT") AND (Spindle_Load_Pct > 0.1) AND (Spindle_RPM > 100.0) AND NOT(AI_Alarm)` into the main branch. Toggles both `SetActive(True, Reset=False)` + `SetVisibility(True)` on True, and `SetActive(False, Reset=True)` + `SetVisibility(False)` on False.
   2. Flowing Particles Coloration Fix (ChipSpark_FX):
      - Root Cause: `P_Sparks` (`/Game/StarterContent/Particles/P_Sparks`) originally referenced unmounted materials (`/NetworkPredictionExtras/...`), leaving `material[0..2] = None` which fell back to the default engine flat grey material.
      - Created `/Game/CNC_Components/Materials/M_CNC_Sparks` (Unlit, Additive) using `T_Spark_Core` texture, `ParticleColor`, `VectorParameter("Color")`, and `ScalarParameter("EmissiveBrightness")`.
      - In `BP_VF2TR_Machine`: Added member variable `Sparks_MID` (type `MaterialInstanceDynamic`).
      - In `Event BeginPlay`: Initialized `Sparks_MID` via `CreateDynamicMaterialInstance` from `M_CNC_Sparks`, assigned `Sparks_MID` to slots 0, 1, and 2 of `ChipSpark_FX`, and initialized parameters.
      - In `Update_Sparks_FX`: Wired dynamic parameter updates on `Sparks_MID` and `SetColorParameter`:
        * `STEEL_4140`: Vivid glowing orange-gold sparks `(R=1.0, G=0.35, B=0.03)` with `EmissiveBrightness = 8.0`.
        * `AL6061`: Crisp bright silver-cyan aluminum chips `(R=0.75, G=0.90, B=1.0)` with `EmissiveBrightness = 3.0`.
      - Preserved blue flashy effect (`Coolant_FX`) 100% unchanged in mesh, material (`WaterMaterial`), color, and scale.
   3. Verification & Compilation:
      - `BP_VF2TR_Machine` & `WBP_CNC_Dashboard`: UP_TO_DATE (0 errors, 0 warnings).
      - Placed actor `BP_VF2TR_Machine_C_2` in `/Game/L_CNC_Machine` saved clean in IDLE with both FX inactive and hidden.
      - All self-tests passed: `--test-phase1` through `--test-phase6` (0 errors).

- 23-11-2026: Enhanced visibility and visual impact of Coolant_FX & added dynamic Cutting_PointLight:
   1. Coolant_FX Geometry, Position & High-Emissive Cyan-Blue Shader:
      - Adjusted `Coolant_FX` transform under `Axis_Z`:
        * Scale increased to `RelativeScale3D = (0.32, 0.32, 0.75)` (5–8x larger volume).
        * Location lowered to `RelativeLocation = (0.0, -158.0, 78.0)` (lowering Z offset by -7.3 cm to 78.0 cm and vertical Y by +10.0 cm into open cutting zone below spindle nose).
        * Rotation set to `RelativeRotation = (0.0, 0.0, 90.0)` aligning cylinder height collinear with World Z spindle axis.
      - Created `/Game/CNC_Components/Materials/M_CNC_Coolant` (`BLEND_TRANSLUCENT`, `MSM_UNLIT`, two-sided):
        * `EmissiveColor = (0.03, 0.55, 1.0, 1.0)`
        * `EmissiveMultiplier = 22.0` (HDR output)
        * `Opacity = 0.75`
      - Added member variable `Coolant_MID` to `BP_VF2TR_Machine`, initialized in `Event BeginPlay` from `M_CNC_Coolant` and assigned to slot 0 of `Coolant_FX`.
      - In `Update_Coolant_FX`: added dynamic pulse/flicker modulating `EmissiveMultiplier` smoothly between 18.0 and 28.0 via `GetGameTimeInSeconds * 12.0` and `Sin`.
   2. Dynamic Cutting_PointLight at Cutter Tip:
      - Added `PointLightComponent` named `Cutting_PointLight` to `Axis_Z` at cutter tip position `(0.0, -168.0, 85.3)`:
        * Defaults: `bAutoActivate = False`, `bVisible = False`, `CastShadows = False`, `AttenuationRadius = 220.0`, `Intensity = 0.0`, `LightColor = (15, 150, 255)`.
      - In `Update_Coolant_FX`:
        * When `Machine_State == "CUT"` and NOT in `ALARM`: activates `Cutting_PointLight` with `LightColor = (15, 150, 255)` and `Intensity` pulsing smoothly between 12000.0 and 16000.0 (average 14000.0).
        * When `Machine_State != "CUT"` or in `ALARM`: sets `Intensity = 0.0`, `SetActive(False, Reset=True)`, and `SetVisibility(False)`.
      - In `Deactivate_Cutting_FX` and `Event BeginPlay`: sets `Intensity = 0.0`, `SetActive(False, Reset=True)`, and `SetVisibility(False)`.
   3. ChipSpark_FX Emissive Multiplier & Scenario 2 Verification:
      - In `Update_Sparks_FX`: updated `STEEL_4140` `EmissiveBrightness = 15.0` and `AL6061` `EmissiveBrightness = 10.0` so sparks and chips glow brilliantly alongside the blue cutting light.
      - Verified `Run_Demo_Scenario(2)` respects `Adaptive_Enabled` (`FRO_Pct = 41.0`, `Spindle_Load_Pct = 8.0` for STEEL_4140 when adaptive is on, and `FRO_Pct = 100.0` on completion).
   4. Status & Verification:
      - `BP_VF2TR_Machine` & `WBP_CNC_Dashboard`: UP_TO_DATE (0 errors, 0 warnings).
      - Level `/Game/L_CNC_Machine` saved clean in IDLE with `Coolant_FX`, `ChipSpark_FX`, and `Cutting_PointLight` all off and hidden.
      - All self-tests passed: `--test-phase1` through `--test-phase6` (0 errors).

- 23-11-2026: Fixed cabin whiteout and restored compact tool-tip cutting glow:
   1. Cabin Whiteout Elimination (`Cutting_PointLight`):
      - Disconnected and removed all PointLight pulse and intensity modulation nodes from `Update_Coolant_FX`.
      - Set `Cutting_PointLight` component defaults and placed actor properties to `Intensity = 0.0`, `bAutoActivate = False`, `bVisible = False`, `is_active = False`, `is_visible = False`.
      - Clean cabin lighting restored with zero white glare.
   2. Crisp, Compact Blue Contact Glow at Tool Tip (`Coolant_FX`):
      - Updated `Coolant_FX` transform in `BP_VF2TR_Machine` defaults and placed actor `BP_VF2TR_Machine_C_2`:
        * `RelativeScale3D = (0.09, 0.09, 0.12)` (compact tool-tip size, not a tall cylinder).
        * `RelativeLocation = (0.0, -168.0, 85.3)` (cutter tip just below spindle nose).
        * `RelativeRotation = (0.0, 0.0, 0.0)`.
      - Recompiled `/Game/CNC_Components/Materials/M_CNC_Coolant` (`BLEND_TRANSLUCENT`, `MSM_UNLIT`, two-sided):
        * `EmissiveColor = LinearColor(0.02, 0.45, 1.0, 1.0)`
        * `EmissiveMultiplier = 6.5`
        * `Opacity = 0.75`
      - Cleaned `Update_Coolant_FX` in `BP_VF2TR_Machine`: dynamic material updates set `EmissiveColor = (0.02, 0.45, 1.0, 1.0)` and `EmissiveMultiplier = 6.5` during active cut (`Machine_State == "CUT"` AND NOT in `ALARM`), without touching any light actor or causing cabin whiteout.
      - Kept `bAutoActivate = False` and `bVisible = False` at startup/IDLE/ALARM/DONE.
   3. Flowing Chip/Spark Particles (`ChipSpark_FX`):
      - Maintained compact cutter-tip scale `(0.08, 0.08, 0.08)` and position `(0.0, -168.0, 85.3)`.
      - Dynamic emissive brightness: `STEEL_4140` -> `(1.0, 0.35, 0.03) * 12.0`; `AL6061` -> `(0.75, 0.90, 1.0) * 8.0`.
      - Interlock: activates only when `Machine_State == "CUT"` AND `Spindle_Load_Pct > 0.1` AND `Spindle_RPM > 100.0` AND NOT in `ALARM`.
   4. HUD Adaptive Values & Scenario 2 Verification:
      - In `BP_VF2TR_Machine` -> `Run_Demo_Scenario(2)`:
        * `Adaptive_Enabled == True` and `Material_Name == "STEEL_4140"`: `FRO_Pct = 41.0`, `Spindle_Load_Pct = 8.0`, `Cutting_Force_N = 850.0`.
        * `Adaptive_Enabled == True` and `Material_Name == "AL6061"`: `FRO_Pct = 115.0`, `Spindle_Load_Pct = 6.3`, `Cutting_Force_N = 350.0`.
        * Reset `FRO_Pct = 100.0` on completion/deactivation in `Deactivate_Cutting_FX` and Scenario 1 (IDLE / RESET).
   5. Status & Verification:
      - `BP_VF2TR_Machine`: `BS_UP_TO_DATE` (0 errors, 0 warnings).
      - `WBP_CNC_Dashboard`: `BS_UP_TO_DATE` (0 errors, 0 warnings).
      - Placed actor `BP_VF2TR_Machine_C_2` in `/Game/L_CNC_Machine` saved clean in IDLE with all FX deactivated and hidden.
      - All self-tests passed: `--test-phase1` through `--test-phase6` (0 errors).

- 23-11-2026: Implemented Phase 7 Regenerative Chatter Suppression (SSV), Spindle Thermal Growth Compensation & Surface Roughness (Ra) Metrology QA:
   1. Precision Machining Physics Engine (`simulator/precision_physics.py`):
      - Regenerative Chatter & Spindle Speed Variation (SSV):
        * Harmonic chatter instability detected when `ap_mm > 0` in susceptible materials (`STEEL_4140`, `TI6AL4V`) inside lobe band `5700 <= RPM <= 6300`.
        * Unsuppressed (`ssv_enabled=False`): generates harmonic vibration (`+4.0 mm/s`), pushing total vibration > 4.5 mm/s (peak 6.91 mm/s) and triggering `WARN_CHATTER_DETECTED`.
        * Suppressed (`ssv_enabled=True`): continuous sinusoidal modulation `effective_rpm = base_rpm * (1.0 + 0.10 * sin(2 * pi * 2.0 * t))` disrupts regenerative phase delay, suppressing vibration to 1.75 mm/s (< 2.0 mm/s) and signaling `SSV_ACTIVE`.
      - Spindle Axial Thermal Growth & Z-Axis Compensation:
        * Models spindle thermal growth: `raw_thermal_drift_mm = 11.7e-6 * 250.0 * max(0.0, temp_c - 25.0)` (0.002925 mm/°C; 87.8 µm / 0.08775 mm at 55.0°C).
        * With `thermal_comp_enabled=True`, applies real-time micro-offset holding residual uncompensated Z error to 1.32 µm (0.00132 mm <= 0.002 mm).
      - Surface Roughness (Ra) Metrology & ISO N7 Grading:
        * Computes arithmetic average roughness: `fz = feed / (effective_rpm * flutes)`, `ra_um = ((fz**2) / (32.0 * 0.8)) * 1000.0 + 0.35 * vib_mm_s`.
        * Grades finish against ISO N7 standard: `surface_qa = "PASS"` if `avg_ra_um <= 1.6` else `"ROUGH_FINISH_WARN"`.
        * Chatter run degraded Ra to 2.340 µm (`ROUGH_FINISH_WARN`); SSV improved Ra to 0.657 µm (`PASS`).
   2. Digital Thread Logging & Telemetry Integration (`simulator/digital_thread.py`, `machine_sim.py`, `stream_to_unreal.py`):
      - Expanded `CSV_FIELDNAMES` with `effective_rpm`, `thermal_drift_mm`, `residual_z_error_mm`, and `ra_um`.
      - Extended JSON digital thread summary with `avg_ra_um`, `peak_ra_um`, `final_z_error_mm`, `ssv_enabled`, `thermal_comp_enabled`, and `surface_qa`.
      - Updated console summary printout with SSV status, thermal compensation, Ra finish grade, and residual Z error.
      - Added CLI flags `--ssv` and `--thermal-comp` to `machine_sim.py` and `stream_to_unreal.py`.
   3. Web Telemetry Dashboard (`simulator/web_dashboard.py`):
      - Added live KPI cards for `Surface Finish (Ra)` and `Z Thermal Error` with live QA color status in `.kpi-grid`.
      - Added `SSV Chatter` and `Thermal Comp` launch options in `Interactive Live Run Launcher` mapped to `POST /api/run`.
   4. Self-Tests & Regression Suite:
      - Added `--test-phase7` to `machine_sim.py` and `stream_to_unreal.py`.
      - Verified full suite: `--test-phase1` through `--test-phase7` all passing with 0 errors.

- 23-11-2026: Fixed Phase 7 Chatter Resonance RPM Range for demo_cut.nc (5000 RPM) & Ra KPI Hold at DONE:
   1. Chatter Resonance Band Update (`simulator/precision_physics.py`):
      - Expanded chatter resonance band in `PrecisionPhysicsConfig`: `chatter_rpm_min = 4800.0`, `chatter_rpm_max = 6300.0`.
      - Both `demo_cut.nc` (5000 RPM) and 6000 RPM runs on `STEEL_4140` and `TI6AL4V` sit inside the unstable regenerative lobe when `ap_mm > 0`.
      - In `demo_cut.nc` on `STEEL_4140` @ 5000 RPM:
        * Without `--ssv`: peak vibration = 6.63 mm/s (> 4.5 mm/s), emits `WARN_CHATTER_DETECTED`, degraded machined Ra = 2.261 µm (`ROUGH_FINISH_WARN`).
        * With `--ssv`: peak vibration = 1.75 mm/s (< 2.0 mm/s), modulates [4500..5500 RPM] (±10%), emits `SSV_ACTIVE`, machined Ra = 0.675 µm (`PASS`).
   2. Machined Ra & Surface QA Hold at DONE (`simulator/web_dashboard.py` & `simulator/machine_sim.py`):
      - Track running machined `avg_ra_um` across cutting frames (`ap_mm > 0`) during simulation and live streaming.
      - In `simulator/web_dashboard.py`:
        * `TelemetryStore` computes running `machined_avg_ra` and `machined_surface_qa`.
        * Web UI holds `dispRa = avgRa` and `dispQa` when tool retracts or enters `STATE: DONE`, preventing KPI card from resetting to 0.00 µm.
        * `Interactive Live Run Launcher` passes `--ssv` and `--thermal-comp` flags to `stream_to_unreal.py`.
   3. Verification & Self-Tests:
      - Enhanced `run_phase7_self_test()` verifying both 6000 RPM and 5000 RPM (`demo_cut.nc`) chatter behaviors, SSV suppression, and DONE Ra hold.
      - Verified full suite: `--test-phase1` through `--test-phase7` all passing with 0 errors.

- 23-11-2026: Enhanced simulator/web_dashboard.py with Center/Lower-Middle Pop-Up Alert Toast Overlay:
   1. Pop-Up Alert Overlay Styling & Placement:
      - Added `#alert-toast-container` centered at `left: 50%; top: 62%; transform: translate(-50%, -50%); z-index: 9999; pointer-events: none;`.
      - Industrial SCADA card design: dark translucent backdrop `rgba(15, 23, 42, 0.95)`, 10px backdrop blur, rounded border, icon badge, bold title, and plain-English description.
   2. Severity Color Coding & Durations:
      - Critical Faults (`toast-critical`): Red border and glow (`#ef4444`), stop badge `🛑`, visible for 5.0 s (e.g., `COLLISION_RAPID_INTO_STOCK`, `COLLISION_FIXTURE_CRASH`, `ALARM_OVERTRAVEL`, `TOOL_LIFE_EXCEEDED`).
      - Machining Warnings (`toast-warning`): Amber/orange border and glow (`#f59e0b`), warning badge `⚠`, visible for 3.5 s (e.g., `WARN_CHATTER_DETECTED`, `WARN_TOOL_WEAR_HIGH`, `WARN_STEEP_PLUNGE`, `ROUGH_FINISH_WARN`).
      - Active Smart Protection / ATC Events (`toast-protection`): Cyan/emerald border and glow (`#06b6d4`), shield/lightning badge `🛡️`/`⚡`, visible for 3.0 s (e.g., `SSV_ACTIVE`, `AUTO_ATC_COMPLETE`, `PLANNED_ATC`).
   3. Smart Deduplication & Auto-Dismiss:
      - Triggers pop-up cleanly once when alert value changes; does not re-trigger or flicker every 30 Hz tick.
      - Smoothly scales and fades out after timer expiration.
      - Instantly dismisses when run resets to `IDLE` or when starting a new live run / log analysis.
   4. Verification:
      - `--test-phase5`: PASSED (0 errors).
      - `--test-phase7`: PASSED (0 errors).

- 23-11-2026: Implemented Phase 8 Multi-Tool Roughing & Finishing Cycle (T01 Flat Endmill -> M06 ATC Swap -> T02 Ball-Nose Finishing):
   1. Multi-Tool Registry & Flank Wear Isolation (`simulator/multi_tool.py`):
      - Created `ToolSpec` and `MultiToolManager` dataclasses supporting standard CNC carousel pockets:
        * Pocket 1: `T01` (`ROUGH_FLAT_12MM`): 12.0 mm diameter, 4 flutes, corner radius $r_\varepsilon = 0.8\text{ mm}$, cutting force factor 1.0, wear rate factor 1.15, stage `"ROUGHING"`.
        * Pocket 2: `T02` (`FINISH_BALL_8MM`): 8.0 mm diameter, 4 flutes, corner radius $r_\varepsilon = 4.0\text{ mm}$, cutting force factor 0.85, wear rate factor 0.65, stage `"FINISHING"`.
      - Independent per-tool flank wear and RUL tracking (`wear_by_tool = {1: 0.0, 2: 0.0}`, `rul_by_tool = {1: 240.0, 2: 240.0}`): switching `T01 -> T02` stores `T01` wear and loads `T02` pristine wear (`0.0000 mm`, `240.0 min RUL`); switching back to `T01` restores `T01` accumulated wear.
   2. Phase 8 G-Code Program (`simulator/demo_multitool.nc`):
      - Stage 1: `T01 M06`, `M03 S5000`, rapid clearance, heavy roughing passes in XY plane ($Z = -28.0\text{ cm}$, $a_p = 3.0\text{ mm}$, $F900$).
      - Mid-program ATC swap: Safe retract to $Z = 0.0\text{ cm}$, `M05`, `T02 M06` (emits 54 `TOOL_CHANGE` frames at 30 Hz / 1.8 s duration, triggering `Run_Demo_Scenario(3)` on Unreal, swaps active tool geometry to $r_\varepsilon = 4.0\text{ mm}$ and stage to `"FINISHING"`).
      - Stage 2: `M03 S6000`, rapid to surface, high-precision contour finishing passes ($Z = -28.4\text{ cm}$, $a_p = 0.4\text{ mm}$, $F650$, corner arcs G02), retract to home $(0,0,0,0,0)$, `M05`, `M30`.
   3. Precision Machining Physics Integration (`simulator/precision_physics.py`):
      - Added dynamic corner radius hook `set_tool_corner_radius(radius_mm: float)`.
      - Partitioned roughness samples into `roughing_ra_samples` and `finishing_ra_samples`.
      - In multi-tool machining, final part surface quality QA is determined by the finishing stage:
        $R_{a,\text{kinematic}} = \frac{f_z^2}{32 \cdot r_\varepsilon} \cdot 1000 + 0.35 \cdot \text{vib}$. With $r_\varepsilon = 4.0\text{ mm}$, finishing $R_a$ drops to $0.569\ \mu\text{m} \le 0.8\ \mu\text{m}$ (`PASS`).
   4. Simulator Integration (`simulator/machine_sim.py`):
      - Added G-code parser support for `T<nn>` (tool pre-selection) and `M06` (ATC swap).
      - Synchronized `MultiToolManager` with `PredictiveMaintenanceManager` and `PrecisionPhysicsEngine`.
      - Enriched telemetry row output with `active_tool` (`"T01"` / `"T02"`), `machining_stage` (`"ROUGHING"` / `"FINISHING"`), and `tool_corner_radius_mm`.
      - Implemented `run_phase8_self_test()` and CLI flag `--test-phase8`.
   5. Digital Thread & Web Dashboard Integration (`simulator/digital_thread.py`, `simulator/web_dashboard.py`):
      - Added `"active_tool"` and `"machining_stage"` to `CSV_FIELDNAMES`.
      - Added `m06_tool_changes`, `roughing_time_s`, `finishing_time_s`, `finishing_ra_um`, `finishing_qa`, and `tool_wear_summary` to JSON digital thread summary and console summary box.
      - Added `simulator/demo_multitool.nc (Multi-Tool Rough + Finish)` to interactive program dropdown (`#launch-prog`) and wired live tool/stage indicators in the KPI strip.
   6. Verification:
      - `--test-phase1` through `--test-phase8`: ALL PASSED (0 errors).

- 23-11-2026: Fixed Alert Layout Shift & Redesigned Toast to Bottom-Center Floating Card in web_dashboard.py:
   1. Elimination of Page Layout Shift:
      - Removed full-width layout-pushing top alert banner (`#alert-banner`) between header and KPI strip.
      - Added compact, fixed-height status pill (`#status-pill`) directly inside `<header>` next to the `LIVE STREAMING` badge.
      - Displays `STATUS: NOMINAL` in muted slate (`#1e293b`) when normal, and active alert code in subtle red/amber/cyan pill when active, keeping header height 100% constant and eliminating all layout jumping.
   2. Sleek Bottom-Center Floating Toast Overlay:
      - Relocated toast from center of screen (`top: 62%`) to bottom-center (`position: fixed; bottom: 22px; left: 50%; transform: translateX(-50%); z-index: 9999; pointer-events: none;`).
      - Restrained modern SCADA design: compact pill/card (`max-width: 520px; padding: 10px 18px; border-radius: 8px; background: rgba(15, 23, 42, 0.94); backdrop-filter: blur(8px); border: 1px solid ...;`).
      - Clear single-line title + subtitle per event (e.g. `SSV Chatter Suppression Active` + `Modulating spindle RPM ±10% at 2 Hz to stabilize cut`).
      - Reserved red strictly for real faults, amber for warnings, cyan/emerald for active protections.
      - Auto-dismisses smoothly after 3.0 seconds, clearing immediately on `IDLE` or new run trigger.
   3. Verification:
      - `--test-phase5`: PASSED (0 errors).
      - `--test-phase7`: PASSED (0 errors).

- 23-11-2026: Fixed JavaScript Update Loop & Null-Safe DOM Access in web_dashboard.py:
   1. JavaScript Syntax Error Resolution:
      - Removed duplicate/stray closing block `desc: alertStr, duration: 3500 }; }` after `parseAlertDetails` that caused a browser script parse failure (`SyntaxError: Unexpected token ':'`).
      - Validated entire inline JavaScript block via `node --check` with 0 syntax errors.
   2. DOM Alignment & Null-Safe Mutators:
      - Added `<span id="headerAlertPill">` inside `#status-pill` so all DOM ID lookups (`status-pill`, `headerAlertPill`, toast elements, KPI cards) resolve cleanly (0 missing IDs).
      - Introduced null-safe helper setters `getEl(id)`, `setText(id, val)`, `setStyle(id, prop, val)`, and `setClass(id, className)`.
      - Wrapped `/api/live` polling, `updateUI(c)`, and `renderCharts(history)` in safe `try / catch` blocks to prevent missing DOM elements or transient network drops from breaking live telemetry.
   3. 30 Hz Telemetry & Connection Status Indicator:
      - Configured polling interval to 33 ms (`30 Hz`), dynamically updating `#conn-status` (`Connected (30 Hz)` in live mode, `Disconnected` on network drop).
   4. Verification:
      - `--test-phase5`: PASSED (0 errors).
      - `--test-phase7`: PASSED (0 errors).

- 23-11-2026: Implemented Phase 8 Multi-Tool Roughing & Finishing Cycle (T01 Flat Endmill -> M06 ATC Swap -> T02 Ball-Nose Finishing):
   1. Multi-Tool Registry & Flank Wear Isolation (`simulator/multi_tool.py`):
      - Created `ToolSpec` and `MultiToolManager` dataclasses supporting standard CNC carousel pockets:
        * Pocket 1: `T01` (`ROUGH_FLAT_12MM`): 12.0 mm diameter, 4 flutes, corner radius $r_\varepsilon = 0.8\text{ mm}$, cutting force factor 1.0, wear rate factor 1.15, stage `"ROUGHING"`.
        * Pocket 2: `T02` (`FINISH_BALL_8MM`): 8.0 mm diameter, 4 flutes, corner radius $r_\varepsilon = 4.0\text{ mm}$, cutting force factor 0.85, wear rate factor 0.65, stage `"FINISHING"`.
      - Independent per-tool flank wear and RUL tracking (`wear_by_tool = {1: 0.0, 2: 0.0}`, `rul_by_tool = {1: 240.0, 2: 240.0}`): switching `T01 -> T02` stores `T01` wear and loads `T02` pristine wear (`0.0000 mm`, `240.0 min RUL`); switching back to `T01` restores `T01` accumulated wear.
   2. Phase 8 G-Code Program (`simulator/demo_multitool.nc`):
      - Stage 1: `T01 M06`, `M03 S5000`, rapid clearance, heavy roughing passes in XY plane ($Z = -28.0\text{ cm}$, $a_p = 3.0\text{ mm}$, $F900$).
      - Mid-program ATC swap: Safe retract to $Z = 0.0\text{ cm}$, `M05`, `T02 M06` (emits 54 `TOOL_CHANGE` frames at 30 Hz / 1.8 s duration, triggering `Run_Demo_Scenario(3)` on Unreal, swaps active tool geometry to $r_\varepsilon = 4.0\text{ mm}$ and stage to `"FINISHING"`).
      - Stage 2: `M03 S6000`, rapid to surface, high-precision contour finishing passes ($Z = -28.4\text{ cm}$, $a_p = 0.4\text{ mm}$, $F650$, corner arcs G02), retract to home $(0,0,0,0,0)$, `M05`, `M30`.
   3. Precision Machining Physics Integration (`simulator/precision_physics.py`):
      - Added dynamic corner radius hook `set_tool_corner_radius(radius_mm: float)`.
      - Partitioned roughness samples into `roughing_ra_samples` and `finishing_ra_samples`.
      - In multi-tool machining, final part surface quality QA is determined by the finishing stage:
        $R_{a,\text{kinematic}} = \frac{f_z^2}{32 \cdot r_\varepsilon} \cdot 1000 + 0.35 \cdot \text{vib}$. With $r_\varepsilon = 4.0\text{ mm}$, finishing $R_a$ drops to $0.569\ \mu\text{m} \le 0.8\ \mu\text{m}$ (`PASS`).
   4. Simulator Integration (`simulator/machine_sim.py`):
      - Added G-code parser support for `T<nn>` (tool pre-selection) and `M06` (ATC swap).
      - Synchronized `MultiToolManager` with `PredictiveMaintenanceManager` and `PrecisionPhysicsEngine`.
      - Enriched telemetry row output with `active_tool` (`"T01"` / `"T02"`), `machining_stage` (`"ROUGHING"` / `"FINISHING"`), and `tool_corner_radius_mm`.
      - Implemented `run_phase8_self_test()` and CLI flag `--test-phase8`.
   5. Digital Thread & Web Dashboard Integration (`simulator/digital_thread.py`, `simulator/web_dashboard.py`):
      - Added `"active_tool"` and `"machining_stage"` to `CSV_FIELDNAMES`.
      - Added `m06_tool_changes`, `roughing_time_s`, `finishing_time_s`, `finishing_ra_um`, `finishing_qa`, and `tool_wear_summary` to JSON digital thread summary and console summary box.
      - Added `simulator/demo_multitool.nc (Multi-Tool Rough + Finish)` to interactive program dropdown (`#launch-prog`) and wired live tool/stage indicators in the KPI strip.
   6. Verification:
      - `--test-phase1` through `--test-phase8`: ALL PASSED (0 errors).

- 24-11-2026: Added CNC Control Pendant & Storage Tray (Pendant_body, Pendant_storage) to BP_VF2TR_Machine:
   1. Asset Registry Discovery:
      - Located `Pendant_body`: `/Game/CNC_Components/Pendant_body.Pendant_body` (StaticMesh)
      - Located `Pendant_storage`: `/Game/CNC_Components/Pendant_storage.Pendant_storage` (StaticMesh)
   2. Blueprint Attachment & Hierarchy Alignment:
      - Attached both `StaticMeshComponent`s (`Pendant_body` and `Pendant_storage`) to `Machine_Orient` (exact parent of enclosure mesh `37-0400-DEF-main`).
      - Applied identical transform matching CAD world origin alignment:
        * Relative Location: `(0.0, 0.0, 0.0)`
        * Relative Rotation: `(Pitch=0.0, Yaw=0.0, Roll=0.0)`
        * Relative Scale3D: `(1.0, 1.0, 1.0)`
      - Configured `CollisionProfileName = "NoCollision"` on both components in the Blueprint template and placed level actor `BP_VF2TR_Machine_C_2`.
   3. Verification & Level Synchronization:
      - Level Outliner checked: 0 loose Pendant actors in `/Game/L_CNC_Machine`.
      - Blueprint compilation: `BP_VF2TR_Machine` status `BS_UP_TO_DATE` with 0 errors and 0 warnings.
      - Level `/Game/L_CNC_Machine` saved clean.
      - Verified Phase 1–8 Python test suite: `--test-phase7` and `--test-phase8` passed with 0 errors.

- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 0 & Step 1 - Body Panels):
   1. Mandatory Backup & Slot Inspection:
      - Full Content backup created at `UnrealProject/Content_Backup_PrePBR` (542 files, 330.68 MB).
      - Inspected material slots across all Haas VF-2TR StaticMesh components:
        * `37-0400-DEF-main`: 6 slots (`mat_6`, `mat_7`, `mat_4`, `mat_1`, `mat_17`, `mat_18`).
        * `37-0400-LEFT_DOOR` / `RIGHT_DOOR`: 3 slots each (`mat_21` glass/tint, `mat_2` frame, `mat_7` body).
        * `37-0400-SIDE_DOORS-main`: 3 slots (`mat_14` frame, `mat_1` panel, `mat_20` glass window opening).
        * `Pendant_body`: 4 slots (`mat_4`, `mat_17`, `mat_23`, `mat_22`).
        * `Pendant_storage`: 2 slots (`mat_17`, `mat_2`).
        * `TR_Body_Working_LowPoly`: 19 slots; `TR_Trunnion_Working_LowPoly`: 8 slots.
        * `37-0281-DEF` (Table): 6 slots; `37-2091-DEF-4` (Spindle Head): 9 slots; `37-4938-DEF` (Column): 4 slots.
   2. Master PBR Material & Material Instances:
      - Created `/Game/Materials/Haas_PBR/M_Haas_Master`: standard Lit PBR with parameters `BaseColor` (Vector), `Roughness` (Scalar, default 0.42), `Metallic` (Scalar, default 0.0), and `EmissiveColor` (Vector, default black).
      - Created `/Game/Materials/Haas_PBR/MI_Haas_Body_LightGrey`: `BaseColor = #D5D7D9` (Linear `0.663, 0.677, 0.692`), `Roughness = 0.42`, `Metallic = 0.0`.
      - Created `/Game/Materials/Haas_PBR/MI_Haas_Body_DarkSkirt`: `BaseColor = #4A4E52` (Linear `0.069, 0.077, 0.086`), `Roughness = 0.42`, `Metallic = 0.0`.
   3. Applied Part Group 1 (Body Panels):
      - `37-0400-DEF-main`: Slots 0, 1, 2, 4, 5 set to `MI_Haas_Body_LightGrey`; Slot 3 (`mat_1` lower skirt) set to `MI_Haas_Body_DarkSkirt`.
      - `10000064525_defeature`: Slot 0 set to `MI_Haas_Body_LightGrey`.
      - `AIR-CABIN_CLOSED`: Slots 0 and 1 set to `MI_Haas_Body_LightGrey`.
      - `ELECTIRCAL_CABINET_DOOR_CLOSED`: Slots 2, 3, 4, 5 set to `MI_Haas_Body_LightGrey` (Slot 0 caution plate and Slot 1 latch left untouched).
      - `37-0400-SIDE_DOORS-main`: Slots 0 and 1 set to `MI_Haas_Body_LightGrey` (Slot 2 window opening left untouched).
   4. Verification:
      - Saved modified assets and level `/Game/L_CNC_Machine` cleanly with 0 errors and 0 warnings.
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.

- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 2 - Part Group 2: Door Frames & Grab Handles):
   1. Material Instances Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_DoorFrame` (parent `M_Haas_Master`): `BaseColor = #4D5156` (Linear `0.0742, 0.0823, 0.0931`), `Roughness = 0.45`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_DoorHandle` (parent `M_Haas_Master`): `BaseColor = #B8BDC2` (Linear `0.4793, 0.5089, 0.5395`), `Roughness = 0.28`, `Metallic = 1.0`.
   2. Applied to Part Group 2 Meshes:
      - `37-0400-LEFT_DOOR`: Slot 1 (`mat_2` handle/latch) set to `MI_Haas_DoorHandle`; Slot 2 (`mat_7` body/frame) set to `MI_Haas_DoorFrame`; Slot 0 (`mat_21` glass) left untouched.
      - `37-0400-RIGHT_DOOR`: Slot 1 (`mat_2` handle/latch) set to `MI_Haas_DoorHandle`; Slot 2 (`mat_7` body/frame) set to `MI_Haas_DoorFrame`; Slot 0 (`mat_21` glass) left untouched.
      - `37-0400-SIDE_DOORS-main`: Slot 0 (`mat_14` frame) set to `MI_Haas_DoorFrame`; Slot 1 kept as `MI_Haas_Body_LightGrey`; Slot 2 kept as `WorldGridMaterial`.
   3. Verification:
      - StaticMeshes and level `/Game/L_CNC_Machine` saved clean (0 errors, 0 warnings).
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.

- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 3 - Part Group 3: Structural Castings):
   1. Inspection & Candidate Meshes:
      - Column: `37-4938-DEF` (4 slots)
      - Base: `VF2_01_Base` (6 slots)
      - Saddle: `37-0059-DEF` (2 slots)
      - Leveling Pads: Not imported in project (cosmetic, confirmed via AGENTS.md)
      - Exclusions Confirmed: `37-2091-DEF-4` (Spindle Head), `37-0281-DEF` (Table), and trunnion meshes left untouched.
   2. Material Instance Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_Casting` (parent `M_Haas_Master`): `BaseColor = #3B3F44` (Linear `0.0437, 0.0497, 0.0578`), `Roughness = 0.58`, `Metallic = 0.0`.
   3. Applied to Structural Castings:
      - `37-4938-DEF` (Column): Slots 0, 1, 2, 3 assigned `MI_Haas_Casting`.
      - `VF2_01_Base` (Base): Slots 0, 1, 2, 3, 4, 5 assigned `MI_Haas_Casting`.
      - `37-0059-DEF` (Saddle): Slots 0, 1 assigned `MI_Haas_Casting`.
   4. Verification:
      - All 12 casting slots updated and saved clean (0 errors, 0 warnings).
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.
      - Level `/Game/L_CNC_Machine` saved clean.

- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 5 - Part Group 5: TR160 Trunnion Table & Rotary Parts):
   1. Inspection & Candidate Meshes:
      - Trunnion Body Housing: `TR_Body_Working_LowPoly` (19 slots) and `TR_Body_PositionTest` (19 slots).
      - Trunnion A-Axis Bridge / Platter Mount: `TR_Trunnion_Working_LowPoly` (8 slots).
      - Precision Rotary Platter Meshes: `160mm_Standard_Platter` (3 slots), `160mm_Standard_Platter_Corrected` (3 slots), `250mm_Optional_Platter` (5 slots).
      - Exclusions Confirmed: `37-0281-DEF` (T-slot Table) verified untouched (`WorldGridMaterial` on all 6 slots, reserved for Part Group 6); `37-2091-DEF-4` and all Part Group 1–4 meshes intact.
   2. Material Instances Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_Trunnion_Body` (parent `M_Haas_Master`): `BaseColor = #2A2D32` (Linear `0.0232, 0.0262, 0.0319`), `Roughness = 0.38`, `Metallic = 1.0` (for dark anodized/painted A-axis trunnion bridge/housing).
      - `/Game/Materials/Haas_PBR/MI_Haas_Trunnion_Platter` (parent `M_Haas_Master`): `BaseColor = #C2C7CC` (Linear `0.5395, 0.5711, 0.6038`), `Roughness = 0.22`, `Metallic = 1.0` (for bare precision-ground C-axis rotary platter and machined faces).
   3. Applied to Part Group 5 Meshes:
      - `TR_Body_Working_LowPoly` (19 slots):
        * Slots 0..16, 18 (dark anodized body casting) -> `MI_Haas_Trunnion_Body`
        * Slot 17 (`mat_5` Haas White Logo Decal) -> Left untouched (`WorldGridMaterial`) for Part Group 10
      - `TR_Body_PositionTest` (19 slots):
        * Slots 0..16, 18 -> `MI_Haas_Trunnion_Body`
        * Slot 17 (`mat_5` Haas White Logo Decal) -> Left untouched (`WorldGridMaterial`) for Part Group 10
      - `TR_Trunnion_Working_LowPoly` (8 slots):
        * Slot 0 (`mat_28` ground platter interface) -> `MI_Haas_Trunnion_Platter`
        * Slots 1..6 (`mat_26`, `mat_38`, `mat_52`, `mat_53`, `mat_54`, `mat_41` cast A-axis bridge) -> `MI_Haas_Trunnion_Body`
        * Slot 7 (`mat_17` precision ground steel mount/bearing ring) -> `MI_Haas_Trunnion_Platter`
      - `160mm_Standard_Platter` (3 slots):
        * Slots 0, 1, 2 (`mat_28`, `mat_13`, `mat_55` ground platter body/slots) -> `MI_Haas_Trunnion_Platter`
      - `160mm_Standard_Platter_Corrected` (3 slots):
        * Slots 0, 1, 2 -> `MI_Haas_Trunnion_Platter`
      - `250mm_Optional_Platter` (5 slots):
        * Slots 0, 1, 2, 3, 4 -> `MI_Haas_Trunnion_Platter`
- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 6 - Part Group 6: Machine T-Slot Table):
   1. Inspection & Candidate Meshes:
      - T-Slot Machine Table: `37-0281-DEF` (6 slots).
      - Asset Search: Verified `37-0281-DEF` is the sole table asset in `/Game/` (`TABLE_VF-2*` is represented by this mesh).
      - Geometry & Section Breakdown:
        * Slot 0 (`mat_17`, 9,417 tris, Y span 5.42 cm): Precision-ground steel top bed surface.
        * Slot 1 (`mat_2`, 149,134 tris, Y span 18.93 cm): Precision-ground steel table bed and T-slot channels.
        * Slot 2 (`mat_4`, 11,426 tris): Under-table saddle mounting interface and linear guide blocks.
        * Slot 3 (`mat_6`, 25,717 tris): Table perimeter coolant drainage trough and collection channels.
        * Slot 4 (`mat_1`, 30,573 tris, X span 239.11 cm): Table side skirts and telescoping way cover wiper wings.
        * Slot 5 (`mat_7`, 10,109 tris): Table outer side skirts and cast side flanges.
   2. Material Instances Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_Table_Steel` (parent `M_Haas_Master`): `BaseColor = #B5BBC0` (Linear `0.4621, 0.4969, 0.5271`), `Roughness = 0.25`, `Metallic = 1.0` (precision-ground steel table bed and machined faces).
      - `/Game/Materials/Haas_PBR/MI_Haas_Table_TSlot` (parent `M_Haas_Master`): `BaseColor = #3A3E42` (Linear `0.0423, 0.0482, 0.0545`), `Roughness = 0.35`, `Metallic = 1.0` (recessed T-slot drainage channels, side skirts, and way cover skirts).
   3. Applied to Part Group 6 Meshes:
      - `37-0281-DEF` (6 slots):
        * Slot 0 (`mat_17` top ground bed surface) -> `MI_Haas_Table_Steel`
        * Slot 1 (`mat_2` machined bed & T-slots) -> `MI_Haas_Table_Steel`
        * Slot 2 (`mat_4` under-table saddle mounting interface) -> `MI_Haas_Table_TSlot`
        * Slot 3 (`mat_6` perimeter coolant drainage trough) -> `MI_Haas_Table_TSlot`
        * Slot 4 (`mat_1` table side skirts & way cover wings) -> `MI_Haas_Table_TSlot`
        * Slot 5 (`mat_7` table cast side flanges) -> `MI_Haas_Table_TSlot`
   4. Exclusions & Safety Verification:
      - Confirmed `Pendant_body`, `Pendant_storage`, door glass, trunnion, spindle head, and all Part Group 1–5 meshes left completely untouched.
- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 7 - Part Group 7: Control Pendant & Storage Tray):
   1. Inspection & Candidate Meshes:
      - Control Pendant Body: `Pendant_body` (4 slots).
        * Slot 0 (`mat_4`, 52,487 tris): Keypad, pushbuttons, jog dial, and controls faceplate ($X \in [110.4, 130.1]$, $Y \in [-222.1, -138.3]$, $Z \in [237.0, 246.2]$ cm).
        * Slot 1 (`mat_17`, 6,084 tris): Main light-grey pendant outer enclosure ($X \in [108.0, 192.8]$, $Y \in [-228.2, -132.4]$, $Z \in [223.7, 244.0]$ cm).
        * Slot 2 (`mat_23`, 2,262 tris): Dark screen bezel and panel surround frame ($X \in [112.4, 190.5]$, $Y \in [-239.5, -138.3]$, $Z \in [226.0, 239.3]$ cm).
        * Slot 3 (`mat_22`, 2,393 tris): Planar glossy LCD display screen ($X \in [108.4, 192.4]$, $Y \in [-225.7, -132.6]$, $Z = 237.48$ cm, depth span 0.00 cm).
      - Storage Tray: `Pendant_storage` (2 slots).
        * Slot 0 (`mat_17`, 92,421 tris): Main light-grey storage tray housing.
        * Slot 1 (`mat_2`, 2,045 tris): Dark edge trim / rubber liner.
   2. Material Instances Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Housing` (parent `M_Haas_Master`): `BaseColor = #D2D5D8` (Linear `0.6445, 0.6654, 0.6867`), `Roughness = 0.38`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Bezel` (parent `M_Haas_Master`): `BaseColor = #2B2F34` (Linear `0.0242, 0.0284, 0.0343`), `Roughness = 0.35`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Screen` (parent `M_Haas_Master`): `BaseColor = #18202C` (Linear `0.0091, 0.0144, 0.0252`), `Roughness = 0.12`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Button_Red` (parent `M_Haas_Master`): `BaseColor = #C8102E` (Linear `0.5776, 0.0052, 0.0273`), `Roughness = 0.32`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Button_Green` (parent `M_Haas_Master`): `BaseColor = #1E8E3E` (Linear `0.0130, 0.2705, 0.0482`), `Roughness = 0.32`, `Metallic = 0.0`.
   3. Applied to Part Group 7 Meshes:
      - `Pendant_body` (4 slots):
        * Slot 0 (`mat_4` keypad / buttons) -> `MI_Haas_Pendant_Bezel`
        * Slot 1 (`mat_17` main housing) -> `MI_Haas_Pendant_Housing`
        * Slot 2 (`mat_23` screen bezel / surround) -> `MI_Haas_Pendant_Bezel`
        * Slot 3 (`mat_22` flat LCD screen) -> `MI_Haas_Pendant_Screen`
      - `Pendant_storage` (2 slots):
        * Slot 0 (`mat_17` main tray body) -> `MI_Haas_Pendant_Housing`
        * Slot 1 (`mat_2` dark edge trim) -> `MI_Haas_Pendant_Bezel`
   4. Exclusions & Safety Verification:
      - Door glass, interior sheet metal, table, spindle, rotary trunnion, and all Part Group 1–6 meshes verified intact.
      - StaticMesh assets saved clean (0 errors, 0 warnings).
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.
      - Level `/Game/L_CNC_Machine` saved clean.
- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 8 - Part Group 8: Operator Safety Window Glass):
   1. Inspection & Candidate Meshes:
      - Front Left Door: `37-0400-LEFT_DOOR` (3 slots). Confirmed `Slot 0 [mat_21]` (231,252 tris, $X \in [-10.4, -4.8]$, $Y \in [-130.1, -71.3]$, $Z \in [186.8, 212.5]$ cm) is the transparent front operator window pane.
      - Front Right Door: `37-0400-RIGHT_DOOR` (3 slots). Confirmed `Slot 0 [mat_21]` (130,032 tris, $X \in [4.8, 10.4]$, $Y \in [-130.1, -71.3]$, $Z \in [194.4, 212.5]$ cm) is the transparent front operator window pane.
      - Side Service Doors: `37-0400-SIDE_DOORS-main` (3 slots). Confirmed `Slot 2 [mat_20]` (544 tris, $X \in [-201.8, 201.8]$, $Y \in [-326.4, -163.3]$, $Z \in [21.8, 159.5]$ cm) is the side observation window glass pane.
      - All other slots on those three meshes preserved intact with Part Group 1 & 2 materials (`MI_Haas_DoorHandle`, `MI_Haas_DoorFrame`, `MI_Haas_Body_LightGrey`).
   2. Translucent Glass Master Material & Material Instance Created:
      - `/Game/Materials/Haas_PBR/M_Haas_Glass`: Translucent master material with `BlendMode = BLEND_Translucent`, `TranslucencyLightingMode = TLM_Surface`, `two_sided = True`. Parameters: `BaseColor` (Vector), `Opacity` (Scalar), `Roughness` (Scalar), `Metallic` (Scalar), `Specular` (Scalar).
      - `/Game/Materials/Haas_PBR/MI_Haas_WindowGlass` (parent `M_Haas_Glass`): `BaseColor = #DCE8E6` (Linear `0.7157, 0.8070, 0.7913`), `Opacity = 0.18`, `Roughness = 0.06`, `Metallic = 0.0`, `Specular = 0.85` (clear safety glass with subtle industrial tint and specular highlights).
   3. Applied to Part Group 8 Window Slots:
      - `37-0400-LEFT_DOOR`: `Slot 0 [mat_21]` -> `MI_Haas_WindowGlass` (Slots 1 & 2 kept as `MI_Haas_DoorHandle` & `MI_Haas_DoorFrame`).
      - `37-0400-RIGHT_DOOR`: `Slot 0 [mat_21]` -> `MI_Haas_WindowGlass` (Slots 1 & 2 kept as `MI_Haas_DoorHandle` & `MI_Haas_DoorFrame`).
      - `37-0400-SIDE_DOORS-main`: `Slot 2 [mat_20]` -> `MI_Haas_WindowGlass` (Slots 0 & 1 kept as `MI_Haas_DoorFrame` & `MI_Haas_Body_LightGrey`).
   4. Exclusions & Safety Verification:
      - Confirmed interior sheet metal, pendant, table bed, spindle head, trunnion, and all Part Group 1–7 meshes remain untouched.
      - StaticMesh assets saved clean (0 errors, 0 warnings).
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.
      - Level `/Game/L_CNC_Machine` saved clean.
- 24-11-2026: Haas VF-2TR Realistic PBR Visual Upgrade (Step 9 - Part Group 9: Interior Sheet Metal, Way Covers & SMTC/ATC Arms):
   1. Inspection & Candidate Meshes:
      - Project-wide scan identified all remaining non-decal meshes with `WorldGridMaterial` slots:
        * Chip conveyor brackets: `CONV-HOLDER-VF-SM` (Slot 0 `mat_17`) and `CONV-SHELF-VF-SM` (Slot 0 `mat_22`).
        * Chip chute deflector: `10000095056_defeature` (Slots 0 & 1 `mat_34`, `mat_26`).
        * Enclosure exhaust mist extraction system: `ENCLOSURE_EXHAUST_SYSTEM` (5 slots).
        * Side-mount tool changer (SMTC): `37-3531-DEF` (7 slots).
        * SMTC double-arm tool changer: `37-3531-ARM-DEF_001` (8 slots) and `37-3531-ARM-DEF` (8 slots).
        * Umbrella tool changer carousel: `37-2104-DEF` (8 slots).
        * Rear electrical cabinet latch: `ELECTIRCAL_CABINET_DOOR_CLOSED` (Slot 1 `mat_2`).
      - Confirmed only 4 slots across the entire project were reserved for Part Group 10 decals:
        * `TR_Body_PositionTest` (Slot 17 `mat_5` Haas white logo)
        * `TR_Body_Working_LowPoly` (Slot 17 `mat_5` Haas white logo)
        * `ELECTIRCAL_CABINET_DOOR_CLOSED` (Slot 0 `mat_19` caution warning plate)
        * `37-2091-DEF-4` (Slot 5 `mat_12` Haas red logo)
   2. Material Instances Created:
      - `/Game/Materials/Haas_PBR/MI_Haas_Stainless_Sheet` (parent `M_Haas_Master`): `BaseColor = #BCC2C7` (Linear `0.5029, 0.5395, 0.5711`), `Roughness = 0.32`, `Metallic = 1.0` (bare stainless telescopic way covers, chip chutes/shelves, and SMTC gripper hardware).
      - `/Game/Materials/Haas_PBR/MI_Haas_Interior_Wall` (parent `M_Haas_Master`): `BaseColor = #505459` (Linear `0.0802, 0.0887, 0.0999`), `Roughness = 0.48`, `Metallic = 0.0` (painted dark-grey interior splash guards, brackets, and arm housings).
   3. Applied to Part Group 9 Meshes:
      - `CONV-HOLDER-VF-SM`: Slot 0 -> `MI_Haas_Stainless_Sheet`.
      - `CONV-SHELF-VF-SM`: Slot 0 -> `MI_Haas_Stainless_Sheet`.
      - `10000095056_defeature`: Slots 0, 1 -> `MI_Haas_Stainless_Sheet`.
      - `ENCLOSURE_EXHAUST_SYSTEM`: Slots 0..3 -> `MI_Haas_Interior_Wall`, Slot 4 -> `MI_Haas_Stainless_Sheet`.
      - `37-3531-DEF`: Slots 0..2 -> `MI_Haas_Interior_Wall`, Slots 3..6 -> `MI_Haas_Stainless_Sheet`.
      - `37-3531-ARM-DEF_001`: Slots 0, 2 -> `MI_Haas_Interior_Wall`, Slots 1, 3..7 -> `MI_Haas_Stainless_Sheet`.
      - `37-3531-ARM-DEF`: Slots 0, 2 -> `MI_Haas_Interior_Wall`, Slots 1, 3..7 -> `MI_Haas_Stainless_Sheet`.
      - `37-2104-DEF`: Slots 0, 1, 2, 7 -> `MI_Haas_Interior_Wall`, Slots 3, 4, 5, 6 -> `MI_Haas_Stainless_Sheet`.
      - `ELECTIRCAL_CABINET_DOOR_CLOSED`: Slot 1 -> `MI_Haas_Stainless_Sheet` (Slot 0 caution plate kept as `WorldGridMaterial`).
   4. Exclusions & Safety Verification:
      - Exactly 4 `WorldGridMaterial` slots remained project-wide (all Part Group 10 decals).
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.
      - Level `/Game/L_CNC_Machine` saved clean.
      - Python digital twin test suite: `--test-phase7` and `--test-phase8` passed with 0 errors.

- 24-11-2026: Haas VF-2TR PBR Visual Refinement (Enclosure Off-White & VF 2 Logo, Pendant Body Partitioning & Storage Tray):
   1. Material Instances Created / Updated:
      - `/Game/Materials/Haas_PBR/MI_Haas_Body_LightGrey` (parent `M_Haas_Master`): Updated to industrial mixed off-white `BaseColor = #C2C5C8` (Linear `0.5395, 0.5520, 0.5841`), `Roughness = 0.48`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Housing` (parent `M_Haas_Master`): Updated to matching off-white `BaseColor = #C2C5C8` (Linear `0.5395, 0.5520, 0.5841`), `Roughness = 0.45`, `Metallic = 0.0`.
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Storage` (parent `M_Haas_Master`): Created `BaseColor = #8E9399` (Linear `0.2674, 0.2862, 0.3106`), `Roughness = 0.42`, `Metallic = 0.0` (dedicated storage tray finish).
      - `/Game/Materials/Haas_PBR/MI_Haas_Pendant_Inlay` (parent `M_Haas_Master`): Created `BaseColor = #C4C8CC` (Linear `0.5520, 0.5756, 0.6038`), `Roughness = 0.28`, `Metallic = 0.15` (precision satin-metal jog dial and inlay trim).
   2. Applied to Main Enclosure (`37-0400-DEF-main`):
      - Slot 0 [mat_6] (255,372 tris, main outer body) -> `MI_Haas_Body_LightGrey` (#C2C5C8)
      - Slot 1 [mat_7] (23,299 tris, inner frame) -> `MI_Haas_Body_LightGrey` (#C2C5C8)
      - Slot 2 [mat_4] (5,120 tris, upper-left branding zone & numeral 2) -> `MI_Haas_Body_DarkSkirt` (#4A4E52)
      - Slot 3 [mat_1] (94 tris, lower dark skirt) -> `MI_Haas_Body_DarkSkirt` (#4A4E52)
      - Slot 4 [mat_17] (738 tris, center top trim) -> `MI_Haas_Body_LightGrey` (#C2C5C8)
      - Slot 5 [mat_18] (368 tris, rectangular VF logo backing badge plate) -> `MI_Haas_Accent_Red` (#C8102E)
   3. Applied to Control Storage Tray (`Pendant_storage`):
      - Slot 0 [mat_17] (92,421 tris, main tray housing) -> `MI_Haas_Pendant_Storage` (#8E9399)
      - Slot 1 [mat_2] (2,045 tris, dark perimeter trim) -> `MI_Haas_Pendant_Bezel` (#2B2F34)
   4. GeometryScript Partitioning & Application to Pendant Body (`Pendant_body`):
      - Repartitioned `Slot 0 [mat_4]` (52,487 triangles) by spatial components into distinct functional slots without modifying mesh bounds, pivot, origin, or vertices:
        * Slot 0 [mat_jog_dial] (49,868 tris, circular handwheel knob) -> `MI_Haas_Pendant_Inlay` (#C4C8CC)
        * Slot 1 [mat_housing] (6,084 tris, housing shell) -> `MI_Haas_Pendant_Housing` (#C2C5C8)
        * Slot 2 [mat_bezel] (2,262 tris, screen surround frame) -> `MI_Haas_Pendant_Bezel` (#2B2F34)
        * Slot 3 [mat_screen] (2,393 tris, LCD screen) -> `MI_Haas_Pendant_Screen` (#18202C)
        * Slot 4 [mat_btn_red] (1,865 tris: HAAS top logo plate [1,111 tris] + upper red E-Stop button [754 tris]) -> `MI_Haas_Button_Red` (#C8102E)
        * Slot 5 [mat_btn_green] (754 tris, lower green Cycle Start button) -> `MI_Haas_Button_Green` (#1E8E3E)
      - Verified mesh bounding box: origin `(150.413105, -185.942963, 234.937057)` and extent `(42.369884, 53.548325, 11.244614)` remain 100.00% identical.
   5. Safety, Verification & Digital Twin Tests:
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE`.
      - Level `/Game/L_CNC_Machine` saved clean and viewports invalidated.
      - Python digital twin test suite: `python -m simulator.machine_sim --test-phase7` and `python -m simulator.machine_sim --test-phase8` passed with 0 errors.

- 24-11-2026: Haas VF-2TR 3D Sound Effects Upgrade (Step 2 - 3D Spatial Audio Wiring & Automation):
   1. Spatial Sound Attenuation Asset (`/Game/Audio/CNC_SFX/SA_CNC_Machine`):
      - Created `SoundAttenuation` asset with shop-floor spatialization parameters:
        * `bAttenuate = True`, `bSpatialize = True`
        * `InnerRadius = 300.0 cm`, `FalloffDistance = 2200.0 cm` (Natural 3D perspective across all Overview, Spindle, and Trunnion camera views without audio dropping out at overview range).
   2. 7 Spatialized AudioComponents in `BP_VF2TR_Machine`:
      - `Audio_Spindle` (parent `37-2091-DEF-4`, Sound: `SFX_Spindle_Loop`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_Servo` (parent `37-0281-DEF`, Sound: `SFX_Servo_Loop`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_Cutting` (parent `ChipSpark_FX`, Sound: `SFX_Cutting_Loop`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_Coolant` (parent `HAAS-P-COOL`, Sound: `SFX_Coolant_Loop`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_Door` (parent `37-0400-LEFT_DOOR`, Sound: `SFX_Door_Slide`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_ATC` (parent `37-3531-DEF`, Sound: `SFX_ATC_Swap`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
      - `Audio_Alarm` (parent `37-2091-DEF-4`, Sound: `SFX_Alarm_Buzzer`, Attenuation: `SA_CNC_Machine`, `bAutoActivate = False`)
   3. Single Real-Time Audio Function (`Update_CNC_Audio`):
      - `Audio_Spindle`: Plays when `Spindle_RPM > 10.0` and `Machine_State != "ALARM"`, dynamic pitch shifting via `Pitch = Clamp(Spindle_RPM / 5000.0, 0.45, 2.2)`, Volume = 0.75; stops otherwise.
      - `Audio_Cutting`: Plays when `Machine_State == "CUT"` and `Machine_State != "ALARM"`, Volume = 0.65; stops otherwise.
      - `Audio_Coolant`: Plays when `(Machine_State == "CUT" OR Nozzle_Manual_Aim)` and `Machine_State != "ALARM"`, Volume = 0.50; stops otherwise.
      - `Audio_Alarm`: Plays when `Machine_State == "ALARM"` OR `AI_Alarm`, Volume = 0.65; stops otherwise.
      - `Audio_Servo`: Plays when `NOT Axes_In_Position` and `Machine_State != "ALARM"`, Volume = 0.55; stops otherwise.
      - Non-repeating play guard: branches on `IsPlaying()` so looping tracks do not restart from sample 0 every tick.
   4. Execution Hooks & Interactive Triggers:
      - `Set_Signals`: Spliced `Update_CNC_Audio` before `K2Node_FunctionResult_0` (Return Node) so live telemetry streams immediately update audio parameters every frame.
      - `Event Tick`: Wired `Update_CNC_Audio` to the terminal pin of `Update_Cutting_FX` in `EventGraph` so standalone Simulate/Play mode updates audio at full frame rate.
      - Door Slide: Wired `Audio_Door -> Play()` in `Toggle_Cabin()` (triggered by the `C` key and UI buttons).
      - ATC Swap: Wired `Audio_ATC -> Play()` in `Trigger_Tool_Change()` (triggered during Scenario 3 Tool Change and G-code M06 swaps).
      - Scenario 1 (IDLE / RESET): Spliced `Stop_All_CNC_Audio()` into `Deactivate_Cutting_FX` (called on reset), halting all looping audio components.
   5. Safety, Verification & Digital Twin Tests:
      - `BP_VF2TR_Machine` compile status: `BS_UP_TO_DATE` (0 errors, 0 warnings).
      - Level `/Game/L_CNC_Machine` saved cleanly.
      - Regression verification: `python -m simulator.machine_sim --test-phase7` and `python -m simulator.machine_sim --test-phase8` both passed with 0 errors.

- 24-11-2026: Web SCADA Dashboard One-Click Showcase Presets Bar (`simulator/web_dashboard.py`):
   1. Live Run Launcher One-Click Showcase Bar:
      - Added a clean preset quick-launch bar (`.preset-bar-row`) with 4 styled buttons inside the Interactive Live Run Launcher panel:
        * `1. Safety Crash Guard` (Red `#ef4444`): `test_crash.nc`, `STEEL_4140`, open-loop baseline (all optimization checkboxes unchecked).
        * `2. Uncompensated Chatter (7A)` (Amber `#f59e0b`): `demo_cut.nc`, `STEEL_4140`, open-loop baseline.
        * `3. Auto-ATC Recovery (Ph 3)` (Purple `#a855f7`): `demo_cut.nc`, `STEEL_4140`, `Adaptive Feed = ON`, `Auto-ATC = ON`, `initial_wear = 0.298 mm`.
        * `4. Multi-Tool Precision (Ph 8)` (Cyan `#06b6d4`): `demo_multitool.nc`, `STEEL_4140`, `Adaptive Feed = ON`, `Auto-ATC = ON`, `SSV Chatter = ON`, `Thermal Comp = ON`, `target_load = 8.0%`.
   2. UI State Synchronization & Instant Feedback:
      - Clicking any preset automatically synchronizes all visible dropdowns (`launch-prog`, `launch-mat`) and checkboxes (`launch-adapt`, `launch-atc`, `launch-ssv`, `launch-thermal`) so evaluators clearly see active flags.
      - Displays an active status banner (`launcher-status`) indicating which preset is running alongside the spawned process PID.
   3. Backend `/api/run` Enhancement:
      - Added support for optional `initial_wear` float parameter (default `0.0`), appending `--initial-wear <val>` to `stream_to_unreal.py` invocation when `initial_wear > 0.0`.
   4. Verification & Digital Twin QA:
      - Ran full digital twin regression suite: `--test-phase5`, `--test-phase6`, `--test-phase7`, and `--test-phase8` (all passed with 0 errors).
      - Zero Unreal `.uasset` files or physics formulas touched.

- 24-11-2026: Fixed Premature Red Spindle, "ALERT: NONE" False Alarms & Bidirectional Reset Synchronization:
   1. Elimination of False Red Spindle Alarms During Healthy Cutting:
      - `simulator/live_predict.py`: Raised anomaly score threshold from 2.5 to 4.5 for generic anomalies, asserting `alarm = True` strictly when `fault_class != "healthy"` OR `anomaly_score >= 4.5`. Added `alert_tag` providing informative tags (e.g. `AI_FAULT_COOLANT_FAULT`, `AI_ANOMALY_WARN`).
      - `simulator/stream_to_unreal.py`: Automatically injects `pr["alert_tag"]` into `Set_Signals` `Alert` argument when an AI alarm triggers and the raw G-code alert string is empty or `"NONE"`.
      - `WBP_CNC_Dashboard` (`Update_Dashboard`): Added `is_real_alert = (Alert != "") AND (Alert != "NONE")`. Guarded alert banner so red styling activates ONLY when `(State == "ALARM") OR is_real_alert OR AI_Alarm`. If `AI_Alarm` is active without a raw alert, displays `"ALERT: AI_ANOMALY_DETECTED"` instead of `"ALERT: NONE"`. Nominal cuts now cleanly display `"ALERT: NONE"` in nominal dark grey text.
      - `BP_VF2TR_Machine` (`EventGraph` & `Update_CNC_Audio`): Added `(Alert_Text != "") AND (Alert_Text != "NONE")` guards to `Fault_Now` so the `"NONE"` string never triggers `Spindle_MID` red emissive glowing fault material or `Audio_Alarm`.
   2. Emergency Spindle Stop on Collision (`simulator/machine_sim.py`):
      - Verified that on `COLLISION_RAPID_INTO_STOCK`, `spindle_rpm = 0.0`, `feed_rate = 0.0`, `spindle_load_pct = 0.0`, and `cutting_force_n = 0.0` on that alarm frame, perfectly matching Unreal's 0 RPM emergency stop display.
   3. Bidirectional Reset Synchronization (`UE5 <-> Web Dashboard`) in `simulator/web_dashboard.py`:
      - Implemented `append_idle_reset_to_active_log()` which appends a clean `IDLE` row (`state="IDLE"`, `spindle_rpm=0.0`, `load_pct=0.0`, `force_n=0.0`, `vib_mm_s=0.0`, `alert="NONE"`, `x=0, y=0, z=0, a=0, c=0`) to the active CSV log in `simulator/logs/`.
      - Integrated `append_idle_reset_to_active_log()` into `POST /api/reset` and into `unreal_button_watcher` (which polls Unreal `Machine_State` every 0.5s when latest log is `ALARM`, automatically transitioning Web SCADA to `IDLE` when Unreal is reset in-game).
   4. Verification, Asset Compilation & Digital Twin QA:
      - `BP_VF2TR_Machine` and `WBP_CNC_Dashboard` compiled `BS_UP_TO_DATE` (0 errors, 0 warnings). Level `/Game/L_CNC_Machine` saved cleanly.
      - Full regression suite passed with 0 errors: `--test-phase5`, `--test-phase6`, `--test-phase7`, `--test-phase8`.
      - Verified collision zero-state (`state=ALARM`, `spindle_rpm=0.0`, `feed_rate=0.0`, `load=0.0`, `force=0.0`, `alert=COLLISION_RAPID_INTO_STOCK`), live predictor healthy scoring (`fault_class=healthy`, `anomaly_score=2.10`, `alarm=False`, `alert_tag=""`), and active log reset sync via automated verification script.

- 25-11-2026: Applied Four Polish Upgrades (Anti-Flicker AI Hysteresis, Blue Cutting FX, Pressurized Coolant Spray & Boosted CNC Audio):
   1. Anti-Flicker Hysteresis & Physical Wear Sanity Guard (`simulator/live_predict.py`):
      - Added 8-frame rolling temporal smoothing (`self.fault_window`) and hysteresis: `AI_FAULT_*` latches ON only when the same non-healthy `fault_class` persists in `>= 6` of the last 8 frames AND mean confidence is `>= 0.78`, clearing only when confidence drops `< 0.60` for 5 consecutive frames.
      - Added anomaly persistence (`self.high_anomaly_window`: `>= 3` of last 4 frames with `score >= 4.5`) so single-frame entry spikes do not trigger false alarms.
      - Added physical wear sanity guard: when `wear_mm < 0.08` and `vibration_mm_s > 4.5`, suppresses false `worn_tool` alarms so Preset 2 (`STEEL_4140` chatter) cleanly reports `WARN_CHATTER_DETECTED` with 0 AI alarm flickering across all 172s.
   2. Enhanced Nominal Blue Spindle Cutting Effect (`BP_VF2TR_Machine`, `M_CNC_Sparks`, `P_CNC_Sparks`):
      - Upgraded `/Game/CNC_Components/Materials/M_CNC_Sparks` to use `ParticleColor.Alpha * SphereMask * Color * EmissiveBrightness` so pure electric cyan-blue (`#00C8FF`) renders without orange RGB channel clipping.
      - Duplicated & upgraded `/Game/CNC_Components/FX/P_CNC_Sparks` (spawn rate `750.0` sparks + `36.0` burst, start radius `4.5`, radial velocity `420.0`, lifetime `0.35–0.75s`, streak size `(7, 55)`), assigned to `ChipSpark_FX` (`scale = 0.20`).
      - Rebuilt `Update_Sparks_FX` to drive `Cutting_PointLight` (`attenuation_radius = 350.0`, `intensity = 24000.0 * factor`) and `ChipSpark_FX` scale (`0.22 * factor`) with `Spindle_RPM` and `Spindle_Load_Pct`: electric cyan-blue `#00C8FF` (`EmissiveBrightness = 18.0 * factor`) for nominal/`AL6061` cuts, amber-orange `#FF8800` (`EmissiveBrightness = 24.0 * factor`) for high-load steel cuts (`Load >= 7.5%`).
   3. Realistic Pressurized Flood Coolant Spray & Splash/Mist (`Coolant_FX`, `CoolantSplash_FX`, `M_CNC_Coolant`, `M_CNC_CoolantSplash`):
      - Upgraded `M_CNC_Coolant` with animated panner-driven flow noise (`EmissiveColor = #B8F2FF`, `EmissiveMultiplier = 2.4`, `Opacity = 0.45`).
      - Aimed `Coolant_FX` (`Cylinder` stream, `loc=(16.25, -177.25, 85.65)`, `rot=(0.0, -119.65, -91.07)`, `scale=(0.032, 0.032, 0.384)`) directly from `HAAS-P-COOL` nozzle tip onto cutter tip `(0.0, -168.0, 85.3)`.
      - Created `M_CNC_CoolantSplash`, `/Game/CNC_Components/FX/P_CNC_CoolantSplash`, and `CoolantSplash_FX` (`ParticleSystemComponent` under `Axis_Z` at `(0.0, -168.0, 85.3)`, `scale=(0.14, 0.14, 0.14)`).
      - Rebuilt `Update_Coolant_FX` so both stream and splash activate on `(Machine_State == "CUT" OR Nozzle_Manual_Aim) AND Machine_State != "ALARM" AND NOT AI_Alarm` and deactivate immediately otherwise (and in `Deactivate_Cutting_FX`).
   4. Boosted CNC Sound Effects & Attenuation (`UnrealProject/SourceAudio/CNC_SFX/`, `/Game/Audio/CNC_SFX/`, `BP_VF2TR_Machine`):
      - Presence-boosted & normalized all 7 `.wav` files to `0.950` peak amplitude (`SFX_Door_Slide` RMS `0.098->0.230`, `SFX_ATC_Swap` RMS `0.150->0.276`, `SFX_Coolant_Loop` RMS `0.071->0.265`) and reimported into `/Game/Audio/CNC_SFX/` preserving `looping` flags.
      - Updated `SA_CNC_Machine` attenuation to `InnerRadius = 900.0`, `FalloffDistance = 4500.0`.
      - Updated component defaults and Blueprint `SetVolumeMultiplier` calls in `Update_CNC_Audio`, `Toggle_Cabin`, and `Trigger_Tool_Change`: `Audio_Door = 1.75`, `Audio_ATC = 1.60`, `Audio_Spindle = 1.30`, `Audio_Cutting = 1.40`, `Audio_Coolant = 1.20`, `Audio_Servo = 1.20`, `Audio_Alarm = 1.40`.
   5. Compile, Save & QA Verification:
      - `BP_VF2TR_Machine` compiled `BS_UP_TO_DATE` (0 errors, 0 warnings); `BP_VF2TR_Machine` and `/Game/L_CNC_Machine` saved.
      - Verified Preset 2 chatter (`0` flickering AI alarms), 6-of-8 `>= 0.78` latch & 5-frame `< 0.60` clear hysteresis, and all Phase 5–8 regression suites (`--test-phase5` through `--test-phase8`: 0 errors).

- 25-11-2026: Fixed `SSV_ACTIVE` Duplication/Flicker, Added Web SCADA Fault Banner, Localized Cutting Light & Aligned Conical Coolant Spray:
   1. `SSV_ACTIVE` Deduplication, Continuity & False Red Alarm Suppression (`simulator/`, `BP_VF2TR_Machine`, `WBP_CNC_Dashboard`):
      - `simulator/precision_physics.py`, `simulator/machine_sim.py`, `simulator/signals.py`, `simulator/digital_thread.py`, `simulator/stream_to_unreal.py`: split all `;`-joined `alarm` and `alert` sources before deduplicating with `dict.fromkeys(...)`, kept `SSV_ACTIVE` continuous whenever `--ssv` is enabled during spindle rotation (`spindle_rpm > 0` and not `ALARM`), and separated `control_modes` (`SSV_ACTIVE`, `ADAPTIVE_FRO`, `THERMAL_COMP`) from fault-only `alarm` / `fault_alerts`. Preset 4 (`demo_multitool.nc`) verified across 3,445 rows (3,389 spinning rows) with `0` `SSV_ACTIVE;SSV_ACTIVE` duplicates and `0` spinning frames missing `SSV_ACTIVE`.
      - Created pure `Is_Real_Fault_Alert(In_Alert)` on both `WBP_CNC_Dashboard` and `BP_VF2TR_Machine` matching strictly real faults/warnings (`COLLISION`, `OVERTRAVEL`, `TOOL_WEAR_CRITICAL`, `TOOL_LIFE_EXCEEDED`, `WARN_CHATTER_DETECTED`, `WARN_OVERLOAD`, `WARN_TOOL_WEAR`, `LOAD_HIGH`, `TEMP_HIGH`, `VIB_HIGH`, `TOOL_WORN`, `AI_FAULT`, `AI_ANOMALY`, `ROUGH_FINISH_WARN`, `FAULT`), ignoring `SSV_ACTIVE`, `ADAPTIVE_FRO`, `THERMAL_COMP`, `WARN_STEEP_PLUNGE`, `NONE`, and `""` (all 16 runtime cases verified on `BP_VF2TR_Machine_C_2` and `WBP_CNC_Dashboard` CDO).
      - Wired `Is_Real_Fault_Alert` into `BP_VF2TR_Machine` `EventGraph` (`Fault_Now`), `Update_CNC_Audio` (`Audio_Alarm`), `Update_Sparks_FX`, and `WBP_CNC_Dashboard.Update_Dashboard`; wired `Material_Name`, `Cutting_Force_N`, and `Adaptive_Enabled` inputs in `Set_Signals` and passed `Adaptive_Enabled` into all `Update_Dashboard` callers (`EventGraph`, `Set_Signals`, `Run_Demo_Scenario`) so `Txt_StateLine` appends `| SSV: ON/OFF | ADAPTIVE: ON/OFF` while `Txt_Alert` stays green `ALERT: NONE` during nominal optimization passes.
   2. Web SCADA Active Fault & Diagnostic Banner (`simulator/web_dashboard.py`):
      - Added full-width `#fault-banner` directly above `.kpi-grid` (`fault-banner-fault` crimson `#EF4444` glow/pulsing dot with fault codes and diagnostic descriptions when `state == "ALARM"` or real faults/warnings including `ROUGH_FINISH_WARN` are active; `fault-banner-nominal` dark green `SYSTEM NOMINAL — NO DETECTED FAULTS` with active closed-loop modes when nominal).
      - Highlighted `State / Block` card (`#kpi-card-state` `.kpi-card-fault` + `#kpi-state-fault` monospace fault badge) and synced `resetMachine()` / `/api/reset` (`fault_alerts = ""`, `control_modes = ""`).
   3. Localized Cutting Light & Zeroed Particle Lights (`BP_VF2TR_Machine`, `P_CNC_Sparks`, `P_CNC_CoolantSplash`):
      - Zeroed `ParticleModuleLight_0` (`DistributionBrightnessOverLife = 0.0`, `DistributionRadiusScale = 0.0`, `DistributionColorScaleOverLife = (0,0,0)`) in `/Game/CNC_Components/FX/P_CNC_Sparks` and `/Game/CNC_Components/FX/P_CNC_CoolantSplash`.
      - Reduced `Cutting_PointLight` `AttenuationRadius` from `350.0` to `70.0` (`light_color = (R=188, G=235, B=255, A=255)` / `#BCEBFF`, `intensity = 0.0`) and `Update_Sparks_FX` light multiplier from `24000.0` to `775.0` (max `1.8 * 775.0 = 1395.0` cd <= `1400`), using `#BCEBFF` (Linear `0.4969, 0.8308, 1.0`) for nominal/AL6061 cuts and warm amber-white `#FFD2A6` (Linear `1.0, 0.6445, 0.3813`) for heavy steel cuts, with spark emissive brightness `12.0` / `15.0`.
   4. Conical Pressurized Flood Coolant Spray (`HAAS-P-COOL` -> Cutter Contact):
      - Attached `Coolant_FX` directly under `Pivot_Coolant_Nozzle` using `/Engine/BasicShapes/Cone.Cone` aligned from the `HAAS-P-COOL` orifice tip (when aimed at `Yaw = -18.0°`, apex pulled `1.5 cm` inside bore) to cutter contact `(0.0, -168.0, 85.3)` (`relative_location = (-28.1435, 19.0484, -12.9765)`, `relative_rotation = (Pitch=-0.00, Yaw=84.6624, Roll=-90.0809)`, `relative_scale3d = (0.056, 0.056, 0.4401)`).
      - Updated `/Game/CNC_Components/Materials/M_CNC_Coolant`, `M_CNC_CoolantSplash`, `BeginPlay`, and `Update_Coolant_FX` (`Coolant_MID`) to aqua-white `#D8F6FF` (Linear `0.6867, 0.9216, 1.0`), `Opacity = 0.65`, `EmissiveMultiplier = 1.5` (`1.8` on splash); `CoolantSplash_FX` at `(0.0, -168.0, 85.3)` (`scale = 0.16`).
   5. Compile, Save & Verification:
      - `WBP_CNC_Dashboard` and `BP_VF2TR_Machine` compiled `BS_UP_TO_DATE` (0 errors, 0 warnings across all graphs); saved Blueprints and `/Game/L_CNC_Machine`.
      - Python syntax compile passed across all 6 `simulator/` scripts; `--test-phase5`, `--test-phase6`, `--test-phase7`, and `--test-phase8` all exited `0` (0 errors).

- 26-11-2026: Fixed `WBP_CNC_Dashboard` PIE Blueprint Compilation Error & Synced Cross-Blueprint Pins:
   1. Diagnosed Exact Error in `/Game/CNC_Components/Blueprints/WBP_CNC_Dashboard`:
      - Removed orphaned duplicate graph `Update_Dashboard_0` (`105` nodes).
      - Fixed `BlueprintLog: Warning: Blueprint failed to compile: WBP_CNC_Dashboard` / `[Compiler] Missing output pin named: Adaptive_Enabled, on node WBP_CNC_Dashboard:Update_Dashboard.K2Node_FunctionEntry_0` (caused by `Unreal.BlueprintGraphPin` empty struct evaluating truthy when `Adaptive_Enabled` was absent, leaving `K2Node_CallFunction_64.bPickA` unlinked).
      - Added boolean input parameter `Adaptive_Enabled` on `WBP_CNC_Dashboard.Update_Dashboard` and wired it into `K2Node_CallFunction_64.bPickA`.
   2. Repaired `BP_VF2TR_Machine` Cross-Blueprint Signatures:
      - Added missing `Material_Name` (`string`), `Cutting_Force_N` (`real`), and `Adaptive_Enabled` (`bool`) inputs to `Set_Signals` and wired them to `K2Node_VariableSet_9`, `K2Node_VariableSet_10`, and `K2Node_VariableSet_11`.
      - Wired `Adaptive_Enabled` into all 4 `Update_Dashboard` call sites (`EventGraph.K2Node_CallFunction_19`, `EventGraph.K2Node_CallFunction_86`, `Set_Signals.K2Node_CallFunction_1`, and `Run_Demo_Scenario.K2Node_CallFunction_1`).
   3. Compile, Save & PIE Verification:
      - `WBP_CNC_Dashboard`, `BP_VF2TR_Machine` (all 24 graphs), and `BP_VF2TR_RotaryAssembly` compiled `BS_UP_TO_DATE` with `0` errors and `0` warnings; saved all Blueprints and `/Game/L_CNC_Machine`.
      - Triggered PIE (`editor_request_begin_play` / `editor_request_end_play`) and confirmed clean startup (`0` Blueprint compile failures or warnings in `CNC_DigitalTwin.log`).

- 26-11-2026: Fixed `SSV_ACTIVE` Alert HUD Display (Preset 4) in `WBP_CNC_Dashboard`, `simulator/machine_sim.py`, and `simulator/web_dashboard.py`:
   1. Telemetry `SSV_ACTIVE` Alert Tag Generation (`simulator/machine_sim.py`):
      - In `_sample` (lines 248–254), whenever `--ssv` is enabled (`self.cfg.ssv`) and the spindle is spinning (`self.rpm > 0.0 or state == "CUT"`) and `state != "ALARM"`, automatically appended `"SSV_ACTIVE"` to `alert_tags`.
      - Combined with any real faults via `dict.fromkeys(alert_tags)` deduplication: emitted `"<FAULT>;SSV_ACTIVE"` on concurrent faults and `"SSV_ACTIVE"` during nominal spindle speed variation. Verified on Preset 4 (`demo_multitool.nc`) yielding 4,985 continuous `SSV_ACTIVE` telemetry samples.
   2. Cyan Informational HUD Styling & Alert Display (`WBP_CNC_Dashboard`):
      - In `WBP_CNC_Dashboard.Update_Dashboard`, updated text selection on `Txt_Alert`: wired `BooleanOR(Is_Fault, Has_SSV)` into `SelectString.bPickA` so when `SSV_ACTIVE` is active, `Append("ALERT: ", Alert)` is selected instead of being suppressed to `"ALERT: NONE"`, clearly displaying `"ALERT: SSV_ACTIVE"`.
      - Wired nested `SelectColor` hierarchy for `Txt_Alert`: real faults/alarms render in red `(1.0, 0.2, 0.2, 1.0)`, `SSV_ACTIVE` active-control info renders in vibrant cyan `#00E5FF` `(0.0, 0.9, 1.0, 1.0)`, and nominal states render in nominal green `(0.2, 1.0, 0.4, 1.0)`.
      - Preserved `BP_VF2TR_Machine` spindle fault shader (`Spindle_MID`) and alarm audio (`Audio_Alarm`): pure function `Is_Real_Fault_Alert("SSV_ACTIVE")` returns `False`, keeping `Spindle_MID` in machined steel (`BaseColor=(0.35, 0.37, 0.40)`, `EmissiveStrength=0.0`) with `Audio_Alarm` silent during SSV cutting.
   3. Web SCADA Active Control Cyan Status Banner (`simulator/web_dashboard.py`):
      - Added `.fault-banner-active-control` (cyan background `rgba(6, 182, 212, 0.15)`, border `1.5px solid #06B6D4`, cyan glow `0 0 16px rgba(6, 182, 212, 0.35)`) and `.fault-dot-active-control`.
      - In `updateUI`, when `modeTokens.includes('SSV_ACTIVE')` with no real faults present, displays cyan banner `ACTIVE CONTROL: SSV_ACTIVE — Spindle Speed Variation Chatter Suppression Engaged` (`Modulating spindle RPM ±10% at 2 Hz to disrupt regenerative chip-thickness phase reinforcement`), preserving crimson `#EF4444` on real faults.
   4. Compilation & Test Verification:
      - `WBP_CNC_Dashboard`, `BP_VF2TR_Machine`, and `BP_VF2TR_RotaryAssembly` compiled with `0` errors and `0` warnings (`BS_UP_TO_DATE`); level `/Game/L_CNC_Machine` saved cleanly.
      - Full regression suites passed: `--test-phase5`, `--test-phase6`, `--test-phase7`, `--test-phase8` (all exited with code 0).

- 26-11-2026: Implemented Action-Specific 5-Axis G-Code Toolpaths & Physical Tool-Change Z-Retract Kinematics (`simulator/*.nc`, `simulator/machine_sim.py`, `simulator/web_dashboard.py`):
   1. Distinct 5-Axis G-Code Toolpath Motion Profiles:
      - `simulator/test_crash.nc` (Preset 1): Rapid diagonal approach (`G00 X-120.0 Y-120.0 Z-50.0 A0.0 C0.0`), centering over stock at safe clearance (`G00 X0.0 Y0.0 Z-200.0`), 1s dwell, followed by a high-speed `G00 Z-280.0` plunge directly into the stock top plane (`Z = -250mm`), immediately triggering `COLLISION_RAPID_INTO_STOCK` with 0 RPM emergency stop.
      - `simulator/demo_cut.nc` (Preset 2): Aggressive multi-lane rectilinear roughing passes in `STEEL_4140` across X/Y (`A0 C0`) at `Z = -255.0mm` (`ap = 5.0mm`, `feed = 800 mm/min`), exceeding `8.0%` spindle load (`12.91%`) and triggering `WARN_CHATTER_DETECTED` (peak vibration `6.63 mm/s > 4.5 mm/s`, suppressed to `< 2.0 mm/s` with SSV).
      - `simulator/demo_atc_recovery.nc` (Preset 3): Angled 3+2 indexed pocket milling (`A15.0 C45.0`) with multi-pass X/Y rectangular step-overs inside the pocket; with `initial_wear = 0.298mm`, wear crosses `0.300mm` mid-cut on Pass 1, triggering autonomous tool swap, safe Z retract to `0.0cm`, wear reset to `0.000mm`, and completion of remaining passes (`state = DONE`).
      - `simulator/demo_multitool.nc` (Preset 4): Stage 1 planar roughing passes with `T01 12mm Flat Endmill` (`A0 C0`), programmed `T02 M06` tool change with physical Z-retract, and Stage 3 simultaneous 5-axis contoured finishing with ball-nose `T02`, smoothly tilting trunnion `A` (`-25.0` to `+25.0 deg`) and rotating platter `C` (`0.0` to `360.0 deg`) with `QA: PASS` (`avg_finish_ra = 0.569 um < 0.8 um`).
   2. Physical Tool-Change Z-Retract Kinematics (`simulator/machine_sim.py`):
      - Programmed `M06`: When tool swap occurs, streams smooth Z-retract frames from cut/clearance level up to safe tool-change clearance height (`Z = 0.0 cm`) using rapid speed (`42.3 cm/s`) under `state == "TOOL_CHANGE"`, followed by 1.8s (54 frames) of physical ATC double-arm swap dwell at `Z = 0.0 cm`.
      - Autonomous `Auto-ATC` (`_handle_tool_life_critical`): When `auto_atc == True`, streams smooth physical Z-retract frames up to `Z = 0.0 cm` under `state == "TOOL_CHANGE"` (triggering `Run_Demo_Scenario(3)` and `Audio_ATC` in Unreal while visually lifting the spindle head clear of the TR160 trunnion), executes the 1.8s swap at `Z = 0.0 cm`, resets wear, restarts spindle, and plunges back to the interrupted cut position.
   3. Web SCADA Preset 3 Integration (`simulator/web_dashboard.py`):
      - Added `demo_atc_recovery.nc (Auto-ATC Recovery)` to the Program dropdown `<select id="launch-prog">`.
      - Updated `SHOWCASE_PRESETS[3]` to launch `"simulator/demo_atc_recovery.nc"` with `material: "STEEL_4140"`, `adaptive: true`, `auto_atc: true`, `initial_wear: 0.298`, and `target_load: 8.0`.
   4. Regression Verification:
      - All phase self-tests passed with 0 errors: `--test-phase1`, `--test-phase2`, `--test-phase3`, `--test-phase4`, `--test-phase5`, `--test-phase6`, `--test-phase7`, `--test-phase8`.
      - Unreal Engine `.uasset` files, Blueprints, PBR materials, and 3D spatial audio strictly preserved without modifications.

- 26-11-2026: Diagnosed and Fixed Preset Movement Inaction & Stream Synchronization (`simulator/stream_to_unreal.py`, `simulator/web_dashboard.py`):
   1. Root Cause Diagnosis:
      - Static Actor Resolution in `stream_to_unreal.py`: Resolved target actors only once at startup. If launched while Unreal was in Editor mode, bound to `/Game/L_CNC_Machine...`, where Event Tick does not run in the editor viewport; when the user later pressed Play (Alt+P), streaming continued to the dormant editor actor while the active Play-In-Editor (PIE) instance (`/Game/UEDPIE_0_...`) received zero updates.
      - Replay Coordinate Offset Inconsistency: In `web_dashboard.py` `replay_worker`, negative centered coordinates (`x_cm`, `y_cm`, `z_cm`) were sent raw to `Set_Axis_Targets`, where `BP_VF2TR_Machine` clamped them all to 0.0 cm. In `stream_to_unreal.py`, `any_neg_x` / `any_neg_y` failed to center positive-only sub-ranges.
      - Process Lifecycle & Pipe Blocking: `web_dashboard.py` `/api/run` rejected consecutive preset clicks with HTTP 409 Conflict instead of gracefully replacing previous streams, and unredirected subprocess standard handles could block on full OS pipe buffers on Windows during 30 Hz streaming.
   2. Implemented Fixes:
      - Dynamic PIE Transition & Recovery (`simulator/stream_to_unreal.py`): Added continuous PIE detection (`pie_path`) every 15 frames in both `play()` and `replay_csv_run` to automatically detect when Play Mode starts (or stops) in Unreal, switching target actors live, invoking `Set_Direct_Mode(True)`, and recovering connections seamlessly. Added startup editor guidance prompt.
      - Robust Travel Envelope Coordinate Mapping (`simulator/stream_to_unreal.py` & `simulator/web_dashboard.py`): Unified coordinate transformation across live streaming and log replay using `is_centered_x = any_neg_x or (max_x <= 38.1)` and `is_centered_y = any_neg_y or (max_y <= 20.32)`, mapping centered Haas VF-2TR travel coordinates cleanly into positive Unreal limits (`X: [0.0, 76.2]`, `Y: [0.0, 40.64]`, `Z: [0.0, 50.8]`).
      - Clean Process Orchestration & Stream Logging (`simulator/web_dashboard.py`): Updated `/api/run` to cleanly terminate and kill any active stream before launching a new preset, redirected stdout/stderr to `simulator/logs/active_stream.log` preventing pipe buffer deadlocks.
   3. Verification:
      - All 4 presets (`test_crash.nc`, `demo_cut.nc`, `demo_atc_recovery.nc`, `demo_multitool.nc`) verified in dry-run mode with dynamic coordinate motion across all 5 axes.
      - Live delivery verified with HTTP 200 responses to `Set_Axis_Targets` on live Unreal Remote Control server.
      - Full regression test suites `--test-phase5`, `--test-phase6`, `--test-phase7`, and `--test-phase8` all passed with 0 errors.
      - Zero Unreal `.uasset` files, Blueprints, PBR materials, or audio components modified.

- 26-11-2026: Suppressed Client Socket Disconnect Tracebacks & Prevented Browser Aborts (`simulator/web_dashboard.py`):
   1. Suppressed Client Socket Disconnect Tracebacks (`simulator/web_dashboard.py`):
      - Subclassed `ThreadingHTTPServer` into `QuietThreadingHTTPServer` and overridden `handle_error(self, request, client_address)` to silently discard `(ConnectionAbortedError, ConnectionResetError, BrokenPipeError)` including chained `__cause__` and `__context__` exceptions, while preserving tracebacks for actual server exceptions.
      - Added `_safe_write(self, data)`, `_safe_send_json(self, status_code, obj)`, and overridden `send_error(self, code, message, explain)` on `DashboardHandler` to cleanly wrap all socket output operations in `do_GET` and `do_POST`.
      - Ensured graceful client disconnect handling during rapid browser navigations, refresh actions, and socket disconnects without console tracebacks.
   2. Prevented Default Form Submissions & In-Flight POST Aborts:
      - Added explicit `type="button"` and `event` propagation to all interactive control buttons in the HTML dashboard.
      - Updated JS functions (`launchShowcasePreset`, `resetMachine`, `triggerLiveRun`, `loadSelectedLog`, `toggleScrubPlay`, `switchToLiveMode`, `replayInUnreal`) with `if (ev && typeof ev.preventDefault === "function") ev.preventDefault();` to prevent browser navigation from severing in-flight POST requests.
   3. Real-Time Unbuffered Dual-Path Stream Logging:
      - Launched child streaming processes with `sys.executable -u` (unbuffered stdout) and added `_tee_worker` background thread in `/api/run` continuously streaming logs to both `simulator/logs/active_stream.log` and `simulator/active_stream.log` in real time.
      - Ensured both log paths are always available, consistent, and cleanly updated.
   4. Verification:
      - Verified abrupt TCP RST socket disconnection test cleanly passes with zero tracebacks.
      - Verified full Phase 5 through 8 regression tests: `--test-phase5`, `--test-phase6`, `--test-phase7`, and `--test-phase8` all passed with 0 errors.
      - Zero Unreal `.uasset` files, Blueprints, PBR materials, or 3D audio components modified.

- 27-11-2026: Implemented Feature A (`--optimize-process`) Process Optimizer Engine & Interactive Pareto Web UI (Steps A1, A2, A3):
   1. Step A1: Modeling Assumptions & Physics Foundations (`ASSUMPTIONS.md`):
      - Created `ASSUMPTIONS.md` documenting Taylor tool-life equations ($V \cdot T^n = C$), Gilbert machining economics ($C_{\text{part}} = C_{\text{mach}} + C_{\text{tool}}$), Haas VF-2TR power/load limits ($P \le 22.4\text{ kW}$, $\text{Load} \le 8.0\%$), chatter avoidance bands ($4800\text{--}6300\text{ RPM}$ for steel/titanium), and surface roughness QA threshold ($R_a \le 1.6\ \mu\text{m}$). Clear disclaimer: synthetic engineering approximations, not physical machine measurements.
   2. Step A2: Offline Process Optimizer Module & Phase 9 Verification Suite (`simulator/process_optimizer.py`, `simulator/test_phase9.py`, `simulator/machine_sim.py`):
      - Implemented `ProcessOptimizer`: G-code trajectory parser, parameter grid search ($N \in [1000, 8100]\text{ RPM}$, $f_z \in [0.02, 0.20]\text{ mm/t}$), Mechanistic Kienzle cutting force and power evaluation, 3-objective Pareto non-domination filtering (Cycle Time, Machining Cost, Tool Life), and normalized utopia distance selection.
      - Persists structured JSON reports to `simulator/logs/optimize_<prog>_<mat>.json` (`source: "SIMULATED_DIGITAL_TWIN_MODEL"`).
      - Added `--optimize-process` and `--test-phase9` CLI commands to `simulator/machine_sim.py`.
      - Validated on `demo_cut.nc` (`STEEL_4140`): default baseline violates 4 constraints (load $10.9\% > 8.0\%$, chatter active, vibration $6.21 > 4.5\text{ mm/s}$, $R_a = 2.209 > 1.6\ \mu\text{m}$); recommended optimal ($1250\text{ RPM}, 750\text{ mm/min}$) resolves all violations, cuts part cost from $\$15.40$ to $\$4.64$ (69.9% savings), reduces cycle time by 14.1%, and extends tool life from $3.6\text{ min}$ to $926.7\text{ min}$.
   3. Step A3: Web SCADA Process Optimizer Tab & Interactive Pareto Chart (`simulator/web_dashboard.py`):
      - Navigation Bar: Added responsive top tab bar switching between "Live Telemetry & SCADA" (Tab 1, 100% untouched 30 Hz live dashboard) and "Process Optimizer (What-If)" (Tab 2, hidden until clicked).
      - Interactive Controls & Banner: Prominent amber warning banner (`SIMULATED DIGITAL TWIN MODEL — NOT PHYSICAL MACHINE DATA`), Program & Material dropdowns, Target Load % input, "Run Offline Optimization", and "Reload Latest Report" buttons.
      - HTML5 Canvas Pareto Chart: Plots Cycle Time (min) vs. Machining Cost ($/part) with Taylor Tool Life encoding (color & radius), connecting Pareto line, Baseline & Recommended markers, and interactive hover tooltip.
      - Side-by-Side Comparison Table: Metric, Baseline, Recommended, and Delta / Improvement columns for RPM, Feed, Chip Load, Cutting Speed, Cycle Time, Cost, Tool Life, Spindle Load, Power, $R_a$, Vibration, Chatter Status, and Constraint Status.
      - Backend Endpoints: `GET /api/optimize/latest` (serves latest JSON report from `simulator/logs/`) and `POST /api/optimize` (executes offline optimization on request, outside the 30 Hz live loop).
   4. Verification:
      - All 9 phase tests passed with 0 errors: `--test-phase1` through `--test-phase9`.
      - Zero Unreal Engine `.uasset` files or Blueprints modified.

- 27-11-2026: Executed Step B1 of Feature B (`--twin-sync`) Digital Twin Online Synchronization:
   1. Modeling Assumptions & Estimator Foundations (`ASSUMPTIONS.md`):
      - Appended Section 8 to `ASSUMPTIONS.md`: "Feature B: Online Digital Twin Synchronization & State Estimation (`--twin-sync`)".
      - Added explicit synthetic disclaimer: the "hidden physical machine" is a software benchmark plant for online state estimation and does not represent empirical data from physical Haas hardware.
      - Documented all hidden plant secret perturbations:
        * Material cutting force constant ($K_c$) offset: `+8.0%`
        * Accelerated hidden flank wear multiplier: `1.35x` nominal rate + `+0.015 mm` initial wear offset
        * Sensor measurement noise: $\sigma_{\text{load}} = 0.25\%$, $\sigma_{\text{vib}} = 0.18\text{ mm/s}$, $\sigma_{\text{temp}} = 0.35^\circ\text{C}$
        * Sensor bias drift: $+0.02^\circ\text{C/min}$ temperature drift and $+0.005\%/\text{min}$ load bias drift
      - Formulated Online Extended Kalman Filter (EKF): state vector $\mathbf{x} = [\text{est\_wear\_mm}, \text{est\_kc\_error\_pct}]^T$, initial covariance $P_0$, process noise covariance $Q$, and measurement noise covariance $R$.
      - Documented explicit `--test-phase10` acceptance criteria: steady-state flank wear error $\le 0.015\text{ mm}$, overall wear RMSE $\le 0.020\text{ mm}$, material constant error estimate within $\pm 2.5\%$ of true $+8.0\%$ offset, and convergence time $\le 15.0\text{ s}$ of active cutting.
   2. Scope Guardrails:
      - Zero `.py` files written or modified (did not write `hidden_physical_machine.py` or `twin_estimator.py`).
      - Zero Unreal Engine `.uasset` files or Blueprints modified.

- 27-11-2026: Implemented Step B2 of Feature B (`--twin-sync`) Hidden Plant, EKF Estimator & Phase 10 Verification:
   1. Synthetic Hidden Physical Machine (`simulator/hidden_physical_machine.py`):
      - Created `HiddenPhysicalMachine` modeling secret perturbations: $+8.0\%$ material cutting force constant ($K_c$) offset, $1.35\times$ nominal wear rate multiplier, $+0.015\text{ mm}$ initial hidden wear step offset, slow sensor bias drifts ($+0.005\%/\text{min}$ load, $+0.02^\circ\text{C/min}$ temp), and zero-mean Gaussian measurement noise ($\sigma_{\text{load}} = 0.25\%$, $\sigma_{\text{vib}} = 0.18\text{ mm/s}$, $\sigma_{\text{temp}} = 0.35^\circ\text{C}$).
      - Exposes only noisy physical sensor readings via `observe()`, keeping true internal plant states hidden.
   2. Online Extended Kalman Filter State Estimator (`simulator/twin_estimator.py`):
      - Implemented 2-state EKF (`TwinStateEstimator`) updating recursively at 30 Hz ($O(1)$ per step): state vector $\mathbf{x} = [\hat{VB}, \hat{\delta}_{K_c}]^T$, $P_0 = \text{diag}([1.0\times 10^{-4}, 25.0])$, $Q = \text{diag}([1.0\times 10^{-8}, 1.0\times 10^{-4}])$, $R = \text{diag}([0.0625, 0.0324])$.
      - Observability gating: executes measurement correction only during active cutting ($a_p > 0.1\text{ mm}$), preventing divergence during non-cutting rapid/idle moves.
      - Tracks real-time convergence: converged when $|\hat{VB} - VB_{\text{true}}| \le 0.015\text{ mm}$ and $|\hat{\delta}_{K_c} - \delta_{K_c,\text{true}}| \le 2.5\%$.
   3. Phase 10 Automated Verification Suite (`simulator/test_phase10.py`):
      - Created `run_phase10_tests()` asserting all benchmark criteria: steady-state flank wear error $\le 0.015\text{ mm}$ over final 5.0 s of cutting, overall wear RMSE $\le 0.020\text{ mm}$, $K_c$ offset estimate within $\pm 2.5\%$ of true $+8.0\%$, convergence time $\le 15.0\text{ s}$, and 100% nominal execution invariance when `--twin-sync` is omitted.
   4. Integration & CLI Plumbing (`simulator/machine_sim.py`, `simulator/digital_thread.py`, `simulator/stream_to_unreal.py`):
      - Added `--twin-sync` and `--test-phase10` CLI flags to `machine_sim.py` and `--twin-sync` to `stream_to_unreal.py`.
      - Extended CSV telemetry schema with 6 twin-sync columns (`true_wear_mm`, `est_wear_mm`, `true_kc_error_pct`, `est_kc_error_pct`, `wear_rmse_mm`, `twin_converged`) and added `twin_sync` section to JSON summary and console reporting.
   5. Verification Results:
      - All 10 phase tests passed with 0 errors: `--test-phase1` through `--test-phase10`.
      - `demo_cut.nc --twin-sync` results: Final True Wear = $0.0340\text{ mm}$, Est Wear = $0.0280\text{ mm}$, Wear RMSE = $0.0050\text{ mm}$ (limit: $\le 0.020\text{ mm}$), True $K_c$ = $+8.00\%$, Est $K_c$ = $+9.19\%$ (delta: $1.19\% \le 2.50\%$), Convergence Time = $0.83\text{ s}$ ($\le 15.0\text{ s}$).
      - Zero modifications to `simulator/web_dashboard.py` (deferred to Step B3) and zero Unreal Engine asset edits.

- 27-11-2026: Implemented Step B3 of Feature B (`--twin-sync`) Web Dashboard Tab 3 & EKF Flank Wear Trajectory Visualization (`simulator/web_dashboard.py`):
   1. Navigation Bar & Multi-Tab Architecture:
      - Added Tab 3 button (`tab-btn-twinsync`, "Twin Sync (Kalman)") to `.nav-tab-bar` alongside Tab 1 ("Live Telemetry & SCADA") and Tab 2 ("Process Optimizer (What-If)").
      - Preserved Tab 1 active by default; Tab 2 and Tab 3 remain hidden until explicitly clicked.
      - Updated `switchNavTab(tabName, ev)` to smoothly toggle between `'live'`, `'optimizer'`, and `'twinsync'` without DOM layout shifts.
   2. Simulated Ground-Truth Plant Benchmark Banner & Controls:
      - Prominent amber warning banner: `SIMULATED GROUND-TRUTH PLANT BENCHMARK — BOTH "PHYSICAL MACHINE" AND EKF TWIN ARE SYNTHETIC MODELS`.
      - Added controls: "Run Live Twin-Sync Cut (STEEL_4140)" button (calls `POST /api/run` with `twin_sync: true`, `program: "simulator/demo_cut.nc"`, `material: "STEEL_4140"`), and "Load Latest Twin-Sync Log" button (calls `GET /api/twin-sync/latest`).
   3. 4 Twin-Sync KPI Summary Cards:
      - **Flank Wear RMSE**: Live / offline wear root-mean-square error with dynamic `≤ 0.020 mm PASS` / `WARN` badge.
      - **Estimator Convergence Time**: Convergence time in seconds with dynamic `≤ 15.0 s PASS` / `SLOW` badge.
      - **True vs. Estimated Wear**: Side-by-side display of ground-truth plant flank wear ($VB_{\text{true}}$) vs. EKF online estimate ($\hat{VB}$).
      - **Estimated Material $K_c$ Mismatch**: Online identified cutting force hardness offset vs. ground-truth $+8.0\%$ plant offset with `± 2.5% PASS` / `WARN` badge.
   4. Responsive HTML5 Canvas Flank Wear Trajectory Chart:
      - Canvas ID: `twinsync-canvas` with Retina / High-DPI scaling.
      - Simulated Ground-Truth Flank Wear: Solid amber line (`#F59E0B`, 2.5px).
      - EKF Estimated Flank Wear: Dashed cyan line (`#06B6D4`, 2.2px, `[6, 4]` dash pattern).
      - Convergence Time Marker: Vertical dashed line (`#A855F7`, 1.8px, `[4, 4]` dash pattern) with text tag `t_conv = Xs`.
      - Interactive hover tooltip (`#twinsync-tooltip`): Displays simulation time, state, ground-truth wear, EKF estimated wear, absolute delta error, estimated material $K_c$ offset, and convergence status.
   5. Backend Telemetry Pass-Through & REST Endpoints:
      - `TelemetryStore`: Extended with twin-sync fields (`twin_sync_active`, `true_wear_mm`, `est_wear_mm`, `true_kc_error_pct`, `est_kc_error_pct`, `wear_rmse_mm`, `twin_converged`) streaming at 30 Hz in $O(1)$.
      - `GET /api/twin-sync/latest`: Discovers most recent twin-sync `.csv` / `_summary.json` run in `simulator/logs/` and serves HTTP 200 JSON with status, file name, summary metadata, and full trajectory frames.
      - `POST /api/run`: Parses optional `"twin_sync": true` in JSON payload (defaults to `False`) and appends `--twin-sync` to child streaming process arguments.
   6. Verification & Regression Results:
      - `GET /api/twin-sync/latest` tested against real HTTP server: returned HTTP 200, status `ok`, 2,014 trajectory frames verified.
      - All 10 phase tests passed with 0 errors: `--test-phase1` through `--test-phase10`.
      - Zero modifications to Unreal Engine `.uasset` files, Blueprints, PBR materials, or 3D audio components. Tab 1 and Tab 2 remain 100% untouched.

- 27-11-2026: Implemented Feature C (`--audio-data`) Sound as Data & Spectral Chatter Detector (Steps C1 & C2):
   1. Step C1: Physics Modeling Assumptions & 7 Spatial Audio Components Baseline (`ASSUMPTIONS.md`):
      - Appended Section 9 to `ASSUMPTIONS.md`: "Feature C: Sound as Data (`--audio-data`)".
      - Added explicit synthetic disclaimer: acoustic waveforms, FFT spectrograms, and spectral chatter detection represent synthetic digital-twin models and do not represent empirical microphone recordings from physical Haas hardware.
      - Documented acoustic sampling parameters: $F_s = 16.0\text{ kHz}$, 1024-point FFT window, tooth-pass frequency ($f_{\text{TPF}} = (\text{RPM}/60) \times N_{\text{flutes}}$), harmonic rolloff ($2\times$ at 0.55, $3\times$ at 0.25), structural chatter whine ($2150\text{ Hz} \pm 65\text{ Hz}$), and spectral detector criteria ($[1700, 3400]\text{ Hz}$ in-band energy ratio $\eta \ge 0.28$ or peak-to-median prominence $\ge 8.0\text{ dB}$).
      - Documented baseline inspection of the 7 existing spatialized `AudioComponent` instances in `BP_VF2TR_Machine` (`Audio_Spindle`, `Audio_Cut`, `Audio_ATC`, `Audio_Door`, `Audio_Nozzle`, `Audio_Cabinet`, `Audio_Alarm`) and mapped dynamic modulation parameters (`audio_spindle_pitch`, `audio_cutting_gain`, `audio_chatter_gain`).
   2. Step C2: Synthetic Audio Synthesis, FFT Spectrogram & Spectral Detector Engine (`simulator/audio_data.py`, `simulator/test_phase11.py`, `simulator/machine_sim.py`, `simulator/digital_thread.py`, `simulator/stream_to_unreal.py`):
      - Created `simulator/audio_data.py`:
        * Implemented `SyntheticAudioAnalyzer`: vectorized `np.fft.rfft` power spectral density (PSD), in-band energy ratio, peak-to-median prominence, spectral chatter detection with 3-frame hysteresis, frame-level agreement tracking, Unreal audio modulation calculations, 32-bin downsampled spectrogram generator, and `save_json_report()`.
        * Added `BackgroundAudioWorker` daemon thread for asynchronous 30 Hz evaluation.
      - Created `simulator/test_phase11.py`:
        * 5-part verification suite asserting default compatibility, uncompensated chatter detection on `demo_cut.nc STEEL_4140`, nominal cut false-positive suppression on `AL6061` ($\le 5.0\%$), per-frame computation latency ($\le 5.0\text{ ms}$), and JSON report persistence.
      - Integrated into Telemetry & CLI Pipeline:
        * Added `--audio-data` and `--test-phase11` CLI arguments to `simulator/machine_sim.py`.
        * Wired 9 audio telemetry fields (`audio_tpf_hz`, `audio_peak_freq_hz`, `audio_band_energy_ratio`, `audio_peak_prominence_db`, `audio_chatter_detected`, `audio_physics_agreement_pct`, `audio_spindle_pitch`, `audio_cutting_gain`, `audio_chatter_gain`) into `simulator/digital_thread.py` CSV/JSON logging and summary.
        * Wired `--audio-data` CLI argument and logger pass-through into `simulator/stream_to_unreal.py`.
   3. Verification Results:
      - All 11 phase tests passed consecutively with 0 errors: `--test-phase1` through `--test-phase11`.
      - `demo_cut.nc --material STEEL_4140 --audio-data`: 1,586 acoustic chatter frames flagged (physics: 1,585 frames), 99.9% audio/physics agreement, peak in-band energy ratio 0.4144 ($\ge 0.2800$), peak prominence 41.56 dB ($\ge 8.00\text{ dB}$), mean compute latency 0.201 ms ($\le 5.0\text{ ms}$).
      - `demo_cut.nc --material AL6061 --audio-data`: 0 false-positive chatter frames (0.00% FPR, 100.0% agreement).
      - Zero modifications to `simulator/web_dashboard.py` (deferred to Step C3). Zero Unreal Engine `.uasset` files, Blueprints, PBR materials, or 3D audio components modified.

- 28-11-2026: Implemented Feature C (`--audio-data`) Web SCADA Spectrogram Tab & Audio Controls (Step C3):
   1. Multi-Tab SCADA Navigation Bar & Layout (`simulator/web_dashboard.py`):
      - Added Tab 4 button (`tab-btn-audio`, "Sound as Data (Spectrogram)") to `.nav-tab-bar` alongside Tabs 1–3.
      - Preserved Tab 1 active by default; Tabs 2, 3, and 4 remain completely hidden until explicitly clicked.
      - Updated `switchNavTab(tabName, ev)` to seamlessly route between `'live'`, `'optimizer'`, `'twinsync'`, and `'audio'`.
   2. Synthetic Acoustic Model Disclaimer Banner & Action Controls:
      - Prominent amber warning banner: `SYNTHETIC DIGITAL TWIN ACOUSTIC MODEL — GENERATED FROM KINEMATIC & KIENZLE TELEMETRY`.
      - Controls: "Run Live Audio-Data Chatter Cut (STEEL_4140)" button (calls `POST /api/run` with `audio_data: true`), "Load Latest Spectrogram Report" button (calls `GET /api/audio/latest`), Master Audio Volume slider (0%–100%) and Mute / Unmute toggle button (calls `POST /api/audio/settings`).
   3. 4 Audio Summary Metric KPI Cards:
      - **Audio vs. Physics Agreement (%)**: Temporal frame agreement with dynamic `≥ 85.0% PASS` badge.
      - **Chatter Detection Status**: Real-time / offline status (`CHATTER DETECTED` vs. `NOMINAL`) plus Peak Prominence (`dB`).
      - **Chatter Band Energy Ratio (1700–3400 Hz)**: Energy ratio with `< 28% NOMINAL` / `≥ 28% CHATTER` badge.
      - **Tooth-Pass & Peak Frequency**: Dual readout for $f_{\text{TPF}}$ (Hz) and identified peak frequency (Hz).
   4. Responsive HTML5 Canvas Time-Frequency Spectrogram (0–8000 Hz vs. Time):
      - Canvas ID: `audio-spectrogram-canvas` with Retina / High-DPI scaling.
      - Time-frequency power density heatmap rendered across 32 compressed frequency bands ($0\text{--}8000\text{ Hz}$).
      - Horizontal dashed boundary markers (`[6, 4]`, `#f43f5e`) and subtle rose shading highlighting the $1700\text{--}3400\text{ Hz}$ Regenerative Chatter Band.
      - Color bar legend on the right representing power in decibels ($-60\text{ dB}$ to $+10\text{ dB}$).
      - Interactive hover inspection tooltip (`#audio-spectrogram-tooltip`): Displays Time (s), Frame index, Frequency Band (Hz), Power (dB), Chatter Band status, Energy Ratio (%), and Spectral Chatter classification.
   5. Backend Telemetry Pass-Through & REST Endpoints:
      - `TelemetryStore`: Pass-through of 9 scalar audio fields in $O(1)$ without FFT computation in the 30 Hz live loop.
      - `GET /api/audio/latest`: Discovers most recent `audio_*.json` report in `simulator/logs/` and serves HTTP 200 JSON with metadata, parameters, metrics, and full 32-band spectrogram frames.
      - `GET /api/audio/settings`: Serves HTTP 200 with current master volume and mute state.
      - `POST /api/audio/settings`: Updates master volume and mute state in `GLOBAL_STORE`.
      - `POST /api/run`: Parses optional `"audio_data": true` boolean in payload (defaults to `False`) and appends `--audio-data` to streaming arguments.
   6. Verification & Regression Results:
      - `GET /api/audio/latest`, `GET /api/audio/settings`, and `POST /api/audio/settings` verified against live HTTP server (HTTP 200, 335 spectrogram frames loaded).
      - All 11 phase tests passed consecutively with 0 errors: `--test-phase1` through `--test-phase11`.
      - Tabs 1–3, nominal CLI runs, and default Showcase Presets remain 100% bitwise untouched.
      - Zero Unreal Engine `.uasset` files or Blueprints modified (Step C4 handles Blueprint audio bindings).

- 28-11-2026: Implemented Feature C (`--audio-data`) Unreal Engine Audio Modulation & Telemetry Streaming (Step C4):
   1. Added 6 Blueprint Member Variables on `BP_VF2TR_Machine` (`/Game/CNC_Components/Blueprints/BP_VF2TR_Machine`):
      - `Audio_Data_Active` (Boolean, default `False`)
      - `Audio_Spindle_Pitch` (Double/Real, default `1.0`)
      - `Audio_Cutting_Gain` (Double/Real, default `1.0`)
      - `Audio_Chatter_Gain` (Double/Real, default `0.0`)
      - `Audio_Master_Volume` (Double/Real, default `1.0`)
      - `Audio_Muted` (Boolean, default `False`)
   2. Created Public Blueprint Function `Update_Audio_Telemetry`:
      - Inputs: `In_Audio_Data_Active` (Boolean), `In_Spindle_Pitch` (Real), `In_Cutting_Gain` (Real), `In_Chatter_Gain` (Real), `In_Master_Volume` (Real), `In_Muted` (Boolean).
      - Logic: Clamps `In_Master_Volume` to `[0.0, 1.0]`, assigns all 6 incoming parameters to corresponding member variables, and executes Return node.
   3. Updated Audio Synthesis Function `Update_CNC_Audio`:
      - Kept function graph intact (preventing call breakages in `Set_Signals` and `Event Tick`); rebuilt internal connections cleanly.
      - Effective Master Volume: Evaluates `0.0` if `Audio_Muted` is True, else `FClamp(Audio_Master_Volume, 0.0, 1.0)`.
      - Master Volume Scaling: Scales all 7 spatialized `AudioComponent` instances (`Audio_Spindle`, `Audio_Cutting`, `Audio_Coolant`, `Audio_Alarm`, `Audio_Servo`, `Audio_Door`, `Audio_ATC`) by `Effective_Master`.
      - Spindle Audio Modulation: When `Audio_Data_Active` is True, uses `Audio_Spindle_Pitch`; when False (default), preserves nominal dynamic pitch shifting `Clamp(Spindle_RPM / 5000.0, 0.45, 2.2)`. Volume scaled by `1.30 * Effective_Master`.
      - Cutting Audio Modulation: When `Audio_Data_Active` is True, pitch shifts upward with `1.0 + Audio_Chatter_Gain * 1.4` (producing distinct chatter whine when chatter is active) and volume scales with `1.40 * Audio_Cutting_Gain * Effective_Master`; when False (default), pitch is 1.0 and volume is `1.40 * Effective_Master`.
      - Preserved Event Tick order: Movement on `Axis_X/Y/Z` runs first in all modes, HUD/Print String executes last.
   4. Blueprint Compilation & Asset Persistence:
      - Compiled `BP_VF2TR_Machine` cleanly: status `BS_UP_TO_DATE: 3`, Total Errors: 0, Total Warnings: 0.
      - Saved `/Game/CNC_Components/Blueprints/BP_VF2TR_Machine` and `/Game/L_CNC_Machine` cleanly to disk via `EditorAssetLibrary.save_asset()`.
   5. Wired Telemetry Streaming in `simulator/stream_to_unreal.py`:
      - Implemented `AudioSettingsPoller` with cached/asynchronous background polling of `http://127.0.0.1:8050/api/audio/settings` (0.5s TTL, zero lock contention in 30 Hz loop).
      - Batched `Update_Audio_Telemetry` into frame Remote Control RPCs across `play(...)`, `replay_csv_run(...)`, `return_to_home(...)`, and exit/teardown handlers.
   6. Full Verification & Regression:
      - All 11 phase test suites passed consecutively with 0 errors: `--test-phase1` through `--test-phase11`.
      - Sample cut verification: `python -m simulator.machine_sim simulator/demo_cut.nc --material STEEL_4140 --audio-data` passed with 99.8% audio/physics agreement and 0.127 ms compute latency.
      - Dry-run verification: `python -m simulator.stream_to_unreal simulator/demo_cut.nc --dry-run --audio-data` passed with 100.0% agreement and 0.111 ms compute latency.

- 29-11-2026: Implemented Feature D (`--tcp`) 5-Axis Tool-Centre-Point Control (RTCP) Engine & Verification (Steps D1 & D2):
   1. Analytical TR160 Forward & Inverse Kinematics (`simulator/kinematics_5axis.py`):
      - Built `TR160Kinematics` using exact Haas CAD TR160 trunnion geometric offsets:
        * Table reference origin to A-tilt axis: $(X_{A0}, Y_{A0}, Z_{A0}) = (-38.100, -26.550, +31.203)\text{ cm}$.
        * Tilt axis to platter surface ($A$-to-platter offset): $d_{AC} = +0.323\text{ cm} = +3.226\text{ mm}$ ($+0.127\text{ in}$ from Haas CAD).
        * C-rotation axis through platter center: $(X_{C0}, Y_{C0}) = (-38.100, -25.546)\text{ cm}$.
      - Forward Kinematics (FK): Converts machine axis vector $(X_m, Y_m, Z_m, A_m, C_m)$ with tool length $L$ into workpiece-frame Tool-Centre-Point position $(X_w, Y_w, Z_w)$ and tool orientation vector $(I_w, J_w, K_w)$.
      - Inverse Kinematics (IK): Converts workpiece-frame TCP target $(X_w, Y_w, Z_w, A_w, C_w)$ into physical machine slide positions $(X_m, Y_m, Z_m)$ necessary to maintain the cutter tip fixed relative to workpiece geometry during simultaneous rotary tilting.
      - Mathematical singularity handling: Near $A = 0^\circ$ (gimbal lock where spindle and platter normal align), preserves previous $C$ angle to prevent numerical oscillations.
      - Physical travel limit verification: Checks machine coordinate bounds against Haas VF-2TR linear travels ($X \in [-38.1, +38.1]\text{ cm}$, $Y \in [-25.4, +25.4]\text{ cm}$, $Z \in [-50.8, 0.0]\text{ cm}$, $A \in [-120.0^\circ, +35.0^\circ]$), raising `ALARM_OVERTRAVEL_<AXIS>` if exceeded.
   2. 5-Axis RTCP Demonstration G-Code (`simulator/demo_5axis.nc`):
      - Machining simultaneous 5-axis sloped plane with tool $T02$ ($8\text{ mm}$ ball-nose, $L = 75.0\text{ mm}$, corner radius $r_\varepsilon = 4.0\text{ mm}$) in aluminum (`AL6061`).
      - Coordinated simultaneous $A$-tilt from $-20^\circ$ to $+20^\circ$ and $C$-rotation from $0^\circ$ to $180^\circ$ while maintaining constant cutter contact along a $15^\circ$ sloped workpiece face.
      - Runs smoothly in 1132 simulation frames (37.34 s duration) with 0 alarms and final state `DONE`.
   3. Phase 12 Verification Test Suite (`simulator/test_phase12.py`):
      - 5 comprehensive verification test suites:
        * Suite 1: Forward/Inverse analytical roundtrip consistency ($< 10^{-6}\text{ mm}$ numerical error across 1000 random orientations).
        * Suite 2: Whole-program trajectory tracking accuracy ($< 0.001\text{ mm}$ maximum TCP error over all 1132 frames of `demo_5axis.nc`).
        * Suite 3: Near-singularity stability ($A \in [-0.01^\circ, +0.01^\circ]$ produces stable finite kinematics without NaN or discontinuities).
        * Suite 4: Travel limit violation handling (correctly triggers `ALARM_OVERTRAVEL_*` when TCP targets demand moves outside physical envelopes).
        * Suite 5: Default compatibility (omitting `--tcp` preserves identical 3-axis + rotary table kinematics across Phases 1–11).
   4. Pipeline Integration:
      - Integrated `--tcp` into `simulator/machine_sim.py`, `simulator/stream_to_unreal.py`, and `simulator/digital_thread.py`.
      - Enriched telemetry row output with `tcp_active` (boolean) and `tcp_tip_error_mm` (float).
      - CLI flag `--test-phase12` added to `machine_sim.py`.

- 29-11-2026: Implemented Feature D (`--tcp`) Web Dashboard Integration & Showcase Preset 5 (Step D3):
   1. Web Dashboard Telemetry & State Pass-Through (`simulator/web_dashboard.py`):
      - Added `tcp_active` (default `False`) and `tcp_tip_error_mm` (default `0.0`) to `TelemetryStore.__init__`, `push()`, and `load_csv_trace()`.
      - Added CSS `.btn-preset-tcp` with cyan/emerald gradient styling and interactive hover states.
   2. Interactive UI & Launcher Controls (`simulator/web_dashboard.py`):
      - Added `id="kpi-rtcp-status"` inside the 5-Axis Kinematics KPI card: displays green badge `RTCP: ON (err 0.000 mm)` when active, hidden otherwise.
      - Added `id="launcher-rtcp-badge"` inside the Live Run Launcher header for immediate operational status.
      - Added `5. 5-Axis RTCP Sloped Face (Ph 12)` button to One-Click Showcase Presets bar.
      - Added `simulator/demo_5axis.nc (5-Axis RTCP Sloped Face)` to Program `<select>` in Tab 1 and Tab 2.
      - Added `5-Axis RTCP (--tcp)` checkbox (`id="launch-tcp"`) to custom run controls (unchecked / False by default).
   3. Frontend Client Logic (`SHOWCASE_PRESETS`, `launchShowcasePreset`, `triggerLiveRun`, `updateUI`):
      - Added Preset 5 to `SHOWCASE_PRESETS`: program `simulator/demo_5axis.nc`, material `AL6061`, `tcp: true`, `adaptive: false`, `auto_atc: false`, `ssv: false`, `thermal_comp: false`.
      - Presets 1–4 omit `tcp` (default `false`), ensuring `--tcp` is never passed unless Preset 5 or `#launch-tcp` is selected.
      - `updateUI(c)` updates `#kpi-rtcp-status` and `#launcher-rtcp-badge` dynamically at 30 Hz.
   4. Backend REST API (`POST /api/run`):
      - Parses optional `"tcp": true` in JSON request payload and appends `--tcp` to `stream_to_unreal.py` invocation arguments.
   5. Comprehensive Regression & System Verification:
      - All 12 test suites passed consecutively with 0 errors: `python -m simulator.machine_sim --test-phase1` through `--test-phase12`.
      - Verified backend command construction: Presets 1–4 omit `--tcp`, Preset 5 includes `--tcp`.
      - Machine simulation runs cleanly: 1132 samples, 0 over-travel alarms, final state DONE.
      - Zero Unreal Engine `.uasset` files or Blueprints modified.

- 30-11-2026: Implemented Feature E Step F5a (`spindle_head` Explode/Restore Motion + Multi-Slot Cache + Glow Gating) on `BP_VF2TR_Machine`:
   1. Multi-Slot Material Cache & Rotary Initial Location:
      - Updated `Init_Fault_View_Cache` in `BP_VF2TR_Machine` to cache all 96 material slots across all 22 components in `FaultView_HomeMaterials`.
      - Cached `BP_VF2TR_RotaryAssembly` initial relative location in `FaultView_HomeLocations["BP_VF2TR_RotaryAssembly"]` (ready for Step F5b rigid body translation).
      - Updated `Restore_Fault_Materials` to restore all 92 non-stationary material slots across 21 components from `FaultView_HomeMaterials`.
   2. Event Tick Order & Legacy Glow Subordination:
      - Maintained exact Event Tick order: `Axis Motion -> Spindle Rotation -> Update_Fault_View_Explode (Branch) -> HUD Readout -> Fault Highlighting`.
      - Gated `Update_Fault_View_Explode(DeltaSeconds)` behind `Branch(FaultView_Active OR FaultView_Alpha > 0.0)` between Step 5 (`K2Node_VariableSet_39.then` - Set Spindle_RPM) and Step 6 (`K2Node_IfThenElse_0.execute` - Branch HUD).
      - Subordinated legacy `Spindle_MID` red alarm glow behind `Branch(NOT FaultView_Active)` before `K2Node_IfThenElse_1.execute` so it never conflicts with Fault View materials.
   3. Smooth Hermite Explode / Collapse for `spindle_head` (`37-2091-DEF-4`):
      - Added member variables `FaultView_Alpha` (Float, default `0.0`) and `FaultView_ExplodeDuration` (Float, default `1.5`).
      - In `Update_Fault_View_Explode(DeltaSeconds)`: interpolated `FaultView_Alpha` toward `1.0` (when `FaultView_Active AND FaultView_Exploding`) or `0.0` (when cleared) using `FInterpTo_Constant` at speed `0.666667` (1.5 s).
      - When `NOT FaultView_Active` and `FaultView_Alpha <= 0.0001`, snaps `FaultView_Alpha = 0.0` and resets `37-2091-DEF-4` to exact `FaultView_HomeLocations["37-2091-DEF-4"]`.
      - When animating: evaluated cubic Hermite ease $EasedAlpha = \alpha^2 \times (3 - 2\alpha)$ and applied local offset $(0.0, -115.350488 \times EasedAlpha, 0.0)\text{ cm}$ (mapping to exact world $+Z = +65.0\text{ cm}$ up under `Machine_Orient`'s Roll $+90^\circ$ and scale $0.5635$).
   4. Live Verification & Rigorous Metrics:
      - Full explosion test: $\alpha = 1.0000$, local offset $Y = -115.3505\text{ cm}$ (world $Z = +65.0000\text{ cm}$).
      - Full restore test: $\alpha = 0.0000$, restore error $= 0.000000\text{ cm}$ ($< 0.001\text{ cm}$).
      - Mid-explosion interrupted restore test ($\alpha \approx 0.467$): restore error $= 0.000000\text{ cm}$ ($< 0.001\text{ cm}$).
      - Blueprints and level saved with 0 compile errors and 0 warnings: `BP_VF2TR_Machine.uasset` and `L_CNC_Machine.umap`.
      - Regression test `--test-phase13` passed cleanly (0 errors).

- 30-11-2026: Implemented Feature E Step F5b (Explode/Restore Motion for All 12 Part Groups / 22 Movable Components) on `BP_VF2TR_Machine`:
   1. Parallel Target Array Architecture & Startup Initialization:
      - Added 3 member variables to `BP_VF2TR_Machine`: `FaultView_TargetComponents` (`Array<SceneComponent>`), `FaultView_TargetHomes` (`Array<Vector>`), and `FaultView_TargetLocalOffsets` (`Array<Vector>`).
      - Implemented `Init_Fault_View_Targets` called synchronously at the end of `Init_Fault_View_Cache` (Event BeginPlay): clears arrays and sequentially populates all 22 movable components across the 12 part groups in deterministic order (`COMPONENTS_ORDER`), capturing each component's live initial relative location in `FaultView_TargetHomes` and pre-converted parent-local offset in `FaultView_TargetLocalOffsets` (via `ParentComponent.GetComponentTransform().InverseTransformVector(DesiredWorldOffsetCm)` under `Machine_Orient`'s Roll $+90^\circ$ and scale $0.5635$).
      - Pre-converted local displacement vectors: `VF2_01_Base` (0.0, 62.112, 0.0), `37-0059-DEF` (0.0, 0.0, 79.858), `37-0281-DEF` (0.0, 0.0, 124.224), `BP_VF2TR_RotaryAssembly` (0.0, -25.288, 168.589), `37-2091-DEF-4` (0.0, -115.350, 0.0), `40T_Spindle_37-4212` (0.0, -159.716, 39.929), `HAAS-P-COOL` (97.604, -19.521, 19.521), doors (0.0, -15.084, 150.843), main enclosure (0.0, -141.970, -49.689), pendant (133.097, 0.0, 26.619), tool changer (-133.097, -13.310, 0.0), chip conveyor (-115.350, 11.535, 28.838).
      - Stationary anchors (`Column_New` / `37-4938-DEF`, `37-2104-DEF`, `37-3531-ARM-DEF`, `Coolant_FX`) excluded from target arrays, remaining strictly stationary at `[0, 0, 0]`.
      - Unified Rigid-Body Rotary Motion: `BP_VF2TR_RotaryAssembly` (`ChildActorComponent`) moves as a single rigid body along $(0.0, -25.288, 168.589)\text{ cm}$ without touching internal rotary pivots (`SM_RotaryBody`, `SM_Trunnion`, `SM_160mmPlatter`).
   2. High-Performance Macro-Based Explode Update (`Update_Fault_View_Explode`):
      - Built using two compact `ForEachLoop` macro nodes over `FaultView_TargetComponents`:
        * Snap Path (`NOT FaultView_Active AND FaultView_Alpha <= 0.0001`): Resets `FaultView_Alpha = 0.0`, then sequentially snaps all 22 components to `FaultView_TargetHomes[Index]`.
        * Animate Path: Evaluates cubic Hermite ease $EasedAlpha = \alpha^2 \times (3 - 2\alpha)$, computes `FaultView_TargetHomes[Index] + FaultView_TargetLocalOffsets[Index] * EasedAlpha`, and applies `K2_SetRelativeLocation`.
      - Completely eliminated bulky per-component node cascades (reduced function graph from >230 nodes to 28 nodes), eliminating wildcard operator type ambiguity and prevent Blueprint editor access violations.
   3. Verification & Numerical Precision:
      - Compiled cleanly with 0 errors and 0 warnings: `BP_VF2TR_Machine` (`BS_UP_TO_DATE: 3`) and `L_CNC_Machine` saved to disk.
      - Full explosion test ($\alpha = 1.0000$): Maximum position error across all 22 components was $0.000000\text{ cm}$.
      - Full collapse & restore test ($\alpha = 0.0000$): Maximum restore position error was $0.000000\text{ cm}$ ($< 0.001\text{ cm}$).
      - Mid-explosion interrupted restore test ($\alpha \approx 0.467 \to 0.0000$): Maximum restore error was $0.000000\text{ cm}$ ($< 0.001\text{ cm}$).
      - Stationary anchor verification: `Column_New`, `37-2104-DEF`, and `37-3531-ARM-DEF` remained exactly at $(0.0, 0.0, 0.0)$.
   4. Regression & Multi-Tool Demo:
      - All 13 self-test suites passed with 0 errors: `python -m simulator.machine_sim --test-phase1` through `--test-phase13`.
      - Standard multi-tool demo (`demo_multitool.nc`) completed cleanly in 5,575 simulation frames with final state `DONE` and `0` errors.

