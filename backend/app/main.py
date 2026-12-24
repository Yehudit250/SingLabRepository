import json
import re
import os
import shutil
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response

from . import auth, db, tracks, worker
from .dsp import SR, analysis as song_analysis, arrange, audio_io, ideas, narration, pipeline, sounds, structure, transpose
from .schemas import (ArrangeRequest, AssetOut, EntryUpdate, JobOut, MakeRoom, NarrationDoc, PartMark, ProcessSettings, ProjectCreate, ProjectDetail, ProjectOut,
                      ProjectUpdate, SecondVoiceAdd, TakeCopy, TakeMove, TrackCreate, TrackCut, TrackOut, TrackUpdate, Transpose, Voice)

MAX_SONG_SECONDS = float(os.environ.get("SINGLAB_MAX_SONG_SECONDS", 420))
MAX_NARRATION_SECONDS = worker.MAX_NARRATION_SECONDS
RETENTION_DAYS = float(os.environ.get("SINGLAB_RETENTION_DAYS", 7))
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
BACKING_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}

app = FastAPI(title="SingLab API", version="0.3.0", dependencies=[Depends(auth.guard)])
app.include_router(auth.router)
_origins = [o.strip() for o in os.environ.get(
    "SINGLAB_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Filename"])
database = db.connection


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def expires(updated_at: str) -> str:
    return (datetime.fromisoformat(updated_at) + timedelta(days=RETENTION_DAYS)).isoformat()


def get_project(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="הפרויקט לא נמצא")
    return row


def project_out(row: sqlite3.Row, cover_id: str | None = None) -> dict:
    return {"id": row["id"], "name": row["name"], "description": row["description"], "status": row["status"],
            "created_at": row["created_at"], "updated_at": row["updated_at"], "expires_at": expires(row["updated_at"]),
            "cover_url": f"/assets/{cover_id}/data" if cover_id else None, "kind": row["kind"]}


def _covers(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["project_id"]: r["id"] for r in conn.execute("SELECT id, project_id FROM assets WHERE kind='cover'")}


def asset_out(row: sqlite3.Row) -> dict:
    item = {k: row[k] for k in row.keys() if k not in ("stored_name", "meta_json")}
    item["data_url"] = f"/assets/{row['id']}/data"
    item["meta"] = json.loads(row["meta_json"]) if row["meta_json"] else None
    return item


def job_out(row: sqlite3.Row) -> dict:
    item = {k: row[k] for k in row.keys() if k not in ("result_json", "settings_json")}
    item["result"] = json.loads(row["result_json"]) if row["result_json"] else None
    if row["status"] == "queued":
        position = worker.queue_position(row["id"])
        item["message"] = f"ממתין בתור (מקום {position})" if position else "ממתין בתור"
    return item


def touch(conn: sqlite3.Connection, project_id: str, status: str | None = None) -> None:
    if status:
        conn.execute("UPDATE projects SET updated_at=?, status=? WHERE id=?", (now(), status, project_id))
    else:
        conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (now(), project_id))


@app.on_event("startup")
def startup() -> None:
    db.initialize_database()
    worker.start(RETENTION_DAYS)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/config")
def config() -> dict:
    return {"max_song_seconds": MAX_SONG_SECONDS, "max_narration_seconds": MAX_NARRATION_SECONDS, "retention_days": RETENTION_DAYS,
            "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024), "defaults": pipeline.DEFAULT_SETTINGS}


@app.get("/stats/cost")
def cost_stats() -> dict:
    """Processing cost per song, measured from the first version (spec: cost control)."""
    with database() as conn:
        rows = conn.execute("SELECT result_json, compute_seconds FROM jobs WHERE kind='process' AND status='completed'").fetchall()
    songs = [json.loads(r["result_json"])["cost"] for r in rows if r["result_json"]]
    if not songs:
        return {"songs": 0}
    total_song = sum(s["song_seconds"] for s in songs)
    total_compute = sum(s["compute_seconds"] for s in songs)
    return {"songs": len(songs), "avg_compute_seconds": round(total_compute / len(songs), 2),
            "compute_seconds_per_song_minute": round(total_compute / max(total_song / 60, 1e-6), 2)}


# ---------- projects ----------

NARRATOR = "קריין"

@app.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate, request: Request) -> dict:
    stamp = now()
    pid = str(uuid.uuid4())
    with database() as conn:
        conn.execute("INSERT INTO projects(id,user_id,name,description,status,created_at,updated_at,kind) "
                     "VALUES(?,?,?,?,?,?,?,?)",
                     (pid, request.state.user_id, payload.name, payload.description, "draft", stamp, stamp, payload.kind))
        tracks.create(conn, pid, label=NARRATOR if payload.kind == "narration" else "")
        return project_out(get_project(conn, pid))


@app.get("/projects", response_model=list[ProjectOut])
def list_projects(request: Request) -> list[dict]:
    with database() as conn:
        rows = conn.execute("SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC",
                            (request.state.user_id,)).fetchall()
        covers = _covers(conn)
    return [project_out(r, covers.get(r["id"])) for r in rows]


@app.get("/projects/{project_id}", response_model=ProjectDetail)
def read_project(project_id: str) -> dict:
    with database() as conn:
        row = get_project(conn, project_id)
        assets = conn.execute("SELECT * FROM assets WHERE project_id=? ORDER BY created_at", (project_id,)).fetchall()
        job = conn.execute("SELECT * FROM jobs WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        channels = [tracks.out(t) for t in tracks.rows(conn, project_id)]
    cover = next((a["id"] for a in assets if a["kind"] == "cover"), None)
    return {**project_out(row, cover), "assets": [asset_out(a) for a in assets], "tracks": channels,
            "analysis": json.loads(row["analysis_json"]) if row["analysis_json"] else None,
            "settings": {**pipeline.DEFAULT_SETTINGS, **(json.loads(row["settings_json"]) if row["settings_json"] else {})},
            "latest_job": job_out(job) if job else None,
            "narration": _narration_doc(row) if row["kind"] == "narration" else None}


@app.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate) -> dict:
    changes = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    with database() as conn:
        get_project(conn, project_id)
        if changes:
            changes["updated_at"] = now()
            conn.execute(f"UPDATE projects SET {', '.join(f'{k}=?' for k in changes)} WHERE id=?",
                         (*changes.values(), project_id))
        return project_out(get_project(conn, project_id))


@app.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str) -> None:
    with database() as conn:
        get_project(conn, project_id)
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    folder = (db.STORAGE_DIR / project_id).resolve()
    if folder.parent == db.STORAGE_DIR.resolve() and folder.exists():
        shutil.rmtree(folder)


KEPT_IN_NEW_VERSION = ("backing", "guide", "backing_original", "guide_original", "cover")


