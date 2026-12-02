import json
import shutil
import subprocess
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from . import audio, db
from .schemas import AssetOut, JobOut, MixRequest, ProjectCreate, ProjectOut, ProjectUpdate

app = FastAPI(title="SingLab API", version="0.1.0")
_origins = [origin.strip() for origin in __import__("os").environ.get(
    "SINGLAB_CORS_ORIGINS", "http://localhost:3000,http://localhost:5173,http://127.0.0.1:5173"
).split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


database = db.connection


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_project(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return row


def asset_out(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["audio_url"] = f"/audio/{item['id']}"
    return item


def job_out(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
    return item


@app.on_event("startup")
def startup() -> None:
    db.initialize_database()


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "ffmpeg_available": shutil.which("ffmpeg") is not None}


@app.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate) -> dict:
    stamp = now()
    project = {"id": str(uuid.uuid4()), "name": payload.name, "description": payload.description,
               "created_at": stamp, "updated_at": stamp}
    with database() as conn:
        conn.execute("INSERT INTO projects(id,name,description,created_at,updated_at) VALUES(?,?,?,?,?)",
                     tuple(project.values()))
    return project


@app.get("/projects", response_model=list[ProjectOut])
def list_projects() -> list[dict]:
    with database() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
    return [dict(row) for row in rows]


@app.get("/projects/{project_id}", response_model=ProjectOut)
def read_project(project_id: str) -> dict:
    with database() as conn:
        return dict(get_project(conn, project_id))


@app.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise HTTPException(status_code=422, detail="Project fields cannot be null")
    if not changes:
        return read_project(project_id)
    changes["updated_at"] = now()
    with database() as conn:
        get_project(conn, project_id)
        assignments = ", ".join(f"{field} = ?" for field in changes)
        conn.execute(f"UPDATE projects SET {assignments} WHERE id = ?", (*changes.values(), project_id))
        row = get_project(conn, project_id)
    return dict(row)


@app.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str) -> None:
    with database() as conn:
        get_project(conn, project_id)
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    project_dir = (db.STORAGE_DIR / project_id).resolve()
    if project_dir.parent == db.STORAGE_DIR.resolve() and project_dir.exists():
        shutil.rmtree(project_dir)


async def save_upload(project_id: str, kind: str, upload: UploadFile) -> dict:
    extension = Path(upload.filename or "audio").suffix.lower()
    if not extension or len(extension) > 12 or not extension[1:].isalnum():
        extension = ".bin"
    asset_id = str(uuid.uuid4())
    stored_name = f"{asset_id}{extension}"
    project_dir = db.STORAGE_DIR / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    destination = project_dir / stored_name
    size = 0
    try:
        with destination.open("wb") as target:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > 500 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Upload exceeds 500 MiB limit")
                target.write(chunk)
        stamp = now()
        with database() as conn:
            get_project(conn, project_id)
            conn.execute("""INSERT INTO assets
                (id,project_id,kind,original_name,stored_name,content_type,size_bytes,created_at)
                VALUES(?,?,?,?,?,?,?,?)""", (asset_id, project_id, kind, upload.filename or stored_name,
                stored_name, upload.content_type or "application/octet-stream", size, stamp))
            row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return asset_out(row)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


@app.post("/projects/{project_id}/uploads", response_model=AssetOut, status_code=201)
async def upload_asset(project_id: str, file: UploadFile = File(...)) -> dict:
    with database() as conn:
        get_project(conn, project_id)
    return await save_upload(project_id, "upload", file)


@app.post("/projects/{project_id}/recordings", response_model=AssetOut, status_code=201)
async def upload_recording(project_id: str, file: UploadFile = File(...)) -> dict:
    with database() as conn:
        get_project(conn, project_id)
    return await save_upload(project_id, "recording", file)


@app.get("/projects/{project_id}/assets", response_model=list[AssetOut])
def list_assets(project_id: str) -> list[dict]:
    with database() as conn:
        get_project(conn, project_id)
        rows = conn.execute("SELECT * FROM assets WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    return [asset_out(row) for row in rows]


def find_asset(conn: sqlite3.Connection, asset_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Audio asset not found")
    return row


@app.get("/audio/{asset_id}")
def serve_audio(asset_id: str) -> FileResponse:
    with database() as conn:
        row = find_asset(conn, asset_id)
        path = db.STORAGE_DIR / row["project_id"] / row["stored_name"]
        filename = row["original_name"]
        content_type = row["content_type"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Stored audio file not found")
    return FileResponse(path, media_type=content_type, filename=filename)


def run_processing_job(job_id: str, project_id: str) -> None:
    stamp = now()
    with database() as conn:
        conn.execute("UPDATE jobs SET status='running', progress=0.05, updated_at=? WHERE id=?", (stamp, job_id))
        rows = conn.execute("SELECT * FROM assets WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    results = []
    errors = []
    total = max(len(rows), 1)
    for index, row in enumerate(rows):
        path = db.STORAGE_DIR / project_id / row["stored_name"]
        try:
            info = audio.probe_audio(path)
            with database() as conn:
                conn.execute("UPDATE assets SET duration_seconds=?, sample_rate=?, channels=? WHERE id=?",
                             (info["duration_seconds"], info["sample_rate"], info["channels"], row["id"]))
            results.append({"asset_id": row["id"], **info})
        except Exception as exc:
            errors.append({"asset_id": row["id"], "error": str(exc)})
        with database() as conn:
            conn.execute("UPDATE jobs SET progress=?, updated_at=? WHERE id=?",
                         (0.05 + 0.9 * (index + 1) / total, now(), job_id))
    status = "failed" if errors else "completed"
    with database() as conn:
        conn.execute("UPDATE jobs SET status=?, progress=1, error=?, result_json=?, updated_at=? WHERE id=?",
                     (status, f"{len(errors)} asset(s) could not be processed" if errors else None,
                      json.dumps({"processed": len(results), "errors": errors, "assets": results}), now(), job_id))


@app.post("/projects/{project_id}/processing-jobs", response_model=JobOut, status_code=202)
def create_processing_job(project_id: str, background_tasks: BackgroundTasks) -> dict:
    job_id = str(uuid.uuid4())
    stamp = now()
    with database() as conn:
        get_project(conn, project_id)
        conn.execute("INSERT INTO jobs(id,project_id,kind,status,progress,created_at,updated_at) VALUES(?,?,?,'queued',0,?,?)",
                     (job_id, project_id, "audio-analysis", stamp, stamp))
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    background_tasks.add_task(run_processing_job, job_id, project_id)
    return job_out(row)


@app.get("/jobs/{job_id}", response_model=JobOut)
def read_job(job_id: str) -> dict:
    with database() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Processing job not found")
    return job_out(row)


@app.post("/projects/{project_id}/render", response_model=AssetOut, status_code=201)
def render_project(project_id: str, payload: MixRequest) -> dict:
    with database() as conn:
        get_project(conn, project_id)
        assets = [find_asset(conn, track.asset_id) for track in payload.tracks]
        if any(asset["project_id"] != project_id for asset in assets):
            raise HTTPException(status_code=400, detail="All tracks must belong to this project")
    paths = [db.STORAGE_DIR / project_id / asset["stored_name"] for asset in assets]
    if any(not path.is_file() for path in paths):
        raise HTTPException(status_code=404, detail="One or more stored audio files are missing")
    render_id = str(uuid.uuid4())
    stored_name = f"{render_id}.wav"
    project_dir = db.STORAGE_DIR / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    output = project_dir / stored_name
    try:
        audio.render_mix(paths, output, [track.gain for track in payload.tracks],
                         [track.offset_ms for track in payload.tracks])
        info = audio.probe_audio(output)
        stamp = now()
        with database() as conn:
            conn.execute("""INSERT INTO assets
                (id,project_id,kind,original_name,stored_name,content_type,size_bytes,duration_seconds,sample_rate,channels,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (render_id, project_id, "render", Path(payload.filename).name,
                stored_name, "audio/wav", output.stat().st_size, info["duration_seconds"],
                info["sample_rate"], info["channels"], stamp))
            row = conn.execute("SELECT * FROM assets WHERE id=?", (render_id,)).fetchone()
        return asset_out(row)
    except audio.AudioBackendUnavailable as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except (RuntimeError, OSError, ValueError) as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"Unable to render audio: {exc}") from exc


@app.get("/projects/{project_id}/export")
def export_project(project_id: str) -> FileResponse:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=501, detail="MP3 export requires FFmpeg in PATH")
    with database() as conn:
        get_project(conn, project_id)
        rows = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind!='render' ORDER BY created_at", (project_id,)).fetchall()
    paths = [db.STORAGE_DIR / project_id / row["stored_name"] for row in rows]
    paths = [path for path in paths if path.is_file()]
    if not paths:
        raise HTTPException(status_code=404, detail="No uploaded tracks available to export")
    project_dir = db.STORAGE_DIR / project_id
    wav_output = project_dir / f"{project_id}-export.wav"
    mp3_output = project_dir / f"{project_id}-export.mp3"
    try:
        audio.render_mix(paths, wav_output, [1.0] * len(paths), [0] * len(paths))
        result = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(wav_output), "-codec:a", "libmp3lame", "-q:a", "2", str(mp3_output)], capture_output=True, text=True, timeout=600)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "FFmpeg MP3 encoding failed")
        return FileResponse(mp3_output, media_type="audio/mpeg", filename="singlab-mix.mp3")
    except Exception as exc:
        wav_output.unlink(missing_ok=True)
        mp3_output.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=422, detail=f"Unable to export MP3: {exc}") from exc
