# SingLab

אולפן מקצועי אצלך בבית. מעלים פלייבק, מקליטים, ומקבלים שיר מוכן: ניקוי, יישור לקצב, תיקון זיופים לפי הסולם והאקורדים של השיר, הרמוניות מהקול של המשתמש, מיקס וייצוא.

## Requirements

- Windows 10/11
- Python 3.11+
- Node.js 20+
- Chrome or Edge with microphone permission

FFmpeg is **not** required: decoding uses libsndfile (via `soundfile`) and MP3 export uses `lameenc`.

## Start

Double-click `start-singlab.bat`, or manually:

```bat
cd m:\SingLab
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r backend\requirements.txt
set "WATCHFILES_FORCE_POLLING=true"
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8001
```

On a network drive (such as `M:` mapped to `\\srv1\...`) file-change events do not arrive, so automatic reload needs polling: `WATCHFILES_FORCE_POLLING` for the server, and `server.watch.usePolling` in `vite.config.ts` for the frontend (already set).

In a second terminal:

```bat
cd m:\SingLab\frontend
npm install
npm run dev
```

Open http://localhost:5173. The frontend proxies the API under `/api` (set `SINGLAB_API_URL` to point the proxy elsewhere). API docs: http://localhost:8001/docs.

## Architecture

Light work runs in the browser (`frontend/src/audio/engine.ts`): WAV recording (AudioWorklet), level meter, room check, sync with the backing track, and preview playback.

Heavy work runs on the server in a processing queue (`backend/app/worker.py`), one job at a time. Every stage is its own replaceable module in `backend/app/dsp/`:

