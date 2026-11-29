"""NordVPN public API: country lookup and recommended OpenVPN servers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

from http_client import JsonHttpClient

log = logging.getLogger("nordvpn")

# Common codes people use that differ from ISO 3166-1 alpha-2 as used by NordVPN
COUNTRY_ALIASES = {"UK": "GB", "EL": "GR"}


@dataclass
class NordServer:
    hostname: str
    load: int
    ip: str
    name: str


class NordVPNClient:
    def __init__(self, base_url: str, timeout: int = 30, retries: int = 3):
        self.http = JsonHttpClient(base_url, timeout=timeout, retries=retries)
        self._countries: Optional[Dict[str, dict]] = None

    def countries(self) -> Dict[str, dict]:
        """Return {ISO code: country dict}, cached for the lifetime of one sync run."""
        if self._countries is None:
            data = self.http.get("servers/countries")
            self._countries = {
                str(c.get("code", "")).upper(): c for c in data if isinstance(c, dict) and c.get("code")
            }
            log.debug("Loaded %d NordVPN countries", len(self._countries))
        return self._countries

    def resolve_country(self, code: str) -> Optional[dict]:
        code = code.upper()
        code = COUNTRY_ALIASES.get(code, code)
        return self.countries().get(code)

    def recommended_servers(
        self,
        country_id: int,
        protocol: str = "udp",
        group: Optional[str] = "legacy_standard",
        limit: int = 5,
    ) -> List[NordServer]:
        technology = f"openvpn_{protocol}"
        params = {
            "filters[country_id]": country_id,
            "filters[servers_technologies][identifier]": technology,
            "limit": limit,
        }
        if group:
            params["filters[servers_groups][identifier]"] = group

        data = self.http.get("servers/recommendations", params=params)
        if not isinstance(data, list):
            raise RuntimeError(f"Unexpected NordVPN response (expected a list): {str(data)[:200]}")

        servers: List[NordServer] = []
        seen = set()
        for item in data:
            hostname = item.get("hostname")
            if not hostname or hostname in seen:
                continue
            if item.get("status") not in (None, "online"):
                log.debug("Skipping %s: status=%s", hostname, item.get("status"))
                continue
            if not _supports_technology(item, technology):
                log.debug("Skipping %s: %s not online/supported", hostname, technology)
                continue
            seen.add(hostname)
            servers.append(
                NordServer(
                    hostname=hostname,
                    load=int(item.get("load") or 0),
                    ip=str(item.get("station") or ""),
                    name=str(item.get("name") or hostname),
                )
            )
        servers.sort(key=lambda s: s.load)  # API already sorts; keep it deterministic
        return servers[:limit]


def _supports_technology(item: dict, technology: str) -> bool:
    techs = item.get("technologies")
    if not techs:  # field not returned -> trust the API filter
        return True
    for tech in techs:
        if tech.get("identifier") == technology:
            status = (tech.get("pivot") or {}).get("status", "online")
            return status == "online"
    return False
