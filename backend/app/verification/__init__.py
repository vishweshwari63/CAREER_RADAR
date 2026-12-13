"""Unified Opportunity Verification Pipeline for CareerRadar."""

from backend.app.verification.confidence import (
    CONFIDENCE_DISCLAIMER,
    compute_verification_confidence,
)
from backend.app.verification.data_validator import validate_job_metadata
from backend.app.verification.duplicate_detector import detect_opportunity_duplicates
from backend.app.verification.source_classifier import (
    SOURCE_CATEGORIES,
    classify_source_url,
)
from backend.app.verification.status_evaluator import (
    APPLICATION_AVAILABILITY_STATES,
    CANONICAL_VERIFICATION_STATUSES,
    evaluate_verification_status,
)
from backend.app.verification.url_resolver import (
    extract_ats_job_id,
    resolve_application_url,
)

__all__ = [
    "APPLICATION_AVAILABILITY_STATES",
    "CANONICAL_VERIFICATION_STATUSES",
    "CONFIDENCE_DISCLAIMER",
    "SOURCE_CATEGORIES",
    "classify_source_url",
    "compute_verification_confidence",
    "detect_opportunity_duplicates",
    "evaluate_verification_status",
    "extract_ats_job_id",
    "resolve_application_url",
    "validate_job_metadata",
]
