#!/usr/bin/env python3
"""
Keep OPNsense OpenVPN client remotes in sync with NordVPN's recommended servers.

For every OpenVPN client instance on OPNsense whose description ends with a
two-letter country code (e.g. "NordVPN NL", "nordvpn-de"), fetch NordVPN's
recommended OpenVPN servers for that country and configure up to MAX_SERVERS
(max 5) of them as the client's remote hosts.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import List, Optional

from config import Config, ConfigError
from logging_setup import setup_logging
from nordvpn import NordVPNClient
from opnsense import OpenVPNClient, OPNsenseClient

log = logging.getLogger("sync")
stop_event = threading.Event()

COUNTRY_SUFFIX_RE = re.compile(r"(?:^|[^A-Za-z])([A-Za-z]{2})\s*$")
_PENDING_IN_MEMORY: set = set()


def reconfigure_marker(cfg: Config) -> str:
    """File that records a saved-but-not-applied change, so the reconfigure is retried."""
    directory = os.path.dirname(os.path.abspath(cfg.log_file)) if cfg.log_file else "/tmp"
    return os.path.join(directory, ".reconfigure-pending")


def country_from_description(description: str) -> Optional[str]:
    match = COUNTRY_SUFFIX_RE.search(description or "")
    return match.group(1).upper() if match else None


def select_clients(opn: OPNsenseClient, cfg: Config) -> List[OpenVPNClient]:
    if cfg.opnsense_client_uuids:
        clients = []
        for uuid in cfg.opnsense_client_uuids:
            inst = opn.get_instance(uuid)
            if inst.role != "client":
                log.warning("Instance %s (%s) is not a client (role=%s); skipping",
                            uuid, inst.description, inst.role)
                continue
            clients.append(inst)
    else:
        clients = opn.list_clients()

    if cfg.opnsense_description_filter:
        pattern = re.compile(cfg.opnsense_description_filter, re.IGNORECASE)
        clients = [c for c in clients if pattern.search(c.description)]
    return clients


def sync_once(cfg: Config) -> bool:
    """Run one sync. Returns True when every selected client was handled without errors."""
    started = time.monotonic()
    log.info("=== Sync run started ===")
    opn = OPNsenseClient(
        cfg.opnsense_url, cfg.opnsense_api_key, cfg.opnsense_api_secret,
        verify_ssl=cfg.opnsense_verify_ssl, ca_bundle=cfg.opnsense_ca_bundle,
        timeout=cfg.http_timeout, retries=cfg.http_retries,
    )
    nord = NordVPNClient(cfg.nordvpn_api_url, timeout=cfg.http_timeout, retries=cfg.http_retries)

    try:
        clients = select_clients(opn, cfg)
    except Exception as exc:  # noqa: BLE001
        log.error("Could not read OpenVPN clients from OPNsense: %s", exc)
        log.debug("Details", exc_info=True)
        return False

    if not clients:
        log.warning("No matching OpenVPN client instances found on OPNsense")
        return True
    log.info("Found %d OpenVPN client(s) to process", len(clients))

    ok = True
    changed = 0
    for client in clients:
        label = f"'{client.description}' ({client.uuid})"
        try:
            code = country_from_description(client.description)
            if not code:
                log.warning("Client %s: description does not end with a 2-letter country code; skipping", label)
                continue
            country = nord.resolve_country(code)
            if not country:
                log.warning("Client %s: country code '%s' is not known to NordVPN; skipping", label, code)
                continue

            log.info("Client %s: country %s (%s, NordVPN id %s)",
                     label, code, country.get("name"), country.get("id"))
            servers = nord.recommended_servers(
                country_id=int(country["id"]),
                protocol=cfg.nordvpn_protocol,
                group=cfg.nordvpn_server_group,
                limit=cfg.max_servers,
            )
            if not servers:
                log.warning("Client %s: NordVPN returned no recommended %s servers for %s; "
                            "keeping current configuration", label, cfg.nordvpn_protocol.upper(), code)
                continue
            if len(servers) < cfg.max_servers:
                log.info("Client %s: only %d recommended server(s) available (max %d)",
                         label, len(servers), cfg.max_servers)
            for s in servers:
                log.debug("  candidate %s load=%d%% ip=%s", s.hostname, s.load, s.ip)

            desired = [f"{s.hostname}:{cfg.remote_port}" if cfg.remote_port else s.hostname for s in servers]
            if desired == client.remotes:
                log.info("Client %s: remotes already up to date (%s)", label, ", ".join(desired))
                continue

            log.info("Client %s: remotes %s -> %s", label,
                     ", ".join(client.remotes) or "<none>", ", ".join(desired))
            if cfg.dry_run:
                log.info("Client %s: DRY_RUN enabled, not applying", label)
                continue
            opn.set_remotes(client.uuid, desired)
            changed += 1
            log.info("Client %s: saved %d remote server(s)", label, len(desired))
        except Exception as exc:  # noqa: BLE001
            ok = False
            log.error("Client %s: update failed: %s", label, exc)
            log.debug("Details", exc_info=True)

    pending_file = reconfigure_marker(cfg)
    pending = os.path.exists(pending_file) or pending_file in _PENDING_IN_MEMORY
    if pending and not changed:
        log.info("A previous OpenVPN reconfigure did not complete; retrying it now")
    if (changed or pending) and not cfg.dry_run:
        try:
            opn.reconfigure()
            if changed:
                log.info("OpenVPN service reconfigured (%d client(s) changed)", changed)
            else:
                log.info("OpenVPN service reconfigured (applied previously saved changes)")
            _PENDING_IN_MEMORY.discard(pending_file)
            if os.path.exists(pending_file):
                os.remove(pending_file)
        except Exception as exc:  # noqa: BLE001
            ok = False
            log.error("Remotes are saved in OPNsense but the OpenVPN reconfigure failed, so they are "
                      "not active yet (will retry next run): %s", exc)
            log.debug("Details", exc_info=True)
            try:
                with open(pending_file, "w", encoding="utf-8") as fh:
                    fh.write(datetime.now().isoformat())
            except OSError as werr:
                log.warning("Could not write %s (%s); the retry will only happen in this process",
                            pending_file, werr)
                _PENDING_IN_MEMORY.add(pending_file)

    log.info("=== Sync run finished in %.1fs (%s) ===",
             time.monotonic() - started, "ok" if ok else "with errors")
    return ok


def next_run(times: List[tuple], now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now()
    candidates = []
    for hour, minute in times:
        at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= now:
            at += timedelta(days=1)
        candidates.append(at)
    return min(candidates)


def run_scheduler(cfg: Config) -> None:
    if cfg.run_on_startup:
        sync_once(cfg)
    while not stop_event.is_set():
        target = next_run(cfg.update_times)
        log.info("Next sync scheduled at %s", target.strftime("%Y-%m-%d %H:%M"))
        # Sleep in short steps so clock/DST changes and shutdown signals are handled promptly
        while not stop_event.is_set():
            remaining = (target - datetime.now()).total_seconds()
            if remaining <= 0:
                break
            stop_event.wait(min(remaining, 30))
        if stop_event.is_set():
            break
        try:
            sync_once(cfg)
        except Exception:  # noqa: BLE001 - never let the scheduler die
            log.exception("Unexpected error during sync")


def _handle_signal(signum, _frame):
    log.info("Received %s, shutting down", signal.Signals(signum).name)
    stop_event.set()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run a single sync and exit")
    parser.add_argument("--dry-run", action="store_true", help="show changes without applying them")
    args = parser.parse_args(argv)

    try:
        cfg = Config.from_env()
    except ConfigError as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-8s] %(message)s")
        logging.getLogger("config").critical("Invalid configuration: %s", exc)
        return 2
    if args.dry_run:
        cfg.dry_run = True

    setup_logging(cfg.log_file, cfg.log_level, cfg.console_log_level,
                  cfg.log_max_bytes, cfg.log_backup_count)
    log.info("opnsense-nordvpn-sync starting")
    log.debug("Configuration: %s", cfg.summary())

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    if args.once:
        return 0 if sync_once(cfg) else 1
    run_scheduler(cfg)
    log.info("Stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
