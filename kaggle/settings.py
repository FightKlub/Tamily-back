"""Kaggle names (not secrets) from config/kaggle.yaml. The API token is never here: it comes
from the KAGGLE_API_TOKEN environment variable (a GitHub Actions secret)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tools.validate_config import DEFAULT_CONFIG, load_yaml_text


@dataclass(frozen=True)
class KaggleSettings:
    username: str
    music_kernel: str = "tamily-music"
    weights_kernel: str = "tamily-weights"
    job_dataset: str = "tamily-job"
    machine_shape: str = "NvidiaTeslaT4"
    timeout_min: int = 30
    poll_s: int = 30


def load_settings(config_dir: Path = DEFAULT_CONFIG) -> KaggleSettings:
    data = load_yaml_text((config_dir / "kaggle.yaml").read_text(encoding="utf-8")) or {}
    if not data.get("username"):
        raise ValueError("config/kaggle.yaml: username is empty (your Kaggle username)")
    return KaggleSettings(**data)
