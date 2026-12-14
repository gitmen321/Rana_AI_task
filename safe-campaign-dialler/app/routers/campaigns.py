from fastapi import APIRouter, HTTPException, UploadFile
from app.lead_csv import parse_leads

router = APIRouter(prefix="/campaign", tags = ["campaigns"])


MAX_CSV_BYTES = 256 * 1024

@router.get("/{campaign_id}")
def get_campaign(campaign_id : str):
    if campaign_id != "demo_1":
        raise HTTPException(status_code= 404, detail="Campaign not found")

    return {"campaign_id": campaign_id, "status": "draft"}


@router.post("")
async def upload_campaign(file: UploadFile):
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="CSV Exceeds 256 KB")
    try:
        phones, duplicates = parse_leads(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))from exc

    return {
        "status": "validated",
        "accepted_leads": len(phones),
        "duplicates_skipped":duplicates,
    }