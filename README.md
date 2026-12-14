# Trailwatch Dashboard

A local, offline hiker-tracking dashboard I built for our thesis project (two-way LoRa GPS hiker tracking) because I wanted to learn more about PHP, MariaDB, geofencing, and how a base station talks to hiker devices. It runs on my laptop with no internet. The maps are local SVG and, when prepared separately, an optional static backdrop image; the app never contacts a tile server.

I'm a Computer Engineering student, so this is a school project and not a finished product. Please read the "What works and what doesn't" part before trusting anything in here.

## What it does

- Takes hiker position packets (latitude, longitude, GPS accuracy, satellites, battery, flags) and checks each one against a safe zone I record from a real GPX track.
- Raises events for off-trail, SOS, link lost (no packet for 25 seconds), and storm turn-back, and queues one reply per packet (SOS first, then off-trail alert, then storm turn-back, then plain ACK).
- Keeps every packet, every reception (direct or through a Checkpoint), and the command timestamps, and exports them to CSV for the thesis data sheets.
- Has helper tools for the test phases in the paper: test sessions, crossings, marker checks, and position error checks.
- Keeps DEMO data and LIVE data in two separate databases so test junk can never end up in real results.

## What works and what doesn't

Works and is tested on my machine (DEMO, no hardware):

- The dashboard, API, database schema, and 16 migration files in the repository (migration 016 is pending application to existing databases).
- Full scratch suite: 581 PASS, 0 FAIL on 2026-12-09 against the disposable scratch database. This includes migration 016, PHASE4/test-site, node position provenance, and sequence-restart warning checks.
- A laptop-side serial line bridge (`tools/serial_bridge.py`) with a fake ESP32 line generator. Its own Python suite gives 93 PASS / 0 FAIL on 2026-12-09 against fake serial and local stub HTTP objects.

Not done yet:

- The firmware source was not found in this checkout, and the Android hiker phone app is not part of this folder. The radio settings above are project-reported; real radio, phone, and board behavior is NOT VERIFIED here.
- The bridge has never run on a real USB serial port. The 84 to 120 ms it logs is laptop-side only on localhost, so it is **not** a timing result for the paper.
- The safe zone currently in LIVE is not my real walked lap. Base Camp and Checkpoint coordinates are not set yet.

The dashboard does not transmit anything over LoRa. Over-the-air packet sizes and encoding belong to the firmware and are not defined here.

## What you need

- Windows with XAMPP (PHP 8.2 and MariaDB). The app uses `C:\xampp\php\php.exe`.
- Node.js, only for the JavaScript tests.
- Python 3.12 for the serial bridge, plus `pyserial` only if you use a real serial port (`--port`).

There is no frontend framework and no package manager for the app itself.

## Setup

1. Copy `config.example.php` to `config.php`. The DEMO profile points at the disposable `hiker_dashboard_test_codex` database and LIVE points at `hiker_dashboard_live`. MariaDB defaults to `DB_HOST=127.0.0.1` and `DB_PORT=3500`; set either environment variable before starting PHP to override it. Normal dashboard/LIVE connections use only that configured port. Scratch/test setup tries 3500, then 3306, then 3307, reports each failed attempt and pins setup, tests, and cleanup to the port that worked. Set a different private bridge token for each in `bridge_tokens.demo` and `bridge_tokens.live`. Bridge callers send the active profile's token in `X-Bridge-Token`. Keep `config.php` and tokens out of git and out of screenshots.
2. Create the databases (DEMO also gets the demo seed, LIVE gets the schema only):

   ```powershell
   $php = 'C:\xampp\php\php.exe'
   $env:DB_HOST = '127.0.0.1'
   $env:DB_PORT = '3500'
   & $php tools/setup_db.php --profile=demo
   & $php tools/setup_db.php --profile=live
   ```

