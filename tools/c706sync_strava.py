# SPDX-License-Identifier: GPL-3.0-or-later
"""Strava client for tools/c706sync.py: OAuth (authorize URL, code exchange,
token refresh) and FIT uploads (POST /uploads, poll GET /uploads/{id}).

Credentials live in a JSON file outside the repository, given on the command
line (--creds) or in C706_STRAVA_CREDS:

    {"client_id": "12345", "client_secret": "...",
     "access_token": "...", "refresh_token": "...", "expires_at": 1798453200}

client_id and client_secret come from the Strava API application; the
tokens are written back by `strava auth` and by every refresh (atomically,
mode 0600, other keys kept). Nothing here logs a secret: messages carry
upload ids, activity ids and HTTP statuses only.

The HTTP layer is one object with request(method, url, headers, body,
timeout) -> (status, headers dict, body bytes); UrllibHttp is the real one,
tests pass a mock. Strava API reference: https://developers.strava.com/docs/
(uploads: POST /api/v3/uploads, GET /api/v3/uploads/{id}; OAuth:
POST /oauth/token with grant_type authorization_code or refresh_token).
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "https://www.strava.com/api/v3"
AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
REDIRECT_URI = "http://localhost/exchange_token"
SCOPE = "activity:write,read"
ENV_CREDS = "C706_STRAVA_CREDS"
REFRESH_MARGIN_S = 300
USER_AGENT = "c706sync/0"


class StravaError(Exception):
    def __init__(self, msg, status=None):
        Exception.__init__(self, msg)
        self.status = status


class RateLimited(StravaError):
    pass


class UrllibHttp:
    def request(self, method, url, headers=None, body=None, timeout=60):
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, dict(r.headers.items()), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers.items()) if e.headers else {}, e.read()


def creds_path(path=None):
    p = path or os.environ.get(ENV_CREDS)
    if not p:
        raise StravaError("no credentials file: give --creds or set %s" % ENV_CREDS)
    return os.path.expanduser(p)


def load_creds(path):
    with open(path) as f:
        c = json.load(f)
    for k in ("client_id", "client_secret"):
        if not c.get(k):
            raise StravaError("%s has no %s" % (path, k))
    return c


def save_creds(path, creds):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(creds, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def multipart(fields, file_field, filename, data):
    """(content type, body) of a multipart/form-data request."""
    b = "----c706sync" + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields:
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                % (b, k, v)).encode()
    out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n" % (b, file_field, filename)).encode()
    out += data
    out += ("\r\n--%s--\r\n" % b).encode()
    return "multipart/form-data; boundary=" + b, bytes(out)


_DUP = re.compile(r"duplicate of[^0-9]*([0-9]+)")


def duplicate_of(error):
    """Activity id named in Strava's "<file> duplicate of activity <id>" error."""
    if not error:
        return None
    m = _DUP.search(error)
    return int(m.group(1)) if m else None


