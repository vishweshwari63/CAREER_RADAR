

from sqlalchemy import text
from backend.app.core.database import engine

MIGRATIONS = [
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS place_id VARCHAR(255)
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS website TEXT
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS address TEXT
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS city VARCHAR(100)
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS business_status VARCHAR(50)
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS career_url TEXT
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS ats_platform VARCHAR(100)
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS verification_status VARCHAR(50)
    DEFAULT 'NEEDS_RESEARCH'
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS monitoring_enabled BOOLEAN
    DEFAULT TRUE
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS last_scanned_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS next_scan_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS last_scan_status VARCHAR(50)
    """,
]

def migrate():
    with engine.begin() as connection:
        for statement in MIGRATIONS:
            connection.execute(text(statement))

    print("Company monitoring migration completed successfully.")

if __name__ == "__main__":
    migrate()