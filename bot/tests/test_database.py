import json

import pytest

from database import Database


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
