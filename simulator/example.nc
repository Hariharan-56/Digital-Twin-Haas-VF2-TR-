(Example program - units inches, positions are distance from home)
G20 G90
M3 S5000
G0 X5 Y2 Z0
G0 Z4
G1 Z6 F30
G1 X10 F40
G1 Y6
G1 X5
G1 Y2
G0 Z0
G0 A30 C90
G1 A60 C180 F20
G4 P1
G0 X0 Y0 A0 C0
M5
M30
