(Haas VF-2TR Over-Travel Test - ~4.2s normal approach before X-axis travel limit violation)
G21 G90
M03 S6000
(1. Spindle spin-up and rotary/Z approach)
G00 Z-15.0 A10.0 C20.0
G01 Z-45.0 F2000.0
(2. Smooth linear approach inside safe envelope)
G01 X150.0 Y30.0 F6000.0
G01 X260.0 Y0.0 F6000.0
(3. Traverse past Haas VF-2TR +381 mm / +38.1 cm X-axis limit)
G01 X450.0 F6000.0
M30
