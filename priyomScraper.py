# SPDX-License-Identifier: AGPL-3.0-or-later
#
# priyomScraper.py — Priyom.org + KiwiSDR data fetcher
# Copyright (C) 2026  contributors
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""
Fetches number-station schedules from priyom.org and KiwiSDR receiver lists
from kiwisdr.com/public.  All results are cached to JSON files on disk so
that Selenium/Chrome is only launched on a cache miss.

Public API
----------
    with PriyomScrape() as p:
        schedule   = p.getSchedule()          # list[tuple]
        next_tx    = p.getNextStation()        # list[dict]
        locations  = p.getStationLocations()   # dict
        receivers  = p.getKiwiServers()        # list[dict]
        nearest    = p.find_closest_kiwi("E06")  # str | None
"""

import json
import math
import re
import datetime
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


# ── cache TTLs ────────────────────────────────────────────────────────────────

_SCHEDULE_TTL  = datetime.timedelta(days=3, hours=12)
_OPERATORS_TTL = datetime.timedelta(days=3, hours=12)
_KIWI_TTL      = datetime.timedelta(days=7)


# ── rough country centroids used by find_closest_kiwi ─────────────────────────
# Significantly expanded vs. the minimal original list.

_COUNTRY_CENTROIDS: dict[str, tuple[float, float]] = {
    # Europe
    "Albania":          (41.15,  20.17),
    "Austria":          (47.52,  14.55),
    "Belarus":          (53.71,  27.97),
    "Belgium":          (50.50,   4.47),
    "Bosnia":           (44.17,  17.78),
    "Bulgaria":         (42.76,  25.23),
    "Croatia":          (45.17,  15.20),
    "Czechia":          (49.82,  15.47),
    "Czech Republic":   (49.82,  15.47),
    "Denmark":          (56.26,   9.50),
    "Estonia":          (58.60,  25.01),
    "Finland":          (64.96,  25.75),
    "France":           (46.23,   2.21),
    "Germany":          (51.17,  10.45),
    "Greece":           (39.07,  21.82),
    "Hungary":          (47.16,  19.50),
    "Iceland":          (64.96, -19.02),
    "Ireland":          (53.41,  -8.24),
    "Italy":            (41.87,  12.57),
    "Latvia":           (56.88,  24.60),
    "Lithuania":        (55.17,  23.88),
    "Luxembourg":       (49.82,   6.13),
    "Moldova":          (47.41,  28.37),
    "Netherlands":      (52.13,   5.29),
    "Norway":           (60.47,   8.47),
    "Poland":           (51.92,  19.15),
    "Portugal":         (39.40,  -8.22),
    "Romania":          (45.94,  24.97),
    "Russia":           (61.52, 105.32),
    "Serbia":           (44.02,  21.01),
    "Slovakia":         (48.67,  19.70),
    "Slovenia":         (46.15,  14.99),
    "Spain":            (40.46,  -3.75),
    "Sweden":           (60.13,  18.64),
    "Switzerland":      (46.82,   8.23),
    "Ukraine":          (48.38,  31.17),
    "United Kingdom":   (55.38,  -3.44),
    "UK":               (55.38,  -3.44),
    # Americas
    "Argentina":        (-34.00, -64.00),
    "Brazil":           (-14.24, -51.93),
    "Canada":           (56.13,  -106.35),
    "Chile":            (-35.68, -71.54),
    "Colombia":         (4.57,   -74.30),
    "Cuba":             (21.52,  -77.78),
    "Mexico":           (23.63,  -102.55),
    "Peru":             (-9.19,  -75.02),
    "USA":              (37.09,  -95.71),
    "United States":    (37.09,  -95.71),
    "Venezuela":        (6.42,   -66.59),
    # Middle East
    "Egypt":            (26.82,   30.80),
    "Iran":             (32.43,   53.69),
    "Iraq":             (33.22,   43.68),
    "Israel":           (31.05,   34.85),
    "Jordan":           (30.59,   36.24),
    "Lebanon":          (33.85,   35.86),
    "Saudi Arabia":     (23.89,   45.08),
    "Syria":            (34.80,   38.99),
    "Turkey":           (38.96,   35.24),
    "UAE":              (23.42,   53.85),
    "Yemen":            (15.55,   48.52),
    # Asia-Pacific
    "Afghanistan":      (33.94,   67.71),
    "Australia":        (-25.27,  133.78),
    "Bangladesh":       (23.68,   90.36),
    "China":            (35.86,  104.20),
    "India":            (20.59,   78.96),
    "Indonesia":        (-0.79,  113.92),
    "Japan":            (36.20,  138.25),
    "Kazakhstan":       (48.02,   66.92),
    "Malaysia":         (4.21,   108.96),
    "Mongolia":         (46.86,  103.85),
    "Myanmar":          (16.87,   96.91),
    "Nepal":            (28.39,   84.12),
    "New Zealand":      (-40.90,  174.89),
    "North Korea":      (40.34,  127.51),
    "Pakistan":         (30.38,   69.35),
    "Philippines":      (12.88,  121.77),
    "Singapore":        (1.35,   103.82),
    "South Korea":      (35.91,  127.77),
    "Sri Lanka":        (7.87,    80.77),
    "Taiwan":           (23.70,  120.96),
    "Thailand":         (15.87,  100.99),
    "Vietnam":          (14.06,  108.28),
    # Africa
    "Algeria":          (28.03,    1.66),
    "Angola":           (-11.20,  17.87),
    "Ethiopia":         (9.15,    40.49),
    "Kenya":            (-0.02,   37.91),
    "Libya":            (26.34,   17.23),
    "Morocco":          (31.79,   -7.09),
    "Nigeria":          (9.08,     8.68),
    "South Africa":     (-28.47,  24.68),
    "Sudan":            (12.86,   30.22),
    "Tanzania":         (-6.37,   34.89),
    "Tunisia":          (33.89,    9.54),
    "Zimbabwe":         (-19.02,  29.15),
}


def _arc_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km via the Vincenty/haversine formula."""
    r = 6_371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi  = math.radians(lat2 - lat1)
    dlam  = math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _cache_fresh(path: Path, ttl: datetime.timedelta) -> bool:
    """Return True when *path* exists and was written within *ttl*."""
    if not path.exists():
        return False
    try:
        ts = json.loads(path.read_text()).get("fetched_at", "")
        age = _utc_now() - datetime.datetime.fromisoformat(ts)
        return age < ttl
    except Exception:
        return False


