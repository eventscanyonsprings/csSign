import argparse
import io
import json
import os
import sys
import time
from datetime import date, datetime
import requests
import yaml
from PIL import Image
import pygame

# --- PATHS (relative to this script so it runs from any CWD) ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SCREEN_WIDTH = 1920
SCREEN_HEIGHT = 1080

# Main photo wall area (everything not covered by the blue bars)
PHOTO_AREA = (0, 0, 1600, 940)
PHOTO_INTERVAL = 10  # seconds - cycle through playlist images
PHOTO_RESCAN_INTERVAL = 300  # seconds - re-read playlist.json (5 min)
PLAYLIST_FILENAME = "playlist.json"
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

# Colors (RGB)
BLUE_BAR = (45, 108, 158)
WHITE = (255, 255, 255)
GRAY = (200, 200, 200)

CLOCK_INTERVAL = 60  # seconds - refresh displayed time


def resolve_path(path):
    if os.path.isabs(path):
        return path
    return os.path.join(BASE_DIR, path)


def load_config(config_path):
    if not os.path.isfile(config_path):
        print(f"Config file not found: {config_path}", file=sys.stderr)
        sys.exit(2)
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    api_key = str(cfg.get("api_key", "")).strip()
    location = str(cfg.get("location", "")).strip()
    if not api_key or not location:
        print(f"config '{config_path}' needs 'api_key' and 'location'.", file=sys.stderr)
        sys.exit(2)
    cfg["api_key"] = api_key
    cfg["location"] = location
    cfg.setdefault("days", 5)
    cfg.setdefault("cache_file", "last_forecast.json")
    cfg.setdefault("icons_dir", "weather_icons")
    cfg.setdefault("forecast_interval_minutes", 30)
    cfg.setdefault("images_dir", "images")
    cfg.setdefault("playlist_file", PLAYLIST_FILENAME)
    cfg.setdefault("photo_interval_seconds", PHOTO_INTERVAL)
    cfg.setdefault("photo_rescan_seconds", PHOTO_RESCAN_INTERVAL)
    cfg.setdefault("miway_stops", ["1055", "1063"])
    cfg.setdefault("miway_limit", 2)
    cfg.setdefault("miway_interval_seconds", 180)
    return cfg


