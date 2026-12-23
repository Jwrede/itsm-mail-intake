"""Minimal client for the GLPI legacy REST API (apirest.php), standard library only."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request


class GLPIError(Exception):
    def __init__(self, status: int, body):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}: {body}")


class GLPI:
    def __init__(self, url: str, *, user_token: str | None = None, login: tuple[str, str] | None = None,
                 app_token: str | None = None, timeout: float = 30):
        self.base = url.rstrip("/") + "/apirest.php"
        self.app_token, self.timeout = app_token, timeout
        headers = {}
        if user_token:
            headers["Authorization"] = f"user_token {user_token}"
        elif login:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{login[0]}:{login[1]}".encode()).decode()
        else:
            raise ValueError("user_token or login required")
        self.session = None
        self.session = self._req("GET", "/initSession", headers=headers)["session_token"]

    def _req(self, method: str, path: str, body=None, params: dict | None = None, headers: dict | None = None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        h = {"Content-Type": "application/json"}
        if self.session:
            h["Session-Token"] = self.session
        if self.app_token:
            h["App-Token"] = self.app_token
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = raw.decode(errors="replace")[:300]
            raise GLPIError(e.code, parsed) from None
        return json.loads(raw) if raw else None

    # generic item access
    def get(self, itemtype: str, item_id: int, **params):
        return self._req("GET", f"/{itemtype}/{item_id}", params=params or None)

    def list(self, itemtype: str, **params):
        params.setdefault("range", "0-999")
        try:
            return self._req("GET", f"/{itemtype}", params=params)
        except GLPIError as e:
            if e.status == 400 and "ERROR_RANGE_EXCEED_TOTAL" in str(e.body):
                return []
            raise

    def sub(self, itemtype: str, item_id: int, sub: str, **params):
        params.setdefault("range", "0-999")
        try:
            return self._req("GET", f"/{itemtype}/{item_id}/{sub}", params=params)
        except GLPIError as e:
            if e.status == 400 and "ERROR_RANGE_EXCEED_TOTAL" in str(e.body):
                return []
            raise

    def add(self, itemtype: str, data: dict) -> int:
        res = self._req("POST", f"/{itemtype}", {"input": data})
        if isinstance(res, list):
            res = res[0]
        if not res.get("id"):
            raise GLPIError(200, res)
        return int(res["id"])

    def update(self, itemtype: str, item_id: int, data: dict) -> None:
        res = self._req("PUT", f"/{itemtype}/{item_id}", {"input": data})
        ok = res[0].get(str(item_id)) if isinstance(res, list) and res else None
        if not ok:
            raise GLPIError(200, res)

    def delete(self, itemtype: str, item_id: int, purge: bool = False) -> None:
        res = self._req("DELETE", f"/{itemtype}/{item_id}", params={"force_purge": int(purge)})
        ok = res[0].get(str(item_id)) if isinstance(res, list) and res else None
        if not ok:
            raise GLPIError(200, res)

    def full_session(self) -> dict:
        return self._req("GET", "/getFullSession")

    def kill(self) -> None:
        try:
            self._req("GET", "/killSession")
        except GLPIError:
            pass
