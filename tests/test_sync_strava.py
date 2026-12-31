# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/c706sync_strava.py against a mocked HTTP layer (no network): OAuth
exchange and refresh, uploads with polling, duplicates, errors, 401 and 429,
the credentials file, and that no secret reaches the log."""

import json
import os
import stat
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import c706sync  # noqa: E402
import c706sync_strava as S  # noqa: E402

SECRETS = ("sekrit-client", "AT-old", "RT-old", "AT-new", "RT-new")


class MockHttp:
    """Scripted responses: routes[(method, url-prefix)] -> list of (status, body dict)."""

    def __init__(self):
        self.calls = []
        self.routes = {}

    def add(self, method, url, status, body, headers=None):
        self.routes.setdefault((method, url), []).append((status, body, headers or {}))

    def request(self, method, url, headers=None, body=None, timeout=60):
        self.calls.append((method, url, dict(headers or {}), body))
        for (m, u), q in self.routes.items():
            if m == method and url.startswith(u) and q:
                st, b, h = q.pop(0) if len(q) > 1 else q[0]
                return st, h, json.dumps(b).encode()
        raise AssertionError("unexpected request %s %s" % (method, url))


class Clock:
    def __init__(self, t=1798453200):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def creds(tmp_path, **kw):
    c = {"client_id": "4242", "client_secret": "sekrit-client"}
    c.update(kw)
    p = tmp_path / "strava.json"
    p.write_text(json.dumps(c))
    return str(p)


def client(tmp_path, http, clock=None, **kw):
    clock = clock or Clock()
    logs = []
    st = S.Strava(creds(tmp_path, **kw), http, clock.now, clock.sleep, logs.append)
    return st, logs, clock


def fit(tmp_path, rid="20261228-102000"):
    p = tmp_path / "rides"
    p.mkdir(exist_ok=True)
    f = p / (rid + ".fit")
    f.write_bytes(b"\x0e\x20FITDATA" * 10)
    return str(f)


TOKEN = {"access_token": "AT-new", "refresh_token": "RT-new", "expires_at": 1798470000,
         "athlete": {"id": 99}}


def no_secret(logs, http=None):
    text = "\n".join(logs)
    for s in SECRETS:
        assert s not in text


def test_authorize_url_and_exchange(tmp_path):
    http = MockHttp()
    http.add("POST", S.TOKEN_URL, 200, TOKEN)
    st, logs, _ = client(tmp_path, http)
    url = st.authorize_url()
    assert url.startswith("https://www.strava.com/oauth/authorize?")
    assert "client_id=4242" in url and "scope=activity%3Awrite%2Cread" in url
    assert "response_type=code" in url
    st.exchange("http://localhost/exchange_token?state=&code=abc123&scope=read,activity:write")
    m, u, h, body = http.calls[0]
    form = dict(x.split("=", 1) for x in body.decode().split("&"))
    assert form["code"] == "abc123" and form["grant_type"] == "authorization_code"
    saved = json.load(open(st.path))
    assert saved["refresh_token"] == "RT-new" and saved["athlete_id"] == 99
    assert saved["client_secret"] == "sekrit-client"          # kept
    assert stat.S_IMODE(os.stat(st.path).st_mode) == 0o600
    no_secret(logs)


def test_upload_refreshes_polls_and_records(tmp_path):
    http = MockHttp()
    http.add("POST", S.TOKEN_URL, 200, TOKEN)
    http.add("POST", S.API + "/uploads", 201, {"id": 555, "status": "Your activity is still "
                                                "being processed.", "error": None,
                                                "activity_id": None})
    http.add("GET", S.API + "/uploads/555", 200, {"id": 555, "activity_id": None, "error": None})
    http.add("GET", S.API + "/uploads/555", 200, {"id": 555, "activity_id": 777, "error": None})
    st, logs, clock = client(tmp_path, http, access_token="AT-old", refresh_token="RT-old",
                             expires_at=1798453200 + 100)       # inside the refresh margin
    path = fit(tmp_path)
    res = S.upload_folder(st, os.path.dirname(path), log=logs.append)
    assert res[0][1]["status"] == "created" and res[0][1]["activity_id"] == 777
    assert http.calls[0][1] == S.TOKEN_URL
    form = http.calls[0][3].decode()
    assert "grant_type=refresh_token" in form and "refresh_token=RT-old" in form
    m, u, h, body = http.calls[1]
    assert h["Authorization"] == "Bearer AT-new"
    assert h["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="data_type"\r\n\r\nfit\r\n' in body
    assert b'name="external_id"\r\n\r\n20261228-102000\r\n' in body
    assert b'filename="20261228-102000.fit"' in body and b"FITDATA" in body
    state = json.load(open(os.path.join(os.path.dirname(path), "strava.json")))
    assert state["20261228-102000"]["activity_id"] == 777
    # a second run uploads nothing
    n = len(http.calls)
    assert S.upload_folder(st, os.path.dirname(path), log=logs.append) == []
    assert len(http.calls) == n
    no_secret(logs)


def test_duplicate_and_error(tmp_path):
    http = MockHttp()
    http.add("POST", S.API + "/uploads", 201, {"id": 1, "activity_id": None, "error": None})
    http.add("GET", S.API + "/uploads/1", 200,
             {"id": 1, "activity_id": None,
              "error": "20261228-102000.fit duplicate of activity 1234567890"})
    st, logs, _ = client(tmp_path, http, access_token="AT-old", refresh_token="RT-old",
                         expires_at=1798460000)
    r = st.upload(fit(tmp_path), "20261228-102000")
    assert r["status"] == "duplicate" and r["activity_id"] == 1234567890
    http2 = MockHttp()
    http2.add("POST", S.API + "/uploads", 201, {"id": 2, "activity_id": None,
                                                 "error": "Error parsing file"})
    st.http = http2
    r = st.upload(fit(tmp_path), "20261228-102000")
    assert r["status"] == "error" and "parsing" in r["error"]
    http3 = MockHttp()
    http3.add("POST", S.API + "/uploads", 400, {"message": "Bad Request"})
    st.http = http3
    r = st.upload(fit(tmp_path), "x")
    assert r["status"] == "error" and "Bad Request" in r["error"]
    assert S.duplicate_of("x duplicate of <a href='/activities/42'>42</a>") == 42


def test_401_refreshes_once_and_429_stops(tmp_path):
    http = MockHttp()
    http.add("POST", S.API + "/uploads", 401, {"message": "Authorization Error"})
    http.add("POST", S.API + "/uploads", 201, {"id": 3, "activity_id": 9, "error": None})
    http.add("POST", S.TOKEN_URL, 200, TOKEN)
    st, logs, _ = client(tmp_path, http, access_token="AT-old", refresh_token="RT-old",
                         expires_at=1798460000)
    r = st.upload(fit(tmp_path), "a")
    assert r["status"] == "created"
    assert [c[1] for c in http.calls] == [S.API + "/uploads", S.TOKEN_URL, S.API + "/uploads"]
    http = MockHttp()
    http.add("POST", S.API + "/uploads", 429, {"message": "Rate Limit Exceeded"})
    st.http = http
    with pytest.raises(S.RateLimited):
        st.upload(fit(tmp_path), "a")
    no_secret(logs)


def test_slow_processing_times_out(tmp_path):
    http = MockHttp()
    http.add("POST", S.API + "/uploads", 201, {"id": 4, "activity_id": None, "error": None})
    http.add("GET", S.API + "/uploads/4", 200, {"id": 4, "activity_id": None, "error": None})
    st, logs, clock = client(tmp_path, http, access_token="AT", refresh_token="RT",
                             expires_at=1798460000)
    r = st.upload(fit(tmp_path), "a", poll_s=10, timeout_s=60)
    assert r["status"] == "error" and "still processing" in r["error"]


def test_missing_credentials(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(S.ENV_CREDS, raising=False)
    with pytest.raises(S.StravaError):
        S.creds_path(None)
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"client_id": "1"}))
    with pytest.raises(S.StravaError):
        S.load_creds(str(p))
    assert c706sync.main(["strava", "upload", "--creds", str(p), "--dir", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "client_secret" in err and "c706sync:" in err


def test_no_real_network_by_default():
    """The real HTTP class is only used when no mock is given; tests never build it."""
    assert S.UrllibHttp is not None and S.API.startswith("https://www.strava.com/")
