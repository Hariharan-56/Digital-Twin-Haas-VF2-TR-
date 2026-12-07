(Haas VF-2TR Preset 2 Demo - Aggressive Multi-Lane Rectilinear Roughing in STEEL_4140)
G21 G90
M03 S5000
(Rapid to safe clearance plane 50mm above stock at A0 C0)
G00 X-60.0 Y-45.0 Z-200.0 A0.0 C0.0
(Controlled feed plunge into stock: Z = -255.0mm, ap = 5.0mm)
G1 Z-250 F540 ; OPT: AIR-CUT ACCELERATION (1.35x)
G1 Z-255 F308.9 ; OPT: STOCK-ENTRY (LOAD CLAMP <= 8.0%)
(Lane 1: Rectilinear roughing pass along +X)
G01 X60.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
(CW Arc corner transition to Lane 2)
G02 X75.0 Y-30.0 I0.0 J15.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
G01 Y-15.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
G02 X60.0 Y0.0 I-15.0 J0.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
(Lane 2: Rectilinear roughing pass along -X)
G01 X-60.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
(CCW Arc corner transition to Lane 3)
G03 X-75.0 Y15.0 I0.0 J15.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
G01 Y30.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
G03 X-60.0 Y45.0 I15.0 J0.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
(Lane 3: Rectilinear roughing pass along +X)
G01 X60.0 F308.9 ; OPT: LOAD CLAMP (13.5% -> 8.0%)
(Feed retract out of stock)
G1 Z-250 F308.9 ; OPT: STOCK-EXIT (LOAD CLAMP <= 8.0%)
G1 Z-200 F810 ; OPT: AIR-CUT ACCELERATION (1.35x)
(Clean retract to home origin)
G00 Z0.0
G00 X0.0 Y0.0 A0.0 C0.0
M05
M30
