import pytest
import requests

import signal_client


class FakeStore:
    def __init__(self, forgotten=10):
        self.forgotten = forgotten
        self.resets = []

    def reset_shared_sender_key(self, group_id):
        self.resets.append(group_id)
        return self.forgotten


class Recorder:
    def __init__(self):
        self.notes = []
        self.group_sends = []
        self.options = []


@pytest.fixture
def signal(monkeypatch):
    recorder = Recorder()
    recorder.store = FakeStore()
    monkeypatch.setattr(signal_client, "account_store", lambda: recorder.store)
    monkeypatch.setattr(signal_client, "send_note_to_self", recorder.notes.append)

    def send_to_group(message, image_base64=None, **options):
        recorder.group_sends.append((message, image_base64))
        recorder.options.append(options)
        outcome = recorder.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(signal_client, "send_to_group", send_to_group)
    return recorder


def test_healthy_send_touches_nothing(signal):
    signal.outcomes = [{"timestamp": "1"}]

    assert signal_client.send_group_message("hi", "img") == {"timestamp": "1"}

    assert signal.group_sends == [("hi", "img")]
    assert signal.store.resets == []
    assert signal.notes == []


def test_failed_send_resets_sender_key_and_retries(signal):
    signal.outcomes = [requests.ReadTimeout("read timed out"), {"timestamp": "2"}]

    assert signal_client.send_group_message("hi", "img") == {"timestamp": "2"}

    assert signal.group_sends == [("hi", "img"), ("hi", "img")]
    assert signal.store.resets == [signal_client.config.SIGNAL_GROUP_ID]
    assert [n.split(" (")[0] for n in signal.notes] == [
        "group send failed",
        "retry after sender key reset",
    ]
    assert "succeeded" in signal.notes[1]


def test_failed_retry_reports_and_raises(signal):
    signal.outcomes = [requests.ReadTimeout("first"), requests.ReadTimeout("second")]

    with pytest.raises(requests.ReadTimeout, match="second"):
        signal_client.send_group_message("hi")

    assert len(signal.group_sends) == 2
    assert "Giving up" in signal.notes[-1]


def test_failed_reset_reports_and_raises(signal):
    signal.outcomes = [requests.ReadTimeout("first")]
    signal.store.reset_shared_sender_key = lambda group_id: (_ for _ in ()).throw(FileNotFoundError("no store"))

    with pytest.raises(FileNotFoundError):
        signal_client.send_group_message("hi")

    assert len(signal.group_sends) == 1
    assert "sender key reset failed" in signal.notes[-1]


def test_styled_escaping_covers_only_what_the_parser_treats_as_markup():
    assert signal_client.escape_styled("a*b`c~d|e\\f") == "a\\*b\\`c\\~d\\|e\\f"


def test_retry_after_sender_key_reset_keeps_the_message_options(signal):
    signal.outcomes = [requests.ReadTimeout("read timed out"), [{"timestamp": "2"}]]
    reply_to = signal_client.Quote(timestamp=1, message="album post")

    signal_client.send_group_message("hi", styled=True, reply_to=reply_to)

    assert signal.options == [{"styled": True, "reply_to": reply_to}] * 2


@pytest.fixture
def posted(monkeypatch):
    """Captures the payload sent to signal-cli-rest-api."""
    payloads = []

    class Response:
        ok = True

        def raise_for_status(self):
            pass

        def json(self):
            return [{"timestamp": "1797016324192"}]

    def request(method, url, json, timeout):
        payloads.append(json)
        return Response()

    monkeypatch.setattr(signal_client.journal, "request", request)
    return payloads


def test_plain_messages_are_sent_as_is(posted):
    signal_client.send_to_group("hi")

    assert "text_mode" not in posted[0]
    assert "quote_timestamp" not in posted[0]


def test_styled_reply_quotes_the_earlier_post(posted):
    signal_client.send_to_group("**4.0**", styled=True, reply_to=signal_client.Quote(timestamp=42, message="album"))

    assert posted[0]["text_mode"] == "styled"
    assert (posted[0]["quote_timestamp"], posted[0]["quote_author"], posted[0]["quote_message"]) == (
        42, signal_client.config.SIGNAL_PHONE_NUMBER, "album"
    )


def test_attachment_carries_its_content_type(posted):
    signal_client.send_to_group("card", "QUJD", image_type="image/png")

    assert posted[0]["base64_attachments"] == ["data:image/png;base64,QUJD"]


def test_sent_timestamp_is_read_from_the_send_response():
    assert signal_client.sent_timestamp([{"timestamp": "1797016324192"}]) == 1797016324192
