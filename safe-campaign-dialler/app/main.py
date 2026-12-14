from fastapi import  FastAPI
from app.routers import campaigns

app = FastAPI(title="Safe campaign Dialler API")

app.include_router(campaigns.router)

@app.get("/health")
def health():
    return {"status": "okay"}