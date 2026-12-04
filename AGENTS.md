# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, OpenCode, …) working in this repository.

## Project Overview

Custom Home Assistant integration (installed via HACS) that pulls the latest MeteoSwiss
"Radar precipitation" composite (HDF5) from the free MeteoSwiss open data API every 5 minutes,
and reports whether it is raining around the user's home location.

Entities exposed (one device, `has_entity_name`):

- `binary_sensor.*` **Rain** — rain detected within the configured radius (`true`/`false`)
- `sensor.*` **Distance** — distance in km to the nearest rain (grid-based, 1 cell ≈ 1 km)
- `sensor.*` **Last Radar Image** — timestamp of the radar image currently in use

Data source: `https://data.geo.admin.ch/ch.meteoschweiz.ogd-radar-precip/YYYYMMDD-ch/rzcYYDDDHHMM<KK>.001.h5`
(a new radar composite is published every 5 minutes, with a delay of up to a few minutes).
The two-letter `KK` code (`vl`/`ul`) depends on which radar stations were used for the
composite and MeteoSwiss has changed it without notice (vl → ul on 2026-12-04), so the
downloader tries known suffixes and walks back in time instead of hard-coding one filename.

The integration is Switzerland-only (`"country": ["CH"]` in `hacs.json`). It requires the
user to have set their location in Home Assistant (`hass.config` latitude/longitude are
used in the config flow). No API key or auth is needed — the data service is open.

## Repository Layout

```
custom_components/meteoswiss_rain_radar/    # the integration
  __init__.py            # async_setup_entry / async_unload_entry, coordinator lifecycle
  manifest.json          # HA manifest: domain, requirements, version, iot_class=cloud_polling
  const.py               # DOMAIN, PLATFORMS, defaults, CONF_* keys, API base URL, VERSION
  config_flow.py         # user flow (radius + threshold; lat/lon captured from hass.config) + options flow
  coordinator.py         # MeteoSwissRainRadarCoordinator: scheduling + data pipeline
  radar_downloader.py    # RadarDownloader: HEAD check + GET via HA's shared aiohttp session
  radar.py               # RadarData: h5 parsing (h5py/numpy), builds boolean rain_mask
  geo.py                 # wgs84_to_grid(): WGS84 -> CH1903+ (EPSG:2056) via pyproj
  detector.py            # RainDetector: nearest wet cell within radius
  models.py              # RadarResult dataclass (coordinator payload)
  entity.py              # CoordinatorEntity base with device_info
  sensor.py              # Distance + Last Radar Image sensors
  binary_sensor.py       # Rain binary sensor
  brand/                 # HACS branding images
tests/
  test_coordinator.py    # scheduling + _async_update_data (hass + freezer fixtures)
  test_radar_data.py     # h5 parsing, uses in-memory fake h5 files
  test_radar_downloader.py # URL building + mocked HTTP (aioclient_mock)
.github/workflows/tests.yml   # CI: ruff, pytest, hassfest, HACS validation
hacs.json                # HACS metadata
pyproject.toml           # project metadata + [tool.ruff] + [tool.pytest] config
requirements_test.txt    # test/lint deps + runtime deps of the integration
```

## Architecture / Data Flow

The data pipeline per refresh (driven by `coordinator._async_update_data`):

1. `_expected_timestamp()` floors "now" to the last 5-minute mark → that is which radar
   file the current half-hour cycle *should* contain.
2. `RadarDownloader.find_available_radar(timestamp)` — the file for the expected mark may
   be unpublished (publication delay) or published under a different product suffix, so the
   known suffixes (`PRECIP_SUFFIXES`, tried in order: `ul`, `vl`) are probed via HTTP
   `HEAD` at the expected timestamp and then at each of the previous `WALKBACK_MAX_STEPS`
   (6) 5-minute steps. Returns the newest `(timestamp, suffix)` pair found, or `None`.
3. If nothing was found:
   - reschedule a retry in 15 s (`_schedule_next_update(retry=True)`), and
   - if we already have data, silently return the previous `RadarResult` (keeps entities
     available — deliberate behavior, see "Gotchas"); only raise `UpdateFailed` when we
     have never succeeded.
4. `RadarDownloader.fetch_radar(timestamp, suffix)` — HTTP `GET` → `BytesIO`.
   (If step 2 fell back to an older file, an info log records the substitute.)
5. `RadarData.from_bytes(bytes, threshold)` — reads `dataset1/data1/data` (reflectivity),
   converts the `where/UL_lat, UL_lon` corner to LV95 grid coordinates, and builds
   `rain_mask = values > threshold` (strict `>`!).
6. `RainDetector.detect(radar, lat, lon, radius_km)` — converts home position to the same
   LV95 grid, scans a disk of `ceil(radius_km)` cells around it, returns
   `(rain: bool, distance_km: float | None)`.

   Steps 5 and 6 are CPU-bound (h5py decode, numpy mask, Python loops) and run via
   `await hass.async_add_executor_job(...)` — never call them directly on the event loop.
7. Result stored in `RadarResult` (models.py) and the next 5-minute update is scheduled.

Scheduling quirk: instead of the standard `update_interval`, the coordinator schedules an
`async_track_point_in_utc_time` callback for `next 5-minute mark + 50 s` (handles the
hour rollover at minute 57–59). `_async_update_data` re-arms that schedule in a
`finally` block (15 s retry after any failure, next 5-minute mark after success) so a
transient network error can never stop the update loop. Do not replace this with a plain
polling interval without understanding the retry logic above.