@app.post("/projects/{project_id}/restart", response_model=ProjectOut, status_code=201)
def restart_project(project_id: str) -> dict:
    """Sing the same song again from the beginning: a new version with the backing ready and nothing recorded.

    The finished song stays as it is, so starting over never costs the user a recording.
    """
    with database() as conn:
        project = get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
        files = conn.execute(f"SELECT * FROM assets WHERE project_id=? AND kind IN ({','.join('?' * len(KEPT_IN_NEW_VERSION))})",
                             (project_id, *KEPT_IN_NEW_VERSION)).fetchall()
        names = {r["name"] for r in conn.execute("SELECT name FROM projects WHERE user_id=?", (project["user_id"],)).fetchall()}
    if project["kind"] != "song" or not any(f["kind"] == "backing" for f in files):
        raise HTTPException(status_code=409, detail="אין עדיין פלייבק לשיר הזה")
    title = re.sub(r" \(גרסה \d+\)$", "", project["name"])
    number = 2
    while f"{title} (גרסה {number})" in names:
        number += 1
    pid, stamp = str(uuid.uuid4()), now()
    source, folder = db.STORAGE_DIR / project_id, db.STORAGE_DIR / pid
    try:
        folder.mkdir(parents=True)
        for row in files:  # also the file in the first key, so the key can still be changed
            for path in {_asset_file(row), tracks.first_file(row, source)}:
                shutil.copyfile(path, folder / path.name)
        with database() as conn:
            conn.execute("INSERT INTO projects(id,user_id,name,description,status,created_at,updated_at,kind,analysis_json) "
                         "VALUES(?,?,?,?,?,?,?,?,?)",
                         (pid, project["user_id"], f"{title} (גרסה {number})", project["description"], "backing", stamp, stamp,
                          "song", project["analysis_json"]))
            tracks.create(conn, pid)
            cover = None
            for row in files:
                asset_id = str(uuid.uuid4())
                cover = asset_id if row["kind"] == "cover" else cover
                copied = {**{k: row[k] for k in row.keys()}, "id": asset_id, "project_id": pid}
                conn.execute(f"INSERT INTO assets({','.join(copied)}) VALUES({','.join('?' * len(copied))})", tuple(copied.values()))
            return project_out(get_project(conn, pid), cover)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


# ---------- audio files ----------

async def save_upload(project_id: str, kind: str, upload: UploadFile, meta: dict | None = None) -> dict:
    extension = Path(upload.filename or "").suffix.lower()
    if kind in ("backing", "source", "sound") and extension not in BACKING_EXTENSIONS:
        raise HTTPException(status_code=415, detail="יש להעלות קובץ MP3, WAV, FLAC או OGG")
    if kind == "recording":
        extension = ".wav"
    asset_id = str(uuid.uuid4())
    stored_name = f"{asset_id}{extension}"
    folder = db.STORAGE_DIR / project_id
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / stored_name
    size = 0
    try:
        with destination.open("wb") as target:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="הקובץ גדול מ־100MB")
                target.write(chunk)
        try:
            length = audio_io.duration(destination)
        except Exception as exc:
            raise HTTPException(status_code=415, detail="לא הצלחנו לקרוא את קובץ השמע") from exc
        with database() as conn:
            spoken = get_project(conn, project_id)["kind"] == "narration"
            longest = MAX_NARRATION_SECONDS if spoken else MAX_SONG_SECONDS
            if length > longest + (60 if kind == "recording" else 0):
                raise HTTPException(status_code=413, detail=f"{'ההקלטה ארוכה' if spoken else 'השיר ארוך'} מדי. "
                                                            f"האורך המרבי הוא {int(longest // 60)} דקות")
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,created_at,meta_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, kind, upload.filename or stored_name, stored_name,
                          upload.content_type or "application/octet-stream", size, length, now(),
                          json.dumps(meta) if meta else None))
            return asset_out(conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone())
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


def _remove_assets(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> None:
    for row in rows:
        conn.execute("DELETE FROM assets WHERE id=?", (row["id"],))
        folder = db.STORAGE_DIR / row["project_id"]
        (folder / row["stored_name"]).unlink(missing_ok=True)
        tracks.first_file(row, folder).unlink(missing_ok=True)


def _create_job(conn: sqlite3.Connection, project_id: str, kind: str, settings: dict | None = None) -> dict:
    job_id = str(uuid.uuid4())
    stamp = now()
    conn.execute("""INSERT INTO jobs(id,project_id,kind,status,progress,message,settings_json,created_at,updated_at)
                    VALUES(?,?,?,'queued',0,?,?,?,?)""",
                 (job_id, project_id, kind, "ממתין בתור", json.dumps(settings or {}), stamp, stamp))
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


@app.post("/projects/{project_id}/backing", response_model=AssetOut, status_code=201)
async def upload_backing(project_id: str, file: UploadFile = File(...)) -> dict:
    with database() as conn:
        get_project(conn, project_id)
    asset = await save_upload(project_id, "backing", file)
    with database() as conn:
        old = conn.execute("SELECT * FROM assets WHERE project_id=? AND id!=? AND kind IN "
                           "('backing','guide','backing_original','guide_original')",
                           (project_id, asset["id"])).fetchall()
        _remove_assets(conn, old)
        conn.execute("UPDATE projects SET analysis_json=NULL WHERE id=?", (project_id,))
        touch(conn, project_id, "backing")
        job = _create_job(conn, project_id, "analysis")
    worker.enqueue(job["id"])  # key/chord/tempo detection starts right away, in the background
    return asset


@app.post("/projects/{project_id}/song", response_model=JobOut, status_code=202)
async def upload_song(project_id: str, file: UploadFile = File(...)) -> dict:
    """A full song (with vocals) in; a backing track and the vocal entry points out (background job)."""
    with database() as conn:
        get_project(conn, project_id)
    asset = await save_upload(project_id, "source", file)
    with database() as conn:
        old = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='source' AND id!=?",
                           (project_id, asset["id"])).fetchall()
        _remove_assets(conn, old)
        touch(conn, project_id, "separating")
        job = _create_job(conn, project_id, "separate")
    worker.enqueue(job["id"])
    return job_out(job)


# Kept for clients of the first version.
app.post("/projects/{project_id}/uploads", response_model=AssetOut, status_code=201)(upload_backing)


def _recordings(conn: sqlite3.Connection, project_id: str, track_id: str) -> list[sqlite3.Row]:
    found = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='recording' ORDER BY created_at",
                         (project_id,)).fetchall()
    return [r for r in found if tracks.clip(r)["track"] == track_id]


def _takes_changed(conn: sqlite3.Connection, project_id: str) -> None:
    """The finished song no longer matches the takes: the next processing must be a full one."""
    left = conn.execute("SELECT 1 FROM assets WHERE project_id=? AND kind='recording'", (project_id,)).fetchone()
    spoken = conn.execute("SELECT 1 FROM projects WHERE id=? AND kind='narration'", (project_id,)).fetchone()
    touch(conn, project_id, "recorded" if left else "draft" if spoken else "backing")


async def _save_take(project_id: str, track_id: str, file: UploadFile, hint_ms: float, play_from: float,
                     start: float, end: float | None) -> dict:
    if not 0 <= play_from <= start or (end is not None and end - start < 0.3):
        raise HTTPException(status_code=422, detail="טווח ההקלטה אינו תקין")
    meta = {"hint_ms": hint_ms, "track": track_id, "play_from": play_from, "start": start}
    if end is not None:
        meta["end"] = end
    asset = await save_upload(project_id, "recording", file, meta)
    with database() as conn:
        takes = _recordings(conn, project_id, track_id)
        new = next(tracks.clip(r) for r in takes if r["id"] == asset["id"])
        # Older takes of this channel that are completely covered by the new one can never be heard again.
        _remove_assets(conn, [r for r in takes if r["id"] != asset["id"] and tracks.clip(r)["start"] >= new["start"] - 0.05
                              and tracks.clip(r)["end"] <= new["end"] + 0.05])
        touch(conn, project_id, "recorded")
    return asset


