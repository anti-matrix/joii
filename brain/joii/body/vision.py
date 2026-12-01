"""Vision (senses).

Reads the DroidCam video stream from the phone on the LAN, runs motion and
face detection, and takes snapshots on request (the "optics" stored with each
memory episode). Video bypasses the body protocol; the brain reads the stream
directly.

v0 tech: OpenCV, MediaPipe face detection. Not implemented yet (milestone 4).
"""
