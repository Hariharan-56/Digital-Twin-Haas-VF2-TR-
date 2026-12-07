(Haas VF-2TR Preset 3 Demo - Angled 3+2 Indexed Pocket Milling with Auto-ATC Recovery)
G21 G90
(Orient rotary trunnion to angled pocket orientation A15.0 C45.0)
G00 X0.0 Y0.0 Z-50.0 A15.0 C45.0
M03 S5000
(Rapid to clearance plane)
G00 X-40.0 Y-40.0 Z-200.0
(Feed plunge into angled pocket face)
G01 Z-255.0 F400.0
(Multi-pass rectangular step-overs inside pocket)
(Pass 1: wear reaches 0.300mm mid-cut, triggering autonomous tool swap)
G01 X40.0 F600.0
G01 Y-20.0
G01 X-40.0
(Pass 2: continued cutting with fresh tool)
G01 Y0.0
G01 X40.0
G01 Y20.0
G01 X-40.0
(Pass 3: pocket floor cleanup)
G01 Y40.0
G01 X40.0
(Feed retract out of stock)
G01 Z-200.0 F600.0
(Clean retract to tool change clearance and restore A0 C0)
G00 Z0.0
G00 X0.0 Y0.0 A0.0 C0.0
M05
M30
