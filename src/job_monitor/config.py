"""Loads the settings from the YAML file and the secrets from the environment."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, field_validator


class ConfigError(Exception):
    """The operator must correct the configuration."""


class Source(BaseModel):
    """One URL to monitor."""

    model_config = ConfigDict(extra="forbid")

    name: str
    url: HttpUrl


class Config(BaseModel):
    """The content of `config.yaml`. Relative paths start at the folder of that file."""

    model_config = ConfigDict(extra="forbid")

    sources: list[Source] = Field(min_length=1)
    cv_path: Path = Path("cv.md")
    store_path: Path = Path("data/postings.parquet")
    title_include: list[str] = []
    title_exclude: list[str] = []
    min_score: int = Field(default=70, ge=0, le=100)
    max_matches: int = Field(default=10, ge=1)
    max_scored_per_run: int = Field(default=50, ge=1)
    model: str = "claude-opus-5-6"

    @field_validator("sources")
    @classmethod
    def names_are_unique(cls, sources: list[Source]) -> list[Source]:
        names = [source.name for source in sources]
        if len(set(names)) != len(names):
            raise ValueError("each source name must be unique")
        return sources

    def wants_title(self, title: str) -> bool:
        """Apply the title filters."""
        is_excluded = any(_contains_words(title, words) for words in self.title_exclude)
        is_included = any(_contains_words(title, words) for words in self.title_include)
        return not is_excluded and (is_included or not self.title_include)


@dataclass(frozen=True, repr=False)
class Secrets:
    """The delivery secrets. The Anthropic SDK reads its own key from the environment.

    The class has no generated `repr`, so a traceback or a log line cannot show a value."""

    gmail_address: str
    gmail_app_password: str
    telegram_bot_token: str
    telegram_chat_id: str


def _contains_words(title: str, words: str) -> bool:
    """Compare full words, so "intern" does not find "International". Ignore the case."""
    return bool(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", title, re.IGNORECASE))


def load_config(path: Path) -> Config:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        config = Config.model_validate(raw)
    except FileNotFoundError:
        raise ConfigError(f"{path} does not exist. Copy config.example.yaml to {path}.") from None
    except (yaml.YAMLError, ValidationError) as error:
        raise ConfigError(f"{path} is not valid: {error}") from error
    folder = path.resolve().parent
    config.cv_path = folder / config.cv_path
    config.store_path = folder / config.store_path
    return config


def load_cv(path: Path) -> str:
    if not path.exists():
        raise ConfigError(f"{path} does not exist. Copy cv.example.md to {path}.")
    cv = path.read_text(encoding="utf-8").strip()
    if not cv:
        raise ConfigError(f"{path} is empty.")
    return cv


def load_secrets() -> Secrets:
    names = [field.upper() for field in Secrets.__dataclass_fields__]
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        raise ConfigError(f"These environment variables are not set: {', '.join(missing)}")
    return Secrets(**{name.lower(): os.environ[name] for name in names})
