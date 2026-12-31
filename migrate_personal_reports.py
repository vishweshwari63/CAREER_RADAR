"""Create report history storage without changing existing tables."""
from backend.app.core.database import engine
from backend.app.models.personal_report import PersonalReport

if __name__ == '__main__':
    PersonalReport.__table__.create(engine, checkfirst=True)
    print('Personal report history table is ready.')
