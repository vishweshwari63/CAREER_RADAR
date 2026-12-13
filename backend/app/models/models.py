from datetime import datetime, timezone

from sqlalchemy import (
    String, Integer, Text, Boolean, DateTime,
    ForeignKey, UniqueConstraint, Index
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(
        String(255), unique=True, index=True
    )

    # Company identity and location
    place_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    website: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    address: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    city: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    business_status: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )

    # Career-page discovery
    career_url: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    ats_platform: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    verification_status: Mapped[str] = mapped_column(
        String(50), default="NEEDS_RESEARCH"
    )
    industry: Mapped[str | None] = mapped_column(
        String(100), nullable=True, index=True
    )
    area: Mapped[str | None] = mapped_column(
        String(150), nullable=True
    )

    # Monitoring controls
    monitoring_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True
    )
    last_scanned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_scan_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_scan_status: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )

    jobs = relationship("Job", back_populates="company")
    career_sources = relationship("CompanySource", back_populates="company")

class Job(Base):
    __tablename__ = "jobs"

    record_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id"), nullable=False, index=True
    )

    job_title: Mapped[str] = mapped_column(String(500))
    normalized_title: Mapped[str] = mapped_column(String(500), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_type: Mapped[str | None] = mapped_column(String(100))
    extraction_status: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    opportunity_type: Mapped[str] = mapped_column(String(50), default="UNKNOWN")
    employment_type: Mapped[str] = mapped_column(String(50), default="UNKNOWN", index=True)
    eligibility_status: Mapped[str] = mapped_column(String(50), default="UNKNOWN")
    candidate_eligibility: Mapped[str] = mapped_column(String(50), default="UNKNOWN", index=True)
    eligibility_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication_status: Mapped[str] = mapped_column(String(50), default="UNVERIFIED")
    review_status: Mapped[str] = mapped_column(String(50), default="PENDING_VERIFICATION")

    # Structured location, experience, industry, qualification, salary & links
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    area: Mapped[str | None] = mapped_column(String(150), nullable=True, index=True)
    experience_min_months: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    experience_max_months: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    experience_level: Mapped[str] = mapped_column(String(50), default="NOT_SPECIFIED", index=True)
    original_experience_text: Mapped[str | None] = mapped_column(String(255), nullable=True)

    industry: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    industries: Mapped[list] = mapped_column(JSONB, default=list)
    job_function: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)

    required_qualifications: Mapped[list] = mapped_column(JSONB, default=list)
    graduation_years: Mapped[list] = mapped_column(JSONB, default=list)
    salary_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    salary_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(String(20), nullable=True)

    application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    ats_platform: Mapped[str | None] = mapped_column(String(100), nullable=True)

    technologies: Mapped[list] = mapped_column(JSONB, default=list)
    experience_mentions: Mapped[list] = mapped_column(JSONB, default=list)
    quality_issues: Mapped[list] = mapped_column(JSONB, default=list)

    is_expired: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_of: Mapped[str | None] = mapped_column(String(30), nullable=True)

    first_discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    company = relationship("Company", back_populates="jobs")
    sources = relationship("JobSource", back_populates="job")
    skills = relationship("JobSkill", back_populates="job")
    applications = relationship("JobApplication", back_populates="job")


class JobSource(Base):
    __tablename__ = "job_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("jobs.record_id", ondelete="CASCADE"),
        nullable=False, index=True
    )

    source_url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        UniqueConstraint("job_id", "source_url", name="uq_job_source_url"),
    )

    job = relationship("Job", back_populates="sources")


class JobSkill(Base):
    __tablename__ = "job_skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("jobs.record_id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    skill_name: Mapped[str] = mapped_column(String(150), index=True)

    __table_args__ = (
        UniqueConstraint("job_id", "skill_name", name="uq_job_skill"),
    )

    job = relationship("Job", back_populates="skills")


class ScanHistory(Base):
    __tablename__ = "scan_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_type: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(50))
    records_discovered: Mapped[int] = mapped_column(Integer, default=0)
    records_saved: Mapped[int] = mapped_column(Integer, default=0)
    records_failed: Mapped[int] = mapped_column(Integer, default=0)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class JobApplication(Base):
    __tablename__ = "job_applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    record_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.record_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_title: Mapped[str] = mapped_column(String(500), nullable=False)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    opportunity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    eligibility_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    job_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="SAVED", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    saved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    job = relationship("Job", back_populates="applications")


