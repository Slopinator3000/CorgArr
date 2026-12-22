"""Process configuration (environment) and runtime settings (database, editable in the UI)."""
import os
import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CORGARR_", env_file=".env", extra="ignore")

    config_dir: Path = Path("/config")
    library_dir: Path = Path("/library")
    static_dir: Path = Path("/app/static")
    secret_key: str = ""
    database_url: str = ""
    scheduler: bool = True

    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.config_dir / 'corgarr.db').as_posix()}"

    def secret(self) -> str:
        if self.secret_key:
            return self.secret_key
        path = self.config_dir / "secret.key"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(secrets.token_hex(32))
        return path.read_text().strip()


env = Env()

# Runtime settings. The first value comes from CORGARR_<KEY> when set, then the database wins.
DEFAULTS: dict[str, str] = {
    "comicvine_api_key": "",
    "metron_username": "",
    "metron_password": "",
    "qbit_url": "",
    "qbit_username": "",
    "qbit_password": "",
    "qbit_category": "corgarr",
    # "remote=>local": how a path reported by qBittorrent maps to a path inside this container.
    "qbit_path_map": "",
    # Suwayomi runs headless inside this container by default.
    "suwayomi_url": "http://127.0.0.1:4567",
    # Which kind of series each Suwayomi source serves: JSON {source id: "comic" | "manga"}.
    # A source that is not listed is offered for both.
    "suwayomi_source_kinds": "{}",
    # FlareSolverr lets Suwayomi reach sources behind Cloudflare's bot check. Run your own
    # FlareSolverr and put its address here; CorgArr pushes these into Suwayomi's own settings.
    "flaresolverr_enabled": "false",
    "flaresolverr_url": "http://flaresolverr:8191",
    "flaresolverr_timeout": "60",
    # Look for new series on the installed sources, for what torrents do not bring.
    "suwayomi_auto_link": "true",
    # Search the indexers for packs when a monitored issue is in no loaded pack.
    "indexer_auto_search": "true",
    "auto_approve": "false",
    # Wait for an admin before a better format replaces files on disk.
    "ask_before_upgrade": "false",
    # Block a download that made no progress for this many minutes. 0: never.
    "stall_minutes": "0",
    "recycle_superseded": "true",
    # Turn CBR, CB7, CBT, RAR, 7z and ZIP files into verified CBZ when they enter the library.
    "convert_to_cbz": "true",
}
SECRET_KEYS = {"comicvine_api_key", "metron_password", "qbit_password"}
MASK = "********"


def get_settings(db) -> dict[str, str]:
    from .models import Setting

    out = {k: os.environ.get(f"CORGARR_{k.upper()}", v) for k, v in DEFAULTS.items()}
    for row in db.query(Setting).all():
        if row.key in out:
            out[row.key] = row.value
    return out


def set_settings(db, values: dict[str, str]) -> None:
    from .models import Setting

    for key, value in values.items():
        if key not in DEFAULTS or (key in SECRET_KEYS and value == MASK):
            continue
        row = db.get(Setting, key)
        if row:
            row.value = str(value)
        else:
            db.add(Setting(key=key, value=str(value)))
    db.commit()


def flag(settings: dict[str, str], key: str) -> bool:
    return settings.get(key, "").lower() in ("1", "true", "yes", "on")
