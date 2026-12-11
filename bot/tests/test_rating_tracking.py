import base64
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest
import requests

import check_ratings
from database import Database
from ratings_card import CHRISTMAS_THEME
from signal_client import Quote

MEMBERS = [{"name": f"m{i}"} for i in range(5)]


def reviews(votes):
    return {"reviews": [{"projectName": m["name"], "rating": 4} for m in MEMBERS[:votes]]}


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "bot.db")


def track(db, *uuids, tracked_at=None):
    for uuid in uuids:
        db.track_album({"uuid": uuid, "name": f"Album {uuid}", "artist": "Artist"}, tracked_at=tracked_at)


def days_ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


@pytest.fixture
def api(monkeypatch):
    """Fake 1001albums API and Signal; records album fetches and sends. Albums in `failing` raise."""
    api.calls, api.failing, api.sent, api.cards, api.themes, api.votes = [], set(), [], [], [], 2

    def fetch_album_reviews(uuid):
        api.calls.append(uuid)
        if uuid in api.failing:
            raise requests.HTTPError("500 Server Error")
        return reviews(api.votes)

    def send_group_message(message, image_base64=None, **options):
        api.sent.append(SentMessage(message, image_base64, options))

    def render(card, theme):
        api.cards.append(card)
        api.themes.append(theme)
        return b"PNG"

    monkeypatch.setattr(check_ratings, "fetch_group_data", lambda: {"name": "nerds", "members": MEMBERS})
    monkeypatch.setattr(check_ratings, "fetch_album_reviews", fetch_album_reviews)
    monkeypatch.setattr(check_ratings, "download_cover", lambda album: None)
    monkeypatch.setattr(check_ratings, "render", render)
    monkeypatch.setattr(check_ratings, "send_group_message", send_group_message)
    return api


@dataclass(frozen=True)
class SentMessage:
    text: str
    image_base64: str | None
    options: dict


def pending(db):
    return [a.uuid for a in db.pending_albums()]


def test_album_is_posted_once_every_member_voted(db, api):
    track(db, "a")
    api.votes = len(MEMBERS)

    check_ratings.check_pending(db, dry_run=False)

    assert len(api.sent) == 1
    assert pending(db) == []


def test_album_waits_while_a_member_has_not_voted(db, api):
    track(db, "a", tracked_at=days_ago(29))
    api.votes = len(MEMBERS) - 1

    check_ratings.check_pending(db, dry_run=False)

    assert api.sent == []
    assert pending(db) == ["a"]


def test_album_is_posted_with_missing_votes_once_voting_closes(db, api):
    track(db, "a", tracked_at=days_ago(30))
    api.votes = len(MEMBERS) - 1

    check_ratings.check_pending(db, dry_run=False)

    [card] = api.cards
    assert card.voting_closed
    assert card.non_voters == ["m4"]
    assert pending(db) == []


def test_voting_window_starts_when_the_album_was_generated(db, api):
    db.catalogue_album({"uuid": "a", "name": "A", "artist": "Artist"}, generated_at="2026-10-30T04:15:00Z")
    track(db, "a", tracked_at=days_ago(1))
    api.votes = 1

    check_ratings.check_pending(db, dry_run=False)

    assert len(api.sent) == 1


def test_dry_run_saves_the_card_instead_of_posting_it(db, api, monkeypatch, tmp_path):
    monkeypatch.setattr(check_ratings.config, "PREVIEW_DIR", str(tmp_path / "previews"))
    track(db, "a")
    api.votes = 5

    check_ratings.check_pending(db, dry_run=True)

    assert api.sent == []
    assert pending(db) == ["a"]
    assert (tmp_path / "previews" / "a.png").read_bytes() == b"PNG"


def test_a_run_checks_a_bounded_batch(db, api):
    track(db, *[f"a{i}" for i in range(5)])

    check_ratings.check_pending(db, dry_run=False)

    assert len(api.calls) == check_ratings.ALBUMS_PER_RUN


