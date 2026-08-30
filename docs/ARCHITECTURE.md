# Architecture

Developer notes for meraki-fw-manager. For what the tool does and how to use
it, start with the [README](../README.md).

## How it works

```mermaid
flowchart LR
    ui["Browser UI (static/)"]
    srv["server.py (127.0.0.1:8474)"]
    col[collector.py]
    pln[planner.py]
    ver[verify.py]
    data[("data/ snapshots + captures")]
    api[("Meraki Dashboard API")]

    ui <-->|"/api/*"| srv
    srv --> col
    srv --> pln
    srv --> ver
    col -->|"networks, firmware, devices"| api
    ver -->|"uplinks, ports, stacks, clients"| api
    col --> data
    ver --> data
    pln -.->|"runbook / waves.sh / plan.json"| ui
```

The server assembles the org picture from per-network reads (org-level rollup
endpoints are invisible to tag-scoped admin keys), caches it as a snapshot in
`data/`, and computes advisories over it. The planner never calls the API — it
compiles a wave plan into artifacts someone (or the Execute button, when
armed) applies. The verifier captures point-in-time network state and diffs
any two captures of the same site.

## The template problem

Firmware for a Meraki configuration template is managed per-template,
per-product: scheduling an upgrade on the template books every bound network,
and a bound network cannot be pinned to a different version. The per-network
control surface is timing only — each child network's upgrade date/time can
be rescheduled individually. Staged upgrades are unsupported on bound
networks, and the unbind/rebind escape hatch reverts firmware and forces
switch-profile re-mapping. The planner encodes exactly that split: version at
the template (manual, needs template access), timing per site (API).

### Why the version step is manual

There is no way to automate a template's firmware version through the Dashboard
API — verified against Cisco's own validated design (*Managing Meraki Firmware
Upgrades for Managed Services*):

- The only firmware-write endpoint is network-scoped: `PUT
  /networks/{networkId}/firmwareUpgrades`. There is no template-scoped firmware
  endpoint in the Dashboard API v1; Cisco's MSP guidance drives firmware by
  network tags, never through config templates.
- A template-bound network rejects a divergent version — a `toVersion` that
  differs from the template returns *"Invalid upgrade version specified."* Only
  the per-network time is writable.
- Meraki Dashboard Workflows don't change this: they orchestrate the same
  network-scoped API, not a privileged template-firmware layer.

So setting the version stays a dashboard, org-admin action, and the tool owns
the part it can reach: per-network timing and verification.

## Components

- **server.py** — stdlib HTTP server on 127.0.0.1:8474. Serves the UI and the
  `/api/*` routes (snapshot, refresh, plan, verify capture/diff, execute).
  Execute refuses unless `ALLOW_WRITES=1`. The org is auto-detected when the key
  sees exactly one; when it sees several, `GET /api/orgs` lists them and the UI
  offers a name picker (or set `MERAKI_ORG_ID` to pin one).
- **meraki_client.py** — Dashboard API v1 client. Follows the api.meraki.com →
  shard redirect without dropping the auth header, pins the shard, retries
  429s honoring `Retry-After`.
- **collector.py** — builds the org snapshot (networks with per-product
  firmware state, devices, statuses, upgrade history) plus the advisory
  engine (timezone anomalies, drift, behind-stable, unbound sites,
  idle-while-behind).
- **planner.py** — turns a wave definition into a four-phase runbook, an
  executable `waves.sh`, and a machine-readable action list.
- **verify.py** — pre/post state capture and diff, also a standalone CLI. The
  diff grades every change (critical/warn/info) into PASS / REVIEW / FAIL.
  Client keywords live in `KEYWORDS` at the top.
- **static/** — single-page vanilla-JS UI, no build step. Tabs deep-link
  (`#fleet`, `#verify`, …) and a diff is shareable via
  `?pre=<captureId>&post=<captureId>`.

## Performance

- The Meraki Dashboard API allows 10 requests per second per organization. A
  snapshot refresh is ~30 calls, a fleet-wide verify capture ~100; both run
  4-wide and finish inside a minute.
- All API calls retry on HTTP 429, honoring `Retry-After`.

## Demo data (for screenshots and development)

`docs/demo_data.py` generates a fully synthetic dataset — fictional org,
sites, serials, MACs, TEST-NET IPs — including a pre/post capture pair that
diffs to a FAIL. No real organization data is involved. Every image in the
README is rendered from it:

```bash
python3 docs/demo_data.py /tmp/demo-data
MFM_DATA_DIR=/tmp/demo-data MERAKI_API_KEY=demo PORT=8475 python3 server.py
```

`MFM_DATA_DIR` points the whole app (server, collector, verify CLI) at an
alternate data directory.

## Notes

- `data/` is gitignored — org state never leaves the machine it was captured
  on.
- Tag-scoped admin keys cannot see configuration templates via the API (404);
  the tool is built around that constraint.
- `waves.sh` exports are POSIX shell; on Windows use the runbook or the GUI.
