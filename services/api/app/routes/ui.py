from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pathlib import Path

router = APIRouter()

@router.get("/", response_class=HTMLResponse)
def home():
    html_path = Path(__file__).resolve().parent.parent / "ui" / "index.html"
    return HTMLResponse(html_path.read_text(encoding="utf-8"))
