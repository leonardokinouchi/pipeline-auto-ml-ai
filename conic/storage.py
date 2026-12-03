import math
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

from conic.config import Settings


@dataclass(frozen=True)
class Measurement:
    device_id: str
    location_id: str
    collected_at: datetime
    sequence: int
    temperature_c: float
    pressure_hpa: float
    source: str
    event_label: int | None = None

    def validate(self) -> None:
        if not self.device_id.strip() or not self.location_id.strip():
            raise ValueError("Dispositivo e ambiente físico são obrigatórios")
        if self.collected_at.tzinfo is None or self.collected_at.utcoffset() is None:
            raise ValueError("Horário da coleta deve incluir fuso horário")
        if not isinstance(self.sequence, int) or isinstance(self.sequence, bool) or self.sequence < 0:
            raise ValueError("Sequência deve ser um inteiro não negativo")
        if self.source not in {"mock", "sensor"}:
            raise ValueError("Origem deve ser mock ou sensor")
        if not math.isfinite(self.temperature_c) or not math.isfinite(self.pressure_hpa):
            raise ValueError("Medições devem ser finitas")
        if self.pressure_hpa <= 0:
            raise ValueError("Pressão deve ser positiva")
        if self.event_label is not None and (type(self.event_label) is not int or self.event_label not in (0, 1)):
            raise ValueError("Rótulo deve ser 0, 1 ou desconhecido")


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings

    @contextmanager
    def connection(self):
        self.settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.settings.database_path, timeout=30)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('environment', ?)", (self.settings.environment,))
            self._check_environment(db)
            db.execute("""CREATE TABLE IF NOT EXISTS measurements (
                id INTEGER PRIMARY KEY,
                device_id TEXT NOT NULL,
                location_id TEXT NOT NULL,
                collected_at TEXT NOT NULL,
                received_at TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK(sequence >= 0),
                temperature_c REAL NOT NULL,
                pressure_hpa REAL NOT NULL CHECK(pressure_hpa > 0),
                source TEXT NOT NULL CHECK(source IN ('mock', 'sensor')),
                UNIQUE(device_id, collected_at, sequence)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_location_time ON measurements(location_id, collected_at)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(measurements)")}
            if "event_label" not in columns:
                db.execute("ALTER TABLE measurements ADD COLUMN event_label INTEGER CHECK(event_label IN (0, 1))")
            db.execute("""CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY, location_id TEXT NOT NULL, created_at TEXT NOT NULL,
                report_json TEXT NOT NULL, artifact_path TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0
            )""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active ON experiments(location_id) WHERE active=1")
            db.execute("""CREATE TABLE IF NOT EXISTS predictions (
                measurement_id INTEGER NOT NULL REFERENCES measurements(id),
                experiment_id TEXT NOT NULL REFERENCES experiments(id),
                score REAL NOT NULL, threshold REAL NOT NULL, is_anomaly INTEGER NOT NULL,
                created_at TEXT NOT NULL, PRIMARY KEY(measurement_id, experiment_id)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS service_status (
                name TEXT PRIMARY KEY, updated_at TEXT NOT NULL, details_json TEXT NOT NULL
            )""")
            if self.settings.environment == "production":
                db.execute("""CREATE TRIGGER IF NOT EXISTS reject_mock_insert
                    BEFORE INSERT ON measurements WHEN NEW.source = 'mock'
                    BEGIN SELECT RAISE(ABORT, 'Mock proibido em production'); END""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS reject_mock_update
                    BEFORE UPDATE ON measurements WHEN NEW.source = 'mock'
                    BEGIN SELECT RAISE(ABORT, 'Mock proibido em production'); END""")

    def _check_environment(self, db) -> None:
        row = db.execute("SELECT value FROM metadata WHERE key = 'environment'").fetchone()
        if row != (self.settings.environment,):
            raise ValueError("O banco pertence a outro ambiente de execução")

    def insert_many(self, measurements) -> int:
        rows = []
        for item in measurements:
            item.validate()
            if self.settings.environment == "production" and item.source == "mock":
                raise ValueError("Dados mock não podem ser gravados em produção")
            rows.append((item.device_id, item.location_id,
                         item.collected_at.astimezone(timezone.utc).isoformat(),
                         datetime.now(timezone.utc).isoformat(), item.sequence,
                         item.temperature_c, item.pressure_hpa, item.source, item.event_label))
        with self.connection() as db:
            self._check_environment(db)
            before = db.total_changes
            db.executemany("""INSERT INTO measurements
                (device_id, location_id, collected_at, received_at, sequence,
                 temperature_c, pressure_hpa, source, event_label) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, collected_at, sequence) DO NOTHING""", rows)
            return db.total_changes - before

    def summary(self) -> dict:
        with self.connection() as db:
            self._check_environment(db)
            count, start, end = db.execute("SELECT COUNT(*), MIN(collected_at), MAX(collected_at) FROM measurements").fetchone()
            origins = dict(db.execute("SELECT source, COUNT(*) FROM measurements GROUP BY source"))
        return {"environment": self.settings.environment, "database": str(self.settings.database_path),
                "measurements": count, "first_collection": start, "last_collection": end, "sources": origins}

    def measurements(self, location_id: str | None = None, limit: int | None = None, since=None):
        import pandas as pd
        clauses, params = [], []
        if location_id:
            clauses.append("location_id=?")
            params.append(location_id)
        if since is not None:
            clauses.append("collected_at>=?")
            params.append(since.astimezone(timezone.utc).isoformat())
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        query = "SELECT * FROM measurements" + where + " ORDER BY collected_at DESC, id DESC"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        with self.connection() as db:
            self._check_environment(db)
            frame = pd.read_sql_query(query, db, params=params)
        if not frame.empty:
            frame["collected_at"] = pd.to_datetime(frame["collected_at"], utc=True, format="mixed")
            frame = frame.sort_values(["collected_at", "id"]).reset_index(drop=True)
        return frame

    def locations(self):
        with self.connection() as db:
            return [r[0] for r in db.execute("SELECT DISTINCT location_id FROM measurements ORDER BY location_id")]

    def experiments(self, location_id=None):
        import json
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            query = "SELECT * FROM experiments"
            rows = db.execute(query + (" WHERE location_id=?" if location_id else "") + " ORDER BY created_at DESC",
                              (location_id,) if location_id else ()).fetchall()
        return [dict(r) | {"report": json.loads(r["report_json"])} for r in rows]

    def predictions(self, location_id):
        import pandas as pd
        from conic.pipeline import active_experiment
        active = active_experiment(self, location_id)
        experiment_id = active["id"] if active else ""
        with self.connection() as db:
            return pd.read_sql_query("""SELECT m.collected_at, m.device_id, p.* FROM predictions p
                JOIN measurements m ON m.id=p.measurement_id JOIN experiments e ON e.id=p.experiment_id
                WHERE m.location_id=? AND e.id=? ORDER BY m.collected_at DESC LIMIT 1000""", db, params=[location_id, experiment_id])

    def heartbeat(self, name, details):
        import json
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO service_status VALUES (?, ?, ?)",
                       (name, datetime.now(timezone.utc).isoformat(), json.dumps(details)))

    def services(self):
        import json
        with self.connection() as db:
            return [{"name": r[0], "updated_at": r[1], **json.loads(r[2])}
                    for r in db.execute("SELECT * FROM service_status")]

    def label_period(self, location_id, start, end, label):
        if label not in (0, 1, None):
            raise ValueError("Rótulo inválido")
        start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        if start > end:
            raise ValueError("Início deve anteceder fim")
        with self.connection() as db:
            cursor = db.execute("UPDATE measurements SET event_label=? WHERE location_id=? AND collected_at BETWEEN ? AND ?",
                                (label, location_id, start.isoformat(), end.isoformat()))
            return cursor.rowcount
