import json
import sqlite3

import pytest

from database import AlbumPost, Database, OpenVotes, Vote


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "bot.db")


def album(uuid):
    return {"uuid": uuid, "name": f"Album {uuid}", "artist": "Artist", "releaseDate": "1992"}


def pending_uuids(db):
    return [a.uuid for a in db.pending_albums()]


def test_tracking_an_album_twice_keeps_one(db):
    db.track_album(album("a"))
    db.track_album(album("a"))

    assert pending_uuids(db) == ["a"]


def test_pending_albums_come_least_recently_checked_first(db):
    for uuid in ("a", "b", "c"):
        db.track_album(album(uuid))
    db.mark_checked("a")
    db.mark_checked("c")

    assert pending_uuids(db) == ["b", "a", "c"]


def test_posted_albums_are_no_longer_pending(db):
    db.track_album(album("a"))
    db.mark_posted("a")

    assert pending_uuids(db) == []


def test_catalogued_albums_are_not_pending(db):
    db.catalogue_album(album("old"), generated_at="2026-02-02T04:17:06Z", global_rating=3.5)

    assert pending_uuids(db) == []


def test_legacy_json_state_is_imported_once(db, tmp_path):
    legacy = tmp_path / "album_state.json"
    legacy.write_text(json.dumps({"tracked_albums": [
        {"uuid": "posted", "name": "P", "artist": "A", "ratings_posted": True},
        {"uuid": "waiting", "name": "W", "artist": "A", "ratings_posted": False, "last_checked": "2026-11-26T07:40:01+00:00"},
    ]}))

    db.import_legacy_state(legacy)
    db.import_legacy_state(legacy)

    assert pending_uuids(db) == ["waiting"]
    assert not legacy.exists()


def test_data_survives_reopening(tmp_path):
    Database(tmp_path / "bot.db").track_album(album("a"))

    assert pending_uuids(Database(tmp_path / "bot.db")) == ["a"]


def test_album_post_is_remembered_for_replies(db):
    db.track_album(album("a"))
    db.record_album_post("a", timestamp=1797016324192, message="**Artist – Album a**")

    assert db.album_post("a") == AlbumPost(timestamp=1797016324192, message="**Artist – Album a**")
    assert db.album_post("unknown") is None


def test_open_votes_count_unrated_albums_of_all_history_per_current_member(db):
    db.track_album(album("a"))
    db.track_album(album("posted"))
    db.mark_posted("posted")
    db.catalogue_album(album("history"))
    db.record_votes("a", [Vote.from_api("m1", None, None), Vote.from_api("m2", 4, None),
                          Vote.from_api("former", None, None)], source="rating-check")
    db.record_votes("posted", [Vote.from_api("m1", "did-not-listen", None), Vote.from_api("m2", None, None)],
                    source="rating-check")
    db.record_votes("history", [Vote.from_api("m1", None, None)], source="history")

    assert db.open_votes(["m1", "m2"]) == [OpenVotes("m1", 3), OpenVotes("m2", 1)]


def test_open_votes_leave_out_the_excluded_albums(db):
    for uuid in ("old", "just-opened"):
        db.catalogue_album(album(uuid))
        db.record_votes(uuid, [Vote.from_api("m1", None, None)], source="history")

    assert db.open_votes(["m1"], excluding=["just-opened"]) == [OpenVotes("m1", 1)]


def test_open_votes_follow_the_latest_observation(db):
    db.track_album(album("a"))
    db.record_votes("a", [Vote.from_api("m1", None, None)], source="rating-check", observed_at="2026-12-01T00:00:00")
    db.record_votes("a", [Vote.from_api("m1", 3, None)], source="rating-check", observed_at="2026-12-02T00:00:00")

    assert db.open_votes(["m1"]) == []


def test_columns_added_later_are_migrated_into_an_existing_database(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE albums (uuid TEXT PRIMARY KEY, artist TEXT NOT NULL, name TEXT NOT NULL,"
                " release_date TEXT, generated_at TEXT, global_rating REAL, data TEXT, tracked_at TEXT,"
                " last_checked_at TEXT, ratings_posted_at TEXT)")
    old.close()

    db = Database(path)
    db.track_album(album("a"))
    db.record_album_post("a", timestamp=1, message="m")

    assert db.album_post("a") == AlbumPost(1, "m")
