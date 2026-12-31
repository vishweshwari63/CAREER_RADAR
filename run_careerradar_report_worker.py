"""Run the existing CareerRadar worker with persistent Windows task logging."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import os

root = Path(__file__).resolve().parent
os.chdir(root)
(root / 'logs').mkdir(exist_ok=True)
handler = RotatingFileHandler(root / 'logs' / 'personal_worker.log', maxBytes=2_000_000, backupCount=3, encoding='utf-8')
logging.basicConfig(level=logging.INFO, handlers=[handler], format='%(asctime)s %(levelname)s %(name)s %(message)s')
try:
    from backend.app.worker.personal_job_worker import main
    raise SystemExit(main())
except Exception:
    logging.exception('Personal worker stopped unexpectedly')
    raise
