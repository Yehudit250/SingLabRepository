"""Server-side processing queue: heavy DSP runs here, one long job at a time, never in the request."""

import json
import logging
import os
import queue
import shutil
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone

from . import db, tracks
from .dsp import analysis as song_analysis, audio_io, narration, pipeline, separation, separation_model, structure, vocal_entry

log = logging.getLogger("singlab.worker")
_queue: "queue.Queue[tuple[str, str]]" = queue.Queue()  # long work, one at a time
_quick: "queue.Queue[tuple[str, str]]" = queue.Queue()  # seconds each: they do not wait behind a separation
QUICK = ("analysis", "remix")
_started = False
MAX_NARRATION_SECONDS = float(os.environ.get("SINGLAB_MAX_NARRATION_SECONDS", 900))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def enqueue(job_id: str) -> None:
    with db.connection() as conn:
        row = conn.execute("SELECT kind FROM jobs WHERE id=?", (job_id,)).fetchone()
    (_quick if row and row["kind"] in QUICK else _queue).put(("job", job_id))


def queue_position(job_id: str) -> int:
    with _queue.mutex:
        items = list(_queue.queue)
    return next((i + 1 for i, (_, j) in enumerate(items) if j == job_id), 0)


def _update(job_id: str, **fields) -> None:
    fields["updated_at"] = now()
    with db.connection() as conn:
        assignments = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE jobs SET {assignments} WHERE id=?", (*fields.values(), job_id))


def _asset_path(row) -> "db.Path":
    return db.STORAGE_DIR / row["project_id"] / row["stored_name"]


def _run_analysis(job, conn_rows) -> dict:
    backing = conn_rows["backing"]
    if backing is None:
        raise RuntimeError("לא הועלה פלייבק לפרויקט")
    _update(job["id"], progress=0.2, message="זיהוי סולם, אקורדים וקצב")
    result = pipeline.analyze(_asset_path(backing))
    with db.connection() as conn:
        conn.execute("UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?",
                     (json.dumps(result), now(), job["project_id"]))
    return {"analysis": result}


def _separate(path, progress) -> tuple[dict, str]:
    """-> the parts, and which engine made them: "model", or the weaker "classic" when the model cannot run."""
    try:
        return separation_model.separate(path, progress, db.DATA_DIR / "models"), "model"
    except Exception:  # noqa: BLE001 - not installed, no internet for the first download, not enough memory...
        log.error("the separation model failed, using plain signal processing: %s", traceback.format_exc())
        return separation.separate(path, progress), "classic"


def _run_separate(job, rows) -> dict:
    """Full song in -> backing track + guide vocal + key/chords/tempo + when to start singing."""
    project_id = job["project_id"]
    source = rows["source"]
    if source is None:
        raise RuntimeError("לא הועלה שיר ליצירת פלייבק")
    _update(job["id"], progress=0.03, message="טוענים את השיר")

    def progress(p: float) -> None:
        _update(job["id"], progress=round(0.05 + 0.8 * p, 3), message="מפרידים את השירה מהנגינה")

    stems, engine = _separate(_asset_path(source), progress)
    _update(job["id"], progress=0.87, message="זיהוי סולם, אקורדים וקצב")
    backing_mono = stems["backing"].mean(axis=1)
    result = song_analysis.analyze_backing(backing_mono)
    _update(job["id"], progress=0.94, message="מחפשים מתי מתחילים לשיר")
    result["vocal_entry"] = vocal_entry.find_entries(stems["words"], result["tempo"]["beats"])
    _update(job["id"], progress=0.97, message="מזהים בתים ופזמונים")
    result["structure"] = structure.detect(backing_mono, result, stems["words"])
    result["source"] = {"name": source["original_name"], "stereo": stems["stereo"], "engine": engine}

    folder = db.STORAGE_DIR / project_id
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now()
    files = {"backing": stems["backing"], "guide": stems["vocals"].mean(axis=1)}
    with db.connection() as conn:
        old = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind IN "
                           "('backing','guide','backing_original','guide_original')", (project_id,)).fetchall()
        conn.execute("DELETE FROM assets WHERE project_id=? AND kind IN "
                     "('backing','guide','backing_original','guide_original')", (project_id,))
        ids = {}
        for kind, data in files.items():
            asset_id = str(uuid.uuid4())
            path = folder / f"{asset_id}.wav"
            audio_io.save_wav(path, data)
            name = f"{source['original_name'].rsplit('.', 1)[0]} - {'פלייבק' if kind == 'backing' else 'קול מנחה'}.wav"
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,sample_rate,channels,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, kind, name, path.name, "audio/wav", path.stat().st_size,
                          len(data) / 44100, 44100, 2 if data.ndim == 2 else 1, stamp))
            ids[kind] = asset_id
        # Keep stored copyrighted material to a minimum: the original song is no longer needed.
        conn.execute("DELETE FROM assets WHERE id=?", (source["id"],))
        conn.execute("UPDATE projects SET analysis_json=?, status='backing', updated_at=? WHERE id=?",
                     (json.dumps(result), stamp, project_id))
    _asset_path(source).unlink(missing_ok=True)
    for row in old:
        _asset_path(row).unlink(missing_ok=True)
        tracks.first_file(row, folder).unlink(missing_ok=True)
    return {"analysis": result, "outputs": ids}


