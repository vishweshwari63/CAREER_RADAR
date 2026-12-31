"""Create delivery history storage without modifying existing reports."""
from backend.app.core.database import engine
from backend.app.models.personal_report import PersonalReport
from backend.app.models.report_delivery import ReportDelivery

if __name__ == '__main__':
    ReportDelivery.__table__.create(engine, checkfirst=True)
    print('Report delivery history table is ready.')
