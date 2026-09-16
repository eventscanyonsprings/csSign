# csDisplay — Lobby Signage Display

Pygame-based 1920x1080 lobby dashboard: photo wall + date/time, current
temperature, 5-day forecast (WeatherAPI), live MiWay bus arrivals, and
management-hours footer. A Flask web UI (`server.py`) manages the photo
playlist from any browser.

## Project layout

| File / folder | Purpose |
|---|---|
| `signage.py` | Main fullscreen dashboard. Run on the display PC. |
| `server.py` | Flask web manager for `images/` + `playlist.json`. |
| `init_playlist.py` | One-shot helper: rebuild `playlist.json` from `images/`. |
| `miway.py` | Standalone MiWay GTFS-RT checker (also imported by signage). |
| `config.yaml` | Dashboard settings (API key, location, timers, stops). |
| `playlist.json` | Photo playlist `[{filename, start_date, end_date}]`, re-read every 5 min. |
| `images/` | Photo wall source images. |
| `weather_icons/` | Cached WeatherAPI icons (auto-downloaded). |
| `last_forecast.json` | Last good forecast cache (offline fallback + `--dummy`). |
| `templates/index.html` | Web UI for `server.py`. |
| `requirements.txt` | Python dependencies. |

## Prerequisites

- Python 3.10+ (tested on 3.14.7)
- Windows PowerShell (same steps work on macOS/Linux with `python3`)
- A [WeatherAPI.com](https://www.weatherapi.com/) key in `config.yaml`

## Setup (once)

```powershell
cd C:\dev\csDisplay
python -m venv myenv
.\myenv\Scripts\Activate.ps1
pip install -r requirements.txt
# server.py also needs Flask (not yet in requirements.txt):
pip install flask werkzeug
```

Edit `config.yaml` (paths are relative to `signage.py`):

```yaml
api_key: "YOUR_WEATHERAPI_KEY"
location: "Mississauga, Ontario, Canada"
days: 5
cache_file: "last_forecast.json"
icons_dir: "weather_icons"
forecast_interval_minutes: 30
images_dir: "images"
playlist_file: "playlist.json"
photo_interval_seconds: 10
photo_rescan_seconds: 300
miway_stops: ["1055", "1063"]
miway_limit: 2
miway_interval_seconds: 180
```

## 1. signage.py — main display

```powershell
.\myenv\Scripts\Activate.ps1
python .\signage.py                 # live: calls WeatherAPI every 30 min
python .\signage.py --dummy         # offline: shows last_forecast.json
python .\signage.py --config C:\dev\csDisplay\config.yaml
python .\signage.py --help
```

- 1920x1080 pygame window. `←`/`→` (or `↑`/`↓`, `PgUp`/`PgDn`, `Space`) step photos manually and restart the auto-advance timer. `ESC` or close window to quit.
- Photo wall `0,0 1600x940` cycles every `photo_interval_seconds` (10 s).
- Playlist re-read every `photo_rescan_seconds` (300 s = 5 min).
- Weather every `forecast_interval_minutes`; clock every 60 s; buses every 180 s.
- Missing `api_key`/`location` gives: `config '...' needs 'api_key' and 'location'.`
  The key must be named exactly `api_key` (not `ndapi_key`).

## 2. server.py — web playlist manager

```powershell
.\myenv\Scripts\Activate.ps1
python .\server.py
```

- **URL: `http://localhost:5000/`** (binds `0.0.0.0:5000`, so LAN PCs can use
  `http://<this-PC-IP>:5000/`, e.g. `http://192.168.1.50:5000/`).
- Defined in `server.py` line 142: `app.run(host="0.0.0.0", port=5000, debug=True)`.
- Stop with `Ctrl+C`. Debug mode auto-reloads; do not expose to the internet.
- UI does: thumbnail grid, upload (jpg/jpeg/png/bmp/webp), delete,
  drag/reorder, per-image start/end date pickers, text-slide creator.

REST endpoints:

- `GET  /` — HTML manager
- `GET  /images/<filename>` — serve image files
- `GET  /api/playlist` — returns playlist (auto-syncs new files in `images/`)
- `POST /api/playlist` — save reordered/edited playlist (JSON list)
- `POST /api/upload` — multipart `file` upload
- `POST /api/save-canvas` — `{"image": "data:image/png;base64,...", ...}`
- `POST /api/delete` — `{"filename": "..."}`

Smoke test:

```powershell
Invoke-RestMethod http://localhost:5000/api/playlist | ConvertTo-Json -Depth 4
```

## 3. init_playlist.py — rebuild playlist from folder

```powershell
.\myenv\Scripts\Activate.ps1
python .\init_playlist.py
```

- Scans `images/` (`jpg/jpeg/png/bmp/webp`), writes sorted `playlist.json`
  with `start_date: null, end_date: null` (always show).
- **Overwrites** `playlist.json` — custom dates/order are lost. Prefer
  editing via `server.py` after the initial build.

## 4. miway.py — bus arrivals test tool

```powershell
.\myenv\Scripts\Activate.ps1
python .\miway.py
python .\miway.py --stops 1055 1063 --limit 2
python .\miway.py --json --limit 2
python .\miway.py --help
```

- Source: `https://www.miapp.ca/GTFS_RT/TripUpdate/TripUpdates.pb`
  (stop 1055 southbound, 1063 northbound at Collegeway @ Broad Hollow Gate).
- Never raises on network failure — returns `{stop: []}`.
  `signage.py` imports `get_arrivals()` from here.

## playlist.json date rules

```json
[
  { "filename": "event.jpg", "start_date": null,         "end_date": null },
  { "filename": "xmas.jpg",  "start_date": "2026-12-01", "end_date": "2026-12-31" },
  { "filename": "new.jpg",   "start_date": "2026-09-16", "end_date": null }
]
```

- Format `YYYY-MM-DD`, inclusive both ends. `null` (or empty) on a side =
  that side unbounded. `null/null` = always show.
- Bad date strings are ignored (treated as `null`) with a console warning.
- Missing files are skipped; missing/corrupt JSON falls back to sorted scan.

## Typical workflow

```powershell
python .\init_playlist.py
python .\server.py      # open http://localhost:5000/, set dates/order
python .\signage.py     # launch the wall display
# Daily ops: leave signage.py running; edits via server.py appear in ~5 min.
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `needs 'api_key' and 'location'` | Key must be exactly `api_key` in `config.yaml`. |
| Black photo area | No active entries for today, or `images/` empty. Check `/api/playlist`. |
| MiWay network error | Feed down; dashboard retries in 3 min, keeps last data. |
| Weather 401/403 | Bad `api_key`; use `--dummy` for offline mode. |
| `TemplateNotFound: index.html` | Run `server.py` from `C:\dev\csDisplay`. |
| Port 5000 in use | `netstat -ano \| findstr :5000`, kill PID, or change `port=` in `server.py`. |
| Flask missing | `pip install flask werkzeug`. |