3. Apply the migrations. There are sixteen migration files (001 to 016), each recorded with a checksum; migration 016 is not yet applied to existing databases. For LIVE, back up first using the commands below:

   ```powershell
   & $php tools/migrate_db.php --profile=demo
   ```

   For LIVE, back up first and then add the explicit switch. The runner refuses without it:

   ```powershell
   & $php tools/backup_db.php --profile=live
   & $php tools/migrate_db.php --profile=live --allow-live-schema
   ```

   Do not edit old migrations. 001 to 009 have mixed line endings and the checksum is taken from the raw bytes, so never normalize them.

4. Set the local operator password with `& $php tools/set_operator_password.php`, then sign in at `/login.php`.

## Running it

```powershell
$php = 'C:\xampp\php\php.exe'
& $php -S 127.0.0.1:8002 -t public public/router.php
```

The read-only API health URL is `http://127.0.0.1:8002/api/status`. When the database is reachable it includes `database_connected: true`, `database_host`, and `database_port`. When it is not reachable it returns HTTP 503 with `database_connected: false` and an error naming the host, port, and MariaDB connection cause. The dashboard still marks the API offline and displays only clearly labelled illustrative demo data while DEMO is active; LIVE does not substitute demo data.

Open `http://127.0.0.1:8002` (8000 also works, I just use 8002). Keep the server on `127.0.0.1`. Operator pages require a login and CSRF tokens, and the local-only guard is ON by default. Never expose this server to a LAN or the internet.

`Launch Dashboard.bat`, `Restart Dashboard.bat`, and `Stop Dashboard.bat` are shortcuts for starting and stopping the server.

## DEMO vs LIVE

`data/mode.json` picks the mode. If it is missing or invalid, the app falls back to DEMO. The badge on the dashboard shows which mode is active, and the Settings page switches modes.

- LIVE rejects anything marked demo, rehearsal, or `test_mode`. Rejections go to the ignored `data/rejections.log`.
- The simulator only runs in DEMO. Never run the tests or the simulator while the badge says LIVE.
- In LIVE, turn on **Bench session** in Settings before bench trials so the new rows are marked BENCH and left out of the research summary. Turn it off before scored field collection.
- Clearing demo data needs typing `CLEAR`, takes a DEMO backup first, and is disabled in LIVE.
- `backup_db.php` defaults to LIVE if you leave out `--profile`, so always pass it.

## Test sessions and phases

Every uplink is stamped with the active test session of the selected site. Without an active session the bridge gets HTTP 409 and nothing is stored. A session records a label, a phase (`PHASE1` to `PHASE4`, plus legacy `BENCH`), phone design (A or B), tester code, free-text test site, and test point. The four phases are: Phase 1 bench (Base Camp and Hiker Node side by side); Phase 2 PUP oval; Phase 3 PUP campus walk with the SIM removed; Phase 4 La Mesa Eco Park, Quezon City (planned, SIM removed). Starting a new session closes the previous one for that selected database site. Duplicate sequences remain deduplicated per site, hiker, session, and sequence. After every hiker reboot, start a new session; the dashboard also warns when it sees a large backward sequence jump.

Phase helpers I built for the paper:

- **Packet annotations** (Phase 1): mark packets as intended INSIDE or OUTSIDE and see whether the stored classification matched.
- **Crossings** (Phase 2 and 3): start, re-entry, and end buttons, with reference packet, outside count, flips, reports after re-entry, and return-to-safe time computed from packet times. Alert latency and the phone observations are typed in by hand.
- **Marker checks** (Phase 2): average the valid fixes in a window and classify that average against the zone.
- **Position error checks** (Phase 2): average two 10 second pauses (inside and outside marker) and compare the phone distance with the tape distance I measure on the ground. The result is signed error, with mean signed, mean absolute, and largest absolute shown as separate lines.

A valid fix means accuracy of 10 m or better and at least 5 satellites. Times in the API and CSV are naive UTC strings. Packet `received_at` only has one-second precision.

## Safe zones and GPX

Mt. Balagbag GPX content is sample material, not the current test site.

