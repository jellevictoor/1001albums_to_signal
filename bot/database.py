"""The bot's persistent memory: tracked albums, runs, HTTP exchanges and vote observations."""
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS albums (
    uuid TEXT PRIMARY KEY,
    artist TEXT NOT NULL,
    name TEXT NOT NULL,
    release_date TEXT,
    generated_at TEXT,
    global_rating REAL,
    data TEXT,
    tracked_at TEXT,
    last_checked_at TEXT,
    ratings_posted_at TEXT,
    post_timestamp INTEGER,
    post_message TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    job TEXT NOT NULL,
    args TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT,
    log TEXT
);

CREATE TABLE IF NOT EXISTS http_exchanges (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs (id),
    at TEXT NOT NULL,
    method TEXT NOT NULL,
    url TEXT NOT NULL,
    request_body TEXT,
    status_code INTEGER,
    response_body TEXT,
    error TEXT,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS http_exchanges_by_url ON http_exchanges (url, at);

CREATE TABLE IF NOT EXISTS vote_observations (
    id INTEGER PRIMARY KEY,
    album_uuid TEXT NOT NULL,
    member TEXT NOT NULL,
    rating INTEGER,
    did_not_listen INTEGER NOT NULL,
    review TEXT,
    observed_at TEXT NOT NULL,
    source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS vote_observations_by_album ON vote_observations (album_uuid, member, observed_at);
"""


# Columns added after the first release; CREATE TABLE IF NOT EXISTS does not add them to existing tables
ADDED_COLUMNS = [
    ("albums", "post_timestamp", "INTEGER"),
    ("albums", "post_message", "TEXT"),
]


def now():
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class Vote:
    """One member's standing on an album at the moment it was observed."""

    member: str
    rating: int | None
    did_not_listen: bool
    review: str | None

    @classmethod
    def from_api(cls, member, rating, review):
        """The API gives a number, "did-not-listen", or nothing yet."""
        return cls(
            member=member,
            rating=rating if isinstance(rating, int) else None,
            did_not_listen=rating == "did-not-listen",
            review=review or None,
        )


@dataclass(frozen=True)
class AlbumPost:
    """The album-of-the-day message as sent, so a ratings summary can reply to it."""

    timestamp: int
    message: str


@dataclass(frozen=True)
class AlbumFacts:
    data: dict  # the album as the 1001albums API describes it
    platform_rating: float | None  # the 1001albums "Rating" across all users


@dataclass(frozen=True)
class OpenVotes:
    """How many still-open albums a member has not rated yet."""

    member: str
    count: int


@dataclass(frozen=True)
class TrackedAlbum:
    uuid: str
    artist: str
    name: str
    since: str  # when the album was generated, or else when the bot started tracking it


class Database:
    def __init__(self, path):
        self.connection = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(SCHEMA)
        self._add_missing_columns()

    def _add_missing_columns(self):
        for table, column, sql_type in ADDED_COLUMNS:
            existing = {row[1] for row in self.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                self.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")

    def execute(self, sql, params=()):
        return self.connection.execute(sql, params)

    def catalogue_album(self, album, generated_at=None, global_rating=None):
        """Record an album's facts without tracking its ratings."""
        self.execute(
            "INSERT INTO albums (uuid, artist, name, release_date, generated_at, global_rating, data)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (uuid) DO UPDATE SET"
            "  release_date = coalesce(excluded.release_date, release_date),"
            "  generated_at = coalesce(excluded.generated_at, generated_at),"
            "  global_rating = coalesce(excluded.global_rating, global_rating),"
            "  data = excluded.data",
            (album["uuid"], album.get("artist", "Unknown"), album.get("name", "Unknown"),
             album.get("releaseDate"), generated_at, global_rating, json.dumps(album)),
        )

    def track_album(self, album, tracked_at=None):
        """Start watching an album's ratings until its summary is posted."""
        self.catalogue_album(album)
        self.execute(
            "UPDATE albums SET tracked_at = coalesce(tracked_at, ?) WHERE uuid = ?",
            (tracked_at or now(), album["uuid"]),
        )

    def pending_albums(self):
        rows = self.execute(
            "SELECT uuid, artist, name, coalesce(generated_at, tracked_at) FROM albums"
            " WHERE tracked_at IS NOT NULL AND ratings_posted_at IS NULL"
            " ORDER BY coalesce(last_checked_at, ''), tracked_at, rowid"
        )
        return [TrackedAlbum(*row) for row in rows]

    def mark_checked(self, uuid, at=None):
        self.execute("UPDATE albums SET last_checked_at = ? WHERE uuid = ?", (at or now(), uuid))

    def mark_posted(self, uuid, at=None):
        self.execute("UPDATE albums SET ratings_posted_at = ? WHERE uuid = ?", (at or now(), uuid))

    def album_facts(self, uuid):
        data, platform_rating = self.execute(
            "SELECT data, global_rating FROM albums WHERE uuid = ?", (uuid,)
        ).fetchone()
        return AlbumFacts(json.loads(data) if data else {}, platform_rating)

    def record_album_post(self, uuid, timestamp, message):
        self.execute(
            "UPDATE albums SET post_timestamp = ?, post_message = ? WHERE uuid = ?", (timestamp, message, uuid)
        )

    def album_post(self, uuid):
        row = self.execute(
            "SELECT post_timestamp, post_message FROM albums WHERE uuid = ? AND post_timestamp IS NOT NULL", (uuid,)
        ).fetchone()
        return AlbumPost(*row) if row else None

    def open_votes(self, members):
        """Per member, the pending albums whose latest observation shows no rating from them."""
        placeholders = ", ".join("?" for _ in members)
        rows = self.execute(
            "WITH latest AS ("
            "  SELECT album_uuid, member, rating,"
            "   row_number() OVER (PARTITION BY album_uuid, member ORDER BY observed_at DESC, id DESC) AS recency"
            "  FROM vote_observations)"
            " SELECT latest.member, count(*) FROM latest"
            " JOIN albums ON albums.uuid = latest.album_uuid"
            " WHERE latest.recency = 1 AND latest.rating IS NULL"
            "  AND albums.tracked_at IS NOT NULL AND albums.ratings_posted_at IS NULL"
            f"  AND latest.member IN ({placeholders})"
            " GROUP BY latest.member ORDER BY latest.member",
            list(members),
        )
        return [OpenVotes(*row) for row in rows]

    def record_votes(self, album_uuid, votes, source, observed_at=None):
        observed_at = observed_at or now()
        self.connection.executemany(
            "INSERT INTO vote_observations"
            " (album_uuid, member, rating, did_not_listen, review, observed_at, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(album_uuid, v.member, v.rating, int(v.did_not_listen), v.review, observed_at, source) for v in votes],
        )

    def start_run(self, job, args):
        return self.execute(
            "INSERT INTO runs (job, args, started_at) VALUES (?, ?, ?)", (job, json.dumps(args), now())
        ).lastrowid

    def end_run(self, run_id, status, log):
        self.execute(
            "UPDATE runs SET ended_at = ?, status = ?, log = ? WHERE id = ?", (now(), status, log, run_id)
        )

    def record_http_exchange(self, run_id, method, url, request_body, status_code, response_body, error, duration_ms):
        self.execute(
            "INSERT INTO http_exchanges"
            " (run_id, at, method, url, request_body, status_code, response_body, error, duration_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, now(), method, url, request_body, status_code, response_body, error, duration_ms),
        )

    def import_legacy_state(self, path):
        """One-off migration from album_state.json; the file is renamed so it is never imported twice."""
        path = Path(path)
        if not path.exists():
            return
        imported_at = now()
        for entry in json.loads(path.read_text())["tracked_albums"]:
            self.track_album(entry, tracked_at=imported_at)
            if entry.get("last_checked"):
                self.mark_checked(entry["uuid"], at=entry["last_checked"])
            if entry.get("ratings_posted"):
                self.mark_posted(entry["uuid"], at=imported_at)
        path.rename(path.with_name(path.name + ".imported"))