@app.post("/projects/{project_id}/recordings", response_model=AssetOut, status_code=201)
async def upload_recording(project_id: str, file: UploadFile = File(...), hint_ms: float = Form(0.0),
                           track: str = Form(""), play_from: float = Form(0.0), start: float = Form(0.0),
                           end: float | None = Form(None)) -> dict:
    """A take for one channel, covering start..end (song seconds).

    play_from: the song position where playback began (earlier than start: a lead-in).
    hint_ms: when playback began inside this recording + estimated latency (from the browser).
    """
    with database() as conn:
        get_project(conn, project_id)
        track_id = get_track(conn, project_id, track)["id"] if track else tracks.rows(conn, project_id)[0]["id"]
    return await _save_take(project_id, track_id, file, hint_ms, play_from, start, end)


@app.post("/projects/{project_id}/recordings/{take_id}/copy", response_model=AssetOut, status_code=201)
def copy_take(project_id: str, take_id: str, payload: TakeCopy) -> dict:
    """The same singing in one more place. It is a take of its own: deleting it brings back what was there before."""
    with database() as conn:
        project = get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
        track_id = get_track(conn, project_id, payload.track)["id"]
        row = find_asset(conn, take_id)
        if row["project_id"] != project_id or row["kind"] != "recording" or project["kind"] != "song":
            raise HTTPException(status_code=404, detail="ההקלטה לא נמצאה")
        clip = tracks.clip(row)
        song_end = float(json.loads(project["analysis_json"] or "{}").get("duration") or MAX_SONG_SECONDS)
        start = max(payload.start, clip["start"])
        length = min(min(payload.end, clip["end"]) - start, song_end - payload.at)
        if length < 0.3:
            raise HTTPException(status_code=422, detail="אין מקום להקלטה הזו כאן")
        meta = {"hint_ms": clip["hint_ms"], "track": track_id, "play_from": clip["play_from"], "start": payload.at,
                "end": payload.at + length, "moved": clip["moved"] + payload.at - start, "source": clip["source"]}
        asset_id = _same_sound(conn, row, meta, now())
        _takes_changed(conn, project_id)
        return asset_out(find_asset(conn, asset_id))


def _same_sound(conn: sqlite3.Connection, row: sqlite3.Row, meta: dict, stamp: str) -> str:
    """One more take with the recording of `row`. Each has a file of its own, so each can be deleted alone."""
    asset_id = str(uuid.uuid4())
    name = f"{asset_id}{Path(row['stored_name']).suffix}"
    shutil.copyfile(_asset_file(row), _asset_file(row).with_name(name))
    conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                    duration_seconds,created_at,meta_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                 (asset_id, row["project_id"], "recording", row["original_name"], name, row["content_type"],
                  row["size_bytes"], row["duration_seconds"], stamp, json.dumps(meta)))
    return asset_id


SHORTEST_PIECE = 0.3


@app.post("/projects/{project_id}/tracks/{track_id}/cut", response_model=list[AssetOut])
def cut_track(project_id: str, track_id: str, payload: TrackCut) -> list[dict]:
    """Divide the recordings of a channel, or take a piece out of them. -> the channel's takes afterwards."""
    start = payload.start
    end = start if payload.mode == "split" else payload.end
    if end is None or (payload.mode == "remove" and end - start < 0.05):
        raise HTTPException(status_code=422, detail="יש לסמן מה לחתוך")
    with database() as conn:
        if get_project(conn, project_id)["kind"] != "song":
            raise HTTPException(status_code=404, detail="השיר לא נמצא")
        _ensure_not_busy(conn, project_id)
        get_track(conn, project_id, track_id)
        done = 0
        for row in _recordings(conn, project_id, track_id):
            clip = tracks.clip(row)
            if clip["end"] <= start or clip["start"] >= end and payload.mode == "remove" or clip["start"] >= start and payload.mode == "split":
                continue
            pieces = [(a, b) for a, b in ((clip["start"], min(start, clip["end"])), (max(end, clip["start"]), clip["end"]))
                      if b - a >= SHORTEST_PIECE]
            if payload.mode == "split" and len(pieces) < 2:
                continue  # at the very edge: nothing to divide
            done += 1
            if not pieces:
                _remove_assets(conn, [row])
                continue
            meta = {**json.loads(row["meta_json"]), "source": clip["source"]}
            conn.execute("UPDATE assets SET meta_json=? WHERE id=?",
                         (json.dumps({**meta, "start": pieces[0][0], "end": pieces[0][1]}), row["id"]))
            for a, b in pieces[1:]:  # as old as the take it came from: what covered it still does
                _same_sound(conn, row, {**meta, "start": a, "end": b}, row["created_at"])
        if not done:
            raise HTTPException(status_code=409, detail="אין כאן הקלטה לחתוך")
        _takes_changed(conn, project_id)
        return [asset_out(r) for r in _recordings(conn, project_id, track_id)]


@app.post("/projects/{project_id}/parts")
def mark_part(project_id: str, payload: PartMark) -> dict:
    """The user decides what a piece of the song is (verse, chorus...). The music and the takes do not change."""
    if payload.end - payload.start < 1:
        raise HTTPException(status_code=422, detail="הקטע קצר מדי. סמנו לפחות שנייה אחת")
    with database() as conn:
        project = get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
        analysis = json.loads(project["analysis_json"] or "null")
        if not analysis:
            raise HTTPException(status_code=409, detail="ניתוח השיר עוד לא הסתיים")
        before = analysis.get("structure") or []
        length = float((analysis.get("original") or analysis).get("duration") or 0)
        sections = analysis.get("source_sections") or before or [{"start": 0.0, "end": length, "kind": "instrumental", "group": None}]
        order = analysis.get("arrangement") or list(range(len(sections)))
        beats = analysis["tempo"].get("beats") or []

        def on_beat(t: float) -> float:  # copies are placed by the borders of parts, so these sit on the beat
            nearest = min(beats, key=lambda b: abs(b - t), default=t)
            return nearest if abs(nearest - t) < 0.3 else t

        sections, order = arrange.mark(sections, order, on_beat(payload.start), on_beat(payload.end), payload.kind)
        analysis.update({"source_sections": sections, "arrangement": order, "structure": arrange.timeline(sections, order)})
        conn.execute("UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?", (json.dumps(analysis), now(), project_id))
        _parts_renamed(conn, project_id, before, analysis["structure"])
    return {"structure": analysis["structure"]}


# ---------- ideas for a second voice ----------

@lru_cache(maxsize=4)
def _melody(source: tuple, backing: Path, analysis_json: str, start: float, end: float) -> dict:
    """The melody between two moments. `source`: the lead channel's takes, or the original singer's file."""
    analysis = json.loads(analysis_json)
    if isinstance(source[0], Path):
        voice = audio_io.load(source[0], mono=True)[int(start * SR): int(end * SR)]
        return ideas.listen(voice, start, analysis, 0.3)
    channel = {"name": "", "role": "lead", "clips": [dict(c) for c in source]}
    return ideas.listen(pipeline.excerpt(channel, backing, start, end), start, analysis, 0.7)


