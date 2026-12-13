"""Non-destructive backfill audit (dry-run by default) for linkedin_opportunities.

Reprocesses stored Gmail / LinkedIn opportunity records using the improved
extractor, URL cleaner, and classifier without modifying the database unless
--apply AND explicit database backup confirmation (--confirm-backup --backup-file)
are supplied.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import nullcontext
import csv
from datetime import datetime, timezone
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
from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.extractor import (
    clean_extracted_url,
    classify_single_url,
    extract_linkedin_job_id,
    extract_opportunity_fields,
    is_generic_job_label,
    is_linkedin_url,
    parse_email_subject,
)
from backend.app.linkedin_intel.validator import validate_linkedin_opportunity
from backend.app.matching.job_classifier import extract_experience_details
from backend.app.matching.job_normalizer import normalize_text
from backend.app.models.models import LinkedInOpportunity

DEFAULT_JSON_REPORT = PROJECT_ROOT / "data" / "linkedin_backfill_audit.json"
DEFAULT_CSV_REPORT = PROJECT_ROOT / "data" / "linkedin_backfill_audit.csv"

CORRUPT_LOCATION_TOKENS = {"at", "in", "on", "view job", "apply", "apply now", "easy apply"}
CORRUPT_COMPANY_TOKENS = {"at", "in", "on", "view job", "apply", "apply now", "easy apply"}
GENERIC_SINGLE_WORD_TITLES = {"engineer", "developer", "intern", "frontend", "backend", "associate"}


def _is_non_job_record(row: LinkedInOpportunity, extracted: dict[str, Any]) -> bool:
    if extracted.get("is_alert_reminder"):
        return True
    if parse_email_subject(row.raw_subject).get("is_reminder"):
        return True
    if (row.job_title or "").strip().lower() == "unsubscribe":
        return True
    src_kind = classify_single_url(clean_extracted_url(row.source_url) or row.source_url)
    app_kind = classify_single_url(clean_extracted_url(row.application_url) or row.application_url)
    if src_kind == "LINKEDIN_SEARCH_RESULTS_URL":
        return True
    if app_kind in {"LINKEDIN_SEARCH_RESULTS_URL", "NON_JOB_UTILITY_URL"} and src_kind in {
        "MALFORMED_OR_MISSING_URL",
        "LINKEDIN_SEARCH_RESULTS_URL",
        "NON_JOB_UTILITY_URL",
    }:
        return True
    return False


def _is_corrupt_company(row: LinkedInOpportunity) -> bool:
    if row.employer_verified or row.matched_company_id or row.verification_status == "VERIFIED":
        return False
    comp = (row.company_name or "").strip()
    if not comp:
        return True
    if "\n" in comp or "http://" in comp.lower() or "https://" in comp.lower() or comp.lower().endswith("\nhttps"):
        return True
    if comp.lower() in CORRUPT_COMPANY_TOKENS:
        return True
    title_lower = (row.job_title or "").lower()
    # Old parser error: "Jobs similar to <Role> at <Company>" or long title phrase copied into company_name
    if title_lower.startswith("jobs similar to ") and comp.lower() in title_lower:
        return True
    if len(comp) >= 20 and comp.lower() in title_lower and len(comp) >= max(20, int(len(title_lower) * 0.6)):
        return True
    return False


def _is_corrupt_location(loc: str | None) -> bool:
    if not loc or not loc.strip():
        return True
    return loc.strip().lower() in CORRUPT_LOCATION_TOKENS


def _needs_url_cleaning(url: str | None) -> bool:
    if not url:
        return False
    cleaned = clean_extracted_url(url)
    return bool(cleaned and cleaned != url)


def _propose_record_enrichment(
    row: LinkedInOpportunity,
    *,
    extracted: dict[str, Any],
    validation_result: dict[str, Any],
    in_duplicate_group: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[str], bool]:
    """Compute safe, conservative field-level proposals and structured review reasons."""
    changes: dict[str, dict[str, Any]] = {}
    provenance: dict[str, str] = {}

    def record_change(field: str, old_val: Any, new_val: Any, source_kind: str) -> None:
        if old_val == new_val:
            return
        changes[field] = {"old": old_val, "new": new_val, "source": source_kind}
        provenance[field] = source_kind

    is_non_job = _is_non_job_record(row, extracted)

    # 1. Company name (never overwrite verified company or invent company on alert/footer rows)
    new_comp = (extracted.get("company_name") or "").strip() or None
    if not is_non_job and new_comp and new_comp.lower() not in CORRUPT_COMPANY_TOKENS:
        if not row.company_name or _is_corrupt_company(row):
            record_change("company_name", row.company_name, new_comp, "extracted_fact")

    # 2. Job title (only replace missing/generic/placeholder on genuine job records)
    new_title = (extracted.get("job_title") or "").strip() or None
    if not is_non_job and new_title and not is_generic_job_label(new_title):
        if is_generic_job_label(row.job_title):
            record_change("job_title", row.job_title, new_title, "extracted_fact")
            new_norm = normalize_text(new_title)
            if new_norm and new_norm != row.normalized_title:
                record_change("normalized_title", row.normalized_title, new_norm, "derived_from_extracted_title")

    # 3. Location (only replace missing or noise token like "at")
    new_loc = (extracted.get("location") or "").strip() or None
    if not is_non_job and new_loc and not _is_corrupt_location(new_loc):
        if _is_corrupt_location(row.location):
            record_change("location", row.location, new_loc, "extracted_fact")
    elif row.location and row.location.strip().lower() in CORRUPT_LOCATION_TOKENS:
        record_change("location", row.location, None, "cleared_corrupt_token")

    # 4. Experience, graduation eligibility, salary, email, dates (fill missing only on genuine jobs)
    if not is_non_job:
        for field, ext_key in (
            ("experience_requirement", "experience_requirement"),
            ("graduation_year_eligibility", "graduation_year_eligibility"),
            ("salary", "salary"),
            ("recruiter_email", "recruiter_email"),
            ("posted_date", "posted_date"),
            ("deadline", "deadline"),
        ):
            old_val = getattr(row, field)
            new_val = extracted.get(ext_key)
            if not old_val and new_val:
                record_change(field, old_val, new_val, "extracted_fact")

        # 5. Skills union (preserve existing skills, add newly extracted ones)
        existing_skills = list(row.required_skills or [])
        new_skills = list(extracted.get("required_skills") or [])
        merged_skills = list(dict.fromkeys([*existing_skills, *new_skills]))
        if len(merged_skills) > len(existing_skills):
            record_change("required_skills", existing_skills, merged_skills, "extracted_fact")

    # 6. URL cleaning and safe upgrades (strip tracking/otpToken; never label LinkedIn posts/app links as career/application URLs)
    new_src = extracted.get("original_post_url") or clean_extracted_url(row.source_url)
    if new_src and row.source_url != new_src and (not row.source_url or _needs_url_cleaning(row.source_url)):
        record_change("source_url", row.source_url, new_src, "cleaned_url")

    cleaned_existing_career = clean_extracted_url(row.career_page_url)
    career_kind = classify_single_url(cleaned_existing_career)
    if row.career_page_url and career_kind in {
        "LINKEDIN_POST_URL",
        "LINKEDIN_JOB_URL",
        "LINKEDIN_SEARCH_RESULTS_URL",
        "LINKEDIN_OTHER_URL",
        "NON_JOB_UTILITY_URL",
    }:
        record_change("career_page_url", row.career_page_url, None, "cleared_non_career_url")
    else:
        new_career = extracted.get("career_page_url") or cleaned_existing_career
        if (
            new_career
            and classify_single_url(new_career) in {"ATS_URL", "OFFICIAL_CAREER_URL", "OTHER_EXTERNAL_URL"}
            and row.career_page_url != new_career
            and (not row.career_page_url or _needs_url_cleaning(row.career_page_url))
        ):
            record_change("career_page_url", row.career_page_url, new_career, "cleaned_url")

    cleaned_existing_app = clean_extracted_url(row.application_url)
    app_kind = classify_single_url(cleaned_existing_app)
    effective_src_after = changes.get("source_url", {}).get("new") or row.source_url
    if row.application_url and app_kind == "LINKEDIN_POST_URL" and effective_src_after:
        # LinkedIn post URLs belong in source_url, never labeled as official application_url.
        record_change("application_url", row.application_url, None, "cleared_post_url_not_application_url")
    else:
        new_app = extracted.get("application_url") or cleaned_existing_app
        if new_app and row.application_url != new_app:
            if (
                not row.application_url
                or _needs_url_cleaning(row.application_url)
                or (is_linkedin_url(row.application_url) and not is_linkedin_url(new_app))
            ):
                record_change("application_url", row.application_url, new_app, "cleaned_url")

    # 7. Matched company / career radar duplicate flags (backfill missing only)
    if not is_non_job:
        if not row.matched_company_id and validation_result.get("matched_company_id"):
            record_change("matched_company_id", row.matched_company_id, validation_result["matched_company_id"], "matched_company_db")
        if not row.official_website_url and validation_result.get("official_website_url"):
            record_change("official_website_url", row.official_website_url, validation_result["official_website_url"], "matched_company_db")
        if not row.employer_verified and validation_result.get("employer_verified"):
            record_change("employer_verified", row.employer_verified, True, "matched_company_db")
        if row.application_link_status == "UNVERIFIED" and validation_result.get("application_link_status") != "UNVERIFIED":
            record_change("application_link_status", row.application_link_status, validation_result["application_link_status"], "inferred_validation")
        if row.verification_status == "NEEDS_VERIFICATION" and validation_result.get("verification_status") != "NEEDS_VERIFICATION":
            record_change("verification_status", row.verification_status, validation_result["verification_status"], "inferred_validation")
        if not row.is_duplicate_of_existing and validation_result.get("is_duplicate_of_existing"):
            record_change("is_duplicate_of_existing", row.is_duplicate_of_existing, True, "matched_existing_job")
        if not row.duplicate_job_record_id and validation_result.get("duplicate_job_record_id"):
            record_change("duplicate_job_record_id", row.duplicate_job_record_id, validation_result["duplicate_job_record_id"], "matched_existing_job")

    # 8. Re-evaluate classification strictly on post-enrichment state
    effective_title = changes["job_title"]["new"] if "job_title" in changes else row.job_title
    effective_comp = changes["company_name"]["new"] if "company_name" in changes else row.company_name
    effective_exp = changes["experience_requirement"]["new"] if "experience_requirement" in changes else row.experience_requirement
    effective_grad = changes["graduation_year_eligibility"]["new"] if "graduation_year_eligibility" in changes else row.graduation_year_eligibility
    effective_skills = changes["required_skills"]["new"] if "required_skills" in changes else (row.required_skills or [])
    effective_app = changes["application_url"]["new"] if "application_url" in changes else row.application_url
    effective_loc = changes["location"]["new"] if "location" in changes else row.location
    effective_ver = changes.get("verification_status", {}).get("new") or row.verification_status
    effective_is_dup = changes.get("is_duplicate_of_existing", {}).get("new", row.is_duplicate_of_existing)

    eff_extracted = {
        **extracted,
        "company_name": effective_comp,
        "job_title": None if is_generic_job_label(effective_title) else effective_title,
        "experience_requirement": effective_exp,
        "graduation_year_eligibility": effective_grad,
        "required_skills": effective_skills,
        "application_url": effective_app,
        "is_alert_reminder": is_non_job,
    }
    if not effective_exp:
        eff_extracted["experience_min_years"] = None
        eff_extracted["experience_max_years"] = None
        eff_extracted["experience_min_months"] = None
        eff_extracted["experience_max_months"] = None
    elif eff_extracted.get("experience_min_years") is None:
        exp_parsed = extract_experience_details(effective_exp, title=eff_extracted["job_title"])
        eff_extracted["experience_min_years"] = exp_parsed.get("experience_min_years")
        eff_extracted["experience_max_years"] = exp_parsed.get("experience_max_years")
        eff_extracted["experience_min_months"] = exp_parsed.get("experience_min_months")
        eff_extracted["experience_max_months"] = exp_parsed.get("experience_max_months")

    cls_res = classify_linkedin_opportunity(eff_extracted, raw_text=row.raw_text or "")
    if row.verification_status != "VERIFIED":
        if cls_res["classification"] != row.classification:
            record_change("classification", row.classification, cls_res["classification"], "inferred_classification")
            record_change("eligibility_match_score", row.eligibility_match_score, cls_res["eligibility_match_score"], "inferred_classification")
            record_change("eligibility_reason", row.eligibility_reason, cls_res["eligibility_reason"], "inferred_classification")
        elif cls_res["eligibility_match_score"] != row.eligibility_match_score and (
            "experience_requirement" in changes or "graduation_year_eligibility" in changes or "required_skills" in changes
        ):
            record_change("eligibility_match_score", row.eligibility_match_score, cls_res["eligibility_match_score"], "inferred_classification")
            record_change("eligibility_reason", row.eligibility_reason, cls_res["eligibility_reason"], "inferred_classification")

    # 9. Structured, actionable manual review reasons (missing optional salary/graduation never triggers review)
    review_reasons: list[str] = []
    if is_non_job:
        review_reasons.append("ALERT_EMAIL_NOT_A_JOB")
    else:
        if not effective_comp or _is_corrupt_company(row) and "company_name" not in changes:
            review_reasons.append("MISSING_COMPANY")
        if is_generic_job_label(effective_title):
            review_reasons.append("MISSING_JOB_TITLE")
        if not effective_exp:
            review_reasons.append("UNKNOWN_EXPERIENCE")
        eff_app_kind = classify_single_url(effective_app)
        if (
            not effective_app
            or is_linkedin_url(effective_app)
            or eff_app_kind in {"LINKEDIN_POST_URL", "LINKEDIN_SEARCH_RESULTS_URL", "NON_JOB_UTILITY_URL", "MALFORMED_OR_MISSING_URL"}
            or effective_ver in {"NEEDS_VERIFICATION", "SUSPICIOUS"}
        ):
            review_reasons.append("UNVERIFIED_APPLICATION_URL")
        if in_duplicate_group or effective_is_dup:
            review_reasons.append("POSSIBLE_DUPLICATE")
        title_lower = (effective_title or "").strip().lower()
        if (title_lower in GENERIC_SINGLE_WORD_TITLES and not effective_comp) or (
            not effective_comp and not effective_loc and not effective_exp
        ):
            review_reasons.append("INSUFFICIENT_JOB_DETAILS")

    needs_manual_review = bool(review_reasons)
    return changes, provenance, review_reasons, needs_manual_review


async def _run_audit_async(
    *,
    db: Session | None = None,
    apply: bool = False,
    confirm_backup: bool = False,
    backup_file: Path | None = None,
    json_report_path: Path | None = DEFAULT_JSON_REPORT,
    csv_report_path: Path | None = DEFAULT_CSV_REPORT,
) -> dict[str, Any]:
    if apply:
        if not confirm_backup or backup_file is None or not backup_file.exists() or backup_file.stat().st_size == 0:
            raise ValueError(
                "Refusing --apply without confirmed non-empty database backup "
                "(pass --confirm-backup --backup-file <existing_backup_path>)."
            )

    owns_session = db is None
    session = SessionLocal() if owns_session else db

    try:
        rows = session.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.id)).all()

        # Detect duplicate LinkedIn job IDs present in existing dataset (reported, never deleted)
        by_li_job_id: dict[str, list[int]] = defaultdict(list)
        for r in rows:
            jid = extract_linkedin_job_id(r.source_url) or extract_linkedin_job_id(r.application_url)
            if jid:
                by_li_job_id[jid].append(r.id)
        dup_li_groups = [
            {"linkedin_job_id": jid, "opportunity_ids": ids}
            for jid, ids in by_li_job_id.items()
            if len(ids) > 1
        ]
        dup_row_ids = {oid for grp in dup_li_groups for oid in grp["opportunity_ids"]}

        records_report: list[dict[str, Any]] = []
        summary_counts = Counter()
        review_reason_counts = Counter()
        classification_before = Counter()
        classification_after = Counter()
        applied_record_ids: list[int] = []

        tx = (
            (session.begin_nested() if not owns_session and session.in_transaction() else session.begin())
            if apply
            else nullcontext()
        )
        with tx:
            for row in rows:
                classification_before[row.classification] += 1

                # Reprocess using clean URLs & stored raw_text/raw_subject
                cleaned_src = clean_extracted_url(row.source_url)
                cleaned_app = clean_extracted_url(row.application_url)
                cleaned_career = clean_extracted_url(row.career_page_url)

                extracted = extract_opportunity_fields(
                    raw_text=row.raw_text,
                    post_url=cleaned_src,
                    application_url_hint=None if is_linkedin_url(cleaned_app) else cleaned_app,
                    career_page_url_hint=cleaned_career,
                    posted_date_hint=row.posted_date,
                    raw_subject=row.raw_subject,
                )
                cls_preview = classify_linkedin_opportunity(extracted, raw_text=row.raw_text or "")
                val_res = await validate_linkedin_opportunity(
                    session,
                    extracted=extracted,
                    classification_result=cls_preview,
                    raw_text=row.raw_text,
                    verify_live_links=False,
                )

                changes, _, review_reasons, needs_review = _propose_record_enrichment(
                    row,
                    extracted=extracted,
                    validation_result=val_res,
                    in_duplicate_group=(row.id in dup_row_ids),
                )

                after_cls = changes.get("classification", {}).get("new") or row.classification
                classification_after[after_cls] += 1

                for rr in review_reasons:
                    review_reason_counts[rr] += 1

                if "company_name" in changes:
                    summary_counts["records_with_improved_company_names"] += 1
                if "job_title" in changes:
                    summary_counts["records_with_improved_job_titles"] += 1
                if "location" in changes:
                    summary_counts["records_with_improved_locations"] += 1
                if "experience_requirement" in changes:
                    summary_counts["records_with_improved_experience_information"] += 1
                if "graduation_year_eligibility" in changes:
                    summary_counts["records_with_improved_graduation_eligibility"] += 1
                if any(f in changes for f in ("source_url", "application_url", "career_page_url")):
                    summary_counts["records_with_cleaned_urls"] += 1
                if "classification" in changes:
                    summary_counts["records_with_improved_classification"] += 1
                if needs_review:
                    summary_counts["records_needing_manual_review"] += 1
                if changes:
                    summary_counts["records_with_proposed_changes"] += 1
                else:
                    summary_counts["records_with_no_changes"] += 1

                entry = {
                    "id": row.id,
                    "opportunity_uid": row.opportunity_uid,
                    "gmail_message_id": row.gmail_message_id,
                    "user_status": row.user_status,
                    "raw_subject": row.raw_subject,
                    "has_changes": bool(changes),
                    "needs_manual_review": needs_review,
                    "review_reasons": review_reasons,
                    "extraction_quality": extracted.get("extraction_quality"),
                    "old": {
                        "company_name": row.company_name,
                        "job_title": row.job_title,
                        "location": row.location,
                        "experience_requirement": row.experience_requirement,
                        "graduation_year_eligibility": row.graduation_year_eligibility,
                        "salary": row.salary,
                        "classification": row.classification,
                        "source_url": row.source_url,
                        "application_url": row.application_url,
                    },
                    "proposed": {
                        "company_name": changes.get("company_name", {}).get("new", row.company_name),
                        "job_title": changes.get("job_title", {}).get("new", row.job_title),
                        "location": changes.get("location", {}).get("new", row.location),
                        "experience_requirement": changes.get("experience_requirement", {}).get("new", row.experience_requirement),
                        "graduation_year_eligibility": changes.get("graduation_year_eligibility", {}).get("new", row.graduation_year_eligibility),
                        "salary": changes.get("salary", {}).get("new", row.salary),
                        "classification": after_cls,
                        "source_url": changes.get("source_url", {}).get("new", row.source_url),
                        "application_url": changes.get("application_url", {}).get("new", row.application_url),
                    },
                    "changes": changes,
                }
                records_report.append(entry)

                if apply and changes:
                    for field, chg in changes.items():
                        setattr(row, field, chg["new"])
                    notes = list(row.validation_notes or [])
                    audit_note = f"Backfill enriched fields: {', '.join(sorted(changes.keys()))}"
                    if audit_note not in notes:
                        notes.append(audit_note)
                    row.validation_notes = notes
                    applied_record_ids.append(row.id)

        summary = {
            "total_records_examined": len(rows),
            "records_with_improved_company_names": summary_counts["records_with_improved_company_names"],
            "records_with_improved_job_titles": summary_counts["records_with_improved_job_titles"],
            "records_with_improved_locations": summary_counts["records_with_improved_locations"],
            "records_with_improved_experience_information": summary_counts["records_with_improved_experience_information"],
            "records_with_improved_graduation_eligibility": summary_counts["records_with_improved_graduation_eligibility"],
            "records_with_cleaned_urls": summary_counts["records_with_cleaned_urls"],
            "records_with_improved_classification": summary_counts["records_with_improved_classification"],
            "records_needing_manual_review": summary_counts["records_needing_manual_review"],
            "records_with_proposed_changes": summary_counts["records_with_proposed_changes"],
            "records_with_no_changes": summary_counts["records_with_no_changes"],
            "records_updated_in_db": len(applied_record_ids),
            "duplicate_linkedin_job_id_groups": len(dup_li_groups),
            "review_reason_counts": dict(review_reason_counts),
            "classification_before": dict(classification_before),
            "classification_after": dict(classification_after),
        }

        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dry_run": not apply,
            "database_modified": bool(apply and applied_record_ids),
            "backup_file_verified": str(backup_file) if (apply and backup_file) else None,
            "summary": summary,
            "duplicate_linkedin_job_id_groups": dup_li_groups,
            "records": records_report,
        }

        if json_report_path is not None:
            json_report_path.parent.mkdir(parents=True, exist_ok=True)
            json_report_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        if csv_report_path is not None:
            csv_report_path.parent.mkdir(parents=True, exist_ok=True)
            with csv_report_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh,
                    fieldnames=[
                        "id",
                        "opportunity_uid",
                        "user_status",
                        "has_changes",
                        "needs_manual_review",
                        "review_reasons",
                        "changed_fields",
                        "old_company_name",
                        "proposed_company_name",
                        "old_job_title",
                        "proposed_job_title",
                        "old_location",
                        "proposed_location",
                        "old_experience_requirement",
                        "proposed_experience_requirement",
                        "old_graduation_year_eligibility",
                        "proposed_graduation_year_eligibility",
                        "old_classification",
                        "proposed_classification",
                        "old_application_url",
                        "proposed_application_url",
                    ],
                )
                writer.writeheader()
                for rec in records_report:
                    writer.writerow({
                        "id": rec["id"],
                        "opportunity_uid": rec["opportunity_uid"],
                        "user_status": rec["user_status"],
                        "has_changes": rec["has_changes"],
                        "needs_manual_review": rec["needs_manual_review"],
                        "review_reasons": ", ".join(rec["review_reasons"]),
                        "changed_fields": ", ".join(sorted(rec["changes"].keys())),
                        "old_company_name": rec["old"]["company_name"],
                        "proposed_company_name": rec["proposed"]["company_name"],
                        "old_job_title": rec["old"]["job_title"],
                        "proposed_job_title": rec["proposed"]["job_title"],
                        "old_location": rec["old"]["location"],
                        "proposed_location": rec["proposed"]["location"],
                        "old_experience_requirement": rec["old"]["experience_requirement"],
                        "proposed_experience_requirement": rec["proposed"]["experience_requirement"],
                        "old_graduation_year_eligibility": rec["old"]["graduation_year_eligibility"],
                        "proposed_graduation_year_eligibility": rec["proposed"]["graduation_year_eligibility"],
                        "old_classification": rec["old"]["classification"],
                        "proposed_classification": rec["proposed"]["classification"],
                        "old_application_url": rec["old"]["application_url"],
                        "proposed_application_url": rec["proposed"]["application_url"],
                    })

        return payload
    except Exception:
        if apply:
            session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


def run_linkedin_backfill_audit(
    *,
    db: Session | None = None,
    apply: bool = False,
    confirm_backup: bool = False,
    backup_file: Path | None = None,
    json_report_path: Path | None = DEFAULT_JSON_REPORT,
    csv_report_path: Path | None = DEFAULT_CSV_REPORT,
) -> dict[str, Any]:
    return asyncio.run(
        _run_audit_async(
            db=db,
            apply=apply,
            confirm_backup=confirm_backup,
            backup_file=backup_file,
            json_report_path=json_report_path,
            csv_report_path=csv_report_path,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Non-destructive LinkedIn opportunities backfill audit (DRY RUN by default)."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply approved conservative enrichments to PostgreSQL (requires --confirm-backup and --backup-file).",
    )
    parser.add_argument(
        "--confirm-backup",
        action="store_true",
        help="Explicitly confirm that a fresh database backup exists before applying changes.",
    )
    parser.add_argument(
        "--backup-file",
        type=Path,
        default=None,
        help="Path to verified non-empty database backup file required when --apply is set.",
    )
    args = parser.parse_args()

    try:
        report = run_linkedin_backfill_audit(
            apply=args.apply,
            confirm_backup=args.confirm_backup,
            backup_file=args.backup_file,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(json.dumps({
        "dry_run": report["dry_run"],
        "database_modified": report["database_modified"],
        "summary": report["summary"],
        "json_report": str(DEFAULT_JSON_REPORT),
        "csv_report": str(DEFAULT_CSV_REPORT),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
