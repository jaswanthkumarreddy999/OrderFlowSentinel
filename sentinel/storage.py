# sentinel/storage.py
# Persistence + audit trail (SQLite — built into Python, zero setup).
#
#   incidents : every failure Sentinel handled — failure, diagnosis, resolution,
#               and any operator decision. Survives restarts; reloaded on boot.
#   audit     : append-only log of every decision and action — who (sentinel /
#               an LLM / the policy engine / an operator), what, when, why.
#               Never cleared by "reset"; reset itself is audited.
#
# In production this would be PostgreSQL (+ an event store); the interface stays
# the same. Database file: data/sentinel.db (override with SENTINEL_DB).

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import List, Optional

DB_PATH = os.environ.get(
    "SENTINEL_DB", str(Path(__file__).resolve().parent.parent / "data" / "sentinel.db"))

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                ts           REAL NOT NULL,
                order_id     TEXT NOT NULL,
                service      TEXT,
                failure_type TEXT,
                record       TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_incidents_order ON incidents(order_id);
            CREATE TABLE IF NOT EXISTS audit (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                ts       REAL NOT NULL,
                actor    TEXT NOT NULL,
                action   TEXT NOT NULL,
                order_id TEXT,
                detail   TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_audit_order ON audit(order_id);
            CREATE TABLE IF NOT EXISTS notifications (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                ts       REAL NOT NULL,
                order_id TEXT,
                audience TEXT NOT NULL,
                kind     TEXT NOT NULL,
                record   TEXT NOT NULL
            );
        """)
    return _conn


def save_incident(record: dict) -> int:
    f = record["failure"]
    with _lock:
        cur = _db().execute(
            "INSERT INTO incidents (ts, order_id, service, failure_type, record) VALUES (?,?,?,?,?)",
            (f.get("detected_at") or time.time(), f["order_id"], f.get("service"),
             f.get("failure_type"), json.dumps(record, default=str)))
        _db().commit()
        return cur.lastrowid


def update_incident(incident_id: int, record: dict):
    with _lock:
        _db().execute("UPDATE incidents SET record=? WHERE id=?",
                      (json.dumps(record, default=str), incident_id))
        _db().commit()


def load_incidents(limit: int = 5000) -> List[dict]:
    """Most recent incidents, oldest first (each with its storage id)."""
    with _lock:
        rows = _db().execute(
            "SELECT id, record FROM (SELECT id, record FROM incidents ORDER BY id DESC LIMIT ?) "
            "ORDER BY id ASC", (limit,)).fetchall()
    out = []
    for rid, rec in rows:
        r = json.loads(rec)
        r["id"] = rid
        out.append(r)
    return out


def clear_incidents():
    with _lock:
        _db().execute("DELETE FROM incidents")
        _db().commit()


def delete_order(order_id: str):
    with _lock:
        _db().execute("DELETE FROM incidents WHERE order_id=?", (order_id,))
        _db().commit()


def save_notification(record: dict) -> int:
    with _lock:
        cur = _db().execute(
            "INSERT INTO notifications (ts, order_id, audience, kind, record) VALUES (?,?,?,?,?)",
            (record["ts"], record.get("order_id"), record["audience"], record["kind"],
             json.dumps(record, default=str)))
        _db().commit()
        return cur.lastrowid


def update_notification(nid: int, record: dict):
    with _lock:
        _db().execute("UPDATE notifications SET record=? WHERE id=?",
                      (json.dumps(record, default=str), nid))
        _db().commit()


def load_notifications(limit: int = 500) -> List[dict]:
    """Most recent notifications, newest first (each with its storage id)."""
    with _lock:
        rows = _db().execute("SELECT id, record FROM notifications ORDER BY id DESC LIMIT ?",
                             (limit,)).fetchall()
    out = []
    for rid, rec in rows:
        r = json.loads(rec)
        r["id"] = rid
        out.append(r)
    return out


def clear_notifications():
    with _lock:
        _db().execute("DELETE FROM notifications")
        _db().commit()


def audit(actor: str, event: str, order_id: Optional[str] = None, **detail):
    """Append one entry to the audit trail (`event` is stored in the `action` column;
    `detail` may contain any keys, including "action")."""
    with _lock:
        _db().execute(
            "INSERT INTO audit (ts, actor, action, order_id, detail) VALUES (?,?,?,?,?)",
            (time.time(), actor, event, order_id, json.dumps(detail, default=str)))
        _db().commit()


def get_audit(limit: int = 200, order_id: Optional[str] = None) -> List[dict]:
    q = "SELECT id, ts, actor, action, order_id, detail FROM audit"
    args: tuple = ()
    if order_id:
        q += " WHERE order_id=?"
        args = (order_id,)
    q += " ORDER BY id DESC LIMIT ?"
    with _lock:
        rows = _db().execute(q, args + (limit,)).fetchall()
    return [{"id": r[0], "ts": r[1], "actor": r[2], "action": r[3], "order_id": r[4],
             "detail": json.loads(r[5] or "{}")} for r in rows]


def stats() -> dict:
    with _lock:
        n_inc = _db().execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        n_aud = _db().execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    return {"db": DB_PATH, "incidents": n_inc, "audit_entries": n_aud}