def _song_melody(project_id: str, start: float, end: float) -> tuple[dict, dict, bool]:
    """-> (melody, analysis, whether it was sung by the user)."""
    if not 1 <= end - start <= ideas.LONGEST:
        raise HTTPException(status_code=422, detail=f"בחרו חלק באורך של עד {int(ideas.LONGEST)} שניות")
    with database() as conn:
        project = get_project(conn, project_id)
        found = {r["kind"]: r for r in conn.execute(
            "SELECT * FROM assets WHERE project_id=? AND kind IN ('backing','guide')", (project_id,)).fetchall()}
        leads = [t["id"] for t in tracks.rows(conn, project_id) if t["role"] == "lead"]
        sources = [[tuple({**tracks.clip(r), "path": _asset_file(r)}.items()) for r in _recordings(conn, project_id, t)]
                   for t in leads]
    if not project["analysis_json"] or "backing" not in found:
        raise HTTPException(status_code=409, detail="ניתוח השיר עוד לא הסתיים")
    choices = [tuple(s) for s in sources if any(dict(c)["start"] < end - 1 and dict(c)["end"] > start + 1 for c in s)]
    own = len(choices)
    if "guide" in found:
        choices.append((_asset_file(found["guide"]),))
    for i, source in enumerate(choices):
        try:
            melody = _melody(source, _asset_file(found["backing"]), project["analysis_json"], start, end)
            return melody, json.loads(project["analysis_json"]), i < own
        except ideas.NoSinging:
            continue
        except pipeline.QualityError as exc:
            raise HTTPException(status_code=409, detail="ההקלטה של הזמר הראשי לא ברורה מספיק כדי לבנות ממנה קול שני") from exc
    raise HTTPException(status_code=409, detail="אין שירה בחלק הזה. הקליטו אותו קודם, ואז נציע קולות שניים שמתאימים לו")


@app.get("/projects/{project_id}/second-voices")
def second_voices(project_id: str, start: float, end: float) -> dict:
    melody, analysis, own = _song_melody(project_id, start, end)
    return {"own": own, "ideas": ideas.describe(melody, analysis)}


def _second_voice(project_id: str, key: str, start: float, end: float) -> tuple[np.ndarray, bool]:
    if key not in ideas.IDEAS:
        raise HTTPException(status_code=404, detail="הרעיון לא נמצא")
    melody, analysis, own = _song_melody(project_id, start, end)
    return ideas.render(melody, analysis, key), own


@app.get("/projects/{project_id}/second-voices/{key}")
def hear_second_voice(project_id: str, key: str, start: float, end: float) -> Response:
    voice, _ = _second_voice(project_id, key, start, end)
    return Response(content=audio_io.flac_bytes(voice), media_type="application/octet-stream", headers=OPAQUE_HEADERS)


@app.post("/projects/{project_id}/second-voices/{key}", status_code=201)
def add_second_voice(project_id: str, key: str, payload: SecondVoiceAdd) -> dict:
    """The idea itself becomes a channel. Only from the user's own voice, never from the original singer's."""
    with database() as conn:
        get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
    voice, own = _second_voice(project_id, key, payload.start, payload.end)
    if not own:
        raise HTTPException(status_code=409, detail="כדי להוסיף את הקול לשיר צריך קודם להקליט את החלק הזה בקול שלך")
    asset_id = str(uuid.uuid4())
    path = db.STORAGE_DIR / project_id / f"{asset_id}.wav"
    audio_io.save_wav(path, voice)
    meta = {"hint_ms": 0, "play_from": payload.start, "start": payload.start, "end": payload.end}
    try:
        with database() as conn:
            name = ideas.IDEAS[key][0]
            track = next((t for t in tracks.rows(conn, project_id) if t["role"] == "harmony" and t["name"] == name), None) \
                or tracks.create(conn, project_id, "harmony", name)
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,created_at,meta_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, "recording", f"{name}.wav", path.name, "audio/wav", path.stat().st_size,
                          len(voice) / SR, now(), json.dumps({**meta, "track": track["id"]})))
            _takes_changed(conn, project_id)
            return {"track": tracks.out(track), "asset": asset_out(find_asset(conn, asset_id))}
    except tracks.TooManyTracks as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail=TOO_MANY) from exc


# ---------- a key that suits the singer ----------

@app.get("/projects/{project_id}/melody-range")
def melody_range(project_id: str) -> dict:
    """The lowest and highest notes of the song's melody in its original key; null when it is not known."""
    with database() as conn:
        project = get_project(conn, project_id)
        analysis = json.loads(project["analysis_json"] or "{}")
        guide = _source_assets(conn, project_id)[1]
    if "melody" not in analysis and guide is not None and analysis:
        found = ideas.vocal_range(audio_io.load(tracks.first_file(guide, db.STORAGE_DIR / project_id), mono=True))
        base_key = json.loads(guide["meta_json"] or "{}").get("base_key", analysis.get("transpose", 0))
        analysis["melody"] = found and {k: v - base_key for k, v in found.items()}
        with database() as conn:
            fresh = json.loads(get_project(conn, project_id)["analysis_json"] or "{}")
            conn.execute("UPDATE projects SET analysis_json=? WHERE id=?",
                         (json.dumps({**fresh, "melody": analysis["melody"]}), project_id))
    return {"melody": analysis.get("melody")}


@app.post("/projects/{project_id}/transpose")
def transpose_project(project_id: str, payload: Transpose) -> dict:
    """Move the backing (and guide) to `semitones` from the original key. Takes in the old key no longer fit."""
    with database() as conn:
        project = get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
        analysis = json.loads(project["analysis_json"] or "null")
        files = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind IN "
                             "('backing','guide','backing_original','guide_original')", (project_id,)).fetchall()
    if not analysis or not files:
        raise HTTPException(status_code=409, detail="ניתוח השיר עוד לא הסתיים")
    now_at = analysis.get("transpose", 0)
    if payload.semitones == now_at:
        return {"removed_recordings": 0, "project": read_project(project_id)}
    folder = db.STORAGE_DIR / project_id
    made: list[tuple] = []
    try:
        for row in files:  # always from the first file, so changing the key again does not wear the sound out
            meta = json.loads(row["meta_json"] or "{}")
            base = {"base": meta.get("base") or row["stored_name"], "base_key": meta.get("base_key", now_at)}
            by = payload.semitones - base["base_key"]
            name = base["base"]
            if by:
                name = f"{uuid.uuid4()}.wav"
                made.append((row, name, base))
                audio_io.save_wav(folder / name, transpose.audio(
                    audio_io.load(folder / base["base"], mono=row["kind"].startswith("guide")), by))
            else:
                made.append((row, name, base))
        with database() as conn:
            _ensure_not_busy(conn, project_id)
            for row, name, base in made:
                conn.execute("UPDATE assets SET stored_name=?, size_bytes=?, content_type=?, meta_json=? WHERE id=?",
                             (name, (folder / name).stat().st_size, "audio/wav" if name.endswith(".wav") else "audio/mpeg", json.dumps(base), row["id"]))
            stale = conn.execute("SELECT * FROM assets WHERE project_id=? AND (kind='recording' OR kind LIKE 'out:%')",
                                 (project_id,)).fetchall()
            conn.execute("DELETE FROM assets WHERE project_id=? AND (kind='recording' OR kind LIKE 'out:%')", (project_id,))
            conn.execute("UPDATE projects SET analysis_json=?, status='backing', updated_at=? WHERE id=?",
                         (json.dumps(transpose.song(analysis, payload.semitones - now_at)), now(), project_id))
    except Exception:
        for _, name, base in made:
            if name != base["base"]:
                (folder / name).unlink(missing_ok=True)
        raise
    for row, name, base in made:  # the files of the previous key
        if row["stored_name"] not in (base["base"], name):
            _asset_file(row).unlink(missing_ok=True)
    for row in stale:
        path = _asset_file(row)
        path.unlink(missing_ok=True)
        if path.parent.name.startswith("render-"):
            shutil.rmtree(path.parent, ignore_errors=True)
    return {"removed_recordings": sum(1 for r in stale if r["kind"] == "recording"), "project": read_project(project_id)}


