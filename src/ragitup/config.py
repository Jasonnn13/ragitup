import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    qdrant_url: str
    secret_key: str | None = None

    @property
    def database_path(self) -> Path:
        return self.data_dir / "ragitup.db"

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            data_dir=Path(os.environ.get("RAGITUP_DATA_DIR", "data")),
            qdrant_url=os.environ.get("RAGITUP_QDRANT_URL", "http://localhost:6333"),
            # Docker Compose passes an empty string when the variable is not set.
            secret_key=os.environ.get("RAGITUP_SECRET_KEY") or None,
        )
