"""Reversible migration for notification_outbox and verification_history tables."""

from __future__ import annotations

import argparse

from sqlalchemy import text

from backend.app.core.database import engine

UPGRADE_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS notification_outbox (
        id SERIAL PRIMARY KEY,
        job_record_id VARCHAR(30) NOT NULL REFERENCES jobs(record_id) ON DELETE CASCADE,
        recipient_email VARCHAR(255) NOT NULL,
        notification_type VARCHAR(30) NOT NULL DEFAULT 'NEW_JOB',
        delivery_status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
        attempts INTEGER NOT NULL DEFAULT 0,
        sent_at TIMESTAMPTZ,
        next_retry_at TIMESTAMPTZ,
        error_message TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT uq_notification_outbox_dedup UNIQUE (job_record_id, recipient_email, notification_type)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_notification_outbox_status_retry
    ON notification_outbox (delivery_status, next_retry_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_notification_outbox_job_record
    ON notification_outbox (job_record_id)
    """,
]

DOWNGRADE_STATEMENTS = [
    "DROP INDEX IF EXISTS ix_notification_outbox_job_record",
    "DROP INDEX IF EXISTS ix_notification_outbox_status_retry",
    "DROP TABLE IF EXISTS notification_outbox",
]


def migrate() -> None:
    with engine.begin() as connection:
        for statement in UPGRADE_STATEMENTS:
            connection.execute(text(statement))
    print("Notification outbox migration completed successfully.")


def rollback() -> None:
    with engine.begin() as connection:
        for statement in DOWNGRADE_STATEMENTS:
            connection.execute(text(statement))
    print("Notification outbox migration rolled back cleanly.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Notification outbox reversible DB migration")
    parser.add_argument("--downgrade", action="store_true", help="Roll back notification_outbox table")
    args = parser.parse_args()
    if args.downgrade:
        rollback()
    else:
        migrate()