# ---------- channels ----------

def get_track(conn: sqlite3.Connection, project_id: str, track_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM tracks WHERE id=? AND project_id=?", (track_id, project_id)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="הערוץ לא נמצא")
    return row


TOO_MANY = f"אפשר לפתוח עד {tracks.MAX_TRACKS} ערוצים בשיר"


@app.post("/projects/{project_id}/tracks", response_model=TrackOut, status_code=201)
def create_track(project_id: str, payload: TrackCreate) -> dict:
    with database() as conn:
        project = get_project(conn, project_id)
        try:
            row = tracks.create(conn, project_id, payload.role, payload.name,
                                label=NARRATOR if project["kind"] == "narration" else "")
        except tracks.TooManyTracks as exc:
            raise HTTPException(status_code=409, detail=TOO_MANY) from exc
        touch(conn, project_id)
        return tracks.out(row)


@app.patch("/projects/{project_id}/tracks/{track_id}", response_model=TrackOut)
def update_track(project_id: str, track_id: str, payload: TrackUpdate) -> dict:
    changes = {k: int(v) if isinstance(v, bool) else v
               for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    with database() as conn:
        old = get_track(conn, project_id, track_id)
        if changes:
            conn.execute(f"UPDATE tracks SET {', '.join(f'{k}=?' for k in changes)} WHERE id=?", (*changes.values(), track_id))
            # Volume, pan and mute only need a re-mix; role and tuning change the processed voice itself.
            # A narration has no separate mixer: there every audible change needs a new file.
            remake = ["role", "tune", "voice"]
            if get_project(conn, project_id)["kind"] == "narration":
                remake += ["volume", "pan", "muted"]
            if any(k in changes and changes[k] != old[k] for k in remake) and _recordings(conn, project_id, track_id):
                _takes_changed(conn, project_id)
            else:
                touch(conn, project_id)
        return tracks.out(get_track(conn, project_id, track_id))


@app.delete("/projects/{project_id}/tracks/{track_id}", status_code=204)
def delete_track(project_id: str, track_id: str) -> None:
    with database() as conn:
        get_track(conn, project_id, track_id)
        if len(tracks.rows(conn, project_id)) == 1:
            raise HTTPException(status_code=409, detail="צריך להישאר לפחות ערוץ אחד")
        takes = _recordings(conn, project_id, track_id)
        if takes:
            _ensure_not_busy(conn, project_id)
            _remove_assets(conn, takes)
        conn.execute("DELETE FROM tracks WHERE id=?", (track_id,))
        if takes:
            _takes_changed(conn, project_id)


# ---------- narration ----------

def _narration_doc(row: sqlite3.Row) -> dict:
    return {**narration.DEFAULTS, **(json.loads(row["narration_json"]) if row["narration_json"] else {})}


def _get_narration(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = get_project(conn, project_id)
    if row["kind"] != "narration":
        raise HTTPException(status_code=409, detail="הפרויקט הזה הוא שיר ולא קריינות")
    return row


@app.put("/projects/{project_id}/narration", status_code=204)
def save_narration(project_id: str, payload: NarrationDoc) -> None:
    """The script, the added sounds and the finishing settings."""
    with database() as conn:
        row = _get_narration(conn, project_id)
        old, new = _narration_doc(row), payload.model_dump(mode="json")
        conn.execute("UPDATE projects SET narration_json=?, updated_at=? WHERE id=?", (json.dumps(new), now(), project_id))
        heard = set(new) - {"script", "words_per_minute"}
        if row["status"] in ("ready", "exported") and any(old[k] != new[k] for k in heard):
            touch(conn, project_id, "recorded")  # the finished file no longer matches


@app.post("/projects/{project_id}/narration/shift", status_code=204)
def make_room(project_id: str, payload: MakeRoom) -> None:
    """Push everything that starts at a point further along, so a new take fits in between."""
    with database() as conn:
        row = _get_narration(conn, project_id)
        _ensure_not_busy(conn, project_id)
        later = [(r, tracks.clip(r)) for r in conn.execute(
            "SELECT * FROM assets WHERE project_id=? AND kind='recording'", (project_id,)).fetchall()]
        later = [(r, c) for r, c in later if c["start"] >= payload.start - 0.05]
        if any(c["end"] + payload.by > MAX_NARRATION_SECONDS for _, c in later):
            raise HTTPException(status_code=422, detail=f"הקריינות יכולה להימשך עד {int(MAX_NARRATION_SECONDS // 60)} דקות")
        for r, c in later:
            meta = {**json.loads(r["meta_json"]), "start": c["start"] + payload.by, "end": c["end"] + payload.by,
                    "play_from": c["play_from"] + payload.by}
            conn.execute("UPDATE assets SET meta_json=? WHERE id=?", (json.dumps(meta), r["id"]))
        doc = _narration_doc(row)
        for cue in doc["cues"]:
            if cue["start"] > 0 and cue["start"] >= payload.start - 0.05:
                cue["start"] += payload.by
        conn.execute("UPDATE projects SET narration_json=? WHERE id=?", (json.dumps(doc), project_id))
        _takes_changed(conn, project_id)


@app.post("/projects/{project_id}/narration/render", response_model=JobOut, status_code=202)
def render_narration(project_id: str) -> dict:
    with database() as conn:
        row = _get_narration(conn, project_id)
        _ensure_not_busy(conn, project_id)
        if not conn.execute("SELECT 1 FROM assets WHERE project_id=? AND kind='recording'", (project_id,)).fetchone():
            raise HTTPException(status_code=409, detail="יש להקליט לפני יצירת הקובץ")
        touch(conn, project_id, "processing")
        job = _create_job(conn, project_id, "narrate", _narration_doc(row))
    worker.enqueue(job["id"])
    return job_out(job)


@app.patch("/projects/{project_id}/takes/{take_id}", response_model=AssetOut)
def move_take(project_id: str, take_id: str, payload: TakeMove) -> dict:
    """Move a narration take along the time line (in a song a take belongs to its place in the music)."""
    with database() as conn:
        _get_narration(conn, project_id)
        _ensure_not_busy(conn, project_id)
        row = conn.execute("SELECT * FROM assets WHERE id=? AND project_id=? AND kind='recording'",
                           (take_id, project_id)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="ההקלטה לא נמצאה")
        clip = tracks.clip(row)
        by = payload.start - clip["start"]
        if clip["end"] + by > MAX_NARRATION_SECONDS:
            raise HTTPException(status_code=422, detail=f"הקריינות יכולה להימשך עד {int(MAX_NARRATION_SECONDS // 60)} דקות")
        meta = {**json.loads(row["meta_json"]), "start": payload.start, "end": clip["end"] + by, "play_from": clip["play_from"] + by}
        conn.execute("UPDATE assets SET meta_json=? WHERE id=?", (json.dumps(meta), take_id))
        _takes_changed(conn, project_id)
        return asset_out(find_asset(conn, take_id))


@app.get("/projects/{project_id}/tracks/{track_id}/voice-preview")
def voice_preview(project_id: str, track_id: str, voice: Voice) -> Response:
    """A few seconds of the narrator's own recording in another voice character."""
    with database() as conn:
        _get_narration(conn, project_id)
        get_track(conn, project_id, track_id)
        takes = _recordings(conn, project_id, track_id)
        if not takes:
            raise HTTPException(status_code=409, detail="יש להקליט קודם, ואז אפשר לשמוע את הקול בסגנונות שונים")
        clip, path = tracks.clip(takes[-1]), _asset_file(takes[-1])
    data = audio_io.flac_bytes(narration.sample(path, clip, voice))
    return Response(content=data, media_type="application/octet-stream", headers=OPAQUE_HEADERS)


@app.post("/projects/{project_id}/sounds", response_model=AssetOut, status_code=201)
async def upload_sound(project_id: str, file: UploadFile = File(...)) -> dict:
    """The user's own music or effect."""
    with database() as conn:
        _get_narration(conn, project_id)
    return await save_upload(project_id, "sound", file)


@app.get("/sounds")
def list_sounds() -> list[dict]:
    return [{"key": key, "name": name, "category": category, "loops": loops, "gain": sounds.gain(category)}
            for key, (name, category, loops) in sounds.LIBRARY.items()]


@app.get("/sounds/{key}/data")
def sound_data(key: str) -> Response:
    if key not in sounds.LIBRARY:
        raise HTTPException(status_code=404, detail="הצליל לא נמצא")
    headers = {**OPAQUE_HEADERS, "Cache-Control": "private, max-age=86400"}
    return Response(content=audio_io.flac_bytes(sounds.render(key)), media_type="application/octet-stream", headers=headers)


# ---------- invited friends (no account) ----------
# The project id in the invite link is what lets a friend in, and only to what recording needs:
# the backing and guide tracks, the song's analysis, and sending a take of their own.

GUEST_KINDS = ("backing", "guide")


@app.get("/join/{project_id}", response_model=ProjectDetail)
def read_invite(project_id: str) -> dict:
    project = read_project(project_id)
    assets = [{**a, "data_url": f"/join/{project_id}{a['data_url']}"} for a in project["assets"] if a["kind"] in GUEST_KINDS]
    return {**project, "description": "", "cover_url": None, "assets": assets, "tracks": [], "latest_job": None}


@app.get("/join/{project_id}/assets/{asset_id}/data")
def invite_asset_data(project_id: str, asset_id: str) -> FileResponse:
    with database() as conn:
        row = find_asset(conn, asset_id)
    if row["project_id"] != project_id or row["kind"] not in GUEST_KINDS:
        raise HTTPException(status_code=404, detail="הקובץ לא נמצא")
    return asset_data(asset_id)


@app.post("/join/{project_id}/recordings", response_model=AssetOut, status_code=201)
async def upload_friend_recording(project_id: str, file: UploadFile = File(...), hint_ms: float = Form(0.0),
                                  singer: str = Form(""), play_from: float = Form(0.0), start: float = Form(0.0),
                                  end: float | None = Form(None)) -> dict:
    singer = singer.strip()[:60]
    if not singer:
        raise HTTPException(status_code=422, detail="יש לכתוב את השם שלך")
    with database() as conn:
        get_project(conn, project_id)
        try:
            track_id = tracks.guest_track(conn, project_id, singer)["id"]
        except tracks.TooManyTracks as exc:
            raise HTTPException(status_code=409, detail=TOO_MANY) from exc
    return await _save_take(project_id, track_id, file, hint_ms, play_from, start, end)


# ---------- song structure & arrangement ----------

@app.put("/projects/{project_id}/vocal-entry", status_code=204)
def set_vocal_entry(project_id: str, payload: EntryUpdate) -> None:
    """The user's own correction of where the singing starts."""
    with database() as conn:
        row = get_project(conn, project_id)
        analysis = json.loads(row["analysis_json"]) if row["analysis_json"] else None
        if not analysis or payload.start >= analysis["duration"] - 1:
            raise HTTPException(status_code=409, detail="אפשר לסמן כניסה רק בתוך השיר, אחרי שהזיהוי הסתיים")
        found = analysis.get("vocal_entry") or {"sections": []}
        later = [s for s in found["sections"] if s["end"] > payload.start + 0.5]
        first = {"start": payload.start, "end": later[0]["end"] if later else analysis["duration"]}
        entry = {**found, "start": payload.start, "sections": [first, *later[1:]]}
        beats = analysis["tempo"]["beats"]
        if len(beats) > 1:
            entry["beats_before"] = sum(b < payload.start - 0.05 for b in beats)
        analysis["vocal_entry"] = entry
        conn.execute("UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?", (json.dumps(analysis), now(), project_id))


TIMELINE_KEYS = ("chords", "tempo", "vocal_entry", "duration")


def _asset_file(row: sqlite3.Row) -> Path:
    return db.STORAGE_DIR / row["project_id"] / row["stored_name"]


def _source_assets(conn: sqlite3.Connection, project_id: str) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    """The un-arranged backing and guide (originals are kept so every edit starts from full quality)."""
    def pick(*kinds):
        for kind in kinds:
            row = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind=?", (project_id, kind)).fetchone()
            if row:
                return row
        return None
    return pick("backing_original", "backing"), pick("guide_original", "guide")


def _ensure_not_busy(conn: sqlite3.Connection, project_id: str) -> None:
    if conn.execute("SELECT 1 FROM jobs WHERE project_id=? AND status IN ('queued','running')", (project_id,)).fetchone():
        raise HTTPException(status_code=409, detail="יש עיבוד פעיל בפרויקט. נסו שוב בעוד רגע")


def _apply_arrangement(project_id: str, sections: list[dict], order: list[int]) -> dict:
    with database() as conn:
        get_project(conn, project_id)
        _ensure_not_busy(conn, project_id)
        row = conn.execute("SELECT analysis_json FROM projects WHERE id=?", (project_id,)).fetchone()
        analysis = json.loads(row["analysis_json"]) if row["analysis_json"] else None
        if not analysis:
            raise HTTPException(status_code=409, detail="ניתוח השיר עוד לא הסתיים")
        backing_row, guide_row = _source_assets(conn, project_id)
    if backing_row is None:
        raise HTTPException(status_code=409, detail="אין פלייבק לפרויקט")
    original = analysis.get("original") or {k: analysis.get(k) for k in (*TIMELINE_KEYS, "key_version")}
    duration = float(original.get("duration") or 0)
    # Validate: sorted, contiguous, covering the whole original song.
    if abs(sections[0]["start"]) > 0.05 or abs(sections[-1]["end"] - duration) > 0.6:
        raise HTTPException(status_code=422, detail="הקטעים צריכים לכסות את כל השיר")
    for a, b in zip(sections, sections[1:]):
        if abs(a["end"] - b["start"]) > 0.02:
            raise HTTPException(status_code=422, detail="הקטעים צריכים להיות רציפים")
    if any(s["end"] - s["start"] < 0.5 for s in sections):
        raise HTTPException(status_code=422, detail="קטע קצר מדי")
    if any(i < 0 or i >= len(sections) for i in order):
        raise HTTPException(status_code=422, detail="סדר קטעים לא תקין")
    new_length = sum(sections[i]["end"] - sections[i]["start"] for i in order)
    if new_length > MAX_SONG_SECONDS * 2:
        raise HTTPException(status_code=413, detail="השיר ארוך מדי אחרי ההארכה")

    prev_sections = analysis.get("source_sections") or analysis.get("structure") or []
    prev_order = analysis.get("arrangement") or list(range(len(prev_sections)))
    same_bounds = len(prev_sections) == len(sections) and all(
        abs(p["start"] - s["start"]) < 0.02 and abs(p["end"] - s["end"]) < 0.02 for p, s in zip(prev_sections, sections))
    removed = 0
    before = analysis.get("structure")
    identity = order == list(range(len(sections)))
    arranged = analysis.get("original") is not None
    if identity and not arranged:
        # The original song in its original order: only the part boundaries / names change.
        analysis.update({"structure": [dict(s) for s in sections], "source_sections": sections, "arrangement": order})
        with database() as conn:
            conn.execute("UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?", (json.dumps(analysis), now(), project_id))
            _parts_renamed(conn, project_id, before, analysis["structure"])
        return {"removed_recordings": 0}
    if identity and arranged:
        return _restore_original(project_id, analysis, sections, order)
    if same_bounds and order == prev_order:
        # Only the names changed: no new audio, recordings stay valid.
        current = analysis.get("structure") or []
        analysis["structure"] = [{**c, "kind": sections[c.get("source", i)]["kind"]} for i, c in enumerate(current)]
        analysis["source_sections"] = sections
        analysis["arrangement"] = order
        with database() as conn:
            conn.execute("UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?", (json.dumps(analysis), now(), project_id))
            _parts_renamed(conn, project_id, before, analysis["structure"])
        return {"removed_recordings": 0}

    backing = audio_io.load(_asset_file(backing_row), mono=False)
    out_backing, mapping = arrange.render(backing, sections, order)
    out_guide = None
    if guide_row is not None:
        out_guide, _ = arrange.render(audio_io.load(_asset_file(guide_row), mono=True), sections, order)
    timeline = arrange.remap(original, sections, order, mapping)
    folder = db.STORAGE_DIR / project_id
    stamp = now()
    files = [("backing", out_backing, backing_row)] + ([("guide", out_guide, guide_row)] if out_guide is not None else [])
    to_delete: list[Path] = []
    with database() as conn:
        for kind, data, source_row in files:
            if source_row["kind"] == kind:  # first arrangement: keep the original aside
                conn.execute("UPDATE assets SET kind=? WHERE id=?", (f"{kind}_original", source_row["id"]))
            else:
                for r in conn.execute("SELECT * FROM assets WHERE project_id=? AND kind=?", (project_id, kind)).fetchall():
                    to_delete += [_asset_file(r), tracks.first_file(r, folder)]
                conn.execute("DELETE FROM assets WHERE project_id=? AND kind=?", (project_id, kind))
            asset_id = str(uuid.uuid4())
            path = folder / f"{asset_id}.wav"
            audio_io.save_wav(path, data)
            name = source_row["original_name"].replace(".wav", "") + " (עריכה).wav"
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,sample_rate,channels,created_at,meta_json)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, kind, name, path.name, "audio/wav", path.stat().st_size,
                          len(data) / 44100, 44100, 2 if data.ndim == 2 else 1, stamp,
                          json.dumps({"base": path.name, "base_key": analysis.get("transpose", 0)})))
        # The timeline changed: earlier takes and results no longer line up with the music.
        stale = conn.execute("SELECT * FROM assets WHERE project_id=? AND (kind='recording' OR kind LIKE 'out:%')",
                             (project_id,)).fetchall()
        removed = sum(1 for r in stale if r["kind"] == "recording")
        for r in stale:
            to_delete.append(_asset_file(r))
        conn.execute("DELETE FROM assets WHERE project_id=? AND (kind='recording' OR kind LIKE 'out:%')", (project_id,))
        analysis.update({k: timeline[k] for k in TIMELINE_KEYS})
        if original.get("key_version") != song_analysis.KEY_VERSION:
            analysis.pop("key_version", None)  # chords of an older version: detected again when processing
        _forget_ranges(conn, project_id)
        analysis.update({"structure": timeline["structure"], "original": original,
                         "source_sections": sections, "arrangement": order})
        conn.execute("UPDATE projects SET analysis_json=?, status='backing', updated_at=? WHERE id=?",
                     (json.dumps(analysis), stamp, project_id))
    for path in to_delete:
        path.unlink(missing_ok=True)
        if path.parent.name.startswith("render-"):
            shutil.rmtree(path.parent, ignore_errors=True)
    return {"removed_recordings": removed}