Record a GPX track with a phone app (I use OsmAnd) while walking the corridor, then open `/safe-zone`, choose the file locally, preview the corridor, and save it after checking it. Nothing is uploaded anywhere.

- The margin is per side (5 to 50 m, default 10 m, with a warning below 10 m).
- A closed loop becomes an outer and an inner ring, so the corridor is safe and the middle of the loop is OUTSIDE. If the preview shows the middle as safe, it is not saved.
- Tracks over 250 points are simplified in the browser (Douglas-Peucker) and the preview shows the point count and the largest deviation.
- Points exactly on the boundary count as INSIDE.
- Every save is a new version. This is generated geometry, not a survey.

Only operator-supplied coordinates are in the site config, and they are marked UNSURVEYED. Real Base Camp and Checkpoint coordinates are entered in Settings and marked verified only after checking them on site. Settings records whether node coordinates were typed manually or filled from this laptop’s browser location, including the reported accuracy; readings worse than 50 m show a warning. The browser location never saves or marks coordinates verified by itself. The GPX file `data/gpx/Balagbag.gpx` is a sample, not the test site.

### Optional offline vector backdrop

The safe-zone editor can show a local OpenStreetMap vector extract at `public/assets/maps/<site-id>.geojson` with matching bounds in `<site-id>.json`. The SVG is display-only; it does not change saved coordinates or corridor geometry, and the app never contacts a map server. Run `python tools/make_map_extract.py --site-id pup` to make one small extract around the raw PUP GPX tracks (40 m padding). Phase 1 bench uses the ITECH demo map generated with `python tools/make_map_extract.py --site-id pup_itech --gpx "data/gpx/2026-12-11_16-15_Fri-ITECH-DEMO.gpx"` (150 m padding by default). Phase 3 “PUP campus walk” uses the existing main PUP map extract, which covers the Phase 3 Inner GPX area. Phase 1 still has no configured site center. Extract generation makes one Overpass data request with at most one retry and refuses an area over 1 km by 1 km. For a manual export from openstreetmap.org, choose Export > Manually select a different area, save as `tmp/pup.osm`, then run `python tools/make_map_extract.py --site-id pup --input tmp/pup.osm --out public/assets/maps`. The extract is limited to 300 KB. Give visible credit to © OpenStreetMap contributors and note the Open Database License (ODbL). This is a small one-time data extraction, not a tile download or bulk map download.

## Serial bridge (no hardware needed to try it)

Current project notes specify an SX1278 (Ra-02) at 433 MHz, SF10 and 17 dBm, with hiker uplinks every 9 to 10 seconds. The base USB serial link is specified at 115200 baud. These are project-reported settings only: no `firmware/` directory or `.ino` source was present in this checkout when checked, and no real-board behavior is verified here.

`tools/serial_bridge.py` reads text lines from the ESP32 over USB (or from stdin), posts each one to the bridge API, and writes one reply line back. `tools/fake_esp32.py` prints fake lines so I can test without boards. This line format is only for the USB link between the Base Camp ESP32 and the laptop. It is **not** the over-the-air packet.

Uplink line, ESP32 to laptop:

```
U,node_id,sequence,latitude,longitude,accuracy_m,satellites,battery,flags,path[,rssi_dbm[,snr_db[,checkpoint_id[,checkpoint_rssi_dbm[,relay_hop_delay_ms]]]]]
```

- `flags` is five 0/1 characters in this order: link_lost, low_battery, emergency, turn_back_received, test_mode.
- `path` is `DIRECT` or `CHECKPOINT_RELAY`.
- Example: `U,H1,1042,14.825014,121.1801059,7.5,7,84,00001,DIRECT,-92,8.5`

Downlink line, laptop to ESP32:

```
D,node_id,sequence_answered,command_type
```

The command types are `ACK`, `OFF_TRAIL_ALERT`, `SOS_ACK`, and `STORM_TURN_BACK`.

