# meraki-fw-manager

[![Latest release](https://img.shields.io/badge/release-v1.0.0-blue)](https://github.com/rtravellin/meraki-fw-manager/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python 3.8+, stdlib only](https://img.shields.io/badge/python-3.8%2B%20stdlib%20only-blue)

Upgrade a fleet of Cisco Meraki sites without surprises. See where every
site stands, plan the upgrade in safe waves, watch it happen live, and prove
nothing broke afterwards — down to a single camera that didn't come back on.
Runs on your own machine, read-only by default.

**[▶ Try the live demo](https://rtravellin.github.io/meraki-fw-manager/demo/)** &nbsp;·&nbsp; **[Visual walkthrough](https://rtravellin.github.io/meraki-fw-manager/walkthrough.html)**
— click around the real app on synthetic data, or read the five screens below.
Both are served from this repo via GitHub Pages.

![Tour: fleet, advisories, planner, live monitor, and a failed verification](docs/tour.gif)

## The problem it solves

Picture a fleet of sites. Their firewalls, switches, Wi-Fi, and cameras all run
off **one** Cisco Meraki template — so they upgrade **together**, in a single
overnight window. That uniformity is the whole point, and the whole trap:

- **All or nothing.** Scheduling the upgrade books every site at once. You
  can't quietly send it to one site first and watch — Meraki won't let a single
  site run a different version.
- **4 AM isn't 4 AM.** A site left on the wrong timezone — say GMT when it's
  somewhere else — fires its "Friday 4 AM" window in *that* zone, not its own,
  so the "off-hours" window can land in the middle of a working day.
- **The quiet failures.** The switch always comes back. The PoE camera on the
  ceiling and the digital-signage player don't always — and nothing pages
  you when they don't. That's the risk that actually matters.

This tool is how you **see it, plan it, watch it, and prove it.**

## What it does

### 1 · See where every site stands

One screen shows every site and every product line — firewalls, switches,
access points, cameras — what version each runs, what's available, and when its
upgrade window is. Amber means a site is behind; a clock marks one that already
has an upgrade booked.

![The fleet matrix](docs/fleet.png)

### 2 · Catch the landmines before upgrade night

It reads the whole fleet and flags what a human should fix *first* — headlined by
the sites whose clock would make that 4 AM window land during business hours,
named site by site.

![Advisories, including the GMT-timezone trap](docs/advisories.png)

### 3 · Plan it in waves, get a runbook

Put one canary site in wave one and the rest behind it. Out comes a
step-by-step runbook, an executable script, and the exact schedule changes —
ready to paste into a change ticket. It even warns you when a site you picked
already has an upgrade scheduled.

![The planner with a generated runbook](docs/planner.png)

### 4 · Watch it happen, live

During the window, one screen shows who's done, who's mid-upgrade, and who
failed — instead of refreshing the Meraki dashboard and hoping.

![The live upgrade monitor](docs/history-live.png)

### 5 · Prove nothing broke

Snapshot a site before the window and again after, then compare. Every switch
port, both WAN links, PoE, switch stacks, and every wired client — with cameras
and signage players (Verkada, BrightSign) tracked by name. One word tells you if
it's safe: **PASS**, **REVIEW**, or **FAIL**.

![A failed verification: a down port, lost PoE, and a missing camera](docs/verify-diff.png)

And it can do the boring parts for you: an **auto-verify** run captures the
baseline, waits for the upgrade to settle, captures again, and reports a verdict
per site — hands-off. If one went wrong, **roll a site back** to its previous
version in a click, inside Meraki's 14-day window.

![Automated verify and one-click rollback](docs/verify-auto.png)

## The one manual step

There's exactly one thing this tool doesn't touch: picking the firmware version
and scheduling it on the template. Meraki only allows that from the dashboard, at
the org-admin level ([here's why, verified against Cisco's own
design](docs/ARCHITECTURE.md#why-the-version-step-is-manual)) — a level this
tool's account never has. So the version decision is a handoff to
whoever holds org admin; the tool owns everything around it — seeing the fleet,
planning the timing, watching the window, and proving the result.

## Get started

You need **Python 3** (on Windows: Microsoft Store "Python 3.12" or `winget
install Python.Python.3.12`; already installed on macOS/Linux, no packages
needed) and **your Meraki API key** (Dashboard > your profile > API access >
Generate; it inherits your own dashboard permissions).

### Windows — one line

In PowerShell:

```powershell
irm https://raw.githubusercontent.com/rtravellin/meraki-fw-manager/main/install.ps1 | iex
```

That installs the latest release to `~\meraki-fw-manager` (re-run any time to
upgrade in place — your captured data is left untouched). Then run `run.ps1`: it
asks for your key and opens the browser at http://127.0.0.1:8474/.

Prefer not to pipe a script? Download the zip from the
[latest release](https://github.com/rtravellin/meraki-fw-manager/releases/latest),
extract it, and run `run.ps1`.

### macOS / Linux

```bash
MERAKI_API_KEY=<your key> python3 server.py
```

then open http://127.0.0.1:8474/. The first load reads your whole organization
(about 30 seconds); after that it's instant.

### Just want to look around?

[**Try it in your browser**](https://rtravellin.github.io/meraki-fw-manager/demo/) —
nothing to install. Or run demo mode locally — a fully synthetic fleet, no
Dashboard and no key needed:

```bash
python3 docs/demo_data.py /tmp/demo-data
MFM_DATA_DIR=/tmp/demo-data MERAKI_API_KEY=demo PORT=8475 python3 server.py
```

## Upgrade day, step by step

1. **Before the window** — Verify tab: pick the sites in tonight's wave,
   label `pre`, **Capture state now**. (Or let auto-verify handle the pre/post
   capture and compare for you.)
2. **Run the upgrade** — per your plan from the Planner tab. Watch the **live
   monitor** on the History tab as devices report in.
3. **After devices settle** (~15–30 min) — capture again as `post`, select the
   two captures, **Compare**.
4. **Read the verdict.** PASS means every port, uplink, and client is back and
   the new firmware is confirmed. Anything critical — a down port, a camera that
   didn't return, a WAN link on backup — is listed by name, before → after. If
   it's bad, roll the site back from the Verify tab.

The comparison is shareable: the page URL after a compare links straight to that
verdict.

## Settings

| Variable | What it does |
|---|---|
| `MERAKI_API_KEY` | Your Dashboard API key (required; use `demo` for demo mode) |
| `MERAKI_ORG_ID` | Optional — pin one org up front; otherwise, when the key sees several, the app lets you pick one by name (and switch any time) |
| `PORT` | Listen port (default `8474`) |
| `ALLOW_WRITES` | `1` enables Execute and Rollback; otherwise the app never writes |

To watch for different client types in verifications, edit the `KEYWORDS`
list at the top of `verify.py`.

## Safety

Everything runs on your machine: the server only listens on 127.0.0.1, rejects
requests that don't come from your own browser, and only talks to the Meraki
Dashboard API. With a read-only key everything works except Execute and
Rollback, and plans export as runbook/script files for change control. Enabling
writes takes a deliberate `ALLOW_WRITES=1` at launch, and even then the only
writes are the schedule changes (or a rollback) from the plan on screen,
confirmed first.

## For developers

Design, components, and the Meraki template-firmware problem this tool works
around — including why the version step can't be automated:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). All README media is rendered from a
synthetic demo dataset (`docs/demo_data.py`) — no real organization data appears
in this repository.

Run the tests (standard-library `unittest`, no packages, no live Dashboard):

```bash
python3 -m unittest discover -s tests
```

They cover the diff engine, advisory and rollup logic, plan/runbook
generation, upgrade-completion detection, capture-id validation, the redirect
host allow-list, and pagination — plus an in-process check of the server's
loopback/CSRF guards and write-gating.

## License

MIT

## Credits

Written and maintained by Richard Travellin.
