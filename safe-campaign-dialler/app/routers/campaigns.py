from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, UploadFile

from app.auth import demo_workspace
from app.lead_csv import parse_leads
from app.store import get_store

router = APIRouter(prefix="/campaign", tags = ["campaigns"])


MAX_CSV_BYTES = 256 * 1024


@router.post("/{campaign_id}/start", status_code=202)
def start_campaign(
    campaign_id: UUID,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    workspace_id: UUID = Depends(demo_workspace),
):
    if not idempotency_key.strip() or len(idempotency_key) > 128:
        raise HTTPException(status_code=400, detail="Invalid Idempotency-Key")

    outcome, status_code, body = get_store().start_campaign(
        workspace_id, campaign_id, idempotency_key
    )
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Campaign not found")
    if outcome == "conflict":
        raise HTTPException(status_code=409, detail="Idempotency-Key already used")
    response.status_code = status_code
    return body


@router.get("/{campaign_id}")
def get_campaign(campaign_id: UUID, workspace_id: UUID = Depends(demo_workspace)):
    campaign = get_store().get_campaign(workspace_id, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


@router.post("", status_code=201)
def upload_campaign(file: UploadFile, workspace_id: UUID = Depends(demo_workspace)):
    content = file.file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="CSV exceeds 256 KB")

    try:
        phones, duplicates = parse_leads(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    campaign_id = get_store().create_campaign(workspace_id, phones)

    return {
        "campaign_id": str(campaign_id),
        "status": "draft",
        "accepted_leads": len(phones),
        "duplicates_skipped": duplicates,
    }