def _stamp() -> str:
    return _utc_now().isoformat()


# ── browser page helpers ───────────────────────────────────────────────────────

class _Page:
    """Thin wrapper around a Selenium driver that adds a short-timeout helper."""

    def __init__(self, driver: webdriver.Chrome, timeout: int = 25):
        self._d   = driver
        self._w   = WebDriverWait(driver, timeout)

    def go(self, url: str) -> None:
        self._d.get(url)

    def wait_for(self, by: str, value: str):
        return self._w.until(EC.presence_of_element_located((by, value)))

    def find_all(self, by: str, value: str, root=None):
        node = root if root is not None else self._d
        return node.find_elements(by, value)

    def find_one(self, by: str, value: str, root=None) -> Optional[object]:
        try:
            node = root if root is not None else self._d
            return node.find_element(by, value)
        except Exception:
            return None

    def attr(self, el, name: str, fallback: str = "") -> str:
        try:
            v = el.get_attribute(name)
            return (v or "").strip() or fallback
        except Exception:
            return fallback

    def text(self, el, fallback: str = "") -> str:
        try:
            return (el.text or "").strip() or fallback
        except Exception:
            return fallback

    def inner_html(self, el) -> str:
        try:
            return el.get_attribute("innerHTML") or ""
        except Exception:
            return ""


# ── main class ────────────────────────────────────────────────────────────────

