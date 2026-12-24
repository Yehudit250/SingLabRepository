"""Channels: every singer, second voice, choir or accompaniment part has its own track.

A track holds takes ("clips"). Each clip covers its own range of the song, so parts can be recorded separately.
Where clips overlap, the newer one is heard.
"""

import json
import uuid
from datetime import datetime, timezone

MAX_TRACKS = 16
ROLE_NAMES = {"lead": "זמר", "harmony": "קול שני", "choir": "מקהלה", "accompaniment": "ליווי"}
ROLE_ORDER = {role: i for i, role in enumerate(ROLE_NAMES)}
_SPREAD = {"lead": 0.0, "harmony": 0.35, "choir": 0.6, "accompaniment": 0.0}


class TooManyTracks(Exception):
    pass


def rows(conn, project_id: str) -> list:
    found = conn.execute("SELECT * FROM tracks WHERE project_id=? ORDER BY sort_order, created_at", (project_id,)).fetchall()
    return sorted(found, key=lambda r: ROLE_ORDER.get(r["role"], 9))


def out(row) -> dict:
    return {"id": row["id"], "name": row["name"], "role": row["role"], "volume": row["volume"], "pan": row["pan"],
            "muted": bool(row["muted"]), "tune": bool(row["tune"]), "guest": bool(row["guest"]),
            "voice": row["voice"]}


def create(conn, project_id: str, role: str = "lead", name: str = "", guest: bool = False,
           label: str = ""):
    existing = rows(conn, project_id)
    if len(existing) >= MAX_TRACKS:
        raise TooManyTracks
    same = sum(1 for r in existing if r["role"] == role)
    if not name:
        taken = {r["name"] for r in existing}
        number = same + 1
        label = label or ROLE_NAMES[role]
        while f"{label} {number}" in taken:
            number += 1
        name = f"{label} {number}"
    track_id = str(uuid.uuid4())
    conn.execute("""INSERT INTO tracks(id,project_id,name,role,volume,pan,muted,tune,guest,sort_order,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                 (track_id, project_id, name, role, 1.0, _SPREAD[role] * (1 if same % 2 else -1), 0,
                  0 if role == "accompaniment" else 1, int(guest),
                  max((r["sort_order"] for r in existing), default=0) + 1, datetime.now(timezone.utc).isoformat()))
    return conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()


def guest_track(conn, project_id: str, name: str):
    """The channel of an invited friend. The owner's own channels are never matched, whatever name is typed."""
    row = conn.execute("SELECT * FROM tracks WHERE project_id=? AND guest=1 AND name=?", (project_id, name)).fetchone()
    return row or create(conn, project_id, "lead", name, guest=True)


def clip(row) -> dict:
    """The song range covered by a recording, and how to place it there."""
    meta = json.loads(row["meta_json"] or "{}")
    hint = float(meta.get("hint_ms", 0))
    play_from = float(meta.get("play_from", 0))
    moved = float(meta.get("moved", 0))  # a copy: how far it is from where it was really sung
    recorded_to = play_from + moved + float(row["duration_seconds"] or 0) - hint / 1000
    end = meta.get("end")
    # Pieces and copies of one recording share its `source`: the same sound, checked and cleaned once.
    return {"track": meta.get("track"), "source": meta.get("source") or row["id"], "hint_ms": hint, "play_from": play_from, "moved": moved,
            "start": float(meta.get("start", 0)), "end": min(float(end), recorded_to) if end is not None else recorded_to}


def first_file(row, folder):
    """The file of a backing or guide in the key it was uploaded in (see `transpose` in main.py)."""
    return folder / (json.loads(row["meta_json"] or "{}").get("base") or row["stored_name"])


def migrate(conn) -> None:
    """Songs from before channels: one channel for the owner, and one for each friend who recorded."""
    for project in conn.execute("SELECT id FROM projects WHERE NOT EXISTS "
                                "(SELECT 1 FROM tracks t WHERE t.project_id=projects.id)").fetchall():
        by_singer = {"": create(conn, project["id"])["id"]}
        takes = conn.execute("SELECT id, meta_json FROM assets WHERE project_id=? AND kind='recording' ORDER BY created_at",
                             (project["id"],)).fetchall()
        for take in takes:
            meta = json.loads(take["meta_json"] or "{}")
            singer = meta.get("singer", "")
            if singer not in by_singer:
                try:
                    by_singer[singer] = create(conn, project["id"], "lead", singer, guest=True)["id"]
                except TooManyTracks:
                    by_singer[singer] = by_singer[""]
            meta["track"] = by_singer[singer]
            conn.execute("UPDATE assets SET meta_json=? WHERE id=?", (json.dumps(meta), take["id"]))
