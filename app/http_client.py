"""Tiny JSON-over-HTTP helper based on the standard library (no external deps)."""

from __future__ import annotations

import base64
import json
import logging
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

log = logging.getLogger("http")


class HttpError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class JsonHttpClient:
    def __init__(
        self,
        base_url: str,
        timeout: int = 30,
        retries: int = 3,
        basic_auth: Optional[tuple] = None,
        verify_ssl: bool = True,
        ca_bundle: Optional[str] = None,
        user_agent: str = "opnsense-nordvpn-sync/1.0",
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = max(1, retries)
        self.headers = {"Accept": "application/json", "User-Agent": user_agent}
        if basic_auth:
            token = base64.b64encode(f"{basic_auth[0]}:{basic_auth[1]}".encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"

        if not verify_ssl:
            self.ssl_context = ssl._create_unverified_context()  # noqa: S323 (opt-in by user)
        elif ca_bundle:
            self.ssl_context = ssl.create_default_context(cafile=ca_bundle)
        else:
            self.ssl_context = ssl.create_default_context()

    def request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Any] = None,
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        data = None
        headers = dict(self.headers)
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method.upper() == "POST":
            # OPNsense expects a body (even empty JSON) on POST
            data = b"{}"
            headers["Content-Type"] = "application/json"

        last_exc: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
            log.debug("%s %s (attempt %d/%d)", method.upper(), url, attempt, self.retries)
            if payload is not None:
                log.debug("Request payload: %s", json.dumps(payload))
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_context) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    log.debug("Response %s (%d bytes)", resp.status, len(raw))
                    if not raw.strip():
                        return {}
                    try:
                        return json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise HttpError(f"Invalid JSON from {url}: {raw[:200]}", resp.status, raw) from exc
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                # 4xx (except 429) will not get better by retrying
                if 400 <= exc.code < 500 and exc.code != 429:
                    raise HttpError(
                        f"HTTP {exc.code} {exc.reason} for {method.upper()} {url}: {body[:300]}",
                        exc.code, body,
                    ) from exc
                last_exc = HttpError(f"HTTP {exc.code} {exc.reason} for {url}", exc.code, body)
            except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError) as exc:
                last_exc = exc
            if attempt < self.retries:
                delay = 2 ** attempt
                log.warning("Request to %s failed (%s), retrying in %ds", url, last_exc, delay)
                time.sleep(delay)

        raise HttpError(f"{method.upper()} {url} failed after {self.retries} attempts: {last_exc}")

    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, payload: Optional[Any] = None) -> Any:
        return self.request("POST", path, payload=payload)
