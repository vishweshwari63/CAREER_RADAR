"""Add application preparation storage. Run explicitly against the intended database."""
from backend.app.core.database import engine
from backend.app.models.models import Job
from backend.app.models.application_preparation import ApplicationPreparation

if __name__ == '__main__':
    ApplicationPreparation.__table__.create(engine, checkfirst=True)
    print('Application preparation table is ready.')
