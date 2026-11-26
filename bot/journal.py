"""Records each job run, its output and every HTTP exchange it makes into the database."""
import io
import json
import sys
import time
import traceback
from contextlib import contextmanager

import requests

TEXT_CONTENT_TYPES = ("application/json", "text/")

_active = None  # (database, run_id) while a recorded run is in progress


class _Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


def _exit_status(code):
    if code in (None, 0):
        return "ok"
    return f"exit {code}"


@contextmanager
def recorded_run(db, job, args):
    """Record a job run: its arguments, everything it prints, and how it ended."""
    global _active
    run_id = db.start_run(job, args)
    log = io.StringIO()
    original_streams = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)
    _active = (db, run_id)
    status = "ok"
    try:
        yield run_id
    except SystemExit as e:
        status = _exit_status(e.code)
        raise
    except BaseException:
        status = "failed"
        traceback.print_exc()
        raise
    finally:
        sys.stdout, sys.stderr = original_streams
        _active = None
        db.end_run(run_id, status, log.getvalue())


def _redacted(payload):
    """Attachments are large and already covered by the response; keep only their size."""
    if not isinstance(payload, dict) or "base64_attachments" not in payload:
        return payload
    return dict(payload, base64_attachments=[f"<{len(a)} chars>" for a in payload["base64_attachments"]])


def _body(response):
    content_type = response.headers.get("Content-Type", "")
    if content_type.startswith(TEXT_CONTENT_TYPES):
        return response.text
    return f"<{len(response.content)} bytes {content_type}>"


def request(method, url, **kwargs):
    """requests.request, journaled against the active run."""
    started = time.monotonic()
    try:
        response = requests.request(method, url, **kwargs)
    except requests.RequestException as e:
        _record(method, url, kwargs, started, error=repr(e))
        raise
    _record(method, url, kwargs, started, status_code=response.status_code, response_body=_body(response))
    return response


def _record(method, url, kwargs, started, status_code=None, response_body=None, error=None):
    if _active is None:
        return
    db, run_id = _active
    payload = kwargs.get("json")
    db.record_http_exchange(
        run_id=run_id,
        method=method,
        url=url,
        request_body=json.dumps(_redacted(payload)) if payload is not None else None,
        status_code=status_code,
        response_body=response_body,
        error=error,
        duration_ms=round((time.monotonic() - started) * 1000),
    )