class PriyomScrape:
    """
    Scraper for priyom.org schedule data and the kiwisdr.com public receiver
    list.  Implements a disk cache so Chrome is only launched when data is
    stale.  Use as a context manager to ensure the browser is closed cleanly.

    Parameters
    ----------
    headless : bool
        Run Chrome without a visible window (default True).
    driver_path : str | None
        Explicit path to chromedriver; auto-detected when None.
    timeout : int
        Selenium wait timeout in seconds (default 25).
    cache_dir : str | Path | None
        Directory for cache JSON files.  Defaults to the current directory.
    """

    _SCHEDULE_URL  = "https://priyom.org/number-stations/station-schedule"
    _OPERATORS_URL = "https://priyom.org/number-stations/operators"
    _KIWI_URL      = "http://kiwisdr.com/public/"

    def __init__(
        self,
        headless: bool = True,
        driver_path: str | None = None,
        timeout: int = 25,
        cache_dir: "str | Path | None" = None,
    ):
        base = Path(cache_dir) if cache_dir else Path(".")
        self._cache = {
            "schedule":  base / "schedule_cache.json",
            "operators": base / "operators_cache.json",
            "kiwi":      base / "kiwisdr_cache.json",
        }

        opts = ChromeOptions()
        if headless:
            opts.add_argument("--headless=new")
        for arg in ("--no-sandbox", "--disable-dev-shm-usage",
                    "--disable-gpu", "--window-size=1920,1080"):
            opts.add_argument(arg)

        svc  = ChromeService(executable_path=driver_path) if driver_path else ChromeService()
        self._browser = webdriver.Chrome(service=svc, options=opts)
        self._page    = _Page(self._browser, timeout)

        # Track which URLs we have already navigated to this session
        self._visited: set[str] = set()

    # ── context-manager support ───────────────────────────────────────────

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        """Quit the browser.  Safe to call multiple times."""
        try:
            self._browser.quit()
        except Exception:
            pass

    # ── internal navigation ───────────────────────────────────────────────

    def _visit(self, url: str, wait_by: str, wait_val: str) -> None:
        """Navigate to *url* (once per session) and wait for a sentinel element."""
        if url not in self._visited:
            self._page.go(url)
            self._page.wait_for(wait_by, wait_val)
            self._visited.add(url)

    def _schedule_page(self) -> None:
        self._visit(self._SCHEDULE_URL, By.CLASS_NAME, "calendar-event")

    def _operators_page(self) -> None:
        self._visit(self._OPERATORS_URL, By.CSS_SELECTOR, "table tr")

    def _kiwi_page(self) -> None:
        self._visit(self._KIWI_URL, By.CSS_SELECTOR, "div.cl-entry")

    # ── cache helpers ─────────────────────────────────────────────────────

    def _read_cache(self, key: str) -> Optional[dict]:
        path = self._cache[key]
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _write_cache(self, key: str, payload: dict) -> None:
        payload["fetched_at"] = _stamp()
        self._cache[key].write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _cache_hit(self, key: str, ttl: datetime.timedelta) -> bool:
        return _cache_fresh(self._cache[key], ttl)

    # ── schedule ──────────────────────────────────────────────────────────

    def getSchedule(self, force_refresh: bool = False) -> list[tuple]:
        """
        Return the full station schedule as a list of 5-tuples:
            (time_str, station_id, frequency, mode, remarks)

        Results are cached for 3.5 days.  Pass ``force_refresh=True`` to
        bypass the cache and scrape immediately.
        """
        if not force_refresh and self._cache_hit("schedule", _SCHEDULE_TTL):
            blob = self._read_cache("schedule")
            if blob and "entries" in blob:
                print("[priyom] schedule: using cached data")
                return [tuple(row) for row in blob["entries"]]

        self._schedule_page()

        rows: list[tuple] = []
        for ev in self._page.find_all(By.CSS_SELECTOR, "div.calendar-event"):
            t    = self._page.text(self._page.find_one(By.CSS_SELECTOR, ".calendar-time",      ev))
            sid  = self._page.text(self._page.find_one(By.CSS_SELECTOR, ".calendar-station",   ev))
            freq = self._page.text(self._page.find_one(By.CSS_SELECTOR, ".calendar-frequency", ev))
            mode = self._page.text(self._page.find_one(By.CSS_SELECTOR, ".calendar-mode",      ev))
            rmk  = self._page.text(self._page.find_one(By.CSS_SELECTOR, ".calendar-remarks",   ev))
            if t and sid and freq:
                rows.append((t, sid, freq, mode, rmk))

        self._write_cache("schedule", {"entries": rows})
        print(f"[priyom] schedule: scraped {len(rows)} entries")
        return rows

    # ── next transmission ─────────────────────────────────────────────────

    def getNextStation(self, force_refresh: bool = False) -> list[dict]:
        """
        Return upcoming transmission(s) plus a trailing TTN entry.

        Each transmission dict has keys: stationID, frequency, mode,
        addInfo, href.  The final dict in the list has only key ``TTN``
        (minutes until next transmission as a string).

        This endpoint is not cached because it is inherently real-time.
        """
        self._schedule_page()

        panel = self._page.find_one(By.ID, "events")
        if panel is None:
            return [{"TTN": "0"}]

        ttn = "0"
        heading = self._page.find_one(By.CSS_SELECTOR, "#events h3")
        if heading:
            words = self._page.text(heading).split()
            # "Next station in X minutes" — word index 3 is the count or "a"
            raw = words[3] if len(words) > 3 else "0"
            ttn = "0" if raw in ("a", "moment") else raw

        transmissions: list[dict] = []
        for item in self._page.find_all(By.CSS_SELECTOR, "#events li"):
            anchor = self._page.find_one(By.TAG_NAME, "a", root=item)
            if anchor is None:
                continue
            href  = self._page.attr(anchor, "href")
            parts = self._page.text(anchor).split()
            if len(parts) < 3:
                continue
            transmissions.append({
                "stationID": parts[0],
                "frequency": parts[1],
                "mode":      parts[2],
                "addInfo":   " ".join(parts[3:]),
                "href":      href,
            })

        transmissions.append({"TTN": ttn})
        return transmissions

    # ── station operator / location table ─────────────────────────────────

    def getStationLocations(self, force_refresh: bool = False) -> dict:
        """
        Return a mapping of station-mode ID → operator metadata.

        Return format::

            {
                "E06": {
                    "operator":       "Russian 6",
                    "country":        "Russia",
                    "active_modes":   ["E06", "S06", "M14", "F01", "F06"],
                    "inactive_modes": ["E17", "E20", ...],
                },
                ...
            }

        Results are cached for 3.5 days.
        """
        if not force_refresh and self._cache_hit("operators", _OPERATORS_TTL):
            blob = self._read_cache("operators")
            if blob and "station_map" in blob:
                print("[priyom] operators: using cached data")
                return blob["station_map"]

        self._operators_page()

        mapping: dict = {}
        data_rows = self._page.find_all(By.CSS_SELECTOR, "table tr")

        for row in data_rows[1:]:   # skip header
            cells = self._page.find_all(By.TAG_NAME, "td", root=row)
            if len(cells) < 4:
                continue

            op_anchor = self._page.find_one(By.TAG_NAME, "a", root=cells[0])
            if op_anchor is None:
                continue
            operator_name = self._page.text(op_anchor)
            nation        = self._page.text(cells[1])
            active        = self._split_modes(self._page.text(cells[2]))
            inactive      = self._split_modes(self._page.text(cells[3]))

            entry = {
                "operator":       operator_name,
                "country":        nation,
                "active_modes":   active,
                "inactive_modes": inactive,
            }
            for mode_id in active:
                mapping[mode_id] = entry

        self._write_cache("operators", {"station_map": mapping})
        print(f"[priyom] operators: scraped {len(mapping)} mode entries")
        return mapping

    @staticmethod
    def _split_modes(raw: str) -> list[str]:
        """Parse a comma-separated mode string, stripping HTML if present."""
        clean = re.sub(r"<[^>]+>", "", raw)
        return [m.strip() for m in clean.split(",") if m.strip()]

    # ── KiwiSDR public receiver list ──────────────────────────────────────

    def getKiwiServers(self, force_refresh: bool = False) -> list[dict]:
        """
        Return all KiwiSDR receivers listed on kiwisdr.com/public.

        Each entry is a dict with keys: url, name, location, gps, grid,
        snr, users, version.  ``gps`` is either ``None`` or a
        ``(lat, lon)`` float tuple.

        Results are cached for 7 days.
        """
        if not force_refresh and self._cache_hit("kiwi", _KIWI_TTL):
            blob = self._read_cache("kiwi")
            if blob and "servers" in blob:
                # Restore gps tuples (JSON stores them as lists)
                servers = blob["servers"]
                for s in servers:
                    if isinstance(s.get("gps"), list):
                        s["gps"] = tuple(s["gps"])
                print(f"[priyom] kiwi: using cached data ({len(servers)} receivers)")
                return servers

        self._kiwi_page()

        receivers: list[dict] = []
        for node in self._page.find_all(By.CSS_SELECTOR, "div.cl-entry"):
            rec = self._parse_receiver(node)
            if rec:
                receivers.append(rec)

        self._write_cache("kiwi", {"servers": receivers})
        print(f"[priyom] kiwi: scraped {len(receivers)} receivers")
        return receivers

    def _parse_receiver(self, node) -> Optional[dict]:
        anchor = self._page.find_one(By.TAG_NAME, "a", root=node)
        if anchor is None:
            return None

        url  = self._page.attr(anchor, "href")
        if not url:
            return None

        name_el  = self._page.find_one(By.CSS_SELECTOR, ".cl-name",   root=node)
        hw_el    = self._page.find_one(By.CSS_SELECTOR, ".cl-sdr_hw", root=node)
        stat_el  = self._page.find_one(By.CSS_SELECTOR, ".cl-users",  root=node)

        name     = self._page.text(name_el)
        hw_text  = self._page.text(hw_el)
        stat_txt = self._page.text(stat_el)
        markup   = self._page.inner_html(node)

        # GPS: gps=(-34.2737, 138.771)
        gps = None
        m = re.search(r"gps=\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)", markup)
        if m:
            gps = (float(m.group(1)), float(m.group(2)))

        # Location label: loc=Near Tarlee, South Australia
        loc_m    = re.search(r"loc=([^\n<]+)", markup)
        location = loc_m.group(1).strip() if loc_m else ""

        # Maidenhead grid square: grid=PF95JR
        grid_m = re.search(r"grid=([A-Za-z0-9]+)", markup)
        grid   = grid_m.group(1).upper() if grid_m else ""

        # SNR and user count come from the status text
        snr_m  = re.search(r"SNR\s+([\d/]+)\s*dB",      stat_txt)
        usr_m  = re.search(r"\(\s*(\d+/\d+)\s+users?\)", stat_txt)
        snr    = snr_m.group(1) if snr_m else ""
        users  = usr_m.group(1) if usr_m else ""

        version = hw_text.split()[0] if hw_text else ""

        return {
            "url":      url,
            "name":     name,
            "location": location,
            "gps":      gps,
            "grid":     grid,
            "snr":      snr,
            "users":    users,
            "version":  version,
        }

    # ── geographic helper ─────────────────────────────────────────────────

    def find_closest_kiwi(
        self,
        station_id: str,
        station_locations: Optional[dict] = None,
        kiwi_servers: Optional[list] = None,
    ) -> Optional[str]:
        """
        Return the URL of the KiwiSDR receiver geographically closest to
        the transmitter country of *station_id*, or ``None`` if the station
        is unknown or no receiver has GPS data.

        Pass pre-fetched *station_locations* and *kiwi_servers* to avoid
        redundant scraping.
        """
        locs = station_locations if station_locations is not None else self.getStationLocations()
        info = locs.get(station_id)
        if not info:
            print(f"[priyom] find_closest_kiwi: no entry for '{station_id}'")
            return None

        nation = info.get("country", "")
        coords = self._country_coords(nation)
        if coords is None:
            print(f"[priyom] find_closest_kiwi: no centroid for country '{nation}'")
            return None

        pool = kiwi_servers if kiwi_servers is not None else self.getKiwiServers()
        gps_pool = [s for s in pool if s.get("gps")]
        if not gps_pool:
            print("[priyom] find_closest_kiwi: no receivers with GPS data")
            return None

        target_lat, target_lon = coords
        nearest  = min(gps_pool,
                       key=lambda s: _arc_distance(target_lat, target_lon,
                                                   s["gps"][0], s["gps"][1]))
        dist_km  = _arc_distance(target_lat, target_lon,
                                 nearest["gps"][0], nearest["gps"][1])
        print(f"[priyom] find_closest_kiwi: {station_id} ({nation}) → "
              f"{nearest['name'][:50]} ({dist_km:.0f} km)")
        return nearest["url"]

    @staticmethod
    def _country_coords(nation: str) -> Optional[tuple[float, float]]:
        """Map a country name to an approximate (lat, lon) centroid."""
        direct = _COUNTRY_CENTROIDS.get(nation)
        if direct:
            return direct
        # Fuzzy fallbacks for compound names seen on priyom.org
        low = nation.lower()
        if "russia" in low or "russian" in low:
            return _COUNTRY_CENTROIDS["Russia"]
        if "korea" in low and "north" in low:
            return _COUNTRY_CENTROIDS["North Korea"]
        if "korea" in low:
            return _COUNTRY_CENTROIDS["South Korea"]
        if "united states" in low or low in ("us", "usa"):
            return _COUNTRY_CENTROIDS["USA"]
        if "united kingdom" in low or low in ("uk", "gb"):
            return _COUNTRY_CENTROIDS["United Kingdom"]
        if "czech" in low:
            return _COUNTRY_CENTROIDS["Czechia"]
        if "bosnia" in low:
            return _COUNTRY_CENTROIDS["Bosnia"]
        return None
