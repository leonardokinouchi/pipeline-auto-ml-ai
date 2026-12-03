from dataclasses import dataclass
from pathlib import Path
import os

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    environment: str
    database_path: Path


def settings_for(environment: str, data_dir: Path | None = None) -> Settings:
    if environment not in {"test", "production"}:
        raise ValueError("Ambiente deve ser test ou production")
    root = data_dir if data_dir is not None else Path(os.getenv("CONIC_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
    return Settings(environment, root / environment / "measurements.sqlite3")
