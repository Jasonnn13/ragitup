import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    database_url: str
    qdrant_url: str
    files_url: str
    files_password: str
    # Where in the bucket the files are. Tests keep theirs apart.
    files_prefix: str = "documents/"
    secret_key: str | None = None
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    private_sites: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Config":
        hosts = os.environ.get("RAGITUP_ALLOWED_HOSTS") or "localhost,127.0.0.1"
        private_sites = os.environ.get("RAGITUP_PRIVATE_SITES", "").lower()
        return cls(
            data_dir=Path(os.environ.get("RAGITUP_DATA_DIR", "data")),
            # Not "localhost": on Windows that name adds a delay to every connection.
            database_url=os.environ.get(
                "RAGITUP_DATABASE_URL", "postgresql://ragitup:ragitup@127.0.0.1:5432/ragitup"
            ),
            qdrant_url=os.environ.get("RAGITUP_QDRANT_URL", "http://127.0.0.1:6333"),
            files_url=os.environ.get("RAGITUP_FILES_URL", "http://127.0.0.1:8333"),
            files_password=os.environ.get("RAGITUP_FILES_PASSWORD", "ragitup"),
            # Docker Compose passes an empty string when the variable is not set.
            secret_key=os.environ.get("RAGITUP_SECRET_KEY") or None,
            allowed_hosts=tuple(host.strip() for host in hosts.split(",")),
            private_sites=tuple(site.strip() for site in private_sites.split(",") if site.strip()),
        )