def _save_outputs(project_id: str, outputs: dict, out_dir) -> dict[str, str]:
    """Register the finished files instead of the previous ones, and delete the previous ones."""
    stamp = now()
    with db.connection() as conn:
        old = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind LIKE 'out:%'", (project_id,)).fetchall()
        conn.execute("DELETE FROM assets WHERE project_id=? AND kind LIKE 'out:%'", (project_id,))
        out_ids = {}
        for name, path in outputs.items():
            asset_id = str(uuid.uuid4())
            stored = f"{path.parent.name}/{path.name}"
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,sample_rate,channels,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, f"out:{name}", f"{name}{path.suffix}", stored, _mime(path),
                          path.stat().st_size, audio_io.duration(path), 44100, 2 if name in ("mix", "before") else 1, stamp))
            out_ids[name] = asset_id
    # Remove previous render folders (keep storage small: privacy + cost).
    for row in old:
        folder = (db.STORAGE_DIR / project_id / row["stored_name"]).parent
        if folder.name.startswith("render-") and folder != out_dir:
            shutil.rmtree(folder, ignore_errors=True)
    return out_ids


def _channels(rows) -> list[dict]:
    """The channels that have takes, lead singers first: harmonies are built from them."""
    channels = [{**t, "clips": []} for t in rows["tracks"]]
    by_id = {c["id"]: c for c in channels}
    for row in rows["recordings"]:  # oldest first: a newer take covers what it overlaps
        clip = tracks.clip(row)
        by_id.get(clip["track"], channels[0])["clips"].append({**clip, "path": _asset_path(row)})
    return [c for c in channels if c["clips"]]


def _run_narrate(job, rows) -> dict:
    project_id = job["project_id"]
    if not rows["recordings"]:
        raise RuntimeError("אין עדיין הקלטה")
    out_dir = db.STORAGE_DIR / project_id / f"render-{job['id']}"
    with db.connection() as conn:
        own = {r["id"]: _asset_path(r) for r in
               conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='sound'", (project_id,)).fetchall()}

    def progress(p: float, message: str) -> None:
        _update(job["id"], progress=round(0.02 + 0.96 * p, 3), message=message)

    try:
        result = narration.process(_channels(rows), json.loads(job["settings_json"] or "{}"), own, out_dir, progress,
                                   pipeline._place_clip, MAX_NARRATION_SECONDS)
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    out_ids = _save_outputs(project_id, result["outputs"], out_dir)
    with db.connection() as conn:
        conn.execute("UPDATE projects SET status='ready', updated_at=? WHERE id=?", (now(), project_id))
    return {**result["report"], "outputs": out_ids}


def _run_process(job, rows) -> dict:
    project_id = job["project_id"]
    backing, recordings, project = rows["backing"], rows["recordings"], rows["project"]
    if backing is None:
        raise RuntimeError("לא הועלה פלייבק לפרויקט")
    if not recordings:
        raise RuntimeError("אין עדיין הקלטה לעיבוד")
    settings = json.loads(job["settings_json"] or "{}")
    analysis = json.loads(project["analysis_json"]) if project["analysis_json"] else None
    channels = _channels(rows)
    out_dir = db.STORAGE_DIR / project_id / f"render-{job['id']}"

    def progress(p: float, message: str) -> None:
        _update(job["id"], progress=round(0.02 + 0.96 * p, 3), message=message)

    try:
        result = pipeline.process(_asset_path(backing), channels, analysis, settings, out_dir, progress)
    except pipeline.QualityError as exc:
        shutil.rmtree(out_dir, ignore_errors=True)
        return {"rejected": True, "quality": exc.report}
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)  # a failed run leaves no half-written files behind
        raise
    out_ids = _save_outputs(project_id, result["outputs"], out_dir)
    with db.connection() as conn:
        conn.execute("UPDATE projects SET analysis_json=?, settings_json=?, status='ready', updated_at=? WHERE id=?",
                     (json.dumps(result["analysis"]), json.dumps(result["report"]["settings"]), now(), project_id))
    return {**result["report"], "outputs": out_ids}


