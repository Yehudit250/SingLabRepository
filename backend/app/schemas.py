from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MIN_PASSWORD = 8


class Credentials(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)

    @field_validator("username")
    @classmethod
    def tidy_name(cls, value: str) -> str:
        return " ".join(value.split())


class NewAccount(Credentials):
    @field_validator("username")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not 2 <= len(value) <= 40 or not value.isprintable():
            raise ValueError("invalid name")
        return value

    @field_validator("password")
    @classmethod
    def valid_password(cls, value: str) -> str:
        if len(value) < MIN_PASSWORD:
            raise ValueError("password too short")
        return value


class SessionOut(BaseModel):
    username: str | None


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
    status: str
    created_at: str
    updated_at: str
    expires_at: str | None = None
    cover_url: str | None = None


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
    data_url: str
    meta: dict | None = None


class JobOut(BaseModel):
    id: str
    project_id: str
    kind: str
    status: str
    progress: float
    message: str | None = None
    error: str | None = None
    result: dict | None = None
    compute_seconds: float | None = None
    created_at: str
    updated_at: str


Role = Literal["lead", "harmony", "choir", "accompaniment"]


class TrackOut(BaseModel):
    id: str
    name: str
    role: Role
    volume: float
    pan: float
    muted: bool
    tune: bool
    guest: bool


class TrackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: Role = "lead"
    name: str = Field(default="", max_length=60)


class TrackUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=60)
    role: Role | None = None
    volume: float | None = Field(default=None, ge=0, le=2)
    pan: float | None = Field(default=None, ge=-1, le=1)
    muted: bool | None = None
    tune: bool | None = None


class ProjectDetail(ProjectOut):
    assets: list[AssetOut]
    tracks: list[TrackOut]
    analysis: dict | None = None
    settings: dict
    latest_job: JobOut | None = None


SongRange = tuple[Annotated[float, Field(ge=0, le=3600)], Annotated[float, Field(ge=0, le=3600)]]


class ProcessSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tune_strength: float = Field(default=0.7, ge=0, le=1)
    tune_speed: float = Field(default=0.5, ge=0, le=1)
    timing_strength: float = Field(default=0.6, ge=0, le=1)
    noise_reduction: float = Field(default=0.7, ge=0, le=1)
    harmony_voices: int = Field(default=1, ge=0, le=2)
    harmony_volume: float = Field(default=0.45, ge=0, le=1)
    harmony_ranges: list[SongRange] = Field(default=[], max_length=60)
    vocal_db: float = Field(default=1.0, ge=-12, le=12)
    backing_volume: float = Field(default=1.0, ge=0, le=1.5)
    reverb: float = Field(default=0.3, ge=0, le=1)
    fill_sections: Literal["all", "chorus", "off"] = "all"
    fill_overrides: list[tuple[Annotated[float, Field(ge=0, le=3600)], Annotated[float, Field(ge=-1, le=3600)]]] = \
        Field(default=[], max_length=120)
    choir_voices: int = Field(default=0, ge=0, le=8)
    choir_volume: float = Field(default=0.5, ge=0, le=1)
    choir_ranges: list[SongRange] = Field(default=[], max_length=60)
    compressor: float = Field(default=0.5, ge=0, le=1)
    warmth: float = Field(default=0.3, ge=0, le=1)
    eq_low: float = Field(default=0.0, ge=-6, le=6)
    eq_mid: float = Field(default=1.5, ge=-6, le=6)
    eq_high: float = Field(default=1.5, ge=-6, le=6)
    reverb_type: Literal["room", "plate", "hall"] = "plate"
    delay: float = Field(default=0.0, ge=0, le=1)
    delay_time: Literal["slap", "1/8", "1/8.", "1/4"] = "1/8"


class SectionIn(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    kind: Literal["intro", "verse", "chorus", "bridge", "instrumental", "outro"]
    group: str | None = Field(default=None, max_length=4)


class ArrangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[SectionIn] = Field(min_length=1, max_length=120)
    order: list[int] = Field(min_length=1, max_length=300)