class Strava:
    def __init__(self, path, http=None, now=time.time, sleep=time.sleep, log=None):
        self.path = path
        self.http = http or UrllibHttp()
        self.now = now
        self.sleep = sleep
        self.log = log or (lambda msg: None)
        self.creds = load_creds(path)

    # ---- OAuth -----------------------------------------------------------------

    def authorize_url(self, redirect_uri=REDIRECT_URI, scope=SCOPE):
        q = urllib.parse.urlencode({"client_id": self.creds["client_id"],
                                    "redirect_uri": redirect_uri, "response_type": "code",
                                    "approval_prompt": "force", "scope": scope})
        return AUTHORIZE_URL + "?" + q

    def _token_request(self, fields):
        body = urllib.parse.urlencode(fields).encode()
        st, hdr, data = self.http.request(
            "POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded",
                                "User-Agent": USER_AGENT}, body)
        if st != 200:
            raise StravaError("token request refused (HTTP %d)" % st, st)
        try:
            d = json.loads(data)
        except ValueError:
            raise StravaError("token response is not JSON", st)
        for k in ("access_token", "refresh_token", "expires_at"):
            if k not in d:
                raise StravaError("token response has no %s" % k, st)
        self.creds["access_token"] = d["access_token"]
        self.creds["refresh_token"] = d["refresh_token"]
        self.creds["expires_at"] = int(d["expires_at"])
        if isinstance(d.get("athlete"), dict) and "id" in d["athlete"]:
            self.creds["athlete_id"] = d["athlete"]["id"]
        if "scope" in d:
            self.creds["scope"] = d["scope"]
        save_creds(self.path, self.creds)
        return d

    def exchange(self, code):
        """Exchange the code from the authorize redirect for tokens (saved)."""
        code = code.strip()
        if "code=" in code:
            q = urllib.parse.urlparse(code).query or code.split("?", 1)[-1]
            vals = urllib.parse.parse_qs(q).get("code")
            if vals:
                code = vals[0]
        self._token_request({"client_id": self.creds["client_id"],
                             "client_secret": self.creds["client_secret"],
                             "code": code, "grant_type": "authorization_code"})
        self.log("strava: authorised (tokens saved to the credentials file)")

    def refresh(self):
        rt = self.creds.get("refresh_token")
        if not rt:
            raise StravaError("no refresh token: run `c706sync strava auth` first")
        self._token_request({"client_id": self.creds["client_id"],
                             "client_secret": self.creds["client_secret"],
                             "refresh_token": rt, "grant_type": "refresh_token"})
        self.log("strava: access token refreshed")

    def token(self):
        exp = int(self.creds.get("expires_at") or 0)
        if not self.creds.get("access_token") or exp - REFRESH_MARGIN_S <= self.now():
            self.refresh()
        return self.creds["access_token"]

    # ---- API -------------------------------------------------------------------

    def _api(self, method, path, headers=None, body=None, retry=True):
        h = {"Authorization": "Bearer " + self.token(), "User-Agent": USER_AGENT}
        if headers:
            h.update(headers)
        st, hdr, data = self.http.request(method, API + path, h, body)
        if st == 401 and retry:
            self.refresh()
            return self._api(method, path, headers, body, False)
        if st == 429:
            raise RateLimited("Strava rate limit reached (HTTP 429); try again later", st)
        try:
            d = json.loads(data) if data else {}
        except ValueError:
            d = {}
        return st, d

    def upload(self, path, external_id, name=None, poll_s=2.0, timeout_s=300.0):
        """Upload one FIT file; -> {"status": "created" | "duplicate" | "error",
        "upload_id", "activity_id", "error"}."""
        with open(path, "rb") as f:
            data = f.read()
        fields = [("data_type", "fit"), ("external_id", external_id)]
        if name:
            fields.append(("name", name))
        ctype, body = multipart(fields, "file", os.path.basename(path), data)
        st, d = self._api("POST", "/uploads", {"Content-Type": ctype}, body)
        if st not in (200, 201):
            msg = d.get("message") or d.get("error") or "HTTP %d" % st
            return {"status": "error", "upload_id": None, "activity_id": None,
                    "error": "upload refused: %s" % msg}
        uid = d.get("id")
        self.log("strava: %s uploaded as upload %s" % (external_id, uid))
        t0 = self.now()
        while True:
            r = self._result(uid, d)
            if r is not None:
                return r
            if self.now() - t0 > timeout_s:
                return {"status": "error", "upload_id": uid, "activity_id": None,
                        "error": "still processing after %d s" % timeout_s}
            self.sleep(poll_s)
            st, d = self._api("GET", "/uploads/%s" % uid)
            if st != 200:
                return {"status": "error", "upload_id": uid, "activity_id": None,
                        "error": "status check failed (HTTP %d)" % st}

    def _result(self, uid, d):
        if d.get("activity_id"):
            return {"status": "created", "upload_id": uid, "activity_id": d["activity_id"],
                    "error": None}
        err = d.get("error")
        if err:
            dup = duplicate_of(err)
            if dup is not None:
                return {"status": "duplicate", "upload_id": uid, "activity_id": dup,
                        "error": err}
            return {"status": "error", "upload_id": uid, "activity_id": None, "error": err}
        return None


# ---- upload bookkeeping ------------------------------------------------------------

STATE = "strava.json"


def load_state(folder):
    p = os.path.join(folder, STATE)
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(folder, state):
    p = os.path.join(folder, STATE)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, p)


def upload_folder(client, folder, files=None, log=print):
    """Upload every <id>.fit in `folder` (or the given files) not yet in
    strava.json; -> list of (ride id, result)."""
    state = load_state(folder)
    if files is None:
        files = sorted(os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".fit"))
    out = []
    for path in files:
        rid = os.path.basename(path)[:-4] if path.endswith(".fit") else os.path.basename(path)
        prev = state.get(rid)
        if prev and prev.get("status") in ("created", "duplicate"):
            continue
        r = client.upload(path, rid)
        if r["status"] == "created":
            log("%s: activity %s" % (rid, r["activity_id"]))
        elif r["status"] == "duplicate":
            log("%s: already on Strava (activity %s)" % (rid, r["activity_id"]))
        else:
            log("%s: %s" % (rid, r["error"]))
        state[rid] = {"status": r["status"], "activity_id": r["activity_id"],
                      "upload_id": r["upload_id"], "error": r["error"]}
        save_state(folder, state)
        out.append((rid, r))
    return out
