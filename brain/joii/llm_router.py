"""LLM router (conscious layer).

Cycles between Haiku, DeepSeek and other cheap models behind one interface,
handling provider differences, fallbacks and cost. API keys come only from
.env.

v0 tech: provider SDKs. Not implemented yet (milestone 5).
"""
