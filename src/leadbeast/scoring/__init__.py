"""M6 Scoring engine — pure function, no I/O.

Dev Spec §10 — same inputs + same pack version always produce the same result.
"""

from leadbeast.scoring.engine import Facts, score

__all__ = ["Facts", "score"]