The bridge reads the bridge token from the environment variable `TRAILWATCH_BRIDGE_TOKEN` and never prints it. It only accepts loopback `http://` URLs. Run `python tools\serial_bridge.py --help` for the options. The base USB baud rate is specified as 115200 in the current project notes; the real firmware link remains NOT VERIFIED here.

A DEMO run needs an active test session first:

```powershell
python tools\fake_esp32.py | python tools\serial_bridge.py --stdin
```

Windows PowerShell puts a BOM at the start of piped text, so the bridge reads stdin as `utf-8-sig`. A real serial port does not send one.

### Launching the serial bridge

On the first run, `Launch Bridge.bat` creates `data/bridge.json` from `data/bridge.example.json`. The example leaves `base_url` unset, so the launcher uses the dashboard port saved by `Launch Dashboard.bat`; start the dashboard first if no saved port is available. Each interactive run lists serial ports and always asks you to choose a numbered entry; it never selects the saved port or a USB adapter automatically. The saved port is marked `(last used)` as a hint only. Your choice is saved back to `data/bridge.json` while preserving the baud and URL. Before starting, it briefly opens and closes the port. If Windows reports an access error, it looks only for existing `serial_bridge.py` Python processes, `serial-monitor`, and Arduino IDE processes, and asks separately before closing any group. Closing Arduino IDE may lose unsaved sketch changes. Unknown port holders cannot be detected; if the port remains busy, unplug and reconnect the ESP32, then choose again. Run `Launch Bridge.bat COM7` to explicitly use a present port without the menu, or `Launch Bridge.bat -NoPrompt` for scripts (it uses the saved port and requires it to be present; it never closes processes). The local `bridge.json` is git-ignored. The launcher reads the active DEMO/LIVE bridge token without displaying it, prints the selected mode, and asks you to type `LIVE` after showing the chosen port before starting in LIVE mode. Use `Launch Bridge.bat --list-ports` to list detected ports, or pass options such as `--baud 115200 --base-url http://127.0.0.1:8000/api` to override the file. The firmware owner must confirm the baud rate before hardware use.

## Simulator

`tools/simulate_hikers.php` posts logical packets to the bridge API in DEMO only. It does not simulate radio hardware.

```powershell
$php = 'C:\xampp\php\php.exe'
& $php tools/simulate_hikers.php --scenario=normal_walk --base-url=http://127.0.0.1:8002/api
& $php tools/simulate_hikers.php --scenario=relay_via_checkpoint --base-url=http://127.0.0.1:8002/api
& $php tools/simulate_hikers.php --gpx=.\trail.gpx --speed=2 --base-url=http://127.0.0.1:8002/api
```

Always pass `--base-url` (the default port is 8000). Scenarios live in `tools/scenarios/`: normal walk, drift off trail, hiker silent, duplicate receptions, out-of-order, SOS, storm turn-back received, relay via Checkpoint, and reply lifecycle. Two more are built into the PHP file: `phase1_replay` and `return_to_safe`. The simulator restarts sequence numbers at 1 on every run, so use one run per session or the second run is flagged as duplicates.

## Backups and data safety

`tools/backup_db.php` uses XAMPP's `mysqldump.exe` and writes a new SQL dump under `backups/<UTC timestamp>/`. It never overwrites an old one. It prints `Backup complete: ...` when it works. Back up LIVE before field use and before any schema change. The `backups/` folder is git-ignored.

`tools/live_check.php` (also on the Settings page in LIVE) is a read-only checklist: database reachable, table integrity, migration checksums, tokens (not shown), site and node registry, flagged rows, local-only guard, and backup age. An empty LIVE database is expected to fail the field setup checks until I set up the site.

## Tests

```powershell
$php = 'C:\xampp\php\php.exe'
& $php tests/run_scratch_suite.php 2>&1
python tests\serial_bridge_test.py
```

