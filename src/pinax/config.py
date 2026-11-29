from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import yaml
from dotenv import load_dotenv
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# Local development keeps the real key outside the repo. The repo's own .env wins.
for _env_file in (REPO_ROOT / ".env", REPO_ROOT.parent / ".env"):
    try:
        if _env_file.exists():
            load_dotenv(_env_file, override=False)
    except OSError:
        pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PINAX_", env_file=None, extra="ignore", case_sensitive=False
    )

    openrouter_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENROUTER_API_KEY", "openrouter_apikey"),
    )
    keenable_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("KEENABLE_API_KEY", "keenable_apikey"),
    )
    model: str = "openai/gpt-4o-mini"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    data_dir: Path = REPO_ROOT / "data"
    seed_path: Path = REPO_ROOT / "seed" / "library.json"
    sources_path: Path = REPO_ROOT / "sources.yaml"
    templates_dir: Path = REPO_ROOT / "templates"
    static_dir: Path = REPO_ROOT / "static"

    max_cost_per_run_usd: float = 0.25
    max_cost_per_day_usd: float = 1.00
    max_items_per_run: int = 3
    poll_interval_seconds: int = 900
    demo_poll_interval_seconds: int = 60
    request_timeout_seconds: float = 60.0
    max_tool_repeats: int = 4
    reader_max_chars: int = 24_000
    max_output_tokens: int = 2_000

    @property
    def db_path(self) -> Path:
        return self.data_dir / "pinax.sqlite"

    @property
    def library_dir(self) -> Path:
        return self.data_dir / "library"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "quarantine"

    @property
    def trash_dir(self) -> Path:
        return self.data_dir / "trash"

    @property
    def briefs_dir(self) -> Path:
        return self.data_dir / "briefs"

    @property
    def inbox_dir(self) -> Path:
        return self.data_dir / "inbox"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def kill_file(self) -> Path:
        return self.data_dir / "KILL"

    @property
    def checkpoints_path(self) -> Path:
        return self.data_dir / "checkpoints.sqlite"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.library_dir,
            self.quarantine_dir,
            self.trash_dir,
            self.briefs_dir,
            self.inbox_dir,
            self.runs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def openrouter_key(self) -> str:
        if not self.openrouter_api_key:
            raise RuntimeError(
                "OPENROUTER_API_KEY is missing. Copy .env.example to .env and add one key."
            )
        return self.openrouter_api_key.get_secret_value()

    def keenable_key(self) -> str | None:
        return self.keenable_api_key.get_secret_value() if self.keenable_api_key else None


class ArxivSource(BaseModel):
    categories: list[str] = Field(default_factory=lambda: ["cs.AI"])
    max_results: int = 20
    revision_batch: int = 20


class RssSource(BaseModel):
    name: str
    url: str


class KeenableSource(BaseModel):
    enabled: bool = False
    topics: list[str] = Field(default_factory=list)
    max_results: int = 5


class InboxSource(BaseModel):
    dir: str = "inbox"
    patterns: list[str] = Field(
        default_factory=lambda: ["*.html", "*.htm", "*.md", "*.txt", "*.json"]
    )


class Sources(BaseModel):
    model_config = ConfigDict(extra="ignore")

    arxiv: ArxivSource = Field(default_factory=ArxivSource)
    rss: list[RssSource] = Field(default_factory=list)
    keenable: KeenableSource = Field(default_factory=KeenableSource)
    inbox: InboxSource = Field(default_factory=InboxSource)

    def allowed_domains(self) -> set[str]:
        domains = {"arxiv.org", "export.arxiv.org", "api.keenable.ai", "openrouter.ai"}
        for feed in self.rss:
            host = urlparse(feed.url).hostname
            if host:
                domains.add(host.lower())
        return domains


def load_sources(path: Path) -> Sources:
    if not path.exists():
        return Sources()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Sources.model_validate(data)
