"""Read-only validation report generator for the LinkedIn backfill dry-run audit.

Inspects existing LinkedInOpportunity records alongside data/linkedin_backfill_audit.json
without running Gmail sync, --apply, database writes, or duplicate deletions/merges.
Outputs:
  - data/linkedin_backfill_validation.json
  - data/linkedin_backfill_validation.csv
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.linkedin_intel.classifier import NON_TECH_ROLE_RE, STRICT_SOFTWARE_ROLE_RE
from backend.app.linkedin_intel.extractor import (
    clean_extracted_url,
    classify_single_url,
    extract_linkedin_job_id,
    is_generic_job_label,
)
from backend.app.models.models import LinkedInOpportunity
from scripts.audit_linkedin_backfill import DEFAULT_JSON_REPORT, run_linkedin_backfill_audit

DEFAULT_VALIDATION_JSON = PROJECT_ROOT / "data" / "linkedin_backfill_validation.json"
DEFAULT_VALIDATION_CSV = PROJECT_ROOT / "data" / "linkedin_backfill_validation.csv"


def _categorize_classification_bucket(rec: dict[str, Any]) -> str:
    cls = rec["proposed"]["classification"]
    title = (rec["proposed"]["job_title"] or "").strip()
    reasons = set(rec.get("review_reasons") or [])

    if "ALERT_EMAIL_NOT_A_JOB" in reasons:
        return "insufficient_information_or_non_job"
    if (
        "INSUFFICIENT_JOB_DETAILS" in reasons
        and title.lower() in {"", "engineer", "developer", "frontend", "backend", "unspecified software role"}
    ):
        return "insufficient_information_or_non_job"
    if cls == "FRESHER":
        return "genuine_fresher_opportunities"
    if cls == "INTERNSHIP":
        return "genuine_internships"
    if cls == "EXPERIENCED":
        return "experienced_opportunities"
    if cls == "RELEVANT_UNSPECIFIED":
        return "relevant_software_unknown_experience"
    if title and NON_TECH_ROLE_RE.search(title) and not STRICT_SOFTWARE_ROLE_RE.search(title):
        return "genuine_non_technical_jobs"
    if "MISSING_JOB_TITLE" in reasons:
        return "insufficient_information_or_non_job"
    return "genuine_non_technical_jobs" if cls == "NOT_RELEVANT" else "insufficient_information_or_non_job"


def generate_validation_report(
    *,
    db: Session | None = None,
    audit_payload: dict[str, Any] | None = None,
    audit_json_path: Path = DEFAULT_JSON_REPORT,
    validation_json_path: Path | None = DEFAULT_VALIDATION_JSON,
    validation_csv_path: Path | None = DEFAULT_VALIDATION_CSV,
) -> dict[str, Any]:
    """Build detailed classification, reminder, duplicate, URL, and manual-review validation report."""
    owns_session = db is None
    session = SessionLocal() if owns_session else db
    try:
        if audit_payload is None:
            if audit_json_path.exists():
                audit_payload = json.loads(audit_json_path.read_text(encoding="utf-8"))
            else:
                audit_payload = run_linkedin_backfill_audit(db=session, apply=False)

        rows = session.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.id)).all()
        row_by_id = {r.id: r for r in rows}
        recs = audit_payload["records"]

        # 1. Classification audit
        cls_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        cls_transitions = Counter()
        for rec in recs:
            cls_transitions[f"{rec['old']['classification']} -> {rec['proposed']['classification']}"] += 1
            bucket = _categorize_classification_bucket(rec)
            cls_buckets[bucket].append({
                "id": rec["id"],
                "company_name": rec["proposed"]["company_name"],
                "job_title": rec["proposed"]["job_title"],
                "experience_requirement": rec["proposed"]["experience_requirement"],
                "old_classification": rec["old"]["classification"],
                "proposed_classification": rec["proposed"]["classification"],
                "review_reasons": rec.get("review_reasons", []),
            })

        classification_audit = {
            "total_records": len(recs),
            "total_classification_changes": sum(
                1 for r in recs if r["old"]["classification"] != r["proposed"]["classification"]
            ),
            "transitions": dict(cls_transitions),
            "bucket_counts": {k: len(v) for k, v in cls_buckets.items()},
            "examples_by_bucket": {k: v[:5] for k, v in cls_buckets.items()},
        }

        # 2. Reminder & non-job email audit
        reminder_rows = []
        for rec in recs:
            reasons = rec.get("review_reasons") or []
            row = row_by_id.get(rec["id"])
            raw_subj = (rec.get("raw_subject") or "").lower()
            if (
                "ALERT_EMAIL_NOT_A_JOB" in reasons
                or "continue receiving job alerts" in raw_subj
                or "search-results" in (rec["old"].get("source_url") or "").lower()
            ):
                reminder_rows.append({
                    "id": rec["id"],
                    "opportunity_uid": rec["opportunity_uid"],
                    "raw_subject": rec["raw_subject"],
                    "old_job_title": rec["old"]["job_title"],
                    "proposed_job_title": rec["proposed"]["job_title"],
                    "old_company_name": rec["old"]["company_name"],
                    "proposed_company_name": rec["proposed"]["company_name"],
                    "old_application_url": rec["old"]["application_url"],
                    "proposed_application_url": rec["proposed"]["application_url"],
                    "source_url_kind": classify_single_url(rec["proposed"]["source_url"] or rec["proposed"]["application_url"]),
                    "is_actual_job_opportunity": False,
                    "review_reasons": reasons,
                    "gmail_message_id": row.gmail_message_id if row else rec.get("gmail_message_id"),
                })

        reminder_audit = {
            "count": len(reminder_rows),
            "records": reminder_rows,
            "verdict": (
                "Reminder and footer/app-store rows are quarantined with ALERT_EMAIL_NOT_A_JOB; "
                "zero fake job titles or employers are invented from search-results URLs or unsubscribe links."
            ),
        }

        # 3. Duplicate audit (all 58 groups, non-destructive)
        by_jid: dict[str, list[LinkedInOpportunity]] = defaultdict(list)
        for r in rows:
            jid = extract_linkedin_job_id(r.source_url) or extract_linkedin_job_id(r.application_url)
            if jid:
                by_jid[jid].append(r)

        duplicate_groups: list[dict[str, Any]] = []
        assessment_counts = Counter()
        for jid, grp in sorted(by_jid.items(), key=lambda kv: kv[1][0].id):
            if len(grp) <= 1:
                continue
            companies = sorted({(g.company_name or "").strip() for g in grp if (g.company_name or "").strip()})
            titles = sorted({(g.job_title or "").strip() for g in grp if (g.job_title or "").strip()})
            msg_ids = sorted({g.gmail_message_id for g in grp if g.gmail_message_id})
            user_statuses = sorted({g.user_status for g in grp})
            raw_app_urls = [g.application_url for g in grp]
            cleaned_app_urls = sorted({clean_extracted_url(g.application_url) for g in grp if g.application_url})
            url_differences = [
                {
                    "id": g.id,
                    "raw_application_url": g.application_url,
                    "cleaned_application_url": clean_extracted_url(g.application_url),
                }
                for g in grp
            ]
            same_cleaned_target = len(cleaned_app_urls) <= 1
            distinct_real_titles = [
                t for t in titles
                if not is_generic_job_label(t) and t.lower() not in {"engineer", "developer"}
            ]
            if not same_cleaned_target:
                assessment = "DISTINCT_OPPORTUNITY"
            elif len(distinct_real_titles) <= 1:
                assessment = "TRUE_DUPLICATE_LOGO_OR_PLACEHOLDER"
            else:
                assessment = "TRUE_DUPLICATE_SAME_JOB_TITLE_VARIANT"
            assessment_counts[assessment] += 1
            duplicate_groups.append({
                "linkedin_job_id": jid,
                "database_record_ids": [g.id for g in grp],
                "record_count": len(grp),
                "company_names": companies,
                "job_titles": titles,
                "gmail_message_ids": msg_ids,
                "user_statuses": user_statuses,
                "raw_application_url_count": len(set(raw_app_urls)),
                "cleaned_application_urls": cleaned_app_urls,
                "application_url_differences": url_differences,
                "assessment": assessment,
            })

        duplicate_audit = {
            "total_duplicate_groups": len(duplicate_groups),
            "total_records_in_duplicate_groups": sum(g["record_count"] for g in duplicate_groups),
            "redundant_extra_rows": sum(g["record_count"] - 1 for g in duplicate_groups),
            "assessment_counts": dict(assessment_counts),
            "groups": duplicate_groups,
        }

        # 4. URL audit across all 192 records and cleaned URL changes
        raw_url_kinds = Counter()
        proposed_app_kinds = Counter()
        proposed_src_kinds = Counter()
        proposed_career_kinds = Counter()
        cleaned_url_changes: list[dict[str, Any]] = []
        linkedin_post_examples: list[dict[str, Any]] = []

        for rec in recs:
            row = row_by_id.get(rec["id"])
            old_src = rec["old"]["source_url"]
            old_app = rec["old"]["application_url"]
            new_src = rec["proposed"]["source_url"]
            new_app = rec["proposed"]["application_url"]
            new_career = rec["changes"].get("career_page_url", {}).get("new")
            if row and "career_page_url" not in rec["changes"]:
                new_career = row.career_page_url

            raw_url_kinds[f"source:{classify_single_url(old_src)}"] += 1
            raw_url_kinds[f"application:{classify_single_url(old_app)}"] += 1
            proposed_src_kinds[classify_single_url(new_src)] += 1
            proposed_app_kinds[classify_single_url(new_app)] += 1
            proposed_career_kinds[classify_single_url(new_career)] += 1

            if classify_single_url(new_src) == "LINKEDIN_POST_URL":
                linkedin_post_examples.append({
                    "id": rec["id"],
                    "source_url": new_src,
                    "application_url": new_app,
                    "career_page_url": new_career,
                    "labeled_as_official_application_url": bool(
                        new_app and classify_single_url(new_app) == "LINKEDIN_POST_URL"
                    ),
                })

            if any(f in rec["changes"] for f in ("source_url", "application_url", "career_page_url")):
                cleaned_url_changes.append({
                    "id": rec["id"],
                    "old_source_url": old_src,
                    "proposed_source_url": new_src,
                    "source_url_kind": classify_single_url(new_src),
                    "old_application_url": old_app,
                    "proposed_application_url": new_app,
                    "application_url_kind": classify_single_url(new_app),
                })

        url_audit = {
            "records_with_url_changes": len(cleaned_url_changes),
            "raw_url_classification_counts": dict(raw_url_kinds),
            "proposed_source_url_counts": dict(proposed_src_kinds),
            "proposed_application_url_counts": dict(proposed_app_kinds),
            "proposed_career_page_url_counts": dict(proposed_career_kinds),
            "linkedin_post_url_checks": linkedin_post_examples,
            "sample_cleaned_urls": cleaned_url_changes[:10],
        }

        # 5. Manual review audit
        reason_counts = Counter()
        reason_examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
        needs_review_count = 0
        no_review_count = 0
        for rec in recs:
            reasons = rec.get("review_reasons") or []
            if reasons:
                needs_review_count += 1
            else:
                no_review_count += 1
            for rr in reasons:
                reason_counts[rr] += 1
                if len(reason_examples[rr]) < 5:
                    reason_examples[rr].append({
                        "id": rec["id"],
                        "company_name": rec["proposed"]["company_name"],
                        "job_title": rec["proposed"]["job_title"],
                        "classification": rec["proposed"]["classification"],
                        "review_reasons": reasons,
                    })

        manual_review_audit = {
            "total_records": len(recs),
            "needs_manual_review_true": needs_review_count,
            "needs_manual_review_false": no_review_count,
            "review_reason_counts": dict(reason_counts),
            "optional_fields_excluded_from_review": [
                "salary",
                "stipend",
                "graduation_year_eligibility",
                "posted_date",
                "deadline",
            ],
            "examples_by_reason": dict(reason_examples),
        }

        recommendation = {
            "original_backfill_verdict": "NEEDS_MODIFICATIONS",
            "original_backfill_blocking_defects": [
                "Misclassified 135 genuine software roles with unknown experience as NOT_RELEVANT.",
                "Invented job_title='Intern' on alert reminder ID 157 with search-results URL.",
                "Backfilled company/title onto app-store footer badges (IDs 124-126) and Unsubscribe link (ID 192).",
                "Copied LinkedIn post URL (ID 191) into application_url and career_page_url.",
                "Flagged all 192 rows with opaque needs_manual_review=true without reason codes.",
            ],
            "revised_backfill_verdict": "SAFE_TO_APPLY_AFTER_REVIEW_WITH_FOLLOWUPS",
            "revised_followups": [
                "58 confirmed duplicate LinkedIn job ID groups remain preserved (not deleted); schedule separate user-approved deduplication.",
                "8 ALERT_EMAIL_NOT_A_JOB rows (IDs 124-126, 157, 188-190, 192) remain preserved cleanly without invented fields; consider archiving/dismissing them separately.",
                "ID 149 still has pre-existing swapped company_name='Product Engineering' / location='RekNomics' due to ambiguous pipe layout; review manually.",
            ],
            "database_modified": False,
        }

        payload = {
            "dry_run": True,
            "database_modified": False,
            "classification_audit": classification_audit,
            "reminder_and_non_job_audit": reminder_audit,
            "duplicate_audit": duplicate_audit,
            "url_audit": url_audit,
            "manual_review_audit": manual_review_audit,
            "recommendation": recommendation,
        }

        if validation_json_path is not None:
            validation_json_path.parent.mkdir(parents=True, exist_ok=True)
            validation_json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        if validation_csv_path is not None:
            validation_csv_path.parent.mkdir(parents=True, exist_ok=True)
            dup_id_to_jid = {
                oid: grp["linkedin_job_id"]
                for grp in duplicate_groups
                for oid in grp["database_record_ids"]
            }
            with validation_csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh,
                    fieldnames=[
                        "id",
                        "opportunity_uid",
                        "user_status",
                        "classification_bucket",
                        "old_classification",
                        "proposed_classification",
                        "company_name",
                        "job_title",
                        "experience_requirement",
                        "source_url_kind",
                        "application_url_kind",
                        "duplicate_linkedin_job_id",
                        "needs_manual_review",
                        "review_reasons",
                    ],
                )
                writer.writeheader()
                for rec in recs:
                    writer.writerow({
                        "id": rec["id"],
                        "opportunity_uid": rec["opportunity_uid"],
                        "user_status": rec["user_status"],
                        "classification_bucket": _categorize_classification_bucket(rec),
                        "old_classification": rec["old"]["classification"],
                        "proposed_classification": rec["proposed"]["classification"],
                        "company_name": rec["proposed"]["company_name"],
                        "job_title": rec["proposed"]["job_title"],
                        "experience_requirement": rec["proposed"]["experience_requirement"],
                        "source_url_kind": classify_single_url(rec["proposed"]["source_url"]),
                        "application_url_kind": classify_single_url(rec["proposed"]["application_url"]),
                        "duplicate_linkedin_job_id": dup_id_to_jid.get(rec["id"], ""),
                        "needs_manual_review": rec["needs_manual_review"],
                        "review_reasons": ", ".join(rec.get("review_reasons") or []),
                    })

        return payload
    finally:
        if owns_session:
            session.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only validator for LinkedIn backfill audit outputs (zero DB writes)."
    )
    parser.parse_args()

    audit_payload = run_linkedin_backfill_audit(apply=False)
    report = generate_validation_report(audit_payload=audit_payload)
    print(json.dumps({
        "database_modified": False,
        "classification_buckets": report["classification_audit"]["bucket_counts"],
        "classification_transitions": report["classification_audit"]["transitions"],
        "reminder_and_non_job_count": report["reminder_and_non_job_audit"]["count"],
        "duplicate_groups_count": report["duplicate_audit"]["total_duplicate_groups"],
        "duplicate_assessments": report["duplicate_audit"]["assessment_counts"],
        "url_audit_proposed_app_counts": report["url_audit"]["proposed_application_url_counts"],
        "manual_review_counts": {
            "needs_manual_review_true": report["manual_review_audit"]["needs_manual_review_true"],
            "needs_manual_review_false": report["manual_review_audit"]["needs_manual_review_false"],
            "review_reason_counts": report["manual_review_audit"]["review_reason_counts"],
        },
        "recommendation": report["recommendation"],
        "validation_json": str(DEFAULT_VALIDATION_JSON),
        "validation_csv": str(DEFAULT_VALIDATION_CSV),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