def _mime(path) -> str:
    return "audio/flac" if path.suffix.lower() == ".flac" else "audio/wav"


def _run_remix(job, rows) -> dict:
    """Effects / levels only: re-mix the stems saved by the last full processing."""
    project_id = job["project_id"]
    settings = json.loads(job["settings_json"] or "{}")
    with db.connection() as conn:
        mix_row = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='out:mix'", (project_id,)).fetchone()
        last = conn.execute("""SELECT result_json FROM jobs WHERE project_id=? AND kind IN ('process','remix')
                               AND status='completed' ORDER BY created_at DESC LIMIT 1""", (project_id,)).fetchone()
    if mix_row is None or rows["backing"] is None:
        raise RuntimeError("אין עדיין שיר מעובד. יש להריץ עיבוד מלא")
    stems_dir = _asset_path(mix_row).parent
    if not pipeline.has_stems(stems_dir):
        raise RuntimeError("חסרים הקולות המעובדים. יש להריץ עיבוד מלא")

    def progress(p: float, message: str) -> None:
        _update(job["id"], progress=round(0.02 + 0.96 * p, 3), message=message)

    result = pipeline.remix(_asset_path(rows["backing"]), stems_dir, settings, rows["tracks"], progress)
    stamp = now()
    with db.connection() as conn:
        old = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind IN ('out:mix','out:before')",
                           (project_id,)).fetchall()
        conn.execute("DELETE FROM assets WHERE project_id=? AND kind IN ('out:mix','out:before')", (project_id,))
        out_ids = {}
        for name, path in result["outputs"].items():
            asset_id = str(uuid.uuid4())
            conn.execute("""INSERT INTO assets(id,project_id,kind,original_name,stored_name,content_type,size_bytes,
                            duration_seconds,sample_rate,channels,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                         (asset_id, project_id, f"out:{name}", f"{name}{path.suffix}", f"{stems_dir.name}/{path.name}",
                          _mime(path), path.stat().st_size, audio_io.duration(path), 44100, 2, stamp))
            out_ids[name] = asset_id
        conn.execute("UPDATE projects SET settings_json=?, status='ready', updated_at=? WHERE id=?",
                     (json.dumps(result["settings"]), stamp, project_id))
    for row in old:  # the previous mix files (same folder; the stems stay)
        _asset_path(row).unlink(missing_ok=True)
    previous = json.loads(last["result_json"]) if last and last["result_json"] else {}
    fixes = [f for f in previous.get("fixes", []) if not f.startswith("עדכנו את האפקטים")]
    return {**previous, "fixes": fixes + ["עדכנו את האפקטים והמיקס בלי לעבד מחדש את ההקלטה."],
            "settings": result["settings"], "cost": result["cost"], "outputs": out_ids}


def _run(job_id: str) -> None:
    with db.connection() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            return
        project = conn.execute("SELECT * FROM projects WHERE id=?", (job["project_id"],)).fetchone()
        if project is None:
            return
        backing = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='backing' ORDER BY created_at DESC",
                               (job["project_id"],)).fetchone()
        recordings = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='recording' ORDER BY created_at",
                                  (job["project_id"],)).fetchall()
        source = conn.execute("SELECT * FROM assets WHERE project_id=? AND kind='source' ORDER BY created_at DESC",
                              (job["project_id"],)).fetchone()
        channels = [tracks.out(t) for t in tracks.rows(conn, job["project_id"])]
    _update(job_id, status="running", progress=0.02, message="מתחילים")
    start = time.perf_counter()
    rows = {"project": project, "backing": backing, "recordings": recordings, "source": source,
            "tracks": channels}
    runners = {"analysis": _run_analysis, "separate": _run_separate, "process": _run_process, "remix": _run_remix,
               "narrate": _run_narrate}
    try:
        result = runners[job["kind"]](job, rows)
        status = "rejected" if result.get("rejected") else "completed"
        _update(job_id, status=status, progress=1.0, message="הסתיים", error=None, result_json=json.dumps(result),
                compute_seconds=round(time.perf_counter() - start, 2))
    except Exception as exc:  # noqa: BLE001 - every failure must reach the user
        log.error("job %s failed: %s", job_id, traceback.format_exc())
        _update(job_id, status="failed", error=_friendly_error(exc),
                compute_seconds=round(time.perf_counter() - start, 2))
        if job["kind"] == "narrate":
            with db.connection() as conn:
                conn.execute("UPDATE projects SET status='recorded' WHERE id=?", (job["project_id"],))
        if job["kind"] == "separate":
            with db.connection() as conn:
                conn.execute("UPDATE projects SET status='draft' WHERE id=?", (job["project_id"],))


DISK_FULL = "אין מספיק מקום פנוי בכונן שבו נשמרים השירים. יש לפנות מקום ולנסות שוב."


def _friendly_error(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    if (isinstance(exc, OSError) and getattr(exc, "errno", None) == 28) or "disk is full" in text \
            or "No space left" in text or exc.__class__.__name__ == "LibsndfileError":
        return DISK_FULL
    return text


def _loop(waiting: "queue.Queue[tuple[str, str]]") -> None:
    while True:
        _, job_id = waiting.get()
        try:
            _run(job_id)
        except Exception:  # noqa: BLE001 - the worker must survive anything (e.g. a full disk)
            log.error("worker error on job %s: %s", job_id, traceback.format_exc())
            try:
                _update(job_id, status="failed", error=DISK_FULL if "full" in traceback.format_exc() else "שגיאה בעיבוד")
            except Exception:  # noqa: BLE001
                pass  # the database itself cannot be written; startup marks the job as failed
        finally:
            waiting.task_done()


def purge_expired(retention_days: float) -> int:
    """Privacy: delete projects (and their audio) not touched for `retention_days`."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    with db.connection() as conn:
        rows = conn.execute("SELECT id FROM projects WHERE updated_at < ?", (cutoff,)).fetchall()
        for row in rows:
            conn.execute("DELETE FROM projects WHERE id=?", (row["id"],))
    for row in rows:
        folder = (db.STORAGE_DIR / row["id"]).resolve()
        if folder.parent == db.STORAGE_DIR.resolve():
            shutil.rmtree(folder, ignore_errors=True)
    return len(rows)


def _janitor(retention_days: float) -> None:
    while True:
        try:
            removed = purge_expired(retention_days)
            if removed:
                log.info("purged %d expired project(s)", removed)
        except Exception:  # noqa: BLE001
            log.exception("purge failed")
        time.sleep(3600)


def start(retention_days: float) -> None:
    global _started
    if _started:
        return
    _started = True
    with db.connection() as conn:  # waiting, or cut off by a restart
        waiting = conn.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at").fetchall()
    for row in waiting:
        enqueue(row["id"])
    threading.Thread(target=_loop, args=(_queue,), name="singlab-worker", daemon=True).start()
    threading.Thread(target=_loop, args=(_quick,), name="singlab-quick", daemon=True).start()
    threading.Thread(target=_janitor, args=(retention_days,), name="singlab-janitor", daemon=True).start()