`__init__.py` wires it up: creates the coordinator, stores it in `hass.data[DOMAIN]`
*and* `entry.runtime_data`, forwards platform setups. If the first refresh fails, the
raised `ConfigEntryNotReady` is deliberately swallowed: the entry still comes up
(entities show as unavailable) and the coordinator's retry loop fills them in once data
is reachable. Do not re-raise it. On unload the platforms are unloaded *after*
`coordinator.stop()` (which removes the time listener; the aiohttp session is
owned by Home Assistant and needs no closing) — keep that order.

## Development Setup

Requires Python ≥ 3.13 (the pinned test environment uses HA 2026.2, which requires 3.13.2;
the system `python3` on macOS is too old — use a Homebrew interpreter).

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
```

(No application runtime dependencies beyond what `requirements_test.txt` covers —
`homeassistant` itself is a test/lint dependency here, since this is a custom component
repo, not a full HA-core project.)

## Commands

Run everything from the repository root (tests import `custom_components...` and rely on
the root being on `sys.path`):

```bash
.venv/bin/ruff check                 # lint (what CI runs)
.venv/bin/ruff check --fix           # lint with auto-fixes
.venv/bin/pytest                     # full test suite
.venv/bin/pytest tests/test_coordinator.py
.venv/bin/pytest -k "threshold"      # single test / expression
```

There is no build step. `mypy` is installed but not part of CI and has no config.

## Code Style

- Ruff is the linter: `line-length = 88`, `target-version = py312`, rules `E`, `F`, `I`
  (pycodestyle, pyflakes, **isort**). Import order and 88-char lines are enforced — run
  `ruff check --fix` before committing.
- The codebase uses `from __future__ import annotations` and modern type syntax
  (`float | None`, `type X = ...` aliases). Follow that.
- Docstrings and comments in English (public repository).
- Entity naming: new entities get a `unique_id` of `<entry.entry_id>_<suffix>` and are
  added in the platform module's `async_setup_entry`; the base class is
  `MeteoSwissRainRadarEntity` (entity.py) with `_attr_has_entity_name = True`.
- Config values: `radius` and `threshold` may live in `entry.data` *or* `entry.options`
  (options flow overrides). Access them as
  `entry.options.get(CONF_X, entry.data[CONF_X])` — never read `entry.data` alone.

## Testing Conventions

- `pytest` with `asyncio_mode = "auto"` (pyproject) — async test functions just work;
  existing tests still carry `@pytest.mark.asyncio` markers (harmless).
- HA-dependent tests use the `hass` and `MockConfigEntry` fixtures from
  `pytest-homeassistant_custom-component`; time-dependent tests use `freezer`
  (pytest-freezer).
- All network access is mocked: `aioclient_mock` (from
  `pytest-homeassistant-custom-component`) for the downloader, `unittest.mock` patches for
  `RadarData`/`RadarDownloader`/`RainDetector` in the coordinator tests. Never hit the
  real MeteoSwiss API from tests.
- When patching a helper that is imported into a module (e.g. `wgs84_to_grid` in
  `radar.py`), patch it **at the point of use** (`...radar.wgs84_to_grid`), not in the
  defining module.
- `RadarData` tests build fake in-memory h5 files with h5py (see
  `test_radar_data._build_fake_h5_bytes`) — reuse that helper instead of downloading
  real radar files.
- CI (`.github/workflows/tests.yml`) runs: `ruff check` → `pytest` → `hassfest` → HACS
  validation, on Python 3.13, plus a weekly cron to catch upstream Home Assistant
  changes (the hassfest/HACS steps track current core; the test dependencies in
  `requirements_test.txt` are pinned to a known-good HA release and bumped deliberately).

## Gotchas (learned from the git history)

- **Do not "modernize" the API base URL** in `const.py` (`data.geo.admin.ch`): a switch
  to a newer endpoint was attempted and deliberately reverted (commit `54f6a85`).
- The file for timestamp T appears only after a delay; the 15 s retry + "keep last
  good data" behavior in `coordinator._async_update_data` is intentional (commit
  `797b137`). Tests pin both behaviors.
- The product suffix in the filename is **not stable**: `vl` (5 radar stations) → `ul`
  (4 stations) on 2026-12-04 07:00 UTC, and MeteoSwiss may change it again. `vl` and `ul`
  live in `PRECIP_SUFFIXES` (`radar_downloader.py`) and are tried in order of preference —
  if a new code appears, add it there; never hard-code a single suffix at the call sites.
- `RadarDownloader.build_url(timestamp, suffix)` returns `(filename, url)` — the order is
  counterintuitive; callers destructure with `_, url = ...`.
- Rain threshold comparison is strictly `>`: a value exactly at the threshold is **not**
  rain. `test_from_bytes_threshold_boundary_is_exclusive` asserts this.
- `RadarDownloader` uses Home Assistant's **shared** aiohttp session
  (`async_get_clientsession(hass)`) with a 30 s per-request timeout and sends
  `Cache-Control: no-cache` to defeat edge caches. Do not create your own client, and do
  **not** add `aiohttp`/`httpx` to `manifest.json` requirements — they are HA core
  dependencies and hassfest rejects them.
- The h5 `where/xscale` attribute is in meters (1000 for the VL product); the detector
  treats one grid cell as 1 km when reporting distance.

## Versioning & Releases

- `manifest.json` → `version` and `pyproject.toml` → `version` are the two sources of
  truth shown to users/HACS. `const.VERSION` is metadata-only (unused by the code);
  keep it in sync with them.
- Release flow: bump the version in `manifest.json` + `pyproject.toml` (+ `const.VERSION`
  for consistency) → commit → create a git tag (HACS updates are tag-based).
- `hacs.json` must keep `country: ["CH"]` and the integration name.

## Known Inconsistencies (resolve, don't paper over)

- `LICENSE` file is **MIT** but `pyproject.toml` declares `license = "Apache-2.0"`.
  Pick one with the maintainer; don't silently change either.
