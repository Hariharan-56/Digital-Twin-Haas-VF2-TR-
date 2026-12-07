(Haas VF-2TR Preset 4 Demo - Multi-Tool Roughing & Simultaneous 5-Axis Finishing)
(Stage 1: Bulk Planar Roughing with T01 12mm Flat Endmill at A0 C0)
G21 G90
T01 M06
M03 S5000
G00 X-50.0 Y-50.0 Z-200.0 A0.0 C0.0
(Controlled feed into stock)
G1 Z-250 F540 ; OPT: AIR-CUT ACCELERATION (1.35x)
G1 Z-280 F28.3 ; OPT: STOCK-ENTRY (LOAD CLAMP <= 8.0%)
(Planar rectilinear roughing passes in XY plane)
G01 X50.0 F28.3 ; OPT: LOAD CLAMP (72.9% -> 8.0%)
G01 Y50.0 F28.3 ; OPT: LOAD CLAMP (72.9% -> 8.0%)
G01 X-50.0 F28.3 ; OPT: LOAD CLAMP (72.9% -> 8.0%)
G01 Y-50.0 F28.3 ; OPT: LOAD CLAMP (72.9% -> 8.0%)
(Feed retract to clearance plane)
G1 Z-250 F308.9 ; OPT: STOCK-EXIT (LOAD CLAMP <= 8.0%)
G1 Z-200 F810 ; OPT: AIR-CUT ACCELERATION (1.35x)
M05

(Stage 2: Programmed M06 Tool Change to T02 8mm Ball-Nose Cutter)
T02 M06

(Stage 3: Simultaneous 5-Axis Precision Finishing with Tilting A and Rotating C)
M03 S6000
(Rapid to approach plane)
G00 X-50.0 Y-50.0 Z-200.0
(Feed down to finishing depth: ap = 0.4mm finish depth)
G1 Z-250 F472.5 ; OPT: AIR-CUT ACCELERATION (1.35x)
G1 Z-284 F19.5 ; OPT: STOCK-ENTRY (LOAD CLAMP <= 8.0%)
(Simultaneous 5-axis contoured finishing sweeps with trunnion tilt A[-25..+25] and platter rotation C[0..360])
G01 X-40.0 Y-40.0 Z-284.0 A-25.0 C0.0 F19.5 ; OPT: LOAD CLAMP (64.7% -> 8.0%)
G01 X40.0 Y-40.0 Z-283.6 A-12.5 C90.0 F19.8 ; OPT: LOAD CLAMP (64.0% -> 8.0%)
G01 X40.0 Y40.0 Z-284.0 A0.0 C180.0 F19.5 ; OPT: LOAD CLAMP (64.7% -> 8.0%)
G01 X-40.0 Y40.0 Z-283.6 A15.0 C270.0 F19.8 ; OPT: LOAD CLAMP (64.0% -> 8.0%)
G01 X-40.0 Y-40.0 Z-284.0 A25.0 C360.0 F19.5 ; OPT: LOAD CLAMP (64.7% -> 8.0%)
(Finishing perimeter pass with corner arcs)
G01 X50.0 A10.0 C360.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G02 X75.0 Y-25.0 I0.0 J25.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G01 Y25.0 A0.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G02 X50.0 Y50.0 I-25.0 J0.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G01 X-50.0 A-10.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G02 X-75.0 Y25.0 I0.0 J-25.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G01 Y-25.0 A0.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
G02 X-50.0 Y-50.0 I25.0 J0.0 F19.5 ; OPT: LOAD CLAMP (68.5% -> 8.0%)
(Feed retract out of stock)
G1 Z-250 F308.9 ; OPT: STOCK-EXIT (LOAD CLAMP <= 8.0%)
G1 Z-200 F810 ; OPT: AIR-CUT ACCELERATION (1.35x)
(Clean retract to home origin)
G00 Z0.0
G00 X0.0 Y0.0 A0.0 C0.0
M05
M30
