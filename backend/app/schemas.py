from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    created_at: str
    updated_at: str


class AssetOut(BaseModel):
    id: str
    project_id: str
    kind: str
    original_name: str
    content_type: str
    size_bytes: int
    duration_seconds: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    created_at: str
    audio_url: str


class JobOut(BaseModel):
    id: str
    project_id: str
    kind: str
    status: str
    progress: float
    error: str | None = None
    result: dict | None = None
    created_at: str
    updated_at: str


class MixTrack(BaseModel):
    asset_id: str
    gain: float = Field(default=1.0, ge=0.0, le=8.0)
    offset_ms: int = Field(default=0, ge=0, le=600000)


class MixRequest(BaseModel):
    tracks: list[MixTrack] = Field(min_length=1, max_length=32)
    filename: str = Field(default="mix.wav", min_length=1, max_length=200)