def _parts_renamed(conn: sqlite3.Connection, project_id: str, before: list | None, after: list) -> None:
    """Verses and choruses are completed by their names and borders: a correction needs a full processing run."""
    def shape(parts):
        return [(p["kind"], round(p["start"], 2), round(p["end"], 2)) for p in parts or []]
    if shape(before) != shape(after) and conn.execute(
            "SELECT 1 FROM assets WHERE project_id=? AND kind='recording'", (project_id,)).fetchone():
        touch(conn, project_id, "recorded")


def _forget_ranges(conn: sqlite3.Connection, project_id: str) -> None:
    """The timeline changed: the parts chosen for harmony, choir and copying now point at other places in the song."""
    row = get_project(conn, project_id)
    if row["settings_json"]:
        settings = {**json.loads(row["settings_json"]), "harmony_ranges": [], "choir_ranges": [],
                    "fill_overrides": []}
        conn.execute("UPDATE projects SET settings_json=? WHERE id=?", (json.dumps(settings), project_id))


def _restore_original(project_id: str, analysis: dict, sections: list[dict], order: list[int]) -> dict:
    """Back to the untouched original backing (no re-render: the kept original file is used as is)."""
    original = analysis.pop("original")
    with database() as conn:
        stale = conn.execute("""SELECT * FROM assets WHERE project_id=? AND (kind IN ('backing','guide')
                                OR kind='recording' OR kind LIKE 'out:%')""", (project_id,)).fetchall()
        removed = sum(1 for r in stale if r["kind"] == "recording")
        _remove_assets(conn, stale)
        for r in stale:
            if _asset_file(r).parent.name.startswith("render-"):
                shutil.rmtree(_asset_file(r).parent, ignore_errors=True)
        for kind in ("backing", "guide"):
            conn.execute("UPDATE assets SET kind=? WHERE project_id=? AND kind=?", (kind, project_id, f"{kind}_original"))
        _forget_ranges(conn, project_id)
        analysis.update({k: original.get(k) for k in (*TIMELINE_KEYS, "key_version")})
        analysis.update({"structure": [dict(s) for s in sections], "source_sections": sections, "arrangement": order})
        conn.execute("UPDATE projects SET analysis_json=?, status='backing', updated_at=? WHERE id=?",
                     (json.dumps(analysis), now(), project_id))
    return {"removed_recordings": removed}


