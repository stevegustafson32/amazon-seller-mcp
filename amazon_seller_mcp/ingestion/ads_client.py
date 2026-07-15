"""Amazon Ads API v3 HTTP client.

Ads v3 is plain REST over httpx (build spec §2). This client owns:
  - LWA access-token injection + the two required Ads headers,
  - async reporting: create report -> poll -> download gzipped JSON,
  - the single write used by the approval-gated path: update_keyword_bid.

Shared by the report pullers and by the MCP confirm_bid_change tool.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import time
from typing import Any

import httpx

from ..shared.config import ADS_HOSTS, Settings
from ..shared.lwa import LwaClient
from .ratelimit import TokenBucket

log = logging.getLogger("amazon_seller_mcp.ads")

ADS_SCOPE = "advertising::campaign_management"


class AdsApiError(RuntimeError):
    pass


class AdsClient:
    def __init__(
        self,
        *,
        lwa: LwaClient,
        client_id: str,
        profile_id: str,
        base_url: str,
        http: httpx.Client | None = None,
        limiter: TokenBucket | None = None,
    ) -> None:
        self._lwa = lwa
        self._client_id = client_id
        self._profile_id = profile_id
        self._base = base_url.rstrip("/")
        self._http = http or httpx.Client(timeout=60.0)
        # Ads v3 reporting is generous but bursty; keep one shared bucket.
        self._limiter = limiter or TokenBucket(rate=2.0, burst=5.0)

    @classmethod
    def from_settings(cls, settings: Settings) -> "AdsClient":
        lwa = LwaClient(
            client_id=settings.ads_lwa_client_id,
            client_secret=settings.ads_lwa_client_secret,
            refresh_token=settings.ads_refresh_token,
            scope=ADS_SCOPE,
        )
        return cls(
            lwa=lwa,
            client_id=settings.ads_lwa_client_id,
            profile_id=settings.ads_profile_id,
            base_url=ADS_HOSTS[settings.ads_region],
        )

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self._lwa.token()}",
            "Amazon-Advertising-API-ClientId": self._client_id,
            "Amazon-Advertising-API-Scope": self._profile_id,
            "Content-Type": "application/json",
        }
        if extra:
            h.update(extra)
        return h

    def _request(self, method: str, path: str, *, extra_headers: dict[str, str] | None = None,
                 **kwargs) -> httpx.Response:
        url = f"{self._base}{path}"
        resp = None
        for attempt in range(2):
            self._limiter.acquire()
            resp = self._http.request(method, url, headers=self._headers(extra_headers), **kwargs)
            if attempt == 0 and resp.status_code == 429:
                time.sleep(2.0)  # throttled: brief backoff, then retry
                continue
            if attempt == 0 and resp.status_code in (401, 403):
                self._lwa.force_refresh()  # token may be stale/revoked: refresh + retry once
                continue
            break
        if resp.status_code >= 400:
            raise AdsApiError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    # --- Async reporting (v3) --------------------------------------------
    def create_report(self, report_type_id: str, start_date: str, end_date: str,
                       columns: list[str], group_by: list[str], time_unit: str = "DAILY",
                       ad_product: str = "SPONSORED_PRODUCTS") -> str:
        """POST /reporting/reports — returns the reportId to poll."""
        body = {
            "name": f"{report_type_id}-{start_date}-{end_date}",
            "startDate": start_date,
            "endDate": end_date,
            "configuration": {
                "adProduct": ad_product,
                "groupBy": group_by,
                "columns": columns,
                "reportTypeId": report_type_id,
                "timeUnit": time_unit,
                "format": "GZIP_JSON",
            },
        }
        resp = self._request("POST", "/reporting/reports", content=json.dumps(body))
        return resp.json()["reportId"]

    def wait_for_report(self, report_id: str, *, poll_seconds: float = 20.0,
                        timeout_seconds: float = 900.0) -> str:
        """Poll GET /reporting/reports/{id} until COMPLETED; return the download URL."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            resp = self._request("GET", f"/reporting/reports/{report_id}")
            payload = resp.json()
            status = payload.get("status")
            if status == "COMPLETED":
                return payload["url"]
            if status in ("FAILURE", "CANCELLED"):
                raise AdsApiError(f"report {report_id} ended {status}: {payload.get('failureReason')}")
            time.sleep(poll_seconds)
        raise AdsApiError(f"report {report_id} did not complete within {timeout_seconds}s")

    def download_report(self, url: str) -> list[dict[str, Any]]:
        """Download + gunzip a completed report into a list of row dicts."""
        self._limiter.acquire()
        resp = self._http.get(url)  # pre-signed URL: no Ads headers
        if resp.status_code >= 400:
            raise AdsApiError(f"download -> {resp.status_code}")
        raw = resp.content
        try:
            data = gzip.decompress(raw)
        except (OSError, gzip.BadGzipFile):
            data = raw
        return json.loads(data.decode("utf-8"))

    def run_report(self, report_type_id: str, start_date: str, end_date: str,
                   columns: list[str], group_by: list[str], **kwargs) -> list[dict[str, Any]]:
        report_id = self.create_report(report_type_id, start_date, end_date, columns, group_by, **kwargs)
        log.info("ads report %s created (%s..%s)", report_id, start_date, end_date)
        url = self.wait_for_report(report_id)
        return self.download_report(url)

    def list_profiles(self) -> list[dict[str, Any]]:
        return self._request("GET", "/v2/profiles").json()

    @property
    def client_id(self) -> str:
        return self._client_id

    @property
    def base_url(self) -> str:
        return self._base

    # --- Write (approval-gated only) -------------------------------------
    def update_keyword_bid(self, keyword_id: str, bid: float) -> dict[str, Any]:
        """PUT /sp/keywords — the only mutating call in the system."""
        body = [{"keywordId": keyword_id, "bid": round(float(bid), 2)}]
        resp = self._request(
            "PUT", "/sp/keywords",
            content=json.dumps(body),
            extra_headers={
                "Content-Type": "application/vnd.spKeyword.v3+json",
                "Accept": "application/vnd.spKeyword.v3+json",
            },
        )
        return resp.json()

    def close(self) -> None:
        self._http.close()
        self._lwa.close()


def fetch_ads_profiles(access_token: str, client_id: str, ads_host: str,
                       http: httpx.Client | None = None) -> list[dict[str, Any]]:
    """GET /v2/profiles with a raw access token (used by the Ads OAuth helpers).

    Shared by scripts/get_ads_token.py (local) and the hosted /setup/ads-auth
    route so both render the same profile list.
    """
    client = http or httpx.Client(timeout=30.0)
    try:
        resp = client.get(
            f"{ads_host.rstrip('/')}/v2/profiles",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Amazon-Advertising-API-ClientId": client_id,
            },
        )
        resp.raise_for_status()
        return resp.json()
    finally:
        if http is None:
            client.close()
