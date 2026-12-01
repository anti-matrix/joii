"""SensorServer bridge (body interface layer).

Connects as a WebSocket client to the SensorServer app on the phone and
converts its raw readings into protocol streams/events: `motion` (ax, ay, az,
gx, gy, gz at 50 Hz), `light` (lux at 2 Hz) and `proximity` (near, cm, on
change). Raw senses only: derived events such as "picked up" belong to the
reflex and cerebellum layers.

v0 tech: `websockets` client. Not implemented yet (milestone 3).
"""
