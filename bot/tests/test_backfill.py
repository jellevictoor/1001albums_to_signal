import pytest

from database import Database
from main import import_history


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "bot.db")


def history_entry(uuid, rating, review=None):
    return {
        "album": {"uuid": uuid, "artist": "Sugar", "name": "Copper Blue", "releaseDate": "1992"},
        "rating": rating,
        "review": review,
        "generatedAt": "2026-11-05T04:15:09.351Z",
        "globalRating": 3.6,
    }


def test_member_history_becomes_catalogue_and_votes(db):
    import_history(db, "11to3", [history_entry("cb", 5, "loud"), history_entry("x", None)], source="backfill")

    assert db.execute("SELECT uuid, release_date, generated_at, global_rating FROM albums ORDER BY uuid").fetchall() == [
        ("cb", "1992", "2026-11-05T04:15:09.351Z", 3.6),
        ("x", "1992", "2026-11-05T04:15:09.351Z", 3.6),
    ]
    assert db.execute(
        "SELECT album_uuid, member, rating, review, source FROM vote_observations ORDER BY album_uuid"
    ).fetchall() == [("cb", "11to3", 5, "loud", "backfill"), ("x", "11to3", None, None, "backfill")]


def test_backfill_does_not_make_old_albums_pending(db):
    import_history(db, "11to3", [history_entry("cb", 5)], source="backfill")

    assert db.pending_albums() == []


def test_backfill_keeps_tracking_of_albums_already_tracked(db):
    db.track_album({"uuid": "cb", "artist": "Sugar", "name": "Copper Blue"})

    import_history(db, "11to3", [history_entry("cb", 5)], source="backfill")

    assert [a.uuid for a in db.pending_albums()] == ["cb"]
