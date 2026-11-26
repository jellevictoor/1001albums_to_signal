import json
import sys

import pytest
import requests

import check_ratings
import main


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    path = tmp_path / "album_state.json"
    monkeypatch.setattr(main, "STATE_FILE", str(path))
    return path


def tracked(uuid, posted):
    return {"uuid": uuid, "name": f"Album {uuid}", "artist": "Artist", "ratings_posted": posted}


def write_state(path, albums):
    path.write_text(json.dumps({"tracked_albums": albums}))


def tracked_uuids(path):
    return [a["uuid"] for a in json.loads(path.read_text())["tracked_albums"]]


def test_unposted_album_survives_when_newer_albums_are_tracked(state_file):
    write_state(state_file, [tracked("old", posted=False)] + [tracked(f"p{i}", posted=True) for i in range(13)])

    main.track_album({"uuid": "new", "name": "New", "artist": "Artist"})

    assert "old" in tracked_uuids(state_file)


def test_posted_albums_are_pruned_beyond_the_window(state_file):
    write_state(state_file, [tracked(f"p{i}", posted=True) for i in range(14)])

    main.track_album({"uuid": "new", "name": "New", "artist": "Artist"})

    assert tracked_uuids(state_file) == [f"p{i}" for i in range(1, 14)] + ["new"]


MEMBERS = [{"name": f"m{i}"} for i in range(5)]


@pytest.fixture
def api(monkeypatch):
    """Fake 1001albums API; records which albums were fetched. Albums in `failing` raise."""
    calls = []
    failing = set()

    def fetch_album_reviews(uuid):
        calls.append(uuid)
        if uuid in failing:
            raise requests.HTTPError("500 Server Error")
        return {"reviews": [{"projectName": m["name"], "rating": 4} for m in MEMBERS[:2]]}

    monkeypatch.setattr(check_ratings, "fetch_group_data", lambda: {"members": MEMBERS})
    monkeypatch.setattr(check_ratings, "fetch_album_reviews", fetch_album_reviews)
    monkeypatch.setattr(check_ratings, "send_group_message", lambda message: None)
    api.calls, api.failing = calls, failing
    return api


def run_check(monkeypatch, *flags):
    monkeypatch.setattr(sys, "argv", ["check_ratings.py", *flags])
    check_ratings.main()


def test_dry_run_leaves_state_untouched(state_file, api, monkeypatch):
    write_state(state_file, [tracked("a", posted=False)])
    before = state_file.read_text()
    api.calls.clear()
    monkeypatch.setattr(
        check_ratings,
        "fetch_album_reviews",
        lambda uuid: {"reviews": [{"projectName": m["name"], "rating": 4} for m in MEMBERS]},
    )
    monkeypatch.setattr(check_ratings, "send_group_message", pytest.fail)

    run_check(monkeypatch, "--dry-run")

    assert state_file.read_text() == before


def test_a_run_checks_a_bounded_batch(state_file, api, monkeypatch):
    write_state(state_file, [tracked(f"a{i}", posted=False) for i in range(5)])

    run_check(monkeypatch)

    assert len(api.calls) == check_ratings.ALBUMS_PER_RUN


def test_consecutive_runs_rotate_through_pending_albums(state_file, api, monkeypatch):
    uuids = [f"a{i}" for i in range(2 * check_ratings.ALBUMS_PER_RUN)]
    write_state(state_file, [tracked(u, posted=False) for u in uuids])

    run_check(monkeypatch)
    run_check(monkeypatch)

    assert sorted(api.calls) == sorted(uuids)


def test_a_failing_album_does_not_block_the_queue(state_file, api, monkeypatch):
    uuids = [f"a{i}" for i in range(2 * check_ratings.ALBUMS_PER_RUN)]
    write_state(state_file, [tracked(u, posted=False) for u in uuids])
    api.failing.add("a0")

    run_check(monkeypatch)
    run_check(monkeypatch)

    assert api.calls.count("a0") == 1