def parse_ymd(value):
    """Parse 'YYYY-MM-DD' -> date, or None if null/empty/invalid.

    A null (None) start/end means that bound is not used.
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        print(f"Ignoring bad playlist date (want YYYY-MM-DD): {value!r}")
        return None


def playlist_entry_active(entry, today=None):
    """True if today's date falls within the entry's [start_date, end_date].

    Either bound null (None) means that side is unbounded.
    """
    today = today or date.today()
    start = parse_ymd(entry.get("start_date"))
    end = parse_ymd(entry.get("end_date"))
    if start is not None and today < start:
        return False
    if end is not None and today > end:
        return False
    return True


def icon_filename_from_url(icon_url):
    clean = icon_url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    parts = [p for p in clean.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[-2]}_{parts[-1]}"
    return parts[-1] if parts else "unknown.png"


def build_synthetic_dummy_forecast(days=5):
    now = datetime.now()
    descs = ["Sunny", "Partly cloudy", "Cloudy", "Light rain", "Sunny"]
    icons = ["day_113.png", "day_116.png", "day_119.png", "day_296.png", "day_113.png"]
    forecast = []
    for i in range(days):
        d = now if i == 0 else datetime.fromordinal(now.toordinal() + i)
        forecast.append({
            "date_iso": d.strftime("%Y-%m-%d"),
            "date_label": d.strftime("%a %b %d").replace(" 0", " "),
            "avgtemp_c": 20 + i,
            "desc": descs[i % len(descs)],
            "icon_url": "",
            "icon_file": icons[i % len(icons)],
        })
    return {
        "saved_at": now.isoformat(timespec="seconds"),
        "location": "DUMMY",
        "current_temp_c": 22,
        "forecast": forecast,
    }

class WeatherDashboard:
    def __init__(self, config, dummy=False):
        self.config = config
        self.dummy = dummy
        self.api_key = config["api_key"]
        self.location = config["location"]
        self.days = int(config.get("days", 5))
        self.cache_file = resolve_path(config.get("cache_file", "last_forecast.json"))
        self.icons_dir = resolve_path(config.get("icons_dir", "weather_icons"))
        os.makedirs(self.icons_dir, exist_ok=True)
        self.weather_update_interval = int(
            config.get("forecast_interval_minutes", 30)) * 60
        pygame.init()
        pygame.font.init()

        # Set up 1080p canvas
        self.screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
        pygame.display.set_caption("Weather Dashboard" + (" [DUMMY]" if dummy else ""))

        # Layout Dimensions
        self.sidebar_width = 320
        self.sidebar_x = SCREEN_WIDTH - self.sidebar_width
        
        self.bottombar_height = 140
        self.bottombar_y = SCREEN_HEIGHT - self.bottombar_height
        self.bottombar_width = SCREEN_WIDTH - self.sidebar_width

        # Fonts
        self.font_title = pygame.font.SysFont("Arial", 28, bold=True)
        self.font_time = pygame.font.SysFont("Arial", 72, bold=True)
        self.font_time_period = pygame.font.SysFont("Arial", 28, bold=True)
        self.font_label = pygame.font.SysFont("Arial", 22)
        self.font_date = pygame.font.SysFont("Arial", 27, bold=True)
        self.font_temp_large = pygame.font.SysFont("Arial", 48, bold=True)
        self.font_forecast_date = pygame.font.SysFont("Arial", 24, bold=True)
        self.font_forecast_temp = pygame.font.SysFont("Arial", 26, bold=True)
        self.font_forecast_desc = pygame.font.SysFont("Arial", 16)
        self.font_bus_title = pygame.font.SysFont("Arial", 27, bold=True)
        self.font_bus_dir = pygame.font.SysFont("Arial", 22, bold=True)
        self.font_bus_line = pygame.font.SysFont("Arial", 26, bold=True)
        self.font_bus_sub = pygame.font.SysFont("Arial", 20)

        # State Data
        self.current_temp = "--"
        self.forecast_data = []  # List of dicts: {'date': str, 'temp': str, 'desc': str, 'icon': Surface}

        # Photo wall (main black area at 0,0 1600x940, behind blue bars)
        # Source of truth is playlist.json: [{filename, start_date, end_date}].
        # start/end are YYYY-MM-DD; null on either side = unbounded side.
        # playlist.json mtime is checked each photo loop; a change triggers
        # an instant reload. photo_rescan_seconds (default 5 min) remains as
        # a backup for date-window changes when the file is untouched.
        self.photo_rect = pygame.Rect(*PHOTO_AREA)
        self.images_dir = resolve_path(config.get("images_dir", "images"))
        self.playlist_file = config.get("playlist_file", PLAYLIST_FILENAME)
        if not os.path.isabs(self.playlist_file):
            # Relative playlist path resolves next to images_dir's parent
            # (BASE_DIR) unless it already contains a directory part.
            self.playlist_file = resolve_path(self.playlist_file)
        self.photo_interval = int(config.get("photo_interval_seconds", PHOTO_INTERVAL))
        self.photo_rescan = int(config.get("photo_rescan_seconds", PHOTO_RESCAN_INTERVAL))
        self.photo_files = []
        self.photo_index = 0
        self.photo_cache = {}  # path -> scaled 1600x940 Surface
        self.photo_surface = None
        self.last_photo_update = 0.0
        self.last_photo_scan = 0.0
        self.playlist_mtime = None  # stored on startup; checked each photo loop
        self.scan_photo_files()
        self.playlist_mtime = self._playlist_mtime()
        self.last_photo_scan = time.time()
        self.update_photo(force=True)
        
        # Clock cache (1-minute timer): only advance displayed time each minute.
        self.cached_now = datetime.now()
        self.last_clock_update = 0.0

        # Forecast timer (30-minute timer from config).
        self.last_weather_update = 0.0

        # MiWay bus timer (3-minute default from config).
        try:
            from miway import STOPS as MIWAY_STOPS, get_arrivals as miway_get_arrivals
        except Exception as e:
            print(f"MiWay import failed: {e}")
            MIWAY_STOPS, miway_get_arrivals = {}, None
        self.miway_stops = [str(s) for s in config.get("miway_stops", list(MIWAY_STOPS) or ["1055", "1063"])]
        self.miway_labels = {sid: MIWAY_STOPS.get(sid, sid) for sid in self.miway_stops}
        self.miway_limit = int(config.get("miway_limit", 2))
        self.miway_interval = int(config.get("miway_interval_seconds", 180))
        self._miway_fetch = miway_get_arrivals
        self.bus_data = {sid: [] for sid in self.miway_stops}
        self.last_bus_update = 0.0

        # Initial Weather Fetch
        self.update_weather_data()
        self.update_bus_data()

    def load_icon_surface(self, icon_url, icon_file):
        """90x90 pygame Surface, preferring weather_icons/ disk cache.

        Live mode downloads + saves missing icons; dummy mode never uses
        the network and returns None when no cached file exists.
        """
        icon_path = os.path.join(self.icons_dir, icon_file)
        pil_img = None
        if os.path.isfile(icon_path):
            try:
                pil_img = Image.open(icon_path).convert("RGBA")
            except Exception as e:
                print(f"Could not read cached icon {icon_path}: {e}")
        if pil_img is None and not self.dummy and icon_url:
            try:
                icon_res = requests.get(icon_url, timeout=5)
                if icon_res.status_code == 200:
                    with open(icon_path, "wb") as f:
                        f.write(icon_res.content)
                    pil_img = Image.open(io.BytesIO(icon_res.content)).convert("RGBA")
                    print(f"Downloaded icon -> {icon_path}")
                else:
                    print(f"Icon download failed ({icon_res.status_code}): {icon_url}")
            except Exception as e:
                print(f"Error downloading icon {icon_url}: {e}")
        if pil_img is None:
            return None
        surf = pygame.image.fromstring(pil_img.tobytes(), pil_img.size, pil_img.mode)
        return pygame.transform.smoothscale(surf, (90, 90))

    def apply_payload(self, payload):
        try:
            self.current_temp = f"{round(payload['current_temp_c'])}\u00b0C"
        except Exception:
            self.current_temp = "--"
        new_forecast = []
        for day in payload.get("forecast", []):
            new_forecast.append({
                "date": day.get("date_label", day.get("date_iso", "")),
                "temp": f"{round(day.get('avgtemp_c', 0))}\u00b0C",
                "desc": day.get("desc", ""),
                "icon": self.load_icon_surface(day.get("icon_url", ""),
                                               day.get("icon_file", "unknown.png")),
            })
        self.forecast_data = new_forecast
        self.last_weather_update = time.time()

    def save_payload(self, payload):
        try:
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            print(f"Forecast cache written: {self.cache_file}")
        except Exception as e:
            print(f"Could not write forecast cache: {e}")

    def load_cached_payload(self):
        if not os.path.isfile(self.cache_file):
            return None
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"Could not read forecast cache {self.cache_file}: {e}")
            return None

    def update_weather_data(self):
        """Live: call API + write JSON cache. Dummy: read JSON cache only."""
        if self.dummy:
            payload = self.load_cached_payload()
            if payload is None:
                print(f"No cache {self.cache_file}; using synthetic dummy data.")
                payload = build_synthetic_dummy_forecast(self.days)
            else:
                print(f"Loaded forecast from cache (dummy mode): {self.cache_file}")
            self.apply_payload(payload)
            return
        url = "https://api.weatherapi.com/v1/forecast.json"
        params = {"key": self.api_key, "q": self.location, "days": self.days}
        
        try:
            res = requests.get(url, params=params, timeout=5)
            if res.status_code == 200:
                data = res.json()
                payload = {
                    "saved_at": datetime.now().isoformat(timespec="seconds"),
                    "location": self.location,
                    "current_temp_c": data["current"]["temp_c"],
                    "forecast": [],
                }
                for day in data["forecast"]["forecastday"]:
                    raw_date = datetime.strptime(day["date"], "%Y-%m-%d")
                    formatted_date = raw_date.strftime("%a %b %d").replace(" 0", " ")
                    icon_path = day["day"]["condition"]["icon"].replace("64x64", "128x128")
                    icon_url = f"https:{icon_path}" if icon_path.startswith("//") else icon_path
                    payload["forecast"].append({
                        "date_iso": day["date"],
                        "date_label": formatted_date,
                        "avgtemp_c": day["day"]["avgtemp_c"],
                        "desc": day["day"]["condition"]["text"],
                        "icon_url": icon_url,
                        "icon_file": icon_filename_from_url(icon_url),
                    })
                self.apply_payload(payload)
                self.save_payload(payload)
                print("Weather data updated successfully.")
            else:
                print(f"Weather API status {res.status_code}: {res.text[:200]}")
                if not self.forecast_data:
                    payload = self.load_cached_payload()
                    if payload:
                        print("Falling back to cached forecast.")
                        self.apply_payload(payload)
                        self.last_weather_update = time.time() - self.weather_update_interval + 60
        except Exception as e:
            print(f"Error fetching weather: {e}")
            if not self.forecast_data:
                payload = self.load_cached_payload()
                if payload:
                    print("Falling back to cached forecast.")
                    self.apply_payload(payload)

    def update_bus_data(self):
        """Fetch next 2 buses per direction via miway.py (3-min timer)."""
        if self._miway_fetch is None:
            return
        try:
            data = self._miway_fetch(stops=self.miway_stops, limit=self.miway_limit)
        except Exception as e:
            print(f"MiWay fetch error: {e}")
            return
        if isinstance(data, dict):
            for sid in self.miway_stops:
                buses = data.get(sid, [])
                self.bus_data[sid] = buses[:self.miway_limit] if isinstance(buses, list) else []
            print(f"Bus data updated: {sum(len(v) for v in self.bus_data.values())} arrivals.")
        self.last_bus_update = time.time()

    # --- PHOTO WALL (playlist.json cycling in 0,0 1600x940) ---

    def _playlist_mtime(self):
        """Return playlist.json mtime, or None if missing/unreadable."""
        try:
            return os.path.getmtime(self.playlist_file)
        except OSError:
            return None

    def scan_photo_files(self):
        """Re-read playlist.json and build the date-filtered file list.

        playlist.json format:
            [{"filename": "x.jpg", "start_date": "YYYY-MM-DD"|null,
              "end_date": "YYYY-MM-DD"|null}, ...]
        An image shows only when today is within [start_date, end_date];
        a null bound means that side is ignored. Order in the file is the
        display order. Filenames are resolved against images_dir. Missing
        files are skipped. Falls back to a sorted images_dir scan when the
        playlist file is missing/unreadable so the screen never goes black
        just because the JSON is absent.
        """
        today = date.today()
        files = []
        try:
            with open(self.playlist_file, "r", encoding="utf-8") as f:
                playlist = json.load(f)
        except FileNotFoundError:
            print(f"Playlist not found: {self.playlist_file}; scanning {self.images_dir}.")
            playlist = None
        except Exception as e:
            print(f"Could not read playlist {self.playlist_file}: {e}; scanning {self.images_dir}.")
            playlist = None
        if playlist is None:
            try:
                files = sorted(
                    os.path.join(self.images_dir, f)
                    for f in os.listdir(self.images_dir)
                    if f.lower().endswith(PHOTO_EXTS)
                )
            except Exception as e:
                print(f"Could not scan images dir {self.images_dir}: {e}")
                files = []
        else:
            if not isinstance(playlist, list):
                print(f"Playlist {self.playlist_file} must be a JSON list; got {type(playlist).__name__}.")
                playlist = []
            for entry in playlist:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("filename", "")).strip()
                if not name:
                    continue
                if not playlist_entry_active(entry, today):
                    continue
                full = name if os.path.isabs(name) else os.path.join(self.images_dir, name)
                if not os.path.isfile(full):
                    print(f"Playlist file missing, skipping: {full}")
                    continue
                if full not in files:
                    files.append(full)
            print(f"Playlist {self.playlist_file}: {len(files)} active image(s) for {today.isoformat()}.")
        # Preserve the current image across rescans when it is still active.
        current = self.photo_files[self.photo_index] if self.photo_files and 0 <= self.photo_index < len(self.photo_files) else None
        # Drop stale cache entries and keep index in range.
        self.photo_cache = {p: s for p, s in self.photo_cache.items() if p in set(files)}
        self.photo_files = files
        if current in files:
            self.photo_index = files.index(current)
        else:
            self.photo_index = 0
        return files

    def load_scaled_photo(self, path):
        """Cover-scale image to fill 1600x940, center-cropped (excess hidden)."""
        if path in self.photo_cache:
            return self.photo_cache[path]
        try:
            pil_img = Image.open(path).convert("RGB")
        except Exception as e:
            print(f"Could not read photo {path}: {e}")
            return None
        tw, th = self.photo_rect.size
        iw, ih = pil_img.size
        if iw <= 0 or ih <= 0:
            return None
        # Cover: scale so both dims >= target, then center-crop.
        scale = max(tw / iw, th / ih)
        nw, nh = max(1, round(iw * scale)), max(1, round(ih * scale))
        pil_img = pil_img.resize((nw, nh), Image.BICUBIC)
        left = (nw - tw) // 2
        top = (nh - th) // 2
        pil_img = pil_img.crop((left, top, left + tw, top + th))
        surf = pygame.image.fromstring(pil_img.tobytes(), pil_img.size, pil_img.mode)
        self.photo_cache[path] = surf
        # Bound cache so a huge folder can't grow RAM forever.
        while len(self.photo_cache) > 20:
            oldest = next(iter(self.photo_cache))
            if oldest == path:
                break
            del self.photo_cache[oldest]
        return surf

    def update_photo(self, force=False, rescan=False):
        """Advance to next image when timer elapses.

        At the start of the photo loop the playlist.json mtime is checked:
        if it changed since startup/last scan the playlist is reloaded.
        The photo_rescan_seconds timer remains as a backup so date-window
        changes still take effect even when the file is untouched.
        Pass rescan=True to force a re-read now.
        """
        current_mtime = self._playlist_mtime()
        if current_mtime != self.playlist_mtime:
            rescan = True
        if rescan or (not force and time.time() - self.last_photo_scan > self.photo_rescan):
            self.scan_photo_files()
            self.playlist_mtime = self._playlist_mtime()
            self.last_photo_scan = time.time()
        if not self.photo_files:
            self.photo_surface = None
            return
        if not force:
            self.photo_index = (self.photo_index + 1) % len(self.photo_files)
        path = self.photo_files[self.photo_index]
        surf = self.load_scaled_photo(path)
        if surf is None:
            # Skip unreadable file once rather than sticking on black.
            try:
                nxt = (self.photo_index + 1) % len(self.photo_files)
                if nxt != self.photo_index:
                    self.photo_index = nxt
                    self.photo_surface = self.load_scaled_photo(self.photo_files[nxt])
                    return
            except Exception:
                pass
            self.photo_surface = None
            return
        self.photo_surface = surf
        self.last_photo_update = time.time()

    def step_photo(self, direction):
        """Manually step +-1 through the playlist (arrow keys).

        Resets the auto-advance timer so the stepped-to image stays up for
        a full photo_interval. Skips unreadable files once.
        """
        if not self.photo_files:
            self.scan_photo_files()
            if not self.photo_files:
                return
        self.photo_index = (self.photo_index + direction) % len(self.photo_files)
        for _ in range(len(self.photo_files)):
            surf = self.load_scaled_photo(self.photo_files[self.photo_index])
            if surf is not None:
                self.photo_surface = surf
                break
            self.photo_index = (self.photo_index + direction) % len(self.photo_files)
        else:
            self.photo_surface = None
        self.last_photo_update = time.time()

    def paint_photo(self):
        """Blit current photo clipped to 0,0 1600x940 (bars paint over excess)."""
        if self.photo_surface is None:
            return
        self.screen.set_clip(self.photo_rect)
        self.screen.blit(self.photo_surface, self.photo_rect.topleft)
        self.screen.set_clip(None)

    # --- MODULAR PAINT ROUTINES ---

    def blit_centered(self, surf, y, x_offset=0):
        """Blit a surface horizontally centered in the 320px sidebar."""
        x = self.sidebar_x + (self.sidebar_width - surf.get_width()) // 2 + x_offset
        self.screen.blit(surf, (x, y))
        return y + surf.get_height()

    def blit_wrapped_centered(self, text, font, color, y):
        """Word-wrap + center each line in the sidebar. Returns new y."""
        max_w = self.sidebar_width - 24
        words, lines, cur = str(text).split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.size(trial)[0] <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        for line in lines or [""]:
            y = self.blit_centered(font.render(line, True, color), y)
        return y

    def blit_direction_label(self, label, y):
        """Render 'Southbound (to ...)' as two centered lines: head + (detail)."""
        if "(" in label and label.rstrip().endswith(")"):
            head, rest = label.split("(", 1)
            head, rest = head.strip(), "(" + rest.strip()
            y = self.blit_centered(self.font_bus_dir.render(head, True, WHITE), y)
            y = self.blit_wrapped_centered(rest, self.font_bus_sub, WHITE, y)
            return y
        return self.blit_wrapped_centered(label, self.font_bus_dir, WHITE, y)

    def paint_date(self, now):
        """Paints date header centered in upper sidebar (TEST: centered)."""
        date_str = now.strftime("%b %d, %Y").upper()
        day_str = now.strftime("%A").upper()

        y = 40
        y = self.blit_centered(self.font_date.render(date_str, True, WHITE), y)
        y = self.blit_centered(self.font_label.render(day_str, True, WHITE), y + 4)

    def paint_time(self, now):
        """Paints 12-hour clock time centered (TEST: centered)."""
        time_str = now.strftime("%I:%M").lstrip("0")
        period_str = now.strftime("%p")

        surf_time = self.font_time.render(time_str, True, WHITE)
        surf_period = self.font_time_period.render(period_str, True, WHITE)
        gap = 8
        total_w = surf_time.get_width() + gap + surf_period.get_width()
        x = self.sidebar_x + (self.sidebar_width - total_w) // 2
        y = 115
        self.screen.blit(surf_time, (x, y))
        self.screen.blit(surf_period, (x + surf_time.get_width() + gap, y + 32))

    def paint_local_temp(self):
        """Paints current temperature centered (TEST: centered)."""
        y = self.blit_centered(self.font_label.render("LOCAL TEMP", True, GRAY), 210)
        self.blit_centered(self.font_temp_large.render(self.current_temp, True, WHITE), y + 6)

    def paint_buses(self):
        """Paints next 2 buses per direction, centered (TEST: centered)."""
        y = 330
        y = self.blit_centered(self.font_bus_title.render("BUSES", True, GRAY), y)
        y += 6
        for sid in self.miway_stops:
            label = self.miway_labels.get(sid, sid)
            y = self.blit_direction_label(label, y)
            y += 4
            buses = self.bus_data.get(sid, [])
            if not buses:
                y = self.blit_centered(self.font_bus_sub.render("No upcoming buses", True, WHITE), y)
                y += 10
                continue
            for b in buses[:self.miway_limit]:
                mins = b.get("mins", 0)
                when = "DUE" if mins <= 0 else f"{mins} min"
                head = b.get("headsign", "")
                line = f"{b.get('route', '?')} - {when}"
                y = self.blit_centered(self.font_bus_line.render(line, True, WHITE), y)
                if head:
                    y = self.blit_wrapped_centered(head, self.font_bus_sub, WHITE, y)
                sub = f"{b.get('time_str', '')} ({sid})"
                y = self.blit_centered(self.font_bus_sub.render(sub, True, GRAY), y)
                y += 10

    def paint_weather_forecast(self):
        """Paints 5-day forecast along the bottom bar with date headers."""
        # 1. Paint 'WEEKLY WEATHER FORECAST' Header
        title1 = self.font_title.render("WEEKLY WEATHER", True, WHITE)
        title2 = self.font_title.render("FORECAST", True, WHITE)
        self.screen.blit(title1, (30, self.bottombar_y + 35))
        self.screen.blit(title2, (30, self.bottombar_y + 70))

        # 2. Divide remaining horizontal area equally across forecast items
        start_x = 320
        available_width = self.bottombar_width - start_x
        col_width = available_width / max(1, len(self.forecast_data))

        for i, day in enumerate(self.forecast_data):
            x = start_x + (i * col_width)
            y = self.bottombar_y + 15

            # Render Date (Title Case e.g., "Mon Oct 8")
            date_surf = self.font_forecast_date.render(day["date"], True, GRAY)
            self.screen.blit(date_surf, (x, y))

            # Render Weather Icon
            if day["icon"]:
                self.screen.blit(day["icon"], (x, y + 25))

            # Render Temperature & Condition Text
            temp_surf = self.font_forecast_temp.render(day["temp"], True, WHITE)
            desc_surf = self.font_forecast_desc.render(day["desc"], True, WHITE)

            text_x = x + 98
            self.screen.blit(temp_surf, (text_x, y + 32))
            self.screen.blit(desc_surf, (text_x, y + 62))

    def paint_office_hours(self):
        """Bottom of right panel: Management Hours, centered to sidebar."""
        lines = [
            (self.font_bus_dir, "REGULAR", GRAY),
            (self.font_bus_dir, "MANAGEMENT HOURS", GRAY),
            (self.font_bus_sub, "Mon, Thu, Fri  8am - 5pm", WHITE),
        ]
        total_h = sum(f.get_height() for f, _, _ in lines) + 4 * (len(lines) - 1)
        y = SCREEN_HEIGHT - total_h - 30  # 30px padding above bottom edge
        for font, text, color in lines:
            y = self.blit_centered(font.render(text, True, color), y)
            y += 4

    def render(self):
        """Main repaint loop."""
        # Clear screen black
        self.screen.fill((0, 0, 0))

        # Photo wall first so blue bars paint over any excess.
        self.paint_photo()

        # Draw Side and Bottom Bar background rects (extended flush to edges)
        pygame.draw.rect(self.screen, BLUE_BAR, (self.sidebar_x, 0, self.sidebar_width, SCREEN_HEIGHT))
        pygame.draw.rect(self.screen, BLUE_BAR, (0, self.bottombar_y, self.bottombar_width, self.bottombar_height))

        # Invoke granular paint routines. cached_now advances on the 1-minute
        # clock timer; temps + forecast icons refresh on the 30-minute timer.
        self.paint_date(self.cached_now)
        self.paint_time(self.cached_now)
        self.paint_local_temp()
        self.paint_buses()
        self.paint_weather_forecast()
        self.paint_office_hours()

        pygame.display.flip()

    def run(self):
        clock = pygame.time.Clock()
        running = True

        while running:
            # Handle Pygame Quit / manual photo stepping events.
            for event in pygame.event.get():
                if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                    running = False
                elif event.type == pygame.KEYDOWN and event.key in (pygame.K_RIGHT, pygame.K_DOWN, pygame.K_SPACE, pygame.K_PAGEDOWN):
                    self.step_photo(+1)   # next image, auto-timer restarts
                elif event.type == pygame.KEYDOWN and event.key in (pygame.K_LEFT, pygame.K_UP, pygame.K_PAGEUP):
                    self.step_photo(-1)   # previous image, auto-timer restarts

            now_ts = time.time()

            # 1-minute timer: update just the displayed time/date.
            if now_ts - self.last_clock_update > CLOCK_INTERVAL:
                self.cached_now = datetime.now()
                self.last_clock_update = now_ts

            # 30-minute timer: refresh forecast (icons + temps + local temp).
            if now_ts - self.last_weather_update > self.weather_update_interval:
                self.update_weather_data()

            # Photo wall timer: cycle playlist; re-read playlist.json every 5 min.
            if now_ts - self.last_photo_update > self.photo_interval:
                self.update_photo()

            # 3-minute timer: refresh MiWay buses on right bar.
            if now_ts - self.last_bus_update > self.miway_interval:
                self.update_bus_data()

            # Render canvas frame
            self.render()
            clock.tick(30)  # Limit frame rate to 30 FPS

        pygame.quit()

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Weather dashboard display.")
    parser.add_argument("--dummy", action="store_true",
                        help="Do not call the weather API; load last_forecast.json "
                             "(or synthetic data if no cache exists).")
    parser.add_argument("--config", default=os.path.join(BASE_DIR, "config.yaml"),
                        help="Path to config.yaml (default: ./config.yaml).")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    cfg_path = args.config if os.path.isabs(args.config) else resolve_path(args.config)
    cfg = load_config(cfg_path)
    app = WeatherDashboard(cfg, dummy=args.dummy)
    app.run()