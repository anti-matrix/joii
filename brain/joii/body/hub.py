"""Body hub (body interface layer).

WebSocket server that body components (the phone face app now, ESP32 boards
later) connect to. It validates every message against the protocol envelope
(v, kind, name, ts, src, data), records the capabilities announced in each
`hello`, forwards body events up to the reflex/cerebellum layers, and sends
brain commands down only to components that announced the matching capability.

v0 tech: `websockets`. Not implemented yet (milestone 2).
"""