| Module | Purpose |
| --- | --- |
| `analysis.py` | Key, chord and tempo detection from the backing track (SingLab's own component) |
| `quality.py` | Rejects takes that are too poor, with an explanation, instead of returning a bad result |
| `align.py` | Latency measurement (GCC-PHAT on playback bleed, or the browser's estimate) and phrase alignment to the beat |
| `cleanup.py` | Noise, reverb and playback-bleed reduction |
| `pitch.py` | YIN pitch tracking, key/chord-aware correction plan (keeps vibrato), formant-preserving TD-PSOLA |
| `harmony.py` | 1–2 harmony voices from the user's own voice, following the chords |
| `structure.py` | Song parts (intro, verse, chorus, bridge, instrumental, outro): beat-tracked bar grid, self-similarity of 4-bar phrases |
| `arrange.py` | Fills unrecorded verses / choruses from the recorded ones; renders shorter / longer versions on bar lines |
| `choir.py` | Choir doubling: copies of the voice with small pitch, timing and pan differences |
| `effects.py` | Vocal effects: phrase leveller + look-ahead compressor, warmth (analogue-style saturation + body), 3-band EQ, de-esser, reverb (room / plate / hall), tempo-synced ping-pong delay that ducks under the voice |
| `mix.py` | Levels, panning, master |
| `pipeline.py` | Connects everything, produces the "what we fixed / tips" report and the per-song cost |

## Backing track from a full song

On "שיר חדש" choose "יש לי שיר מקורי". The server runs `separate` jobs (`backend/app/dsp/separation.py`) with plain signal processing. There is no AI model, no outside service and nothing to download: what is mixed to the exact middle of the stereo picture, inside the range of a voice, is taken out. A six-minute song takes well under a minute.

It works best on stereo songs with a dry lead voice; some echo of the singer can remain. A mono song has no middle, so there the singer is only lowered a little and the page says so.

Outputs:
- **backing**: drums, bass and other instruments, exportable as MP3/WAV.
- **guide**: the original vocal, playable quietly in the headphones while recording.
- **vocal_entry**: from `dsp/vocal_entry.py` (an estimate; the user can set the exact moment), when to start singing, every entry after an instrumental break, and the beats of the intro.

The recording page shows a countdown before each entry. The original song file is deleted right after separation.

## Design

`frontend/src/studio.css` holds the "night studio" theme, loaded after `SingLab.css`:
- slow aurora background
- gradient-edged glass panels
- console-style sliders
- LED level meter
- REC state while recording
- a round equaliser on the home page

The Rubik font (`@fontsource-variable/rubik`, OFL licence) is bundled with the site, so no external font server is contacted. Animations switch off when the system asks for reduced motion.

## Song structure, one verse + one chorus, choir

- Each backing upload and separation detects the song parts (`analysis.structure`).
- **One verse and one chorus are enough.** With `fill_sections` set to `all` (the default), or `chorus` for choruses only, processing copies the recorded verse or chorus into every silent verse or chorus of the same kind. The recording page says when you can stop.
- **Choir**: `choir_voices` (0, 4 or 8) and `choir_volume` double the voice in place.
- **Shorter or longer song**: the "מבנה, קיצור והארכה" page (`/project/{id}/arrange`) edits parts (rename, split on a bar line, merge) and their order (presets, duplicate, delete, move).
  - The page previews the new version in the browser.
  - It saves through `POST /projects/{id}/arrange` (`{sections, order}`).
  - The untouched original is kept as `backing_original` / `guide_original`, so every edit starts from full quality.
  - Choosing the original order restores the original file.
  - A change in timing deletes existing takes, because they no longer line up with the music. A rename or split alone keeps them.
  - `POST /projects/{id}/structure/detect` redetects the parts.

## Channels

Every singer, second voice, choir or accompaniment part has its own channel (`tracks` table, `backend/app/tracks.py`, up to 16 per song). Songs from before channels are migrated on startup.

- The recording page opens a channel per singer, plus channels for `harmony`, `choir` and `accompaniment`.
- **Any part, on its own**: choose a song part or drag the red lines, then record. Playback starts up to 4 seconds earlier as a lead-in and stops at the chosen end. The other channels are heard while recording.
- A take is stored with its `play_from`, `start` and `end` (song seconds). Where takes of a channel overlap, the newer one is heard; an older take that is completely covered is deleted.
- Volume, pan and mute only need a re-mix. Changing the role or the tuning switch needs a full run. Accompaniment is aligned and mixed, but not cleaned or tuned.
- Missing verses and choruses are filled only where no lead singer sang. The user can decide for every part (`fill_overrides`: `[[part start, start of the part to copy, or -1]]`); a chosen copy also replaces what was sung there. Correcting part names or borders after recording leads to a full processing run.
- `POST /projects/{id}/tracks`, `PATCH` / `DELETE /projects/{id}/tracks/{trackId}`.

`harmony_ranges` and `choir_ranges` (lists of `[start, end]`, empty = whole song) limit the automatic harmony and choir to chosen parts. They are cleared when the song is rearranged.

## Narration

A project of kind `narration` needs no backing track: story, podcast, lesson or announcement (up to 15 minutes, `SINGLAB_MAX_NARRATION_SECONDS`).

- **Record**: optional script with a teleprompter; as many takes as needed, each placed on a time line and movable; several narrators, one channel each.
- **Voices** (`dsp/narration.py`, `STYLES`): a character per narrator, such as storyteller, radio, giant or phone. `GET /projects/{id}/tracks/{track}/voice-preview?voice=` returns a few seconds of the narrator's own take.
- **Sounds** (`dsp/sounds.py`): background music, voices without instruments, ambience and short effects. All are synthesised on demand, so there are no files and no copyrights. Users can also upload their own.
- **Render** (job kind `narrate`): cleaning, long pauses shortened (sounds move along with the words), background lowered under speech, loudness brought to about -16 LUFS.

The script, sounds and settings are one document, saved by `PUT /projects/{id}/narration`.

## Key detection

`analysis.py` measures one band per semitone, against the neighbouring bands, and also the song's tuning relative to A=440 (`key.tuning`), which pitch correction follows. `KEY_VERSION` marks the result: a song analysed by an older version gets its key and chords detected again on its next processing run.

## Vocal effects and fast re-mix

The result page has an effects rack with presets (טבעי, חם ועמוק, בהיר ומודרני, אולם, וינטג׳) and these settings:

| Setting | Range |
| --- | --- |
| `compressor` | 0..1 |
| `warmth` | 0..1 |
| `eq_low` / `eq_mid` / `eq_high` | dB, -6..+6, at 160 Hz / 3 kHz / 10 kHz |
| `reverb` + `reverb_type` | 0..1; `room`, `plate` or `hall` |
| `delay` + `delay_time` | 0..1; `slap`, `1/8`, `1/8.` or `1/4` |

The EQ graph in the browser computes the same filters as the server.

Every full processing run saves the processed voices, before effects, as FLAC stems (`stem-*.flac` + `stems.json`) in its render folder. When only mix settings change (effects or levels, see `pipeline.MIX_KEYS`), `POST /process` queues a `remix` job instead: about 7 seconds for a 2-minute song, against about 30 seconds for a full run. Outputs are stored as FLAC (lossless, about half the size of WAV), and the WAV export converts on the fly.

If the disk is full, a job fails with a clear message and the worker keeps running. Partial output of a failed job is deleted.

## Cover picture

`POST /projects/{id}/cover` (JPG/PNG/WEBP, up to 5MB) and `DELETE /projects/{id}/cover`.
- The browser crops the picture to a square and shrinks it to at most 800×800 JPEG before upload, which also drops photo metadata.
- The picture appears on the song cards and is embedded in exported MP3 files (ID3 `APIC`), so music players show it.

## Audio delivery and content filters (NetFree)

Audio is never served as an audio file. `GET /assets/{id}/data` and `GET /projects/{id}/export` return `application/octet-stream`, with no audio extension in the URL and no attachment header. The browser decodes the bytes in memory, and the export download is built locally as a Blob. This stops filters such as NetFree from blocking each newly generated take as an unknown song file.

## Privacy and cost control

- Projects and their audio are deleted automatically `SINGLAB_RETENTION_DAYS` (default 7) days after their last update.
- Songs are limited to `SINGLAB_MAX_SONG_SECONDS` (default 420).
- Every processing job records its compute time. See `GET /stats/cost`.
- Voices are never used to train models.

## Accounts

Login is a name and a password, without e-mail (`backend/app/auth.py`).
- Every user sees only their own songs. `auth.guard` runs before every route, so a new route is private unless it is added to `PUBLIC_PATHS`.
- Passwords are stored as scrypt hashes. The session is a random token in an HttpOnly cookie, valid for 30 days.
- The first account that is opened receives the songs made before there were accounts.
- With no e-mail there is no self-service recovery. The site owner sets a new password with `python -m backend.app.reset_password "user name"`.

## Group recording

The result page has an invite link (`/join/{projectId}`). Friends need no account: the link opens only the backing track and sending a take (`/join/...` in the API). Each friend records over the backing track, and "עדכון התוצאה" merges all voices, each aligned separately, in a channel of their own. Browsers allow the microphone only on `localhost` or HTTPS, so friends on other computers need the site deployed over HTTPS.

## Data

Users, songs and jobs are stored in Supabase (Postgres) when `SUPABASE_DB_URL` is set, otherwise in a SQLite file under `backend/data`. To connect Supabase:

1. In the Supabase dashboard: **Connect** > **Session pooler**, and copy the connection string.
2. Fill in `SUPABASE_DB_URL` and `SUPABASE_DB_PASSWORD` in `backend/.env` (see `backend/.env.example`).
3. Restart the server. The tables are created in a schema named `singlab`, and existing local users and songs are copied over once, if the database is empty.

The `singlab` schema is not served by Supabase's public web API. Do not add it to the exposed schemas.

Audio files stay on the server's disk, under `backend/data/storage` (`SINGLAB_DATA_DIR` overrides `backend/data`). The schema is migrated automatically on startup.
