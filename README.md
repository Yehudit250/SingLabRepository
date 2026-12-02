# SingLab

SingLab is a local Hebrew RTL recording and music-mixing MVP.

## Requirements

- Windows 10/11
- Python 3.11+
- Node.js 20+
- Microphone permission in Chrome or Edge
- FFmpeg is optional for audio mixing/MP3 export; add its `bin` directory to `PATH`

## Start from scratch

```bat
cd m:\SingLab
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install -r backend\requirements.txt
cd frontend
npm install
cd ..
```

Initialize/start the backend:

```bat
.venv\Scripts\activate
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8001
```

In a second terminal:

```bat
cd m:\SingLab\frontend
npm run dev
```

Open http://localhost:5173. API documentation is at http://localhost:8001/docs.

For a single Windows launcher, run `start-singlab.bat`.

## Data

SQLite and uploaded audio are stored under `backend/data`. Set `SINGLAB_DATA_DIR` or `SINGLAB_CORS_ORIGINS` in the environment before startup. Demo dashboard projects are UI-only examples and are not stored in SQLite.

## Feature status

- Project creation, upload, recording, asset serving, SQLite, and processing jobs are implemented.
- Audio normalization, pitch correction, key/chord estimation, AI harmony, and true synchronized browser playback require additional DSP/model integrations and are clearly experimental when shown.
- FFmpeg enables real WAV mixing. MP3 export currently requires an implemented FFmpeg encoding step and is not claimed as working unless enabled in the backend.
