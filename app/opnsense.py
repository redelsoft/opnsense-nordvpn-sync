"""OPNsense API client for OpenVPN instances (VPN > OpenVPN > Instances, OPNsense 23.7+)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from http_client import HttpError, JsonHttpClient

log = logging.getLogger("opnsense")


@dataclass
class OpenVPNClient:
    uuid: str
    description: str
    role: str
    enabled: bool
    remotes: List[str] = field(default_factory=list)


def _selected(value: Any) -> List[str]:
    """Decode OPNsense field values: plain strings, comma lists or option dicts."""
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, dict):
        out = []
        for key, opt in value.items():
            if isinstance(opt, dict):
                if str(opt.get("selected", "0")) in ("1", "True", "true"):
                    out.append(str(key))
            elif opt:
                out.append(str(key))
        return out
    return [str(value)]


class OPNsenseClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        api_secret: str,
        verify_ssl: bool = True,
        ca_bundle: Optional[str] = None,
        timeout: int = 30,
        retries: int = 3,
    ):
        self.http = JsonHttpClient(
            f"{base_url.rstrip('/')}/api",
            timeout=timeout,
            retries=retries,
            basic_auth=(api_key, api_secret),
            verify_ssl=verify_ssl,
            ca_bundle=ca_bundle,
        )

    # --- read -----------------------------------------------------------------
    def list_instance_uuids(self) -> List[Dict[str, Any]]:
        data = self.http.post(
            "openvpn/instances/search", {"current": 1, "rowCount": -1, "searchPhrase": ""}
        )
        rows = data.get("rows", []) if isinstance(data, dict) else []
        log.debug("OPNsense returned %d OpenVPN instance(s)", len(rows))
        return rows

    def get_instance(self, uuid: str) -> OpenVPNClient:
        data = self.http.get(f"openvpn/instances/get/{uuid}")
        inst = data.get("instance") if isinstance(data, dict) else None
        if not inst:
            raise RuntimeError(f"OpenVPN instance {uuid} not found on OPNsense")
        role = (_selected(inst.get("role")) or [""])[0].lower()
        return OpenVPNClient(
            uuid=uuid,
            description=str(inst.get("description") or ""),
            role=role,
            enabled=str(inst.get("enabled", "1")) == "1",
            remotes=_selected(inst.get("remote")),
        )

    def list_clients(self) -> List[OpenVPNClient]:
        clients = []
        for row in self.list_instance_uuids():
            uuid = row.get("uuid")
            if not uuid:
                continue
            # The search grid may show a translated label; check the real value via get()
            instance = self.get_instance(uuid)
            if instance.role == "client":
                clients.append(instance)
            else:
                log.debug("Skipping instance %s (%s): role=%s", uuid, instance.description, instance.role)
        return clients

    # --- write ----------------------------------------------------------------
    def set_remotes(self, uuid: str, remotes: List[str]) -> None:
        payload = {"instance": {"remote": ",".join(remotes)}}
        try:
            result = self.http.post(f"openvpn/instances/set/{uuid}", payload)
        except HttpError as exc:
            if exc.status == 403:
                raise RuntimeError(
                    "HTTP 403 Forbidden on openvpn/instances/set. Give the API user the "
                    "'VPN: OpenVPN: Instances' privilege (System > Access > Users)"
                ) from exc
            raise
        if not isinstance(result, dict) or result.get("result") != "saved":
            raise RuntimeError(f"OPNsense refused the update for {uuid}: {result}")

    def reconfigure(self) -> None:
        try:
            result = self.http.post("openvpn/service/reconfigure")
        except HttpError as exc:
            if exc.status == 403:
                raise RuntimeError(
                    "HTTP 403 Forbidden on openvpn/service/reconfigure. Give the API user the "
                    "'Status: OpenVPN' privilege (System > Access > Users)"
                ) from exc
            raise
        status = str(result.get("result", "")).lower() if isinstance(result, dict) else ""
        if status not in ("ok", "saved"):
            raise RuntimeError(f"OpenVPN reconfigure failed: {result}")
