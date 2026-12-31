from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.core.database import get_db
from backend.app.models.report_delivery import ReportDelivery
from backend.app.services.report_delivery import deliver_report, serialize_delivery, report_recipient

router = APIRouter(prefix='/api/personal-agent', tags=['Report Delivery'])


class DeliveryRequest(BaseModel):
    recipient: str | None = Field(default=None, max_length=254)


@router.get('/deliveries')
def list_deliveries(db: Session = Depends(get_db)):
    rows = db.scalars(select(ReportDelivery).order_by(ReportDelivery.updated_at.desc())).all()
    return {'results': [serialize_delivery(row) for row in rows]}


@router.post('/reports/{report_id}/deliver')
async def send_report(report_id: int, payload: DeliveryRequest = DeliveryRequest(), db: Session = Depends(get_db)):
    if payload.recipient is not None and not report_recipient(payload.recipient):
        raise HTTPException(422, 'Invalid recipient address')
    try:
        return serialize_delivery(await deliver_report(db, report_id, payload.recipient))
    except LookupError as exc:
        raise HTTPException(404, 'Report not found') from exc