class LinkedInOpportunity(Base):
    __tablename__ = "linkedin_opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_uid: Mapped[str] = mapped_column(String(255), unique=True, index=True)

    # Collection metadata (Phase 1)
    collection_source: Mapped[str] = mapped_column(String(50), index=True)
    gmail_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Extracted fields (Phase 2)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    matched_company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    job_title: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    experience_requirement: Mapped[str | None] = mapped_column(String(255), nullable=True)
    graduation_year_eligibility: Mapped[str | None] = mapped_column(String(255), nullable=True)
    required_skills: Mapped[list] = mapped_column(JSONB, default=list)
    salary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    career_page_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    recruiter_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    posted_date: Mapped[str | None] = mapped_column(String(100), nullable=True)
    deadline: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Classification (Phase 3)
    classification: Mapped[str] = mapped_column(String(50), default="NOT_RELEVANT", index=True)
    eligibility_match_score: Mapped[int] = mapped_column(Integer, default=0)
    eligibility_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Validation & deduplication (Phase 4)
    employer_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    official_website_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_link_status: Mapped[str] = mapped_column(String(50), default="UNVERIFIED")
    verification_status: Mapped[str] = mapped_column(String(50), default="NEEDS_VERIFICATION", index=True)
    is_expired: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_duplicate_of_existing: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_job_record_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.record_id", ondelete="SET NULL"),
        nullable=True,
    )
    suspicious_flags: Mapped[list] = mapped_column(JSONB, default=list)
    validation_notes: Mapped[list] = mapped_column(JSONB, default=list)

    # User tracker state (Phase 5)
    user_status: Mapped[str] = mapped_column(String(50), default="NEW", index=True)
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    matched_company = relationship("Company")
    duplicate_job = relationship("Job")


class CompanySource(Base):
    __tablename__ = "company_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), default="CAREER_PAGE")
    location_filter: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location_aliases: Mapped[list] = mapped_column(JSONB, default=list)
    ats_platform: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_successful_scan: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_scheduled_scan: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_discovered_job_count: Mapped[int] = mapped_column(Integer, default=0)
    extraction_status: Mapped[str] = mapped_column(String(50), default="PENDING")
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    monitoring_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    metadata_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint("company_id", "source_url", name="uq_company_source_url"),
    )

    company = relationship("Company", back_populates="career_sources")


class VerificationHistory(Base):
    __tablename__ = "verification_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    target_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    verification_status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    previous_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    source_category: Mapped[str] = mapped_column(String(50), default="UNKNOWN")
    application_availability: Mapped[str] = mapped_column(String(50), default="UNAVAILABLE")
    original_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    ats_platform: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence_score: Mapped[int] = mapped_column(Integer, default=0)
    confidence_evidence: Mapped[list] = mapped_column(JSONB, default=list)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_record_id: Mapped[str] = mapped_column(
        ForeignKey("jobs.record_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recipient_email: Mapped[str] = mapped_column(String(255), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(30), nullable=False, default="NEW_JOB")
    delivery_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint(
            "job_record_id",
            "recipient_email",
            "notification_type",
            name="uq_notification_outbox_dedup",
        ),
    )

    job = relationship("Job")


Index("ix_jobs_company_opportunity", Job.company_id, Job.opportunity_type)
Index("ix_job_applications_status_updated", JobApplication.status, JobApplication.updated_at)
Index(
    "ix_linkedin_opp_classification_verif",
    LinkedInOpportunity.classification,
    LinkedInOpportunity.verification_status,
)
Index("ix_company_sources_status", CompanySource.extraction_status, CompanySource.monitoring_enabled)
Index(
    "ix_verification_history_target",
    VerificationHistory.target_type,
    VerificationHistory.target_id,
    VerificationHistory.checked_at,
)
Index(
    "ix_notification_outbox_status_retry",
    NotificationOutbox.delivery_status,
    NotificationOutbox.next_retry_at,
)
