import os
import sqlite3
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

URL = os.getenv("DATABASE_URL")
LOCAL_PATH = os.getenv("CEDAR_SQLITE", "cedar-portal.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    role TEXT NOT NULL, password TEXT, disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL,
    phase TEXT NOT NULL, due TEXT NOT NULL DEFAULT '', closeout BIGINT NOT NULL,
    created TEXT NOT NULL, construction_authorized TEXT, authorized_by TEXT
);
CREATE TABLE IF NOT EXISTS project_defaults (
    project TEXT PRIMARY KEY REFERENCES projects(id), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_locations (
    project TEXT PRIMARY KEY REFERENCES projects(id), latitude REAL NOT NULL, longitude REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    project TEXT NOT NULL REFERENCES projects(id), uid TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY (project, uid)
);
CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), kind TEXT NOT NULL,
    title TEXT NOT NULL, status TEXT NOT NULL, audience TEXT NOT NULL,
    partner TEXT, author TEXT NOT NULL, parent TEXT, body TEXT NOT NULL,
    payload TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cedar_entries_project ON entries(project, kind, created);
CREATE TABLE IF NOT EXISTS labour_plans (task TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE, plan TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    filename TEXT NOT NULL, mime TEXT NOT NULL, content BYTEA NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    digest TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id),
    expires BIGINT NOT NULL, purpose TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sandbox_backups (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, created TEXT NOT NULL, actor TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sandbox_files (
    backup TEXT REFERENCES sandbox_backups(id) ON DELETE CASCADE, id TEXT, filename TEXT, mime TEXT, content BYTEA,
    PRIMARY KEY(backup,id)
);
CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, hits INTEGER NOT NULL, expires BIGINT NOT NULL);
"""

def connect():
    if URL:
        conn = psycopg.connect(URL, row_factory=dict_row, connect_timeout=5)
        conn.execute("SET search_path TO cedar_portal")
        return conn
    conn = sqlite3.connect(LOCAL_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

class DB:
    def __init__(self, connection):
        self.connection = connection

    def run(self, sql, args=()):
        return self.connection.execute(sql.replace("?", "%s") if URL else sql, args)

    def one(self, sql, args=()):
        row = self.run(sql, args).fetchone()
        return dict(row) if row else None

    def all(self, sql, args=()):
        return [dict(row) for row in self.run(sql, args).fetchall()]

    def lock(self, project):
        if URL:
            self.run("SELECT id FROM projects WHERE id = ? FOR UPDATE", (project,))

@contextmanager
def database(write=False):
    conn = connect()
    try:
        if write and not URL:
            conn.execute("BEGIN IMMEDIATE")
        yield DB(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

def initialize():
    conn = connect()
    try:
        if URL:
            conn.execute("SELECT pg_advisory_xact_lock(8325614)")
            conn.execute("CREATE SCHEMA IF NOT EXISTS cedar_portal")
        for statement in SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.commit()
    finally:
        conn.close()
