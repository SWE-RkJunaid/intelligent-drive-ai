"""Layered configuration: default.yaml, then the profile, then environment variables."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

REPO_ROOT = Path(__file__).resolve().parents[3]
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
MIN_TOKEN_LENGTH = 16

ENV_OVERRIDES = {
    "IDAI_HOST": ("server", "host"),
    "IDAI_PORT": ("server", "port"),
    "IDAI_API_TOKEN": ("server", "api_token"),
    "IDAI_DATA_DIR": ("storage", "data_dir"),
    "IDAI_LOG_LEVEL": ("logging", "level"),
    "IDAI_VISION_BACKEND": ("vision", "backend"),
    "IDAI_VISION_PROVIDER": ("vision", "provider"),
    "IDAI_SERVICES": ("services", "provider"),
}


class _Section(BaseModel):
    # A misspelt key must fail loudly rather than be ignored.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class VehicleSettings(_Section):
    id: str = Field(min_length=1)


class ServerSettings(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8010, ge=1, le=65535)
    api_token: SecretStr | None = None
    dashboard_dir: Path = Path("dashboard/dist")  # the built web dashboard

    @model_validator(mode="after")
    def _check_exposure(self) -> "ServerSettings":
        token = self.api_token.get_secret_value() if self.api_token else ""
        if token and len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"api_token must be at least {MIN_TOKEN_LENGTH} characters")
        if self.host not in LOOPBACK_HOSTS and not token:
            raise ValueError("api_token is required when the server is not bound to loopback")
        return self


class StorageSettings(_Section):
    data_dir: Path
    database: str = "idai.db"


class LoggingSettings(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class VisionSettings(_Section):
    backend: Literal["onnx", "pt", "tensorrt"] = "onnx"
    onnx: Path
    pt: Path
    engine: Path  # TensorRT, built on the Jetson itself
    data: Path
    resize: Literal["stretch", "letterbox"] = "stretch"
    provider: Literal["cpu", "cuda"] = "cpu"
    threads: int = Field(default=4, ge=0, le=64)  # 0 lets ONNX Runtime decide
    imgsz: int = Field(default=512, gt=0)
    conf: float = Field(default=0.314, gt=0, lt=1)


SensorName = Literal["road_camera", "driver_camera", "radar", "gps", "imu", "obd", "microphone"]
OutputName = Literal["buzzer", "display", "haptic"]


class SensorSettings(_Section):
    driver: str
    rate_hz: float = Field(gt=0, le=200)
    options: dict[str, Any] = Field(default_factory=dict)


class OutputSettings(_Section):
    driver: str
    options: dict[str, Any] = Field(default_factory=dict)


class CameraSettings(_Section):
    """The road camera. Until calibrated, distances are rough estimates."""

    horizontal_fov_deg: float = Field(default=70.0, gt=20, lt=170)
    calibrated: bool = False
    height_m: float = Field(default=1.3, gt=0.3, lt=4)
    horizon_ratio: float = Field(default=0.45, gt=0, lt=1)  # from the top of the frame
    # The part searched for vehicles: left, top, right, bottom as fractions of the frame.
    # Distances are still measured against the whole frame.
    roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)

    # Boxes wider than this share of the searched area are ignored; 1.0 keeps all.
    # Lowering it also hides a real vehicle that is close enough to fill the view.
    max_box_width: float = Field(default=1.0, ge=0.5, le=1.0)

    @model_validator(mode="after")
    def _roi_inside_frame(self) -> "CameraSettings":
        left, top, right, bottom = self.roi
        if not (0 <= left <= right - 0.1 and right <= 1 and 0 <= top <= bottom - 0.1 <= 0.9):
            raise ValueError("roi must be left, top, right, bottom within 0..1, 0.1 or more apart")
        return self


class CollisionSettings(_Section):
    corridor_half_width_m: float = Field(default=1.8, gt=0)
    ttc_caution_s: float = Field(default=4.0, gt=0)
    ttc_warning_s: float = Field(default=2.5, gt=0)
    ttc_critical_s: float = Field(default=1.5, gt=0)
    object_heights_m: dict[str, float] = Field(
        default_factory=lambda: {"BIKE": 1.5, "BUS": 3.0, "CAR": 1.5, "MAN": 1.7, "TRUCK": 3.0}
    )

    @model_validator(mode="after")
    def _ordered(self) -> "CollisionSettings":
        if not self.ttc_critical_s < self.ttc_warning_s < self.ttc_caution_s:
            raise ValueError("TTC limits must satisfy critical < warning < caution")
        return self


class DmsSettings(_Section):
    model: Path = Path("models/driver_monitoring/face_landmarker.task")


class HazardSettings(_Section):
    impact_g: float = Field(default=0.8, gt=0.2, lt=4)
    merge_radius_m: float = Field(default=15.0, gt=0)


class CrashSettings(_Section):
    """Starting values. They have not been checked against real crash data."""

    impact_g: float = Field(default=4.0, gt=2, lt=16)
    severe_g: float = Field(default=8.0, gt=2, lt=32)  # enough on its own
    speed_drop_kmh: float = Field(default=20.0, gt=0)
    audio_peak: float = Field(default=0.9, gt=0, le=1)
    window_s: float = Field(default=2.0, gt=0, le=10)
    countdown_s: float = Field(default=15.0, gt=0, le=120)

    @model_validator(mode="after")
    def _ordered(self) -> "CrashSettings":
        if self.severe_g <= self.impact_g:
            raise ValueError("severe_g must be larger than impact_g")
        return self


class ServicesSettings(_Section):
    provider: Literal["overpass", "off"] = "overpass"
    url: str = Field(default="https://overpass-api.de/api/interpreter", pattern="^https://")
    radius_m: tuple[int, ...] = (5_000, 20_000)
    timeout_s: float = Field(default=8.0, gt=0, le=60)
    per_kind: int = Field(default=3, ge=1, le=10)
    fallback_file: Path = Path("config/emergency_services.yaml")


class BlackboxSettings(_Section):
    fps: float = Field(default=10.0, gt=0, le=30)
    pre_s: float = Field(default=30.0, ge=0, le=120)
    post_s: float = Field(default=15.0, ge=0, le=120)
    max_gb: float = Field(default=2.0, gt=0)
    cooldown_s: float = Field(default=60.0, ge=0)  # between clips of the same warning
    telemetry_days: float = Field(default=7.0, gt=0)


class Settings(_Section):
    profile: str
    simulation: bool
    vehicle: VehicleSettings
    server: ServerSettings
    storage: StorageSettings
    logging: LoggingSettings
    vision: VisionSettings
    camera: CameraSettings = Field(default_factory=CameraSettings)
    collision: CollisionSettings = Field(default_factory=CollisionSettings)
    dms: DmsSettings = Field(default_factory=DmsSettings)
    hazards: HazardSettings = Field(default_factory=HazardSettings)
    crash: CrashSettings = Field(default_factory=CrashSettings)
    services: ServicesSettings = Field(default_factory=ServicesSettings)
    blackbox: BlackboxSettings = Field(default_factory=BlackboxSettings)
    sensors: dict[SensorName, SensorSettings] = Field(default_factory=dict)
    outputs: dict[OutputName, OutputSettings] = Field(default_factory=dict)

    @property
    def database_path(self) -> Path:
        return self.storage.data_dir / self.storage.database


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        content = yaml.safe_load(handle) or {}
    if not isinstance(content, dict):
        raise ValueError(f"{path} must contain a mapping")
    return content


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_settings(env: Mapping[str, str] | None = None, config_dir: Path | None = None) -> Settings:
    env = os.environ if env is None else env
    config_dir = config_dir or REPO_ROOT / "config"
    profile = env.get("IDAI_PROFILE") or "mac-sim"
    profiles = {path.stem: path for path in (config_dir / "profiles").glob("*.yaml")}
    if profile not in profiles:
        raise ValueError(f"Unknown profile '{profile}'. Available: {sorted(profiles)}")

    data = _merge(_read_yaml(config_dir / "default.yaml"), _read_yaml(profiles[profile]))
    for variable, (section, key) in ENV_OVERRIDES.items():
        if env.get(variable):
            data = _merge(data, {section: {key: env[variable]}})
    data["profile"] = profile
    if env.get("IDAI_ROAD_ROI"):
        data = _merge(data, {"camera": {"roi": env["IDAI_ROAD_ROI"].split(",")}})
    if env.get("IDAI_ROAD_MAX_BOX_WIDTH"):
        data = _merge(data, {"camera": {"max_box_width": env["IDAI_ROAD_MAX_BOX_WIDTH"]}})
    if env.get("IDAI_ROAD_VIDEO"):
        # A recording replaces the road camera; it is reported as "replay".
        rate = data.get("sensors", {}).get("road_camera", {}).get("rate_hz", 15)
        data.setdefault("sensors", {})["road_camera"] = {
            "driver": "opencv.video_file",
            "rate_hz": rate,
            "options": {"path": env["IDAI_ROAD_VIDEO"]},
        }

    # Relative paths are resolved against the repository root, not the working directory.
    for section, key in (
        ("storage", "data_dir"),
        *(("vision", key) for key in ("onnx", "pt", "engine", "data")),
    ):
        data[section][key] = REPO_ROOT / data[section][key]

    server = data.setdefault("server", {})
    server["dashboard_dir"] = REPO_ROOT / server.get(
        "dashboard_dir", ServerSettings().dashboard_dir
    )

    dms = data.setdefault("dms", {})
    dms["model"] = REPO_ROOT / dms.get("model", DmsSettings().model)

    services = data.setdefault("services", {})
    services["fallback_file"] = REPO_ROOT / services.get(
        "fallback_file", ServicesSettings().fallback_file
    )

    return Settings.model_validate(data)
