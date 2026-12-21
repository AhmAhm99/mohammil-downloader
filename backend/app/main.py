"""واجهة REST (FastAPI) + تقديم واجهة الويب."""
from __future__ import annotations

import hmac
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import extractor
from .config import load_settings
from .errors import classify
from .formats import parse_option
from .manager import DownloadManager
from .security import InvalidURL, validate_url
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

settings = load_settings()
settings.ensure_dirs()
store = Store(settings.db_path)
manager = DownloadManager(store, settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    manager.start()
    yield
    manager.stop()


app = FastAPI(title="Media Downloader", version="1.0.0", lifespan=lifespan)


def require_key(request: Request) -> None:
    if not settings.api_key:
        return
    supplied = request.headers.get("x-api-key") or request.query_params.get("key") or ""
    if not hmac.compare_digest(supplied, settings.api_key):
        raise HTTPException(401, "مفتاح API غير صحيح")


api = APIRouter(prefix="/api", dependencies=[Depends(require_key)])


class AnalyzeIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class DownloadIn(AnalyzeIn):
    option_id: str = Field(max_length=32)
    title: str | None = Field(default=None, max_length=300)
    thumbnail: str | None = Field(default=None, max_length=2048)


def _checked_url(url: str) -> str:
    try:
        return validate_url(url, settings.allow_private_urls)
    except InvalidURL as exc:
        raise HTTPException(400, str(exc)) from exc


def _public(job: dict) -> dict:
    out = dict(job)
    out["file_url"] = f"/api/downloads/{job['id']}/file" if job["status"] == "completed" else None
    return out


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@api.post("/analyze")
def analyze(body: AnalyzeIn) -> dict:
    url = _checked_url(body.url)
    try:
        return extractor.analyze(url, settings)
    except ValueError as exc:  # رسائل عربية جاهزة من المحلل
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, classify(exc)[0]) from exc


@api.post("/downloads", status_code=201)
def create_download(body: DownloadIn) -> dict:
    url = _checked_url(body.url)
    try:
        parse_option(body.option_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    thumb = body.thumbnail if body.thumbnail and body.thumbnail.startswith(("http://", "https://")) else None
    return _public(manager.submit(url, body.option_id, body.title, thumb))


@api.get("/downloads")
def list_downloads() -> list[dict]:
    return [_public(j) for j in store.list(100)]


def _job_or_404(job_id: str) -> dict:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "المهمة غير موجودة")
    return job


@api.get("/downloads/{job_id}")
def get_download(job_id: str) -> dict:
    return _public(_job_or_404(job_id))


@api.post("/downloads/{job_id}/retry")
def retry_download(job_id: str) -> dict:
    _job_or_404(job_id)
    if not manager.retry(job_id):
        raise HTTPException(409, "لا يمكن إعادة المحاولة في الحالة الحالية")
    return _public(_job_or_404(job_id))


@api.post("/downloads/{job_id}/cancel")
def cancel_download(job_id: str) -> dict:
    _job_or_404(job_id)
    if not manager.cancel(job_id):
        raise HTTPException(409, "المهمة ليست نشطة")
    return _public(_job_or_404(job_id))


@api.delete("/downloads/{job_id}", status_code=204)
def delete_download(job_id: str) -> None:
    _job_or_404(job_id)
    if not manager.remove(job_id):
        raise HTTPException(409, "ألغِ المهمة النشطة أولاً")


@api.get("/downloads/{job_id}/file")
def get_file(job_id: str) -> FileResponse:
    job = _job_or_404(job_id)
    if job["status"] != "completed" or not job["filename"]:
        raise HTTPException(409, "الملف غير جاهز")
    base = (settings.downloads_dir / job_id).resolve()
    path = (base / job["filename"]).resolve()
    if base not in path.parents or not path.is_file():
        raise HTTPException(404, "الملف غير موجود (ربما انتهت صلاحيته)")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, filename=path.name)  # يدعم Range للاستئناف


app.include_router(api)

_web = Path(__file__).resolve().parents[2] / "web"
if _web.is_dir():
    app.mount("/", StaticFiles(directory=_web, html=True), name="web")