- The suite creates and drops its own `hiker_dashboard_scratch_*` databases and never touches `hiker_dashboard_live`. Run it only while the badge says DEMO and MariaDB is healthy, and only once at a time (it takes several minutes).
- Keep the `2>&1`. FAIL lines go to stderr, and without it a failed file can hide behind a count of 0 FAIL.
- Count lines starting with `PASS` and `FAIL`, and search case-sensitively for `FAILED`. A case-insensitive search matches PASS lines whose test names contain "failed".
- The Python bridge tests are separate and are not part of the PHP suite count.
- `tests/test-preflight.js` is a safety helper loaded by other tests. Running it alone in LIVE mode is expected to refuse.

## API

Everything returns JSON except the CSV exports. Operator routes need the local login and a CSRF token on writes. Bridge routes need `X-Bridge-Token`. `GET /api/safe-zone` also accepts a valid bridge token, so anyone holding the LIVE token can read the polygon.

- Read: `GET /api/status`, `/api/hikers`, `/api/hikers/{node_id}/latest`, `/api/positions/latest`, `/api/events`, `/api/logs/packets`, `/api/safe-zone`, `/api/sites`, `/api/network-nodes`, `/api/reference-points`, `/api/research/summary`, `/api/test-sessions/active`, `/api/settings/phase-mode`, `/api/clock-check`, `/api/live-check`
- Crossings: `GET /api/crossings?session_id=`, `GET /api/crossings/{id}`, `POST /api/crossings/start`, `POST /api/crossings/{id}/reentry`, `POST /api/crossings/{id}/end`, `PUT /api/crossings/{id}`
- Checks: `GET` and `POST /api/marker-checks`, `GET` and `POST /api/position-errors`
- Settings and registry: `POST /api/settings/site`, `POST /api/settings/phase-mode`, `POST /api/test-sessions/start`, `PUT /api/safe-zone`, hiker, network node, reference point, and site location create and update routes, plus `POST /api/events/{id}/resolve`
- Storm: `POST /api/commands/storm-turn-back`, `GET /api/commands/storm-turn-back/active`
- Bridge: `POST /api/bridge/ingest`, `POST /api/bridge/status`, `POST /api/bridge/validate` (dry run, nothing saved), `GET /api/commands/pending`, `POST /api/commands/{id}/status`
- CSV: `GET /api/export.csv?type=` with `packets`, `events`, `crossings`, `marker_checks`, or `position_errors` (the last three also need `session_id`). Each row has a source label: DEMO, REHEARSAL, TEST, BENCH, or REAL.

Bridge errors: 400 for a bad field or unknown hiker or base, 401 for a bad token, 409 when there is no active session, 422 when LIVE rejects a demo or test packet. A duplicate sequence returns 201 with `duplicate: true`; ordinary duplicates have no command, while a duplicate with emergency set returns `SOS_ACK` without adding another packet or emergency event. The bridge sends `base_id` in the reception, not in the uplink.

## Project layout

- `public/` - pages, API router, JavaScript, CSS
- `src/` - database connection, geofence, operator auth, API service
- `sql/` - schema, demo seed, ordered migrations
- `tools/` - setup, migrate, backup, live check, simulator, serial bridge, fake ESP32
- `tests/` - PHP, JavaScript, PowerShell, and Python tests
- `config/sites.php` - default site registry (coordinates marked UNSURVEYED)
- `docs/` - project status, Chapter 4 data notes, phone link notes, loop corridors

For the current detailed state of the project, see `docs/PROJECT_STATUS.md`. If this README and that file disagree, trust the status file and the code.

## Notes

- The alarm is an on-screen alert only. No sounder or physical alarm has been checked.
- Command timestamps stop at the bridge's "sent" report, so they do not prove the hiker received anything. The 2 s downlink window and separate 15 s phone-side warning are not judged by the dashboard.
- The paper is a reference and I did not change it. Where the code and the paper differ, the difference is noted in `docs/PROJECT_STATUS.md`.
