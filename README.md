# opnsense-nordvpn-sync

A small Docker service that keeps the **remote servers of OpenVPN clients on OPNsense** in line with
**NordVPN's recommended servers** for the client's country.

How it works, once per scheduled time:

1. Reads all OpenVPN **client** instances through the OPNsense API (`VPN > OpenVPN > Instances`).
2. Takes the two-letter country code at the **end of the instance description**
   (`NordVPN NL`, `nordvpn-de`, `VPN_SE`, …). Instances without a code are skipped. So are codes NordVPN doesn't know.
3. Asks the NordVPN API for recommended OpenVPN (UDP or TCP) servers in that country.
4. Writes **at most 5** of them (fewer if NordVPN returns fewer) to the instance's *Remote* field, then
   reconfigures the OpenVPN service. Nothing is written if the list is unchanged. If NordVPN returns
   no servers, the existing configuration is kept.

The script is plain Python 3 (standard library only, no pip dependencies).

## Requirements

* OPNsense **23.7 or newer** with the client configured under **VPN > OpenVPN > Instances**
  (the legacy "Clients" pages are not reachable through the API).
  The instance must already be fully configured for NordVPN (certificate, TLS key, credentials, etc.);
  this tool only changes the **Remote** field.
* An OPNsense user with an API key/secret (System > Access > Users > *API keys*) and **both** privileges:
  * **VPN: OpenVPN: Instances**: read the clients and save the remotes (`api/openvpn/instances/*`)
  * **Status: OpenVPN**: apply the change (`api/openvpn/service/*`, the reconfigure step)

  If the reconfigure fails, the saved remotes are not active yet. The tool keeps a marker file
  (`.reconfigure-pending` next to the log file) and retries the reconfigure on every run until it succeeds.
* Docker with the compose plugin.

## Quick start

```bash
cp .env.example .env              # put the API key + secret in here
mkdir -p logs && sudo chown 1000:1000 logs
# edit docker-compose.yml: OPNSENSE_URL, UPDATE_TIME, TZ, ...
docker compose up -d --build
docker compose logs -f
```

Run a one-off sync (e.g. to test) or a dry run that only shows what would change:

```bash
docker compose run --rm opnsense-nordvpn-sync --once --dry-run
docker compose run --rm opnsense-nordvpn-sync --once
```

## Settings (environment variables in `docker-compose.yml`)

| Variable | Default | Description |
|---|---|---|
| `OPNSENSE_URL` | *(required)* | Base URL of OPNsense, e.g. `https://192.168.1.1` |
| `OPNSENSE_API_KEY` / `OPNSENSE_API_SECRET` | *(required)* | API credentials. `*_FILE` variants are supported for Docker secrets |
| `OPNSENSE_VERIFY_SSL` | `true` | Set `false` for a self-signed certificate |
| `OPNSENSE_CA_BUNDLE` | – | Path to a CA file to trust instead of disabling verification |
| `OPNSENSE_CLIENT_UUIDS` | – | Comma-separated instance UUIDs. Empty = all client instances |
| `OPNSENSE_DESCRIPTION_FILTER` | – | Regex (case-insensitive) the description must match, e.g. `^NordVPN` |
| `NORDVPN_PROTOCOL` | `udp` | `udp` or `tcp`. Must match the instance's protocol |
| `NORDVPN_SERVER_GROUP` | `legacy_standard` | NordVPN server group filter. `none` disables it |
| `MAX_SERVERS` | `5` | Number of servers to configure (1–5) |
| `REMOTE_PORT` | – | If set, written as `host:port` (NordVPN: 1194 UDP, 443 TCP) |
| `UPDATE_TIME` | `04:00` | 24-hour `HH:MM`. Several allowed: `04:00,16:00` |
| `TZ` | `Europe/Amsterdam` | Time zone used for `UPDATE_TIME` and log timestamps |
| `RUN_ON_STARTUP` | `true` | Also sync immediately when the container starts |
| `DRY_RUN` | `false` | Log changes but don't apply them |
| `LOG_FILE` | `/logs/opnsense-nordvpn-sync.log` | Log file inside the container (`none` = console only) |
| `LOG_LEVEL` | `INFO` | File log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `CONSOLE_LOG_LEVEL` | = `LOG_LEVEL` | Level for `docker logs` |
| `LOG_MAX_SIZE` | `100MB` | Rotate when the file reaches this size |
| `LOG_BACKUP_COUNT` | `9` | Rotated files kept: `.log.1` … `.log.9` (10 files in total) |
| `HTTP_TIMEOUT` / `HTTP_RETRIES` | `30` / `3` | Per-request timeout (s) and retry attempts |

`DEBUG` adds the candidate servers with their load, every API request and payload, and stack traces on errors.

## Exit codes (`--once`)

`0` success, `1` one or more clients failed, `2` invalid configuration.

## Notes

* NordVPN's recommendations are load-based and change often, so expect the remotes to be updated
  on most runs. Each update reconfigures OpenVPN, which can briefly drop the tunnel. Schedule
  `UPDATE_TIME` at a quiet moment.
* `UK` is accepted as an alias for `GB`.
