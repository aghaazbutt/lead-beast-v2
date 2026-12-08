"""Load and validate pack YAML files (pack.yaml + problems.yaml)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from leadbeast.core.errors import ValidationFailed
from leadbeast.packs.schema import PackSpec, ProblemSpec


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValidationFailed(f"{path}: expected a YAML mapping at top level")
    return data


def load_pack(pack_dir: Path) -> PackSpec:
    """Load `pack.yaml` from pack_dir. Optionally merge `problems.yaml`.

    Example layout::

        packs/visibility_gap/
          pack.yaml       # main pack config
          problems.yaml   # Problem Library (§19.2)
    """
    pack_path = pack_dir / "pack.yaml"
    if not pack_path.exists():
        raise ValidationFailed(f"No pack.yaml at {pack_path}")

    main = _read_yaml(pack_path)
    problems_path = pack_dir / "problems.yaml"
    if problems_path.exists():
        problems_doc = _read_yaml(problems_path)
        merged_problems = problems_doc.get("problems", [])
        main.setdefault("problems", []).extend(merged_problems)
        if "pressure" in problems_doc and "pressure" not in main:
            main["pressure"] = problems_doc["pressure"]

    try:
        pack = PackSpec.model_validate(main)
    except ValidationError as e:
        raise ValidationFailed(f"{pack_path}: {e}") from e

    # §19.2 loader invariant — every problem's symptoms must be produced by a signal
    # the pack lists. We check this at load time.
    all_signal_names = {s.signal for s in pack.all_signals()}
    for p in pack.problems:
        for sym in p.symptoms:
            if sym.signal not in all_signal_names and sym.signal not in _KNOWN_DETECTOR_SIGNALS:
                raise ValidationFailed(
                    f"problem {p.id} references signal {sym.signal!r} "
                    f"that is not produced by any enabled detector"
                )
    return pack


def validate_problem(data: dict[str, Any]) -> ProblemSpec:
    """Validate one problem definition (used by CLI `lb problem validate`)."""
    return ProblemSpec.model_validate(data)


# Signals produced by built-in detectors (keep in sync with src/leadbeast/detectors/).
# Loader accepts these as "known" even if the pack doesn't list them under weights.
_KNOWN_DETECTOR_SIGNALS: frozenset[str] = frozenset(
    {
        # Dev Spec §9 built-ins
        "has_website",
        "domain_alive",
        "parked",
        "mobile_friendly",
        "load_time",
        "https",
        "last_updated",
        "contact_path",
        "booking_or_call_capture",
        "listing_claimed",
        "photo_count",
        "hours_present",
        "review_count",
        "review_velocity",
        "last_review_age",
        "map_pack_rank",
        "organic_rank",
        "ads_seen",
        "social_active",
        "fresh_content",
        "email_list_signup",
        "pixels",
        "cms",
        "email_platform",
        "chat_widget",
        "booking_widget",
        "crm_forms",
        "open_status",
        "recent_activity",
        "closure_signals",
        "licence_active",
        "licence_type",
        "issued_date",
        "size_band",
        "size_source",
        "operating_style",
        # §19.4
        "review_mentions_unanswered",
        "review_mentions_delay",
        "review_mentions_no_callback",
        "urgent_help_post",
        "repeated_post",
        "hiring_post",
        "hiring_repost",
        "immediate_start",
        "site_down",
        "cert_expired",
        "domain_expiring",
        "permit_open",
        "permit_overdue",
        "owner_change",
        "new_location",
        "licence_renewal_due",
        # §26
        "schema_presence",
        # §29
        "geo_visibility",
        # §30 (agency readiness)
        "social_activity_gap",
        "ads_account_status",
        "email_capture_present",
        "blog_activity_gap",
        "review_response_rate",
        "branding_consistency",
        "analytics_tracking_present",
        "chatbot_present",
        "nap_consistency",
        "backlink_strength",
        "platform_age",
        "ssl_present",
        "ecommerce_ready",
        # §28
        "ai_mention",
    }
)
