"""Import authorized LinkedIn Gmail alerts using CareerRadar's existing pipeline."""
import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    log_dir = root / 'logs'
    log_dir.mkdir(exist_ok=True)
    logger = logging.getLogger('careerradar.gmail_sync')
    logger.setLevel(logging.INFO)
    logger.addHandler(RotatingFileHandler(log_dir / 'gmail_sync.log', maxBytes=1_000_000, backupCount=3, encoding='utf-8'))
    try:
        from backend.app.core.database import SessionLocal
        from backend.app.linkedin_intel.pipeline import sync_gmail_alerts_pipeline
        with SessionLocal() as db:
            result = asyncio.run(sync_gmail_alerts_pipeline(db, max_results=50, verify_live_links=False))
        logger.info('Import completed. Candidates=%s New=%s Duplicates=%s', result['fetched_candidates'], len(result['created']), len(result['duplicates']))
        print('Import completed. Candidates:', result['fetched_candidates'], 'New:', len(result['created']), 'Duplicates:', len(result['duplicates']))
        return 0
    except Exception as exc:
        logger.error('Import failed. Error type: %s', type(exc).__name__)
        print('Import failed. Error type:', type(exc).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
