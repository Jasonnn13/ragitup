import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    qdrant_url: str
    secret_key: str | None = None
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")

    @property
    def database_path(self) -> Path:
        return self.data_dir / "ragitup.db"

    @classmethod
    def from_env(cls) -> "Config":
        hosts = os.environ.get("RAGITUP_ALLOWED_HOSTS") or "localhost,127.0.0.1"
        return cls(
            data_dir=Path(os.environ.get("RAGITUP_DATA_DIR", "data")),
            # Not "localhost": on Windows that name adds a delay to every connection.
            qdrant_url=os.environ.get("RAGITUP_QDRANT_URL", "http://127.0.0.1:6333"),
            # Docker Compose passes an empty string when the variable is not set.
            secret_key=os.environ.get("RAGITUP_SECRET_KEY") or None,
            allowed_hosts=tuple(host.strip() for host in hosts.split(",")),
        )