@app.post("/projects/{project_id}/arrange")
def arrange_project(project_id: str, payload: ArrangeRequest) -> dict:
    """Edit the song structure and/or build a shorter / longer backing from its sections."""
    result = _apply_arrangement(project_id, [s.model_dump() for s in payload.sections], payload.order)
    return {**result, "project": read_project(project_id)}


@app.post("/projects/{project_id}/structure/detect")
def detect_structure(project_id: str) -> dict:
    """(Re)detect verses and choruses on the original backing; restores the original order."""
    with database() as conn:
        get_project(conn, project_id)
        row = conn.execute("SELECT analysis_json FROM projects WHERE id=?", (project_id,)).fetchone()
        analysis = json.loads(row["analysis_json"]) if row["analysis_json"] else None
        backing_row, guide_row = _source_assets(conn, project_id)
    if not analysis or backing_row is None:
        raise HTTPException(status_code=409, detail="ניתוח השיר עוד לא הסתיים")
    original = analysis.get("original") or {k: analysis.get(k) for k in TIMELINE_KEYS}
    mono = audio_io.load(_asset_file(backing_row), mono=True)
    guide = audio_io.load(_asset_file(guide_row), mono=True) if guide_row is not None else None
    sections = structure.detect(mono, {**analysis, **original}, guide)
    if not analysis.get("source_sections"):
        # Never arranged and no structure yet: store it directly.
        analysis.update({"structure": sections, "source_sections": sections,
                         "arrangement": list(range(len(sections)))})
        with database() as conn:
            conn.execute("UPDATE projects SET analysis_json=? WHERE id=?", (json.dumps(analysis), project_id))
        return {"removed_recordings": 0, "project": read_project(project_id)}
    result = _apply_arrangement(project_id, sections, list(range(len(sections))))
    return {**result, "project": read_project(project_id)}


