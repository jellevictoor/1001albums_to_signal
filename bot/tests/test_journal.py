import json

import pytest
import requests

import journal
from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "bot.db")


def runs(db):
    return db.execute("SELECT job, args, status, log, ended_at FROM runs").fetchall()


def exchanges(db):
    return db.execute(
        "SELECT run_id, method, url, request_body, status_code, response_body, error FROM http_exchanges"
    ).fetchall()


class FakeResponse:
    def __init__(self, status_code=200, body="", content_type="application/json"):
        self.status_code = status_code
        self.text = body
        self.content = body.encode()
        self.headers = {"Content-Type": content_type}


@pytest.fixture
def http(monkeypatch):
    """Replaces the network; `http.outcome` is returned or raised."""
    http.outcome = FakeResponse(body='{"ok": true}')

    def request(method, url, **kwargs):
        if isinstance(http.outcome, Exception):
            raise http.outcome
        return http.outcome

    monkeypatch.setattr(journal.requests, "request", request)
    return http


def test_run_records_its_output_and_outcome(db):
    with journal.recorded_run(db, "album-bot", ["--dry-run"]):
        print("Fetching album")

    [(job, args, status, log, ended_at)] = runs(db)
    assert (job, json.loads(args), status) == ("album-bot", ["--dry-run"], "ok")
    assert "Fetching album" in log
    assert ended_at


def test_run_that_exits_with_an_error_code_is_recorded_as_such(db):
    with pytest.raises(SystemExit), journal.recorded_run(db, "rating-check", []):
        raise SystemExit(1)

    assert runs(db)[0][2] == "exit 1"


def test_crashed_run_keeps_the_traceback(db):
    with pytest.raises(ValueError), journal.recorded_run(db, "rating-check", []):
        raise ValueError("boom")

    _, _, status, log, _ = runs(db)[0]
    assert status == "failed"
    assert "ValueError: boom" in log


def test_http_exchange_is_recorded_against_the_run(db, http):
    with journal.recorded_run(db, "album-bot", []) as run_id:
        journal.request("GET", "https://api/groups/x", timeout=30)

    assert exchanges(db) == [(run_id, "GET", "https://api/groups/x", None, 200, '{"ok": true}', None)]


def test_attachments_are_not_stored_in_full(db, http):
    payload = {"message": "hi", "base64_attachments": ["data:image/jpeg;base64," + "A" * 1000]}

    with journal.recorded_run(db, "album-bot", []):
        journal.request("POST", "https://signal/v2/send", json=payload)

    request_body = json.loads(exchanges(db)[0][3])
    assert request_body["message"] == "hi"
    assert request_body["base64_attachments"] == ["<1023 chars>"]


def test_binary_responses_are_summarised(db, http):
    http.outcome = FakeResponse(body="JFIF...", content_type="image/jpeg")

    with journal.recorded_run(db, "album-bot", []):
        journal.request("GET", "https://img/cover")

    assert exchanges(db)[0][5] == "<7 bytes image/jpeg>"


def test_failed_exchange_records_the_error_and_reraises(db, http):
    http.outcome = requests.Timeout("read timed out")

    with journal.recorded_run(db, "album-bot", []), pytest.raises(requests.Timeout):
        journal.request("POST", "https://signal/v2/send", json={"message": "hi"})

    assert exchanges(db)[0][4:] == (None, None, "Timeout('read timed out')")


def test_requests_outside_a_run_are_not_recorded(db, http):
    journal.request("GET", "https://api/groups/x")

    assert exchanges(db) == []
