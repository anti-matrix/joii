"""Mind (conscious layer).

Runs only on salient events, or every 30 to 60 seconds while someone is
present. Builds the prompt from salient events, mood and retrieved memories,
calls the LLM router, and parses the JSON reply
({"say", "emotion", "actions", "memory_note"}) into body commands and memory
notes. Its self-model says plainly what joii is, who built it and what it
runs on.

v0 tech: LLM router. Not implemented yet (milestone 5).
"""