@app.delete("/assets/{asset_id}", status_code=204)
def delete_asset(asset_id: str) -> None:
    with database() as conn:
        row = find_asset(conn, asset_id)
        if row["kind"] == "recording":
            _ensure_not_busy(conn, row["project_id"])
        _remove_assets(conn, [row])
        if row["kind"] == "recording":
            _takes_changed(conn, row["project_id"])


def find_asset(conn: sqlite3.Connection, asset_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="הקובץ לא נמצא")
    return row


# Audio is delivered as opaque binary data (no audio MIME type, no file extension in the URL,
# no attachment header). The browser decodes it in memory. This keeps content filters such as
# NetFree from treating every freshly generated take as a downloadable song file.
OPAQUE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@app.get("/assets/{asset_id}/data")
def asset_data(asset_id: str) -> FileResponse:
    with database() as conn:
        row = find_asset(conn, asset_id)
    path = db.STORAGE_DIR / row["project_id"] / row["stored_name"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="הקובץ לא נמצא בשרת")
    return FileResponse(path, media_type="application/octet-stream", headers=OPAQUE_HEADERS)


@app.get("/projects/{project_id}/assets", response_model=list[AssetOut])
def list_assets(project_id: str) -> list[dict]:
    with database() as conn:
        get_project(conn, project_id)
        rows = conn.execute("SELECT * FROM assets WHERE project_id=? ORDER BY created_at", (project_id,)).fetchall()
    return [asset_out(r) for r in rows]


# ---------- processing ----------

@app.post("/projects/{project_id}/process", response_model=JobOut, status_code=202)
def process_project(project_id: str, settings: ProcessSettings | None = None) -> dict:
    with database() as conn:
        get_project(conn, project_id)
        if not conn.execute("SELECT 1 FROM assets WHERE project_id=? AND kind='backing'", (project_id,)).fetchone():
            raise HTTPException(status_code=409, detail="יש להעלות פלייבק לפני העיבוד")
        if not conn.execute("SELECT 1 FROM assets WHERE project_id=? AND kind='recording'", (project_id,)).fetchone():
            raise HTTPException(status_code=409, detail="יש להקליט לפני העיבוד")
        requested = (settings or ProcessSettings()).model_dump(mode="json")  # lists, as saved: compared below
        project = get_project(conn, project_id)
        previous = json.loads(project["settings_json"]) if project["settings_json"] else None
        mix_row = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='out:mix'", (project_id,)).fetchone()
        # Only effects / levels changed and the processed voices are saved: a quick re-mix is enough.
        analysis = json.loads(project["analysis_json"] or "{}")
        quick = (previous is not None and analysis.get("key_version") == song_analysis.KEY_VERSION and mix_row is not None and project["status"] in ("ready", "exported")
                 and not pipeline.needs_full_process(previous, requested)
                 and pipeline.has_stems(_asset_file(mix_row).parent))
        if not quick:
            touch(conn, project_id, "processing")
        job = _create_job(conn, project_id, "remix" if quick else "process", requested)
    worker.enqueue(job["id"])
    return job_out(job)


@app.get("/jobs/{job_id}", response_model=JobOut)
def read_job(job_id: str) -> dict:
    with database() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="העבודה לא נמצאה")
    return job_out(row)


# ---------- cover picture ----------

MAX_COVER_BYTES = 5 * 1024 * 1024


def _image_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@app.post("/projects/{project_id}/cover", response_model=ProjectOut)
async def upload_cover(project_id: str, file: UploadFile = File(...)) -> dict:
    """The song's cover picture (shown in the library and embedded in the exported MP3)."""
    data = await file.read(MAX_COVER_BYTES + 1)
    if len(data) > MAX_COVER_BYTES:
        raise HTTPException(status_code=413, detail="התמונה גדולה מדי (עד 5MB)")
    mime = _image_type(data)
    if mime is None:
        raise HTTPException(status_code=415, detail="אפשר להעלות תמונה מסוג JPG, PNG או WEBP")
    asset_id = str(uuid.uuid4())
    folder = db.STORAGE_DIR / project_id
    with database() as conn:
        get_project(conn, project_id)
        _remove_assets(conn, conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='cover'", (project_id,)).fetchall())
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{asset_id}.img").write_bytes(data)
        conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,created_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (asset_id, project_id, "cover", "cover", f"{asset_id}.img", mime, len(data), now()))
        return project_out(get_project(conn, project_id), asset_id)


@app.delete("/projects/{project_id}/cover", status_code=204)
def delete_cover(project_id: str) -> None:
    with database() as conn:
        get_project(conn, project_id)
        _remove_assets(conn, conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='cover'", (project_id,)).fetchall())


@app.get("/projects/{project_id}/export")
def export_project(project_id: str, format: str = Query("mp3", pattern="^(mp3|wav)$"),
                   which: str = Query("mix", pattern="^(mix|backing)$")) -> Response:
    kind = "out:mix" if which == "mix" else "backing"
    with database() as conn:
        project = get_project(conn, project_id)
        row = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind=?", (project_id, kind)).fetchone()
        if which == "mix" and row is not None:
            touch(conn, project_id, "exported")
        cover = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='cover'", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=409, detail="השיר עוד לא עובד. יש להריץ עיבוד תחילה" if which == "mix"
                            else "אין עדיין פלייבק לפרויקט")
    path = db.STORAGE_DIR / project_id / row["stored_name"]
    if format == "wav":
        data = audio_io.to_wav_bytes(path)
    else:
        title = project["name"] + (" - פלייבק" if which == "backing" else "")
        picture = _asset_file(cover).read_bytes() if cover is not None and _asset_file(cover).is_file() else None
        data = audio_io.id3_tag(title, picture, cover["content_type"] if cover is not None else "image/jpeg") \
            + audio_io.encode_mp3(audio_io.load(path, mono=False))
    filename = f"{project['name']}{' - פלייבק' if which == 'backing' else ''}.{format}"
    headers = {**OPAQUE_HEADERS, "X-Filename": quote(filename)}
    return Response(content=data, media_type="application/octet-stream", headers=headers)
