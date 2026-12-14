from fastapi import  FastAPI

app = FastAPI(title="Safe campaign Dialler API")

@app.get("/health")
def health():
    return {"status": "okay"}