def test_consecutive_runs_rotate_through_pending_albums(db, api):
    uuids = [f"a{i}" for i in range(2 * check_ratings.ALBUMS_PER_RUN)]
    track(db, *uuids)

    check_ratings.check_pending(db, dry_run=False)
    check_ratings.check_pending(db, dry_run=False)

    assert sorted(api.calls) == sorted(uuids)


def test_a_failing_album_does_not_block_the_queue(db, api):
    uuids = [f"a{i}" for i in range(2 * check_ratings.ALBUMS_PER_RUN)]
    track(db, *uuids)
    api.failing.add("a0")

    check_ratings.check_pending(db, dry_run=False)
    check_ratings.check_pending(db, dry_run=False)

    assert api.calls.count("a0") == 1


def test_every_check_records_each_members_vote(db, api, monkeypatch):
    track(db, "a")
    monkeypatch.setattr(check_ratings, "fetch_album_reviews", lambda uuid: {"reviews": [
        {"projectName": "m0", "rating": 4, "review": "great"},
        {"projectName": "m1", "rating": "did-not-listen"},
        {"projectName": "m2", "rating": None},
    ]})

    check_ratings.check_pending(db, dry_run=False)

    rows = db.execute(
        "SELECT album_uuid, member, rating, did_not_listen, review, source FROM vote_observations ORDER BY member"
    ).fetchall()
    assert rows == [
        ("a", "m0", 4, 0, "great", "rating-check"),
        ("a", "m1", None, 1, None, "rating-check"),
        ("a", "m2", None, 0, None, "rating-check"),
    ]


def test_votes_from_former_members_do_not_complete_an_album(db, api, monkeypatch):
    track(db, "a")
    reviews_with_former_member = reviews(len(MEMBERS) - 1)
    reviews_with_former_member["reviews"].append({"projectName": "former", "rating": 3})
    monkeypatch.setattr(check_ratings, "fetch_album_reviews", lambda uuid: reviews_with_former_member)

    check_ratings.check_pending(db, dry_run=False)

    assert api.sent == []


def test_ratings_are_posted_as_a_card_replying_to_the_album_post(db, api):
    track(db, "a")
    db.record_album_post("a", timestamp=42, message="**Artist – Album a**")
    api.votes = len(MEMBERS)

    check_ratings.check_pending(db, dry_run=False)

    [sent] = api.sent
    assert sent.text == "**4.0** · Artist – Album a"
    assert base64.b64decode(sent.image_base64) == b"PNG"
    assert sent.options == {"image_type": "image/png", "styled": True, "reply_to": Quote(42, "**Artist – Album a**")}


def test_card_lists_members_highest_rating_first(db, api, monkeypatch):
    track(db, "a")
    monkeypatch.setattr(check_ratings, "fetch_album_reviews", lambda uuid: {"reviews": [
        {"projectName": m["name"], "rating": rating, "review": "ok" if rating == 1 else None}
        for m, rating in zip(MEMBERS, [3, 5, 1, 4, 2])
    ]})

    check_ratings.check_pending(db, dry_run=False)

    [card] = api.cards
    assert [(r.member, r.rating, r.review) for r in card.ratings] == [
        ("m1", 5, None), ("m3", 4, None), ("m0", 3, None), ("m4", 2, None), ("m2", 1, "ok"),
    ]
    assert card.group == "nerds"


def test_album_without_a_recorded_post_gets_a_plain_card(db, api):
    track(db, "a")
    api.votes = len(MEMBERS)

    check_ratings.check_pending(db, dry_run=False)

    assert api.sent[0].options["reply_to"] is None


def test_album_closed_without_any_rating_is_retired_without_a_post(db, api):
    track(db, "a", tracked_at=days_ago(31))
    api.votes = 0

    check_ratings.check_pending(db, dry_run=False)

    assert api.sent == []
    assert pending(db) == []


def test_card_theme_follows_the_season(db, api, monkeypatch):
    monkeypatch.setattr(check_ratings, "today", lambda: date(2026, 12, 24))
    track(db, "a")
    api.votes = len(MEMBERS)

    check_ratings.check_pending(db, dry_run=False)

    assert api.themes == [CHRISTMAS_THEME]
