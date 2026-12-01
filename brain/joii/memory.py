"""Memory.

JSON store of episodes written by the LLM itself. Each episode holds its
optics (camera frame, sensor state, mood, owner expression) and its
description as one record with equal weight: the image stays as it was, the
description may be rewritten through reflection and dreams. Supports
embedding search for retrieval and periodic reflection into higher-level
conclusions. Dreams are stored separately and tagged as dreams.

v0 tech: JSON + local embeddings. Not implemented yet (milestone 7).
"""
