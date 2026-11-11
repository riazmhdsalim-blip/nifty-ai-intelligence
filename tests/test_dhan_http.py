import io
import json
import sys
from urllib.error import HTTPError, URLError

import pytest

import nifty_ai_intelligence.dhan_http as http_module
from nifty_ai_intelligence.dhan_http import DhanHTTPError, DhanHTTPSession


class FakeResponse:
    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def test_standard_library_http_post_sends_json_and_returns_json(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["method"] = request.method
        captured["url"] = request.full_url
        captured["body"] = request.data
        captured["headers"] = request.headers
        captured["timeout"] = timeout
        return FakeResponse(b'{"status":"success","data":{"ok":true}}')

    monkeypatch.setattr(http_module, "urlopen", fake_urlopen)
    response = DhanHTTPSession().post(
        "https://api.dhan.co/v2/test",
        json={"IDX_I": [13, 21]},
        headers={"access-token": "test-token"},
        timeout=7,
    )

    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.dhan.co/v2/test"
    assert json.loads(captured["body"]) == {"IDX_I": [13, 21]}
    assert captured["headers"]["Access-token"] == "test-token"
    assert captured["headers"]["Content-type"] == "application/json"
    assert captured["timeout"] == 7
    assert response.json() == {"status": "success", "data": {"ok": True}}


def test_standard_library_http_get_encodes_query_and_decodes_csv(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["method"] = request.method
        captured["url"] = request.full_url
        return FakeResponse(b"Symbol\nNIFTY\n")

    monkeypatch.setattr(http_module, "urlopen", fake_urlopen)
    response = DhanHTTPSession().get(
        "https://example.test/constituents",
        params={"segment": "IDX_I", "ids": [13, 21]},
    )

    assert captured["method"] == "GET"
    assert captured["url"] == "https://example.test/constituents?segment=IDX_I&ids=13&ids=21"
    assert response.content == b"Symbol\nNIFTY\n"
    assert "NIFTY" in response.text


def test_http_error_preserves_status_for_fail_closed_auth_checks(monkeypatch):
    def fake_urlopen(request, timeout):
        raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b"denied"))

    monkeypatch.setattr(http_module, "urlopen", fake_urlopen)
    response = DhanHTTPSession().post("https://api.dhan.co/v2/test", json={})

    assert response.status_code == 403
    with pytest.raises(DhanHTTPError, match="HTTP 403"):
        response.raise_for_status()


def test_url_error_is_reported_as_transport_error(monkeypatch):
    def fake_urlopen(request, timeout):
        raise URLError("offline")

    monkeypatch.setattr(http_module, "urlopen", fake_urlopen)

    with pytest.raises(DhanHTTPError, match="URLError"):
        DhanHTTPSession().get("https://api.dhan.co/v2/test")


def test_dhan_monitor_import_does_not_require_upstox_http_or_protobuf_packages(tmp_path):
    import os
    import subprocess

    source_dir = os.path.abspath("src")
    script = """
import importlib.abc
import sys

class BlockOptionalUpstoxDependencies(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "requests" or fullname.startswith("google.protobuf"):
            raise ImportError("optional Upstox dependency imported by Dhan runtime: " + fullname)
        return None

sys.meta_path.insert(0, BlockOptionalUpstoxDependencies())
import nifty_ai_intelligence.dhan_live_monitor
print("DHAN_RUNTIME_IMPORT_OK")
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = source_dir
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=os.path.abspath("."),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "DHAN_RUNTIME_IMPORT_OK" in result.stdout
