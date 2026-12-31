from datetime import datetime, timezone
from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.core.database import Base


class PersonalReport(Base):
    __tablename__ = 'personal_job_reports'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(200), unique=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
