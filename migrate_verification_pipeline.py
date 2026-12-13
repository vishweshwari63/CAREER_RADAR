"""Idempotent migration to create the verification_history audit table."""

from sqlalchemy import text

from backend.app.core.database import engine

MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS verification_history (
        id SERIAL PRIMARY KEY,
        target_type VARCHAR(40) NOT NULL,
        target_id VARCHAR(120) NOT NULL,
        verification_status VARCHAR(50) NOT NULL,
        previous_status VARCHAR(50),
        source_category VARCHAR(50) NOT NULL DEFAULT 'UNKNOWN',
        application_availability VARCHAR(50) NOT NULL DEFAULT 'UNAVAILABLE',
        original_source_url TEXT,
        resolved_application_url TEXT,
        ats_platform VARCHAR(100),
        confidence_score INTEGER NOT NULL DEFAULT 0,
        confidence_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
        http_status INTEGER,
        retry_count INTEGER NOT NULL DEFAULT 0,
        error_detail TEXT,
        reason TEXT,
        checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_verification_history_target
    ON verification_history (target_type, target_id, checked_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_verification_history_status
    ON verification_history (verification_status)
    """,
]


def migrate() -> None:
    with engine.begin() as connection:
        for statement in MIGRATIONS:
            connection.execute(text(statement))
    print("Verification pipeline migration completed successfully.")


if __name__ == "__main__":
    migrate()
