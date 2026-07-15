"""SP-API HTTP client (LWA-only auth; no AWS SigV4).

Amazon retired IAM/SigV4 signing for SP-API — a valid LWA access token in the
``x-amz-access-token`` header is sufficient. This client covers the three call
shapes the ingestion modules use: the Reports API, Data Kiosk (GraphQL), and the
synchronous Product Pricing endpoints. One shared token bucket per process.
"""

from __future__ import annotations

import gzip
import io
import logging
import time
from typing import Any

import httpx

from ..shared.config import Settings
from ..shared.lwa import LwaClient
from .ratelimit import TokenBucket

log = logging.getLogger("amazon_seller_mcp.spapi")

REPORTS_PATH = "/reports/2021-06-30"
KIOSK_PATH = "/dataKiosk/2023-11-15"
PRICING_PATH = "/products/pricing/v0"


class SpApiError(RuntimeError):
    pass


class SpApiClient:
    def __init__(self, *, lwa: LwaClient, host: str, marketplace_id: str,
                 http: httpx.Client | None = None, limiter: TokenBucket | None = None) -> None:
        self._lwa = lwa
        self._host = host.rstrip("/")
        self.marketplace_id = marketplace_id
        self._http = http or httpx.Client(timeout=60.0)
        self._limiter = limiter or TokenBucket(rate=1.0, burst=5.0)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SpApiClient":
        lwa = LwaClient(
            client_id=settings.spapi_lwa_client_id,
            client_secret=settings.spapi_lwa_client_secret,
            refresh_token=settings.spapi_refresh_token,
        )
        return cls(lwa=lwa, host=settings.spapi_host, marketplace_id=settings.spapi_marketplace_id)

    def _request(self, method: str, path: str, *, extra_headers: dict | None = None,
                 **kwargs) -> httpx.Response:
        url = f"{self._host}{path}"
        resp = None
        for attempt in range(2):
            self._limiter.acquire()
            headers = {"x-amz-access-token": self._lwa.token(), "Content-Type": "application/json"}
            headers.update(extra_headers or {})
            resp = self._http.request(method, url, headers=headers, **kwargs)
            if attempt == 0 and resp.status_code == 429:
                time.sleep(2.0)  # throttled: brief backoff, then retry
                continue
            if attempt == 0 and resp.status_code in (401, 403):
                self._lwa.force_refresh()  # stale/revoked token: refresh + retry once
                continue
            break
        if resp.status_code >= 400:
            raise SpApiError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    # --- Reports API ------------------------------------------------------
    def create_report(self, report_type: str, start: str, end: str,
                      report_options: dict[str, str] | None = None) -> str:
        body: dict[str, Any] = {
            "reportType": report_type,
            "marketplaceIds": [self.marketplace_id],
            "dataStartTime": f"{start}T00:00:00Z",
            "dataEndTime": f"{end}T23:59:59Z",
        }
        if report_options:
            body["reportOptions"] = report_options
        return self._request("POST", f"{REPORTS_PATH}/reports", json=body).json()["reportId"]

    def wait_for_report(self, report_id: str, *, poll_seconds: float = 20.0,
                        timeout_seconds: float = 900.0) -> str:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            payload = self._request("GET", f"{REPORTS_PATH}/reports/{report_id}").json()
            status = payload.get("processingStatus")
            if status == "DONE":
                return payload["reportDocumentId"]
            if status in ("CANCELLED", "FATAL"):
                raise SpApiError(f"report {report_id} ended {status}")
            time.sleep(poll_seconds)
        raise SpApiError(f"report {report_id} timed out")

    def download_document(self, document_id: str) -> str:
        meta = self._request("GET", f"{REPORTS_PATH}/documents/{document_id}").json()
        self._limiter.acquire()
        raw = self._http.get(meta["url"]).content
        if meta.get("compressionAlgorithm") == "GZIP":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")

    def run_flat_file_report(self, report_type: str, start: str, end: str,
                             report_options: dict[str, str] | None = None) -> list[dict[str, str]]:
        report_id = self.create_report(report_type, start, end, report_options)
        log.info("sp report %s created (%s)", report_id, report_type)
        doc_id = self.wait_for_report(report_id)
        text = self.download_document(doc_id)
        return list(parse_tsv(text))

    # --- Data Kiosk (GraphQL) --------------------------------------------
    def run_kiosk_query(self, query: str, *, poll_seconds: float = 20.0,
                        timeout_seconds: float = 900.0) -> list[dict[str, Any]]:
        import json as _json

        query_id = self._request("POST", f"{KIOSK_PATH}/queries", json={"query": query}).json()["queryId"]
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            payload = self._request("GET", f"{KIOSK_PATH}/queries/{query_id}").json()
            status = payload.get("processingStatus")
            if status == "DONE":
                doc_id = payload.get("dataDocumentId")
                if not doc_id:  # DONE with no rows
                    return []
                meta = self._request("GET", f"{KIOSK_PATH}/documents/{doc_id}").json()
                self._limiter.acquire()
                raw = self._http.get(meta["url"]).content
                if meta.get("compressionAlgorithm") == "GZIP":
                    raw = gzip.decompress(raw)
                return [_json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
            if status in ("CANCELLED", "FATAL"):
                raise SpApiError(f"kiosk query {query_id} ended {status}")
            time.sleep(poll_seconds)
        raise SpApiError(f"kiosk query {query_id} timed out")

    # --- Product Pricing (sync) ------------------------------------------
    def get_item_offers(self, asin: str, condition: str = "New") -> dict[str, Any]:
        return self._request(
            "GET", f"{PRICING_PATH}/items/{asin}/offers",
            params={"MarketplaceId": self.marketplace_id, "ItemCondition": condition},
        ).json()

    def get_competitive_pricing(self, asins: list[str]) -> dict[str, Any]:
        return self._request(
            "GET", f"{PRICING_PATH}/competitivePrice",
            params={"MarketplaceId": self.marketplace_id, "Asins": ",".join(asins), "ItemType": "Asin"},
        ).json()

    def close(self) -> None:
        self._http.close()
        self._lwa.close()


def parse_tsv(text: str):
    """Yield dict rows from an Amazon flat-file (tab-separated) report."""
    lines = text.splitlines()
    if not lines:
        return
    header = lines[0].split("\t")
    for line in lines[1:]:
        if not line.strip():
            continue
        values = line.split("\t")
        yield dict(zip(header, values))
