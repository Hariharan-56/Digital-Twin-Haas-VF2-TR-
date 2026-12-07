(Haas VF-2TR Preset 1 Demo - Safety Crash Guard)
G21 G90
M03 S6000
(Diagonal G00 rapid positioning across X/Y at safe Z height)
G00 X-120.0 Y-120.0 Z-50.0 A0.0 C0.0
(Position to stock center at safe clearance plane)
G00 X0.0 Y0.0 Z-200.0
(Brief dwell)
G04 P1.0
(Fatal high-speed G00 plunge directly into stock volume Z=-280mm vs top Z=-250mm)
G00 Z-280.0
