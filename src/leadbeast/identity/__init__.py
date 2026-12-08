"""M3 Identity resolution.

Dev Spec §11:
- Normalize names, phones (E.164), domains, addresses
- Block on same phone / same domain / same postcode + first-name-token
- Score pairs within a block with rapidfuzz
- Decide: merge above high threshold, review between, separate below
- Record why in identity_link; merges are reversible via unmerge(link_id)
- Design favours missing a merge over making a bad one
"""

from leadbeast.identity.compare import ComparisonResult, compare
from leadbeast.identity.decide import Decision, decide
from leadbeast.identity.normalize import Normalized, normalize

__all__ = ["ComparisonResult", "Decision", "Normalized", "compare", "decide", "normalize"]
