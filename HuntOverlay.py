# HuntOverlay.py
# Hunt Map Overlay By sKhaled
#
# Project overview
# This app is a click through, always on top overlay that draws POIs (points of interest)
# inside a user defined rectangle on the screen.
#
# Runtime folder
# All runtime files live in:
#   %LOCALAPPDATA%\HuntOverlay
#
# Seeded files on first run
#   data.json     POI coordinate dataset
#   poiData.json  style definitions for POI types
#   config.json   user settings, per map rect ratios, keybinds, hidden POIs
#
# Core behavior
#   Loads data.json and poiData.json from %LOCALAPPDATA%\HuntOverlay
#   Applies a screen rectangle per map based on detected aspect ratio
#   Draws POIs in that rectangle using normalized coordinates derived from a 4096x4096 grid
#
# New features in this version
# Multi language support (English, Chinese, Russian, Spanish).
# All user facing text runs through a small translation layer (i18n.py); English is
# the source of truth and missing translations fall back to English. A "Language:"
# dropdown in the Settings tab switches language live and is saved to config.json.

# Hide behavior note
# If you hide a POI while hovering possible_xp, it only hides it from possible_xp,
# not from its source category (armories, towers, big_towers).
# Hidden POIs are stored per category in config.json.

import sys, os, json, ctypes, traceback, shutil, threading
import urllib.request, urllib.error
from datetime import datetime, timedelta
from PySide6 import QtCore, QtGui, QtWidgets
# Translation layer. tr() wraps every user facing string; see i18n.py.
import i18n
from i18n import tr

HUD_WIKI_API = "https://huntshowdown.wiki.gg/api.php"


def _load_cached_hud_icon_assets():
    """Load already-downloaded HUD icons from the persistent user data folder."""
    folder = os.path.join(udir(), "hud_icons")
    if not os.path.isdir(folder):
        return {}
    out = {}
    for filename in os.listdir(folder):
        path = os.path.join(folder, filename)
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            continue
        if os.path.splitext(filename)[1].lower() not in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
            continue
        out[os.path.splitext(filename)[0]] = path
    return out


def _download_hud_icon_assets():
    """Download image files referenced by the HUD page using MediaWiki's query API."""
    import urllib.parse
    folder = os.path.join(udir(), "hud_icons")
    os.makedirs(folder, exist_ok=True)
    headers = {
        "User-Agent": "HuntOverlay/1.1 (HUD icon picker; personal use)",
        "Accept": "application/json,text/plain,*/*",
    }

    def api(params):
        url = HUD_WIKI_API + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read()
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict) and data.get("error"):
            raise RuntimeError(str(data["error"].get("info", data["error"])))
        return data

    # query/prop=images is more reliable here than action=parse&prop=images,
    # which can return an empty list on wiki.gg's customised MediaWiki setup.
    data = api({"action": "query", "titles": "HUD", "prop": "images",
                "imlimit": "max", "format": "json", "formatversion": "2"})
    pages = data.get("query", {}).get("pages", [])
    if isinstance(pages, dict):
        pages = list(pages.values())
    titles = []
    for page in pages:
        # formatversion=2 returns image entries as objects, not strings:
        # [{"ns": 6, "title": "File:..."}]. Older API versions may
        # return plain title strings, so accept both forms.
        for entry in (page.get("images", []) or []):
            if isinstance(entry, str):
                title = entry
            elif isinstance(entry, dict):
                title = entry.get("title", "")
            else:
                title = ""
            if title:
                titles.append(title)
    # Some wiki configurations paginate image lists.
    while data.get("continue"):
        params = {"action": "query", "titles": "HUD", "prop": "images",
                  "imlimit": "max", "format": "json", "formatversion": "2"}
        params.update(data["continue"])
        data = api(params)
        pages = data.get("query", {}).get("pages", [])
        if isinstance(pages, dict):
            pages = list(pages.values())
        for page in pages:
            for entry in (page.get("images", []) or []):
                if isinstance(entry, str):
                    title = entry
                elif isinstance(entry, dict):
                    title = entry.get("title", "")
                else:
                    title = ""
                if title:
                    titles.append(title)

    titles = list(dict.fromkeys(t for t in titles if isinstance(t, str) and t.startswith("File:")))
    if not titles:
        raise RuntimeError("The wiki returned no images for the HUD page (API response was empty).")

    out = {}
    for start in range(0, len(titles), 40):
        batch = titles[start:start + 40]
        info_data = api({"action": "query", "titles": "|".join(batch),
                         "prop": "imageinfo", "iiprop": "url", "format": "json",
                         "formatversion": "2"})
        image_pages = info_data.get("query", {}).get("pages", [])
        if isinstance(image_pages, dict):
            image_pages = list(image_pages.values())
        for page in image_pages:
            info = (page.get("imageinfo") or [{}])[0]
            image_url = info.get("url")
            title = page.get("title", "").replace("File:", "")
            if not image_url or not title:
                continue
            ext = os.path.splitext(urllib.parse.urlparse(image_url).path)[1].lower()
            if ext not in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
                continue
            safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in title).strip()
            dest = os.path.join(folder, safe)
            if not os.path.isfile(dest) or os.path.getsize(dest) == 0:
                req = urllib.request.Request(image_url, headers=headers)
                with urllib.request.urlopen(req, timeout=30) as response, open(dest, "wb") as f:
                    f.write(response.read())
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                out[os.path.splitext(title)[0]] = dest
    if not out:
        raise RuntimeError(f"Found {len(titles)} HUD page image references, but none could be downloaded as supported image files.")
    return out

# Map order is intentionally set to the release order requested.
MAPS = ["Stillwater Bayou", "Lawson Delta", "DeSalle", "Mammon's Gulch"]

CONFIG_VERSION = "1.3.0"

user32 = ctypes.windll.user32
GetKey = user32.GetAsyncKeyState

# Win32 virtual key codes used by defaults and modifier detection.
VK_TAB = 0x09
VK_H = 0x48
VK_BT = 0xC0
VK1, VK2, VK3, VK4 = 0x31, 0x32, 0x33, 0x34

VK_ESC = 0x1B
VK_DELETE = 0x2E
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12

DEFAULT_HIDDEN_POSSIBLE_XP = [
    "armories:1508:2096",
    "big_towers:1320:3328",
]

def key(vk: int) -> bool:
    return (GetKey(vk) & 0x8000) != 0

def topmost(hwnd: int) -> None:
    try:
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
    except:
        pass

def click_through(hwnd: int) -> None:
    try:
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x80 | 0x8000000 | 0x20)
    except:
        pass

def bd() -> str:
    # Base directory used by bundled builds (PyInstaller _MEIPASS) and normal .py runs.
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

def udir() -> str:
    # All runtime files live here.
    p = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "HuntOverlay")
    os.makedirs(p, exist_ok=True)
    return p

def ensure_user_file(filename: str) -> str:
    """
    Ensure a file exists in %LOCALAPPDATA%\\HuntOverlay by copying from:
      1) bundled resources (PyInstaller _MEIPASS)
      2) script folder (when running as .py)
    Returns the user file path.
    """
    dst = os.path.join(udir(), filename)
    if os.path.isfile(dst):
        return dst

    src1 = os.path.join(bd(), filename)
    src2 = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)

    src = src1 if os.path.isfile(src1) else (src2 if os.path.isfile(src2) else "")
    if src:
        try:
            shutil.copyfile(src, dst)
        except:
            pass

    return dst

ICON = os.path.join(bd(), "myicon.ico") if os.path.isfile(os.path.join(bd(), "myicon.ico")) else ""
DATA_PATH = ensure_user_file("data.json")
STYLE_PATH = ensure_user_file("poiData.json")
CONFIG_PATH = os.path.join(udir(), "config.json")
META_PATH = os.path.join(udir(), "update_meta.json")

# Kamille's current map API: one flat POI dataset per map plus shared type metadata.
DATA_URL_TEMPLATE = "https://hunt.kamille.ovh/maps/cache/data-{map_id}.json"
STYLE_URL = "https://hunt.kamille.ovh/maps/cache/poi-types.json"
UPDATE_INTERVAL = timedelta(hours=24)

def load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_json(path: str, obj) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(obj, indent=2))
    except:
        pass

def load_update_meta() -> dict:
    try:
        return load_json(META_PATH)
    except:
        return {}

def save_update_meta(meta: dict) -> None:
    save_json(META_PATH, meta)

def needs_data_update() -> bool:
    last = load_update_meta().get("last_check", "")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= UPDATE_INTERVAL
    except:
        return True

LAST_FETCH_ERROR = ""

def fetch_remote_file(url: str, dst: str) -> bool:
    """Download JSON and retain the exact failure reason for refresh diagnostics."""
    global LAST_FETCH_ERROR
    try:
        request_url = url + ("&" if "?" in url else "?") + "_ho=" + str(int(datetime.now().timestamp() * 1000))
        req = urllib.request.Request(request_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HuntOverlay/1.1",
            "Cache-Control": "no-cache, no-store", "Pragma": "no-cache",
            "Accept": "application/json,text/plain,*/*"
        })
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read()
            status = getattr(r, "status", 200)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        parsed = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(parsed, (list, dict)):
            raise ValueError(f"Unexpected JSON root: {type(parsed).__name__}")
        with open(dst, "wb") as f:
            f.write(raw)
        LAST_FETCH_ERROR = ""
        return True
    except Exception as exc:
        LAST_FETCH_ERROR = f"{type(exc).__name__}: {exc}"
        return False

def format_last_update(ts: str) -> str:
    if not ts:
        return tr("Data: never updated")
    try:
        dt = datetime.fromisoformat(ts)
        return tr("Data updated: ") + dt.strftime("%Y-%m-%d %H:%M")
    except:
        return tr("Data: unknown")

def q2rgb(c: QtGui.QColor):
    return [c.red(), c.green(), c.blue()]

def rgb2q(v, fallback=QtGui.QColor(255, 180, 80)) -> QtGui.QColor:
    try:
        r, g, b = v
        return QtGui.QColor(int(r), int(g), int(b))
    except:
        return QtGui.QColor(fallback)

def screenWH():
    g = QtGui.QGuiApplication.primaryScreen().geometry()
    return g.width(), g.height()

def detect_aspect_label(w: int, h: int) -> str:
    """
    Aspect bucketing
    32:9 if a >= 3.20
    21:9 if a >= 2.20
    else 16:9
    """
    if h <= 0:
        return "16:9"
    a = float(w) / float(h)
    if a >= 3.20:
        return "32:9"
    if a >= 2.20:
        return "21:9"
    return "16:9"

def default_rect_ratio_16_9():
    return {
  "rx": 0.308203125,
  "ry": 0.13819444444444445,
  "rw": 0.384375,
  "rh": 0.6833333333333333
}

def default_rect_ratio_21_9():
    return {"rx": 0.35625, "ry": 0.13796296296296295, "rw": 0.287890625, "rh": 0.6833333333333333}
def default_rect_ratio_32_9():
    return {"rx": 0.40390625, "ry": 0.1375, "rw": 0.1921875, "rh": 0.6833333333333333}

def default_rect_ratio_by_aspect():
    return {"16:9": default_rect_ratio_16_9(), "21:9": default_rect_ratio_21_9(), "32:9": default_rect_ratio_32_9()}

def default_keybinds():
    """
    Keybind schema is stored under settings.keybinds
    Each action is a dict:
      vk: int virtual key code
      ctrl alt shift: optional booleans for modifier gated binds
    Only hide_hovered uses modifiers by default.
    """
    return {
        "toggle_master": {"vk": VK_BT},
        "toggle_overlay": {"vk": VK_TAB},
        "toggle_crosshair": {"vk": 0x35},
        "hide_overlay": {"vk": VK_H},
        "map_1": {"vk": VK1},
        "map_2": {"vk": VK2},
        "map_3": {"vk": VK3},
        "map_4": {"vk": VK4},
        "hide_hovered": {"vk": VK_DELETE, "ctrl": True, "alt": True, "shift": True},
    }

def vk_to_label(vk: int) -> str:
    if vk == VK_TAB: return "Tab"
    if vk == VK_BT: return "`"
    if vk == VK_DELETE: return "Delete"
    if vk == VK_SHIFT: return "Shift"
    if vk == VK_CONTROL: return "Ctrl"
    if vk == VK_MENU: return "Alt"
    if 0x30 <= vk <= 0x39: return chr(vk)
    if 0x41 <= vk <= 0x5A: return chr(vk)
    if vk == VK_ESC: return "Esc"
    return f"VK_{vk}"

def rotate90cw_norm(x, y):
    """
    Converts 4096 map coordinates into normalized u,v (0..1) after 90° clockwise rotation.
    v is top down for painting.
    """
    xr = float(y)
    yr = 4095.0 - float(x)
    u = xr / 4095.0
    v = yr / 4095.0
    if u < 0: u = 0.0
    if u > 1: u = 1.0
    if v < 0: v = 0.0
    if v > 1: v = 1.0
    return u, v

def detect_data_format(game_data) -> str:
    """
    Supports two formats
    indexed_r: list of dicts with "i" map index and "r" categories
    named: list of dicts with "n" map name and direct category arrays
    """
    if isinstance(game_data, list) and game_data:
        a = game_data[0]
        if isinstance(a, dict) and "i" in a and ("r" in a or "a" in a):
            return "indexed_r"
        if isinstance(a, dict) and "n" in a:
            return "named"
        # New Kamille endpoint: a flat list of POI records with c=[x,y] and ac assignments.
        if isinstance(a, dict) and "c" in a and "ac" in a:
            return "kamille_flat"
    return "unknown"

def get_map_block(game_data, fmt: str, map_name: str):
    if fmt == "named":
        for m in game_data:
            if isinstance(m, dict) and m.get("n") == map_name:
                return m
        return None

    if fmt == "indexed_r":
        try:

            idx = MAPS.index(map_name)

        except ValueError:

            return None

        for m in game_data:
            if isinstance(m, dict) and m.get("i") in (idx, idx + 1):
                return m
        return None

    return None

def get_category_list(map_block, fmt: str, category: str):
    if not isinstance(map_block, dict):
        return []
    if fmt in ("named", "kamille_flat"):
        v = map_block.get(category, [])
        return v if isinstance(v, list) else []
    if fmt == "indexed_r":
        r = map_block.get("r", {})
        if isinstance(r, dict):
            v = r.get(category, [])
            return v if isinstance(v, list) else []
        return []
    return []

def find_style_by_category(style_json, category: str):
    if not isinstance(style_json, dict):
        return None
    for _, spec in style_json.items():
        if isinstance(spec, dict) and spec.get("categories") == category:
            return spec
    return None

def kamille_category_for_assignment(assignment, style_json):
    """Resolve a Kamille `ac` entry to the site's parent POI category.

    Current entries commonly look like ["workbench_weapon", 0, 1, 3].
    The first element is the assignment identifier; trailing values are metadata
    (e.g. level/variant flags) and must not be interpreted as categories.
    """
    if isinstance(assignment, (list, tuple)):
        raw = str(assignment[0]) if assignment else ""
    elif isinstance(assignment, dict):
        raw = str(assignment.get("type") or assignment.get("category") or
                  assignment.get("id") or assignment.get("key") or "")
    else:
        raw = str(assignment or "")
    raw = raw.strip().lower()
    if not raw:
        return None

    specs = []
    for key, spec in (style_json or {}).items():
        if not isinstance(spec, dict):
            continue
        plural = str(spec.get("categories") or "").strip().lower()
        base = str(spec.get("type") or key).strip().lower()
        if plural:
            specs.append((base, plural))
            if raw == plural:
                return plural
    # Prefer the longest matching parent type, avoiding accidental short-prefix matches.
    matches = [(len(base), plural) for base, plural in specs
               if raw == base or raw.startswith(base + "_")]
    if matches:
        return max(matches)[1]
    return None


def _kamille_records_payload(payload):
    """Accept Kamille's current map-object format and older records envelopes."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        # Current endpoint: one map object with category arrays directly on it.
        if isinstance(payload.get("i"), int) and isinstance(payload.get("n"), str):
            return payload
        for key in ("pois", "records", "items", "features", "data", "locations"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise ValueError("Kamille POI response is not a map object or recognized records list")


def normalize_kamille_map(payload, map_id, map_name, style_json, diagnostics=None):
    """Normalize current Kamille map-object JSON into HuntOverlay named-map schema."""
    source = _kamille_records_payload(payload)
    stats = diagnostics if diagnostics is not None else {}
    categories = {}
    style_lookup = {}
    for key, spec in (style_json or {}).items():
        if isinstance(spec, dict) and spec.get("categories"):
            cat = str(spec["categories"])
            categories.setdefault(cat, [])
            style_lookup[cat.lower()] = cat
    stats.update({"map_id": map_id, "map": map_name, "records": 0,
                  "valid_coordinates": 0, "assignment_entries": 0,
                  "recognized_assignments": 0, "unrecognized_assignments": 0,
                  "category_counts": {}})

    # Current endpoint has category arrays at the top level, e.g. spawns,
    # armories and towers. The category key itself is authoritative.
    if isinstance(source, dict):
        if source.get("n") and source.get("n") != map_name:
            raise ValueError(f"Expected {map_name}, received {source.get('n')}")
        entries = []
        for raw_category, values in source.items():
            cat = style_lookup.get(str(raw_category).lower())
            if cat and isinstance(values, list):
                for item in values:
                    entries.append((cat, item))
    else:
        entries = [(None, item) for item in source]

    seen = {cat: set() for cat in categories}
    for direct_category, item in entries:
        if not isinstance(item, dict):
            continue
        stats["records"] += 1
        coords = item.get("c")
        if isinstance(coords, dict):
            coords = [coords.get("x"), coords.get("y")]
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            continue
        try:
            x, y = float(coords[0]), float(coords[1])
        except (TypeError, ValueError):
            continue
        if not (0 <= x <= 4095 and 0 <= y <= 4095):
            continue
        stats["valid_coordinates"] += 1
        assigned = set()
        if direct_category:
            assigned.add(direct_category)
        assignments = item.get("ac", [])
        if isinstance(assignments, (str, dict)):
            assignments = [assignments]
        if not isinstance(assignments, (list, tuple)):
            assignments = []
        for assignment in assignments:
            stats["assignment_entries"] += 1
            cat = kamille_category_for_assignment(assignment, style_json)
            if cat in categories:
                stats["recognized_assignments"] += 1
                assigned.add(cat)
            else:
                stats["unrecognized_assignments"] += 1
        # Use id where available; coordinates are a stable fallback.
        identity = str(item.get("id") or (round(x, 3), round(y, 3)))
        for cat in assigned:
            if identity not in seen[cat]:
                categories[cat].append(item)
                seen[cat].add(identity)

    stats["category_counts"] = {k: len(v) for k, v in categories.items()}
    stats["categorized_poi_total"] = sum(len(v) for v in categories.values())
    block = {"i": map_id, "n": map_name}
    block.update(categories)
    return block

def qcolor_from_any(value, fallback: QtGui.QColor) -> QtGui.QColor:
    try:
        c = QtGui.QColor(str(value))
        return c if c.isValid() else QtGui.QColor(fallback)
    except:
        return QtGui.QColor(fallback)

def overlay_radius_from_spec(spec_radius) -> int:
    """
    Converts poiData.json radius into a stable on screen radius baseline.
    """
    try:
        r = float(spec_radius)
    except:
        r = 12.0
    px = int(round(r * 0.25))
    if px < 3: px = 3
    if px > 10: px = 10
    return px

def build_default_config():
    profiles = {}
    for m in MAPS:
        profiles[m] = {"rect_ratio_by_aspect": default_rect_ratio_by_aspect()}
    return {
        "version": CONFIG_VERSION,
        "profiles": profiles,
        "settings": {
            "language": "en",
            "enable_num_switch": True,
            "selected_map": MAPS[0],
            "visible_overlay": False,
            "master_on": True,
            "global_scale": 1.00,
            "marker_size_scale": 1,
            "icon_size_scale": 1,
            "icons_enabled": True,
            "tint_icons": False,
            "minimize_to_tray": False,
            "hold_tab_to_show": False,
            "block_shift_tab": True,
            "keybinds": default_keybinds(),
            "types": {},
            "hidden": {"possible_xp": list(DEFAULT_HIDDEN_POSSIBLE_XP)},
        },
    }

def deep_merge(default: dict, existing: dict) -> dict:
    """
    Merge existing user config into default.
    - New keys from default are added.
    - Existing user values are preserved.
    - Dicts are merged recursively.
    """
    result = {}
    for k, v in default.items():
        if k not in existing:
            result[k] = v
        elif isinstance(v, dict) and isinstance(existing[k], dict):
            result[k] = deep_merge(v, existing[k])
        else:
            result[k] = existing[k]
    return result

def load_or_replace_config():
    """
    If config.json is missing or unreadable, write and return fresh defaults.
    If the version is outdated, migrate by merging user values into the new defaults.
    User settings are preserved across version updates.
    """
    if not os.path.isfile(CONFIG_PATH):
        d = build_default_config()
        save_json(CONFIG_PATH, d)
        return d

    try:
        d = load_json(CONFIG_PATH)
    except:
        d = {}

    if not isinstance(d, dict):
        d = build_default_config()
        save_json(CONFIG_PATH, d)
        return d

    if d.get("version") != CONFIG_VERSION:
        d = deep_merge(build_default_config(), d)
        # Always apply the latest default rect ratios on version change so that
        # map coordinate updates from Hunt patches are picked up automatically.
        fresh_rects = default_rect_ratio_by_aspect()
        for m in MAPS:
            if isinstance(d.get("profiles", {}).get(m), dict):
                d["profiles"][m]["rect_ratio_by_aspect"] = fresh_rects
        d["version"] = CONFIG_VERSION
        save_json(CONFIG_PATH, d)

    return d

class KeyCaptureDialog(QtWidgets.QDialog):
    """
    Small capture dialog that polls GetAsyncKeyState and records one non modifier key press.
    Ctrl Alt Shift are captured and returned too.
    Esc cancels.
    """
    def __init__(self, action_name: str, p=None):
        super().__init__(p)
        self.setWindowTitle(tr("Set keybind: ") + str(action_name))
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Tool)

        self.result_bind = None

        v = QtWidgets.QVBoxLayout(self)
        lbl = QtWidgets.QLabel(tr("Press a key now\nCtrl Alt Shift are captured too\nEsc cancels"))
        lbl.setAlignment(QtCore.Qt.AlignCenter)
        v.addWidget(lbl)

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(10)

        self._prev_down = set()

    def _poll(self):
        if key(VK_ESC):
            self.reject()
            return

        mods = {"ctrl": key(VK_CONTROL), "alt": key(VK_MENU), "shift": key(VK_SHIFT)}

        down = set()
        for vk in range(1, 256):
            if key(vk):
                down.add(vk)

        new_down = [vk for vk in down if vk not in self._prev_down]
        self._prev_down = down

        for vk in new_down:
            if vk in (VK_CONTROL, VK_MENU, VK_SHIFT):
                continue
            self.result_bind = {"vk": int(vk), "ctrl": bool(mods["ctrl"]), "alt": bool(mods["alt"]), "shift": bool(mods["shift"])}
            self.accept()
            return

class SVPad(QtWidgets.QWidget):
    changed = QtCore.Signal(int, int)
    def __init__(self, p=None):
        super().__init__(p)
        self.setMinimumSize(180, 140)
        self.h = 255
        self.s = 255
        self.v = 255
        self.cross = QtCore.QPointF(0, 0)

    def setHue(self, h: int):
        self.h = max(0, min(359, int(h)))
        self.update()

    def setSV(self, sv: int, vv: int):
        self.s = max(0, min(255, int(sv)))
        self.v = max(0, min(255, int(vv)))
        self.cross = QtCore.QPointF(self.s / 255 * self.width(), (1 - self.v / 255) * self.height())
        self.update()

    def mousePressEvent(self, e):
        self._hit(e)

    def mouseMoveEvent(self, e):
        self._hit(e)

    def _hit(self, e):
        x = max(0, min(self.width(), e.position().x()))
        y = max(0, min(self.height(), e.position().y()))
        S = int(round(x / max(1, self.width()) * 255))
        V = int(round((1 - y / max(1, self.height())) * 255))
        if S != self.s or V != self.v:
            self.setSV(S, V)
            self.changed.emit(self.s, self.v)

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        hc = QtGui.QColor()
        hc.setHsv(self.h, 255, 255)
        g = QtGui.QLinearGradient(0, 0, self.width(), 0)
        g.setColorAt(0, QtGui.QColor(255, 255, 255))
        g.setColorAt(1, hc)
        p.fillRect(self.rect(), g)
        g2 = QtGui.QLinearGradient(0, 0, 0, self.height())
        g2.setColorAt(0, QtGui.QColor(0, 0, 0, 0))
        g2.setColorAt(1, QtGui.QColor(0, 0, 0, 255))
        p.fillRect(self.rect(), g2)
        p.setPen(QtGui.QPen(QtGui.QColor(240, 240, 240), 1))
        p.drawEllipse(self.cross, 5, 5)
        p.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 1))
        p.drawEllipse(self.cross, 3, 3)

class AdvColorDlg(QtWidgets.QDialog):
    def __init__(self, start: QtGui.QColor, start_size: int = 0, start_outline: QtGui.QColor = None, p=None):
        super().__init__(p)
        self.setWindowTitle(tr("Pick Color"))
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Tool)
        self.setStyleSheet(
            "QWidget{background:#1e1f22;color:#e6e6e6;}"
            "QSlider::groove:horizontal{height:6px;background:#2b2d30;}"
            "QSlider::handle:horizontal{width:12px;background:#90a0ff;margin:-6px 0;border-radius:3px;}"
            "QSpinBox,QLineEdit{background:#2b2d30;color:#e6e6e6;border:1px solid #3a3c40;}"
            "QPushButton{background:#2b2d30;border:1px solid #3a3c40;padding:4px 10px;}"
            "QPushButton:hover{background:#34363a;}"
        )
        self.outline_color = QtGui.QColor(start_outline or QtGui.QColor("#D6D6D6"))
        self.outline_btn = QtWidgets.QPushButton(tr("Outline color") + ": " + self.outline_color.name())
        self.outline_btn.clicked.connect(self._pick_outline)
        self.pad = SVPad(self)
        self.size_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.size_slider.setRange(1, 40)
        self.size_slider.setValue(max(1, min(40, int(start_size or 6))))
        self.size_value = QtWidgets.QLabel(str(self.size_slider.value()))
        self.size_slider.valueChanged.connect(lambda v: self.size_value.setText(str(v)))
        self.h = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.h.setRange(0, 359)
        self.r = QtWidgets.QSpinBox()
        self.g = QtWidgets.QSpinBox()
        self.b = QtWidgets.QSpinBox()
        for sp in (self.r, self.g, self.b):
            sp.setRange(0, 255)
        self.hex = QtWidgets.QLineEdit()
        self.hex.setMaxLength(7)
        self.hex.setPlaceholderText("#RRGGBB")
        self.prev = QtWidgets.QLabel()
        self.prev.setFixedSize(48, 48)
        self.prev.setFrameShape(QtWidgets.QFrame.Panel)
        self.prev.setFrameShadow(QtWidgets.QFrame.Sunken)

        presets = [
            "#ffffff", "#000000", "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff",
            "#ffa500", "#ffc107", "#795548", "#9e9e9e", "#607d8b", "#8bc34a", "#3f51b5", "#e91e63"
        ]
        grid = QtWidgets.QGridLayout()
        for i, hx in enumerate(presets):
            b = QtWidgets.QPushButton()
            b.setFixedSize(20, 20)
            b.setStyleSheet(f"border:1px solid #3a3c40;background:{hx};")
            b.clicked.connect(lambda _, h=hx: self._set_hex(h))
            grid.addWidget(b, i // 8, i % 8)

        def row(lbl, spin):
            h = QtWidgets.QHBoxLayout()
            h.addWidget(QtWidgets.QLabel(lbl))
            h.addWidget(spin)
            return h

        v = QtWidgets.QVBoxLayout(self)
        v.addWidget(self.pad)
        v.addWidget(self.outline_btn)
        size_row = QtWidgets.QHBoxLayout()
        size_row.addWidget(QtWidgets.QLabel(tr("Dot size")))
        size_row.addWidget(self.size_slider, 1)
        size_row.addWidget(self.size_value)
        v.addLayout(size_row)
        v.addWidget(QtWidgets.QLabel(tr("Hue")))
        v.addWidget(self.h)
        rgb = QtWidgets.QHBoxLayout()
        rgb.addLayout(row("R", self.r))
        rgb.addLayout(row("G", self.g))
        rgb.addLayout(row("B", self.b))
        v.addLayout(rgb)
        hh = QtWidgets.QHBoxLayout()
        hh.addWidget(QtWidgets.QLabel(tr("Hex")))
        hh.addWidget(self.hex)
        hh.addStretch(1)
        hh.addWidget(self.prev)
        v.addLayout(hh)
        v.addWidget(QtWidgets.QLabel(tr("Presets")))
        v.addLayout(grid)
        bt = QtWidgets.QHBoxLayout()
        ok = QtWidgets.QPushButton(tr("OK"))
        ca = QtWidgets.QPushButton(tr("Cancel"))
        bt.addStretch(1)
        bt.addWidget(ok)
        bt.addWidget(ca)
        v.addLayout(bt)

        self.h.valueChanged.connect(self._h_changed)
        self.pad.changed.connect(self._sv_changed)
        self.r.valueChanged.connect(self._rgb_changed)
        self.g.valueChanged.connect(self._rgb_changed)
        self.b.valueChanged.connect(self._rgb_changed)
        self.hex.editingFinished.connect(self._hex_changed)
        ok.clicked.connect(self.accept)
        ca.clicked.connect(self.reject)

        self._lock = False
        self._from_color(start)

    def _preview(self, c: QtGui.QColor):
        self.prev.setStyleSheet(f"background: rgb({c.red()},{c.green()},{c.blue()}); border:1px solid #3a3c40;")

    def _set_hex(self, hx: str):
        c = QtGui.QColor(hx if hx.startswith("#") else "#" + hx)
        if c.isValid():
            self._from_color(c)

    def _hex_changed(self):
        self._set_hex(self.hex.text().strip())

    def _h_changed(self, h: int):
        if self._lock:
            return
        self._lock = True
        self.pad.setHue(h)
        self._sync_rgb_hex(self.selectedColor())
        self._lock = False

    def _sv_changed(self, S: int, V: int):
        if self._lock:
            return
        self._lock = True
        c = QtGui.QColor()
        c.setHsv(self.h.value(), S, V)
        self._sync_rgb_hex(c)
        self._lock = False

    def _rgb_changed(self, _=None):
        if self._lock:
            return
        self._lock = True
        c = QtGui.QColor(self.r.value(), self.g.value(), self.b.value())
        h, S, V, _a = c.getHsv()
        h = max(0, h)
        self.h.setValue(h)
        self.pad.setHue(h)
        self.pad.setSV(S, V)
        self._sync_hex_only(c)
        self._lock = False

    def _sync_rgb_hex(self, c: QtGui.QColor):
        self._preview(c)
        self.hex.setText("#{0:02x}{1:02x}{2:02x}".format(c.red(), c.green(), c.blue()))
        self.r.setValue(c.red())
        self.g.setValue(c.green())
        self.b.setValue(c.blue())

    def _sync_hex_only(self, c: QtGui.QColor):
        self._preview(c)
        self.hex.setText("#{0:02x}{1:02x}{2:02x}".format(c.red(), c.green(), c.blue()))

    def _from_color(self, c: QtGui.QColor):
        h, S, V, _a = c.getHsv()
        h = max(0, h)
        self._lock = True
        self.h.setValue(h)
        self.pad.setHue(h)
        self.pad.setSV(S, V)
        self._sync_rgb_hex(c)
        self._lock = False

    def selectedColor(self) -> QtGui.QColor:
        c = QtGui.QColor()
        c.setHsv(self.h.value(), self.pad.s, self.pad.v)
        return c

    def selectedSize(self) -> int:
        return int(self.size_slider.value())

    def _pick_outline(self):
        c = QtWidgets.QColorDialog.getColor(self.outline_color, self, "Choose outline color")
        if c.isValid():
            self.outline_color = c
            self.outline_btn.setText(tr("Outline color") + ": " + c.name())

    def selectedOutline(self) -> QtGui.QColor:
        return QtGui.QColor(self.outline_color)

class DotChip(QtWidgets.QPushButton):
    changed = QtCore.Signal(QtGui.QColor)
    sizeChanged = QtCore.Signal(int)
    outlineChanged = QtCore.Signal(QtGui.QColor)
    def __init__(self, fill: QtGui.QColor, border=QtGui.QColor(214, 214, 214), start_size=6, p=None):
        super().__init__(p)
        self.fill = QtGui.QColor(fill)
        self.border = QtGui.QColor(border)
        self.dot_size = int(start_size)
        self.setFixedSize(20, 20)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.clicked.connect(self.pick)
        self._paint()

    def _paint(self):
        f = self.fill
        b = self.border
        self.setStyleSheet(
            "QPushButton{"
            f"border:2px solid rgb({b.red()},{b.green()},{b.blue()});"
            "border-radius:10px;"
            f"background: rgb({f.red()},{f.green()},{f.blue()});"
            "}"
            "QPushButton:hover { background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,50), stop:1 transparent); }"
        )

    def setFill(self, c: QtGui.QColor):
        self.fill = QtGui.QColor(c)
        self._paint()
        self.changed.emit(self.fill)

    def pick(self):
        d = AdvColorDlg(self.fill, self.dot_size, self.border, self)
        if ICON:
            d.setWindowIcon(QtGui.QIcon(ICON))
        if d.exec() == QtWidgets.QDialog.Accepted:
            self.setFill(d.selectedColor())
            self.border = d.selectedOutline()
            self._paint()
            self.outlineChanged.emit(self.border)
            self.dot_size = d.selectedSize()
            self.sizeChanged.emit(self.dot_size)


class CrosshairCanvas(QtWidgets.QWidget):
    """Centered 16x16 pixel-art editor; each pointer action paints one grid cell."""
    GRID = 16
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QtGui.QImage(self.GRID, self.GRID, QtGui.QImage.Format_ARGB32)
        self.image.fill(QtCore.Qt.transparent)
        self.color = QtGui.QColor("#ff3030")
        self.tool = "draw"
        self.setMinimumSize(320, 320)
    def _grid_rect(self):
        side = min(self.width(), self.height())
        side = max(self.GRID, side - (side % self.GRID))
        return QtCore.QRect((self.width()-side)//2, (self.height()-side)//2, side, side)
    def paintEvent(self, event):
        p=QtGui.QPainter(self); p.fillRect(self.rect(), QtGui.QColor("#242629"))
        target=self._grid_rect(); cell=target.width()//self.GRID
        for y in range(self.GRID):
            for x in range(self.GRID):
                shade="#dddddd" if (x+y)%2==0 else "#aaaaaa"
                p.fillRect(target.x()+x*cell,target.y()+y*cell,cell,cell,QtGui.QColor(shade))
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform,False)
        p.drawImage(target,self.image)
        p.setPen(QtGui.QPen(QtGui.QColor("#555555"),1))
        for i in range(self.GRID+1):
            xx=target.x()+i*cell; yy=target.y()+i*cell
            p.drawLine(xx,target.top(),xx,target.bottom())
            p.drawLine(target.left(),yy,target.right(),yy)
        p.setPen(QtGui.QPen(QtGui.QColor("#eeeeee"),1,QtCore.Qt.DotLine))
        p.drawLine(target.center().x(),target.top(),target.center().x(),target.bottom())
        p.drawLine(target.left(),target.center().y(),target.right(),target.center().y())
    def _paint_at(self,pos):
        target=self._grid_rect()
        if not target.contains(pos): return
        cell=target.width()//self.GRID
        x=(pos.x()-target.x())//cell; y=(pos.y()-target.y())//cell
        if not (0<=x<self.GRID and 0<=y<self.GRID): return
        if self.tool=="erase": self.image.setPixelColor(x,y,QtGui.QColor(0,0,0,0))
        else: self.image.setPixelColor(x,y,self.color)
        self.update()
    def mousePressEvent(self,e):
        if e.button()==QtCore.Qt.LeftButton: self._paint_at(e.position().toPoint())
    def mouseMoveEvent(self,e):
        if e.buttons() & QtCore.Qt.LeftButton: self._paint_at(e.position().toPoint())

class CrosshairEditor(QtWidgets.QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("Crosshair customizer"); self.resize(520,560)
        v=QtWidgets.QVBoxLayout(self); self.canvas=CrosshairCanvas(); v.addWidget(self.canvas,1)
        tools=QtWidgets.QHBoxLayout(); self.draw=QtWidgets.QPushButton("Draw"); self.erase=QtWidgets.QPushButton("Erase"); self.color=QtWidgets.QPushButton("Color")
        for b in (self.draw,self.erase,self.color): tools.addWidget(b)
        v.addLayout(tools); self.draw.clicked.connect(lambda:setattr(self.canvas,"tool","draw")); self.erase.clicked.connect(lambda:setattr(self.canvas,"tool","erase"))
        self.color.clicked.connect(self.pick_color)
        row=QtWidgets.QHBoxLayout(); row.addWidget(QtWidgets.QLabel("Name")); self.name=QtWidgets.QLineEdit("My Crosshair"); row.addWidget(self.name,1); self.save=QtWidgets.QPushButton("Save PNG"); row.addWidget(self.save); v.addLayout(row)
        self.save.clicked.connect(self.accept)
    def pick_color(self):
        c=QtWidgets.QColorDialog.getColor(self.canvas.color,self,"Crosshair color")
        if c.isValid(): self.canvas.color=c; self.canvas.tool="draw"


class Panel(QtWidgets.QWidget):
    mapSel = QtCore.Signal(str)
    tnums = QtCore.Signal(bool)
    resetColors = QtCore.Signal()
    typeToggled = QtCore.Signal(str, bool)
    typeColor = QtCore.Signal(str, QtGui.QColor)
    typeSize = QtCore.Signal(str, int)
    typeOutline = QtCore.Signal(str, QtGui.QColor)
    typeShape = QtCore.Signal(str, str)
    typeIconMode = QtCore.Signal(str, bool)
    applyPreset = QtCore.Signal(str)
    savePreset = QtCore.Signal(str)
    presetBindEdit = QtCore.Signal(str)
    presetSelectionChanged = QtCore.Signal(str)
    deletePreset = QtCore.Signal(str)
    scaleChanged = QtCore.Signal(float)
    markerSizeChanged = QtCore.Signal(int)
    iconSizeChanged = QtCore.Signal(int)
    tintIconsChanged = QtCore.Signal(bool)
    iconVisibilityChanged = QtCore.Signal(bool)
    iconSizeForTypeChanged = QtCore.Signal(str, int)

    requestBindEdit = QtCore.Signal(str)
    resetConfig = QtCore.Signal()
    minimizeToTrayChanged = QtCore.Signal(bool)
    holdTabModeChanged = QtCore.Signal(bool)
    blockShiftTabChanged = QtCore.Signal(bool)
    forceRefresh = QtCore.Signal()
    languageChanged = QtCore.Signal(str)
    hudIconsReady = QtCore.Signal(object)
    hideCrosshairWithOverlayChanged = QtCore.Signal(bool)
    panelResized = QtCore.Signal(int, int)


    def __init__(self, type_order, type_specs, start_scale: float, binds_label_map: dict, binds_current: dict, aspect: str, config_version: str, start_min_to_tray: bool, start_hold_tab_mode: bool, start_block_shift_tab: bool, start_language: str, p=None):
        super().__init__(p, QtCore.Qt.Window | QtCore.Qt.WindowStaysOnTopHint)
        # Keep references needed for live re-translation.
        self.type_order = type_order
        self.type_specs = type_specs
        self.binds_label_map = binds_label_map
        self.aspect = aspect
        self.config_version = config_version
        self.setWindowTitle(tr("Hunt Map Overlay"))
        self.setMinimumSize(310, 420)
        self.resize(390, 650)
        self.setStyleSheet(
            "QWidget{background:#1e1f22;color:#e6e6e6;font-size:12px;}"
            "QTabWidget::pane{border:1px solid #2b2d30;top:-1px;}"
            "QTabBar::tab{background:#2b2d30;color:#aaaaaa;padding:5px 14px;border:1px solid #3a3c40;border-bottom:none;}"
            "QTabBar::tab:selected{background:#1e1f22;color:#e6e6e6;}"
            "QTabBar::tab:hover{color:#e6e6e6;}"
            "QComboBox,QSpinBox,QDoubleSpinBox{background:#2b2d30;color:#e6e6e6;border:1px solid #3a3c40;padding:2px 4px;}"
            "QPushButton{background:#2b2d30;border:1px solid #3a3c40;padding:3px 8px;}"
            "QPushButton:hover{background:#34363a;}"
            "QPushButton:disabled{color:#555555;}"
            "QLabel{color:#cfd1d4;}"
            "QCheckBox{spacing:8px;}"
            "QCheckBox::indicator{width:14px;height:14px;}"
        )

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(0)

        # Presets are presented in their own tab between Keybinds and Settings.

        tabs = QtWidgets.QTabWidget()
        self.tabs = tabs
        outer.addWidget(tabs)

        # ── Tab 1: Types ──────────────────────────────────────────────
        types_page = QtWidgets.QWidget()
        tv = QtWidgets.QVBoxLayout(types_page)
        tv.setContentsMargins(8, 8, 8, 8)
        tv.setSpacing(2)

        self.type_widgets = {}
        self.icon_preview_buttons = {}
        self.type_icon_switches = {}
        for tkey in type_order:
            spec = type_specs[tkey]
            chk = QtWidgets.QCheckBox(tr(spec["label"]))
            chip = DotChip(spec["default_fill"], spec["border"], int(spec.get("radius_px", 6)))
            shape = QtWidgets.QComboBox()
            for shape_key, shape_name in [("circle", "Circle"), ("square", "Square"), ("diamond", "Diamond"), ("triangle", "Triangle"), ("star", "Star")]:
                shape.addItem(tr(shape_name), shape_key)
            shape.setCurrentIndex(max(0, shape.findData(spec.get("shape", "circle"))))
            shape.setToolTip("POI marker shape")
            shape.setFixedWidth(82)
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(4)
            row.addWidget(chk)
            row.addStretch(1)
            row.addWidget(shape)
            mode_switch = QtWidgets.QToolButton()
            mode_switch.setText("Icon")
            mode_switch.setCheckable(True)
            mode_switch.setFixedWidth(42)
            mode_switch.setToolTip("Switch this category between its dot marker and assigned HUD icon")
            row.addWidget(mode_switch)
            self.type_icon_switches[tkey] = mode_switch
            preview = QtWidgets.QPushButton("◉")
            preview.setFixedSize(28, 24)
            preview.setToolTip("Preview assigned icon and set its individual size")
            preview.clicked.connect(lambda _, k=tkey, cb=shape: self.editCategoryIconSize(k, cb))
            row.addWidget(preview)
            self.icon_preview_buttons[tkey] = preview
            row.addWidget(chip)
            tv.addLayout(row)
            self.type_widgets[tkey] = (chk, chip, shape)
            chk.toggled.connect(lambda val, k=tkey: self.typeToggled.emit(k, val))
            chip.changed.connect(lambda col, k=tkey: self.typeColor.emit(k, col))
            chip.sizeChanged.connect(lambda size, k=tkey: self.typeSize.emit(k, size))
            chip.outlineChanged.connect(lambda col, k=tkey: self.typeOutline.emit(k, col))
            shape.currentIndexChanged.connect(lambda _idx, k=tkey, cb=shape: self.typeShape.emit(k, str(cb.currentData())))
            shape.currentIndexChanged.connect(lambda _idx, k=tkey, cb=shape: self.refreshCategoryIconPreview(k, cb))
            mode_switch.toggled.connect(lambda checked, k=tkey: self.typeIconMode.emit(k, checked))
            if tkey == "possible_xp":
                line = QtWidgets.QFrame()
                line.setFrameShape(QtWidgets.QFrame.HLine)
                line.setStyleSheet("background:#2b2d30;max-height:1px;margin:2px 0;")
                tv.addWidget(line)

        # Quick action directly below the Bileweaver Compounds category.
        icon_action_row = QtWidgets.QHBoxLayout()
        self.btn_auto_icon = QtWidgets.QPushButton("Assign Icons")
        self.btn_auto_icon.setToolTip("Automatically select the downloaded HUD icon whose name matches each POI category")
        self.btn_auto_icon.setEnabled(False)
        icon_action_row.addWidget(self.btn_auto_icon, 1)
        self.btn_toggle_icons = QtWidgets.QPushButton("Icons: On")
        self.btn_toggle_icons.setCheckable(True)
        self.btn_toggle_icons.setChecked(True)
        self.btn_toggle_icons.setToolTip("Turn all HUD icons on or off. When off, icon markers are shown as dots.")
        icon_action_row.addWidget(self.btn_toggle_icons, 1)
        tv.addLayout(icon_action_row)
        self.btn_auto_icon.clicked.connect(self.autoSelectMatchingIcons)
        self.btn_toggle_icons.toggled.connect(self._icon_visibility_button_changed)

        # Separate global size controls for normal dots and downloaded icons.
        marker_size_row = QtWidgets.QHBoxLayout()
        self.lbl_marker_size = QtWidgets.QLabel("Dot size: 1×")
        self.marker_size_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.marker_size_slider.setRange(-90, 100); self.marker_size_slider.setSingleStep(1); self.marker_size_slider.setPageStep(10); self.marker_size_slider.setValue(0)
        self.marker_size_slider.setTickPosition(QtWidgets.QSlider.TicksBelow); self.marker_size_slider.setTickInterval(10)
        self.marker_size_slider.setToolTip("Adjust all POI dot sizes: negative values shrink, positive values enlarge. 0% keeps the original size.")
        marker_size_row.addWidget(self.lbl_marker_size); marker_size_row.addWidget(self.marker_size_slider, 1)
        tv.addLayout(marker_size_row)
        self.marker_size_slider.valueChanged.connect(self._marker_size_slider_changed)

        icon_size_row = QtWidgets.QHBoxLayout()
        self.lbl_icon_size = QtWidgets.QLabel("Icon size: 1×")
        self.icon_size_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.icon_size_slider.setRange(-90, 100); self.icon_size_slider.setSingleStep(1); self.icon_size_slider.setPageStep(10); self.icon_size_slider.setValue(0)
        self.icon_size_slider.setTickPosition(QtWidgets.QSlider.TicksBelow); self.icon_size_slider.setTickInterval(10)
        self.icon_size_slider.setToolTip("Adjust all HUD icon sizes: negative values shrink, positive values enlarge. 0% keeps the original size.")
        icon_size_row.addWidget(self.lbl_icon_size); icon_size_row.addWidget(self.icon_size_slider, 1)
        tv.addLayout(icon_size_row)
        self.icon_size_slider.valueChanged.connect(self._icon_size_slider_changed)

        self.chk_tint_icons = QtWidgets.QCheckBox("Use dot color for icons")
        self.chk_tint_icons.setToolTip("Tint each selected HUD icon with that POI category's dot color")
        tv.addWidget(self.chk_tint_icons)
        self.chk_tint_icons.toggled.connect(self.tintIconsChanged.emit)

        self.btn_unselect_all = QtWidgets.QPushButton("Unselect all")
        self.btn_unselect_all.setToolTip("Clear every POI category checkmark")
        tv.addWidget(self.btn_unselect_all)
        self.btn_unselect_all.clicked.connect(
            lambda: [parts[0].setChecked(False) for parts in self.type_widgets.values()]
        )

        tv.addSpacing(6)

        map_row = QtWidgets.QHBoxLayout()
        self.map_lbl = QtWidgets.QLabel(tr("Map:"))
        map_row.addWidget(self.map_lbl)
        self.cmb = QtWidgets.QComboBox()
        for m in MAPS:
            self.cmb.addItem(tr(m), m)
        self.cmb.currentIndexChanged.connect(self._emit_map_sel)
        map_row.addWidget(self.cmb, 1)
        tv.addLayout(map_row)

        self.chk_nums = QtWidgets.QCheckBox(tr("1–4 map switch"))
        tv.addWidget(self.chk_nums)
        self.chk_nums.toggled.connect(self.tnums)

        tv.addSpacing(6)

        scale_row = QtWidgets.QHBoxLayout()
        self.scale_lbl = QtWidgets.QLabel(tr("Scale:"))
        scale_row.addWidget(self.scale_lbl)
        self.btn_dec = QtWidgets.QPushButton("−")
        self.btn_dec.setFixedWidth(26)
        self.btn_inc = QtWidgets.QPushButton("+")
        self.btn_inc.setFixedWidth(26)
        self.scale_box = QtWidgets.QDoubleSpinBox()
        self.scale_box.setRange(0.10, 5.00)
        self.scale_box.setDecimals(2)
        self.scale_box.setSingleStep(0.05)
        self.scale_box.setValue(float(start_scale))
        self.scale_box.setFixedWidth(68)
        scale_row.addWidget(self.btn_dec)
        scale_row.addWidget(self.btn_inc)
        scale_row.addStretch(1)
        scale_row.addWidget(self.scale_box)
        tv.addLayout(scale_row)
        self.btn_dec.clicked.connect(self._dec_scale)
        self.btn_inc.clicked.connect(self._inc_scale)
        self.scale_box.valueChanged.connect(lambda x: self.scaleChanged.emit(float(x)))

        tv.addSpacing(6)
        self.btn_def_colors = QtWidgets.QPushButton(tr("Reset Colors"))
        tv.addWidget(self.btn_def_colors)
        self.btn_def_colors.clicked.connect(self.resetColors)

        tv.addStretch(1)
        tabs.addTab(types_page, tr("Types"))

        # ── Tab 2: Keybinds ───────────────────────────────────────────
        kb_page = QtWidgets.QWidget()
        kv = QtWidgets.QVBoxLayout(kb_page)
        kv.setContentsMargins(8, 8, 8, 8)
        kv.setSpacing(4)

        self.kb_rows = {}
        self.kb_name_labels = {}
        for action, label in binds_label_map.items():
            row = QtWidgets.QHBoxLayout()
            name_lbl = QtWidgets.QLabel(tr(label))
            row.addWidget(name_lbl)
            row.addStretch(1)
            cur_lbl = QtWidgets.QLabel(binds_current.get(action, ""))
            cur_lbl.setStyleSheet("color:#90a0ff;")
            cur_lbl.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            row.addWidget(cur_lbl)
            btn = QtWidgets.QPushButton(tr("Set"))
            btn.setFixedWidth(36)
            row.addWidget(btn)
            kv.addLayout(row)
            self.kb_rows[action] = (btn, cur_lbl)
            self.kb_name_labels[action] = name_lbl
            btn.clicked.connect(lambda _, a=action: self.requestBindEdit.emit(a))

        kv.addStretch(1)
        tabs.addTab(kb_page, tr("Keybinds"))

        # ── Tab 3: Presets ────────────────────────────────────────────
        preset_page = QtWidgets.QWidget()
        pv = QtWidgets.QVBoxLayout(preset_page)
        pv.setContentsMargins(8, 8, 8, 8)
        pv.setSpacing(6)
        self.preset_combo = QtWidgets.QComboBox()
        self.preset_combo.setMinimumWidth(120)
        pv.addWidget(QtWidgets.QLabel("Saved presets"))
        pv.addWidget(self.preset_combo)
        preset_actions = QtWidgets.QHBoxLayout()
        self.btn_apply_preset = QtWidgets.QPushButton("Apply")
        self.btn_save_preset = QtWidgets.QPushButton("Add preset")
        self.btn_delete_preset = QtWidgets.QPushButton("Delete")
        preset_actions.addWidget(self.btn_apply_preset)
        preset_actions.addWidget(self.btn_save_preset)
        preset_actions.addWidget(self.btn_delete_preset)
        pv.addLayout(preset_actions)
        key_row = QtWidgets.QHBoxLayout()
        self.preset_key_label = QtWidgets.QLabel("Key: not set")
        key_row.addWidget(self.preset_key_label, 1)
        self.btn_preset_key = QtWidgets.QPushButton("Set key")
        key_row.addWidget(self.btn_preset_key)
        pv.addLayout(key_row)
        pv.addStretch(1)
        self.preset_combo.currentTextChanged.connect(self.presetSelectionChanged.emit)
        self.btn_apply_preset.clicked.connect(lambda: self.applyPreset.emit(str(self.preset_combo.currentText())))
        self.btn_save_preset.clicked.connect(lambda: self.savePreset.emit(""))
        self.btn_preset_key.clicked.connect(lambda: self.presetBindEdit.emit(str(self.preset_combo.currentText())))
        self.btn_delete_preset.clicked.connect(lambda: self.deletePreset.emit(str(self.preset_combo.currentText())))
        tabs.addTab(preset_page, tr("Presets"))

        # ── Tab 4: Crosshair ──────────────────────────────────────────
        crosshair_page = QtWidgets.QWidget()
        chv = QtWidgets.QVBoxLayout(crosshair_page)
        chv.setContentsMargins(8, 8, 8, 8)
        chv.setSpacing(8)
        crosshair_heading = QtWidgets.QLabel("Crosshair")
        crosshair_heading.setStyleSheet("font-size:16px;font-weight:600;padding:4px 0;")
        chv.addWidget(crosshair_heading)
        self.btn_crosshair_editor = QtWidgets.QPushButton("Crosshair customizer")
        chv.addWidget(self.btn_crosshair_editor)
        chv.addWidget(QtWidgets.QLabel("Saved crosshairs — click a preview to select"))
        self.crosshair_list = QtWidgets.QListWidget()
        self.crosshair_list.setViewMode(QtWidgets.QListView.IconMode)
        self.crosshair_list.setIconSize(QtCore.QSize(48,48))
        self.crosshair_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.crosshair_list.setMaximumHeight(160)
        self.crosshair_list.setSpacing(6)
        chv.addWidget(self.crosshair_list)
        cross_scale_row=QtWidgets.QHBoxLayout(); cross_scale_row.addWidget(QtWidgets.QLabel("Crosshair scale"))
        self.crosshair_scale = QtWidgets.QSpinBox(); self.crosshair_scale.setRange(10,500); self.crosshair_scale.setSuffix("%"); cross_scale_row.addWidget(self.crosshair_scale)
        chv.addLayout(cross_scale_row)
        cross_offset_row=QtWidgets.QHBoxLayout(); cross_offset_row.addWidget(QtWidgets.QLabel("Offset X"))
        self.crosshair_offset_x=QtWidgets.QSpinBox(); self.crosshair_offset_x.setRange(-1000,1000); cross_offset_row.addWidget(self.crosshair_offset_x)
        cross_offset_row.addWidget(QtWidgets.QLabel("Offset Y")); self.crosshair_offset_y=QtWidgets.QSpinBox(); self.crosshair_offset_y.setRange(-1000,1000); cross_offset_row.addWidget(self.crosshair_offset_y)
        chv.addLayout(cross_offset_row)
        chv.addStretch(1)
        tabs.addTab(crosshair_page, tr("Crosshair"))

        # ── Tab 5: Settings ───────────────────────────────────────────
        cfg_page = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(cfg_page)
        cv.setContentsMargins(8, 8, 8, 8)
        cv.setSpacing(6)

        # Language selector sits at the very top of Settings.
        lang_row = QtWidgets.QHBoxLayout()
        self.lang_lbl = QtWidgets.QLabel(tr("Language:"))
        lang_row.addWidget(self.lang_lbl)
        self.cmb_lang = QtWidgets.QComboBox()
        for code, name in i18n.LANGUAGES:
            self.cmb_lang.addItem(name, code)
        li = self.cmb_lang.findData(start_language)
        if li >= 0:
            self.cmb_lang.setCurrentIndex(li)
        lang_row.addWidget(self.cmb_lang, 1)
        cv.addLayout(lang_row)
        self.cmb_lang.currentIndexChanged.connect(self._emit_lang_changed)

        hud_icon_row = QtWidgets.QHBoxLayout()
        self.btn_download_hud_icons = QtWidgets.QPushButton("Download Hunt HUD icons")
        self.lbl_hud_icons = QtWidgets.QLabel("Not downloaded")
        self.lbl_hud_icons.setStyleSheet("color:#777777;font-size:11px;")
        hud_icon_row.addWidget(self.btn_download_hud_icons)
        hud_icon_row.addWidget(self.lbl_hud_icons, 1)
        cv.addLayout(hud_icon_row)
        self.btn_download_hud_icons.clicked.connect(lambda: self.hudIconsReady.emit({"start": True}))

        cv.addSpacing(4)

        self.chk_tray = QtWidgets.QCheckBox(tr("Minimize to system tray"))
        self.chk_tray.setChecked(bool(start_min_to_tray))
        cv.addWidget(self.chk_tray)
        self.chk_tray.toggled.connect(lambda b: self.minimizeToTrayChanged.emit(bool(b)))

        self.chk_hold_tab = QtWidgets.QCheckBox(tr("Hold Tab to show overlay"))
        self.chk_hold_tab.setChecked(bool(start_hold_tab_mode))
        cv.addWidget(self.chk_hold_tab)
        self.chk_hold_tab.toggled.connect(lambda b: self.holdTabModeChanged.emit(bool(b)))

        self.chk_block_shift_tab = QtWidgets.QCheckBox(tr("Block Shift+Tab"))
        self.chk_block_shift_tab.setChecked(bool(start_block_shift_tab))
        cv.addWidget(self.chk_block_shift_tab)
        self.chk_block_shift_tab.toggled.connect(lambda b: self.blockShiftTabChanged.emit(bool(b)))

        self.chk_hide_crosshair_with_overlay = QtWidgets.QCheckBox("Hide Crosshair with overlay")
        self.chk_hide_crosshair_with_overlay.setChecked(False)
        self.chk_hide_crosshair_with_overlay.setToolTip("When enabled, hiding the POI overlay also hides the crosshair.")
        cv.addWidget(self.chk_hide_crosshair_with_overlay)
        self.chk_hide_crosshair_with_overlay.toggled.connect(self.hideCrosshairWithOverlayChanged.emit)

        cv.addSpacing(4)
        self.btn_reset_cfg = QtWidgets.QPushButton(tr("Reset to Default Config"))
        cv.addWidget(self.btn_reset_cfg)
        self.btn_reset_cfg.clicked.connect(self.resetConfig)

        cv.addSpacing(8)

        self.chk_backup_before_update = QtWidgets.QCheckBox("Back up files before replacing them")
        self.chk_backup_before_update.setChecked(True)
        self.chk_backup_before_update.setToolTip("Creates timestamped backups before updates.")
        cv.addWidget(self.chk_backup_before_update)
        backup_row = QtWidgets.QHBoxLayout()
        self.btn_create_backup = QtWidgets.QPushButton("Create Backup")
        self.btn_restore_backup = QtWidgets.QPushButton("Restore Backup")
        backup_row.addWidget(self.btn_create_backup)
        backup_row.addWidget(self.btn_restore_backup)
        cv.addLayout(backup_row)

        update_row = QtWidgets.QHBoxLayout()
        self.update_label = QtWidgets.QLabel(tr("Data: checking..."))
        self.update_label.setStyleSheet("color:#666666;font-size:11px;")
        update_row.addWidget(self.update_label)
        update_row.addStretch(1)
        self.btn_force_refresh = QtWidgets.QPushButton("Refresh POI")
        self.btn_force_refresh.setFixedWidth(90)
        update_row.addWidget(self.btn_force_refresh)
        cv.addLayout(update_row)
        self.btn_force_refresh.clicked.connect(self.forceRefresh)

        cv.addSpacing(2)
        info_style = "color:#555555;font-size:11px;"
        self.lbl_info = QtWidgets.QLabel(f"Aspect: {aspect}  |  v{config_version}")
        self.lbl_info.setStyleSheet(info_style)
        cv.addWidget(self.lbl_info)
        lbl_path = QtWidgets.QLabel("%LOCALAPPDATA%\\HuntOverlay")
        lbl_path.setStyleSheet(info_style)
        cv.addWidget(lbl_path)

        cv.addStretch(1)
        tabs.addTab(cfg_page, tr("Settings"))

    def _icon_visibility_button_changed(self, enabled):
        self.btn_toggle_icons.setText("Icons: On" if enabled else "Icons: Off")
        self.iconVisibilityChanged.emit(bool(enabled))

    def _marker_size_slider_changed(self, value):
        self.lbl_marker_size.setText(f"Dot size: {int(value):+d}%")
        self.markerSizeChanged.emit(int(value))

    def setMarkerSizeScale(self, value):
        value = max(-90, min(100, int(value)))
        self.marker_size_slider.blockSignals(True); self.marker_size_slider.setValue(value); self.marker_size_slider.blockSignals(False)
        self.lbl_marker_size.setText(f"Dot size: {value:+d}%")

    def _icon_size_slider_changed(self, value):
        self.lbl_icon_size.setText(f"Icon size: {int(value):+d}%")
        self.iconSizeChanged.emit(int(value))

    def setIconSizeScale(self, value):
        value = max(-90, min(100, int(value)))
        self.icon_size_slider.blockSignals(True); self.icon_size_slider.setValue(value); self.icon_size_slider.blockSignals(False)
        self.lbl_icon_size.setText(f"Icon size: {value:+d}%")

    def refreshCategoryIconPreview(self, tkey, combo):
        btn=self.icon_preview_buttons.get(tkey)
        if not btn: return
        val=str(combo.currentData() or "")
        pm=QtGui.QPixmap(os.path.join(udir(),"hud_icons",val[5:])) if val.startswith("icon:") else QtGui.QPixmap()
        if not pm.isNull(): btn.setIcon(QtGui.QIcon(pm)); btn.setIconSize(QtCore.QSize(20,20)); btn.setText("")
        else: btn.setIcon(QtGui.QIcon()); btn.setText("◉")

    def editCategoryIconSize(self, tkey, combo):
        dlg=QtWidgets.QDialog(self); dlg.setWindowTitle("Assigned icon")
        v=QtWidgets.QVBoxLayout(dlg); preview=QtWidgets.QLabel(); preview.setAlignment(QtCore.Qt.AlignCenter); preview.setMinimumSize(120,100)
        value=str(combo.currentData() or "")
        if value.startswith("icon:"):
            path=os.path.join(udir(),"hud_icons",value[5:]); pm=QtGui.QPixmap(path)
            if not pm.isNull(): preview.setPixmap(pm.scaled(96,96,QtCore.Qt.KeepAspectRatio,QtCore.Qt.SmoothTransformation))
        else: preview.setText("No icon assigned")
        v.addWidget(preview); v.addWidget(QtWidgets.QLabel("Assigned icon size"))
        size=QtWidgets.QSpinBox(); size.setRange(1,10); size.setValue(int(getattr(self,"category_icon_sizes",{}).get(tkey,1))); v.addWidget(size)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel); v.addWidget(buttons); buttons.accepted.connect(dlg.accept); buttons.rejected.connect(dlg.reject)
        if dlg.exec()==QtWidgets.QDialog.Accepted: self.iconSizeForTypeChanged.emit(tkey,size.value())

    def setHudIcons(self, icons):
        """Populate each POI shape selector with neatly grouped, shortened HUD names."""
        import re
        self.hud_icon_paths = dict(icons or {})
        # Group icons by the HUD page's actual subject areas, not by a
        # single catch-all bucket. The source filenames vary, so classify by
        # meaningful terms and remove the displayed group prefix from names.
        groups = [
            ("Event Markers", ("bileweaver", "webbed hunter", "high striker", "cargo", "event", "circus", "cache", "hoard", "scout tower", "convoy", "stronghold")),
            ("Map", ("map", "minimap", "player icon", "teammate icon", "extraction point", "supply point", "location of")),
            ("Targets", ("assassin", "butcher", "scrapbeak", "spider", "hellborn", "rotjaw", "bloodskin", "boss", "wild target", "caged boss", "bounty token", "wellspring")),
            ("Movement", ("crouch", "breath", "elevator", "movement", "beetle")),
            ("Buffs & Status", ("regeneration", "stamina", "poison", "wet", "weighed down", "bleed", "burn", "status", "effect")),
            ("Teammates", ("hunter", "teammate", "downed", "dead hunter", "revive", "team")),
            ("Tarot Cards", ("chariot", "devil", "sun", "tarot", "destiny")),
            ("Melee Weapons", ("sledgehammer", "wood axe", "shovel", "pitchfork", "melee")),
            ("Weapons", ("weapon", "maxim", "sealed weapon")),
            ("Fire & Light", ("lantern", "water bottle", "fire", "light")),
            ("Traps", ("trap", "trip mine", "dynamite satchel")),
            ("Resupply", ("ammo", "tool box", "saddle bag", "beetle cocoon", "resupply", "crate", "pack")),
            ("Traits", ("trait", "charm")),
            ("Healing", ("health", "healing", "medical", "vitality")),
            ("Currency", ("cash", "blood bond", "purse", "register")),
            ("Envelopes & Rewards", ("envelope", "experience", "upgrade point", "pledge mark", "dark sight boost", "four shot boon")),
            ("Unlocks", ("gun oil", "blueprint", "unlock")),
            ("Barrels", ("barrel", "powder keg")),
            ("Music", ("piano", "gramophone", "music")),
            ("Gameplay", ("rift", "clue", "trace", "ping", "bounty")),
            ("Noise Traps", ("chicken", "dog coop", "horse", "cow", "crow", "duck", "bat")),
        ]
        def classify_icon(raw_name):
            clean = re.sub(r"(?i)^hud[ _-]*", "", str(raw_name)).replace("_", " ").replace("-", " ")
            clean = re.sub(r"(?i)\bicon\b|\bping[ _-]*marker\b", " ", clean)
            clean = re.sub(r"\s+", " ", clean).strip()
            low = clean.lower()
            for family, terms in groups:
                if any(term in low for term in terms):
                    child = clean
                    # Strip the group wording only when it is a leading prefix.
                    child = re.sub(r"(?i)^" + re.escape(family).replace(r"\ ", r"\s+") + r"[ _:-]*", "", child).strip()
                    prefix_aliases = {"Map": ("map", "minimap"), "Targets": ("target", "boss target", "wild target"),
                        "Movement": ("movement",), "Buffs & Status": ("effect", "status", "buff"),
                        "Teammates": ("teammate", "team"), "Tarot Cards": ("tarot card",),
                        "Melee Weapons": ("melee weapon",), "Weapons": ("weapon",),
                        "Fire & Light": ("fire", "light"), "Traps": ("trap",), "Resupply": ("resupply",),
                        "Traits": ("trait",), "Healing": ("healing",), "Currency": ("currency",),
                        "Envelopes & Rewards": ("envelope",), "Unlocks": ("unlock",), "Barrels": ("barrel",),
                        "Music": ("music",), "Gameplay": ("gameplay",), "Noise Traps": ("noise trap",),
                        "Event Markers": ("event",)}
                    for alias in prefix_aliases.get(family, ()):
                        child = re.sub(r"(?i)^" + re.escape(alias) + r"[ _:-]+", "", child).strip()
                    return family, child or clean
            # No miscellaneous bucket: retain a useful, separate group based
            # on the first meaningful word so unknown/new wiki icons stay sorted.
            tokens = clean.split()
            family = tokens[0].title() if len(tokens) > 1 else "Other Icons"
            child = " ".join(tokens[1:]) if len(tokens) > 1 else clean
            return family, child or clean

        for _key, (_chk, _chip, combo) in self.type_widgets.items():
            current = str(combo.currentData() or "circle")
            model = QtGui.QStandardItemModel(combo)
            for shape_key, shape_name in [("circle", "Circle"), ("square", "Square"), ("diamond", "Diamond"), ("triangle", "Triangle"), ("star", "Star")]:
                item = QtGui.QStandardItem(tr(shape_name)); item.setData(shape_key, QtCore.Qt.UserRole); model.appendRow(item)
            grouped = {}
            for name, path in self.hud_icon_paths.items():
                family, child = classify_icon(name)
                grouped.setdefault(family, []).append((child, name, path))
            for family in sorted(grouped, key=lambda x: (x != "Map", x.lower())):
                heading = QtGui.QStandardItem(family)
                heading.setFlags(QtCore.Qt.NoItemFlags)
                heading.setFont(QtGui.QFont(combo.font().family(), combo.font().pointSize(), QtGui.QFont.Bold))
                model.appendRow(heading)
                for child, name, path in sorted(grouped[family], key=lambda x: x[0].lower()):
                    item = QtGui.QStandardItem(child)
                    item.setData("icon:" + os.path.basename(path), QtCore.Qt.UserRole)
                    model.appendRow(item)
            # Replacing a QComboBox model can emit currentIndexChanged. Block
            # those signals so the temporary default selection never overwrites
            # the user's persisted icon assignment in self.types/config.json.
            combo.blockSignals(True)
            try:
                combo.setModel(model)
                idx = combo.findData(current)
                if idx < 0 and isinstance(current, str) and current.startswith("icon:"):
                    # Keep saved assignments visible even if the wiki listing
                    # changed or the cache is temporarily incomplete.
                    saved_item = QtGui.QStandardItem(os.path.splitext(os.path.basename(current[5:]))[0].replace("_", " "))
                    saved_item.setData(current, QtCore.Qt.UserRole)
                    model.appendRow(saved_item)
                    idx = combo.findData(current)
                combo.setCurrentIndex(idx if idx >= 0 else 0)
            finally:
                combo.blockSignals(False)
        for tkey, (_chk, _chip, combo) in self.type_widgets.items():
            btn=self.icon_preview_buttons.get(tkey)
            if btn:
                val=str(combo.currentData() or "")
                pm=QtGui.QPixmap(os.path.join(udir(),"hud_icons",val[5:])) if val.startswith("icon:") else QtGui.QPixmap()
                if not pm.isNull(): btn.setIcon(QtGui.QIcon(pm)); btn.setIconSize(QtCore.QSize(20,20)); btn.setText("")
                else: btn.setIcon(QtGui.QIcon()); btn.setText("◉")
        self.lbl_hud_icons.setText(f"{len(self.hud_icon_paths)} icons ready")
        self.btn_download_hud_icons.setEnabled(True)
        self.btn_auto_icon.setEnabled(bool(self.hud_icon_paths))

    def autoSelectMatchingIcons(self):
        """Select the closest-named downloaded HUD icon for each POI category."""
        import re
        from difflib import SequenceMatcher

        def words(value):
            # Split camelCase and punctuation, then ignore generic file/UI words.
            value = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(value))
            parts = re.findall(r"[a-z0-9]+", value.lower())
            ignored = {"hud", "icon", "icons", "file", "image", "img", "poi", "the"}
            return [w for w in parts if w not in ignored]

        def score(left, right):
            a, b = " ".join(words(left)), " ".join(words(right))
            if not a or not b:
                return 0.0
            compact_a, compact_b = a.replace(" ", ""), b.replace(" ", "")
            if compact_a == compact_b:
                return 1.0
            if len(compact_a) >= 4 and (compact_a in compact_b or compact_b in compact_a):
                return 0.88
            sequence = SequenceMatcher(None, compact_a, compact_b).ratio()
            wa, wb = set(words(left)), set(words(right))
            overlap = len(wa & wb) / max(1, len(wa | wb))
            # Token overlap helps names such as "Ammo Box" and "Ammo";
            # sequence similarity catches small spelling/plural differences.
            return max(sequence, overlap * 0.9)

        icon_names = list(self.hud_icon_paths.keys())
        changed = 0
        for tkey, (_chk, _chip, combo) in self.type_widgets.items():
            category_name = self.type_specs.get(tkey, {}).get("label", tkey)
            # User-curated semantic overrides are checked first; fuzzy matching
            # remains the fallback for categories not listed here.
            alias_map = {
                "ammo crate": ["armories", "armory", "armories icon"],
                "ammo crates": ["armories", "armory"],
                "hunting tower": ["cash purse", "money purse"],
                "watchtower": ["blood bond purse", "blood bond"],
                "workbenches": ["gun oil", "weapon oil"],
                "workbench": ["gun oil", "weapon oil"],
                "crashed ballon": ["cargo crate", "cargo"],
                "crashed balloon": ["cargo crate", "cargo"],
                "wild target": ["hellborn", "hell born"],
                "beetle": ["beetle cocoon", "beetle cocoon"],
                "melee weapon": ["shovel"],
                "melee weapons": ["shovel"],
                "compounds": ["sealed bounty", "sealed bounty token"],
            }
            norm_cat = " ".join(words(category_name or tkey))
            candidates = [tkey, category_name] + alias_map.get(norm_cat, [])
            matches = []
            for icon_name in icon_names:
                best = max((score(candidate, icon_name) for candidate in candidates), default=0.0)
                if any(score(alias, icon_name) >= 0.88 for alias in alias_map.get(norm_cat, [])):
                    best = max(best, 1.15)
                if best >= 0.52:
                    matches.append((best, icon_name))
            if matches:
                matches.sort(key=lambda item: (-item[0], len(item[1]), item[1].lower()))
                icon_name = matches[0][1]
                value = "icon:" + os.path.basename(self.hud_icon_paths[icon_name])
                idx = combo.findData(value)
                if idx >= 0 and combo.currentIndex() != idx:
                    combo.setCurrentIndex(idx)
                    changed += 1
        self.lbl_hud_icons.setText(f"{len(self.hud_icon_paths)} icons ready · {changed} matched")

    def _dec_scale(self):
        self.scale_box.setValue(max(self.scale_box.minimum(), self.scale_box.value() - 0.05))

    def _inc_scale(self):
        self.scale_box.setValue(min(self.scale_box.maximum(), self.scale_box.value() + 0.05))

    def _emit_map_sel(self, _idx: int):
        # Emit the English map key (item data), not the translated display text.
        key = self.cmb.currentData()
        if key:
            self.mapSel.emit(str(key))

    def _emit_lang_changed(self, _idx: int):
        code = self.cmb_lang.currentData()
        if code:
            self.languageChanged.emit(str(code))

    def retranslate_ui(self):
        """Re-apply tr() to every static widget after the language changes.
        Per-keybind key labels (e.g. 'Tab') are refreshed by the Overlay via
        setKeybindLabel since they depend on runtime bind state."""
        self.setWindowTitle(tr("Hunt Map Overlay"))

        # Tabs (index order: Types, Keybinds, Presets, Crosshair, Settings).
        self.tabs.setTabText(0, tr("Types"))
        self.tabs.setTabText(1, tr("Keybinds"))
        self.tabs.setTabText(2, tr("Presets"))
        self.tabs.setTabText(3, tr("Crosshair"))
        self.tabs.setTabText(4, tr("Settings"))

        # Type checkboxes.
        for tkey in self.type_order:
            chk, _chip, _shape = self.type_widgets[tkey]
            chk.setText(tr(self.type_specs[tkey]["label"]))
            shape = self.type_widgets[tkey][2]
            for i, shape_name in enumerate(("Circle", "Square", "Diamond", "Triangle", "Star")):
                shape.setItemText(i, tr(shape_name))

        # Types tab controls.
        self.map_lbl.setText(tr("Map:"))
        self.chk_nums.setText(tr("1–4 map switch"))
        self.scale_lbl.setText(tr("Scale:"))
        self.btn_def_colors.setText(tr("Reset Colors"))

        # Map combobox display text (keep selection and English item data).
        self.cmb.blockSignals(True)
        for i in range(self.cmb.count()):
            key = self.cmb.itemData(i)
            self.cmb.setItemText(i, tr(str(key)))
        self.cmb.blockSignals(False)

        # Keybind action name labels and Set buttons.
        for action, lbl in self.binds_label_map.items():
            if action in self.kb_name_labels:
                self.kb_name_labels[action].setText(tr(lbl))
            entry = self.kb_rows.get(action)
            if entry:
                entry[0].setText(tr("Set"))

        # Settings tab.
        self.lang_lbl.setText(tr("Language:"))
        self.chk_tray.setText(tr("Minimize to system tray"))
        self.chk_hold_tab.setText(tr("Hold Tab to show overlay"))
        self.chk_block_shift_tab.setText(tr("Block Shift+Tab"))
        self.btn_reset_cfg.setText(tr("Reset to Default Config"))
        self.btn_force_refresh.setText("Refresh POI")
        self.lbl_info.setText(f"Aspect: {self.aspect}  |  v{self.config_version}")

    def setTypeState(self, tkey: str, enabled: bool, fill_color: QtGui.QColor):
        chk, chip, shape = self.type_widgets[tkey]
        chk.blockSignals(True)
        chip.blockSignals(True)
        chk.setChecked(bool(enabled))
        chip.setFill(fill_color)
        chip.blockSignals(False)
        chk.blockSignals(False)

    def setMap(self, name: str):
        i = self.cmb.findData(name)
        if i >= 0:
            self.cmb.blockSignals(True)
            self.cmb.setCurrentIndex(i)
            self.cmb.blockSignals(False)

    def setPresets(self, names, selected=""):
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems(list(names))
        if selected:
            ix = self.preset_combo.findText(selected)
            if ix >= 0: self.preset_combo.setCurrentIndex(ix)
        self.preset_combo.blockSignals(False)

    def setPresetKeyLabel(self, value):
        self.preset_key_label.setText("Key: " + (value or "not set"))

    def setLastUpdateText(self, txt: str):
        self.update_label.setText(txt)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.panelResized.emit(self.width(), self.height())

    def setKeybindLabel(self, action: str, txt: str):
        entry = self.kb_rows.get(action)
        if entry:
            entry[1].setText(txt)

class Overlay(QtWidgets.QWidget):
    dataUpdateFinished = QtCore.Signal(str)  # emits timestamp string

    def __init__(self):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setMouseTracking(False)
        self._set_overlay_to_primary_monitor()


        if ICON:
            QtWidgets.QApplication.instance().setWindowIcon(QtGui.QIcon(ICON))
            self.setWindowIcon(QtGui.QIcon(ICON))

        if not os.path.isfile(DATA_PATH):
            raise RuntimeError(f"Missing data.json in {udir()}")
        if not os.path.isfile(STYLE_PATH):
            raise RuntimeError(f"Missing poiData.json in {udir()}")

        self.game_data = load_json(DATA_PATH)
        self.fmt = detect_data_format(self.game_data)
        if self.fmt == "unknown":
            raise RuntimeError("Unrecognized data.json format")

        self.poi_style = load_json(STYLE_PATH)

        # Order of types controls draw order and GUI ordering.
        # Stable superset so the panel can expose new categories immediately after
        # a refresh, even when the bundled seed style file is from the older schema.
        self.type_order = [
            "possible_xp", "spawns", "extractions", "bounty_clash_extractions",
            "armories", "towers", "big_towers", "scout_towers", "workbenches",
            "crashed_balloons", "wild_targets", "brutes", "beetles", "easter_eggs",
            "melee_weapons", "cash_registers", "compounds", "supply_points",
            "postal_supplies", "clockmaker_supplies", "firefighter_supplies",
            "medical_supplies", "military_supplies", "bileweaver_compounds",
        ]
        for _spec in self.poi_style.values():
            if isinstance(_spec, dict) and _spec.get("categories"):
                _cat = str(_spec["categories"])
                if _cat not in self.type_order:
                    self.type_order.append(_cat)

        self.type_specs = self._build_type_specs()

        W, H = screenWH()
        self.aspect = detect_aspect_label(W, H)

        self.data = load_or_replace_config()
        self._load_state_from_config(self.data)

        # Build the panel window.
        binds_label_map = {
            "toggle_master": "Toggle master",
            "toggle_overlay": "Toggle overlay",
            "toggle_crosshair": "Show / hide crosshair",
            "hide_overlay": "Hide overlay",
            "map_1": "Map 1  Stillwater",
            "map_2": "Map 2  Lawson",
            "map_3": "Map 3  DeSalle",
            "map_4": "Map 4  Mammon",
            "hide_hovered": "Hide hovered POI",
        }
        binds_current = {a: self._bind_label(a) for a in binds_label_map}
        self.panel = Panel(self.type_order, self.type_specs, self.global_scale, binds_label_map, binds_current, self.aspect, CONFIG_VERSION, self.minimize_to_tray, self.hold_tab_mode, self.block_shift_tab, self.language)
        if ICON:
            self.panel.setWindowIcon(QtGui.QIcon(ICON))
        self.panel.resize(*self.panel_size)
        self.panel.chk_hide_crosshair_with_overlay.setChecked(self.hide_crosshair_with_overlay)

        # Wire GUI events.
        self.panel.tnums.connect(self._set_num_switch)
        self.panel.mapSel.connect(self.switch)
        self.panel.resetColors.connect(self._reset_colors)
        self.panel.typeToggled.connect(self._type_toggle)
        self.panel.typeColor.connect(self._type_color)
        self.panel.typeSize.connect(self._type_size)
        self.panel.typeOutline.connect(self._type_outline)
        self.panel.typeShape.connect(self._type_shape)
        self.panel.typeIconMode.connect(self._type_icon_mode)
        self.panel.applyPreset.connect(self._apply_preset)
        self.panel.savePreset.connect(self._save_preset)
        self.panel.presetBindEdit.connect(self._edit_preset_keybind)
        self.panel.deletePreset.connect(self._delete_preset)
        self.panel.presetSelectionChanged.connect(lambda name: self.panel.setPresetKeyLabel(self._preset_bind_label(name)))
        self.panel.scaleChanged.connect(self._scale_changed)
        self.panel.markerSizeChanged.connect(self._marker_size_changed)
        self.panel.iconSizeChanged.connect(self._icon_size_changed)
        self.panel.iconSizeForTypeChanged.connect(self._category_icon_size_changed)
        self.panel.tintIconsChanged.connect(self._tint_icons_changed)
        self.panel.iconVisibilityChanged.connect(self._icon_visibility_changed)
        self.panel.requestBindEdit.connect(self._edit_keybind)
        self.panel.resetConfig.connect(self._reset_config_to_defaults)
        self.panel.minimizeToTrayChanged.connect(self._set_minimize_to_tray)
        self.panel.holdTabModeChanged.connect(self._set_hold_tab_mode)
        self.panel.blockShiftTabChanged.connect(self._set_block_shift_tab)
        self.panel.hideCrosshairWithOverlayChanged.connect(self._set_hide_crosshair_with_overlay)
        self.panel.panelResized.connect(self._panel_resized)
        self.panel.forceRefresh.connect(self._force_data_refresh)
        self.panel.btn_create_backup.clicked.connect(self._create_manual_backup)
        self.panel.btn_restore_backup.clicked.connect(self._restore_manual_backup)
        self.panel.btn_crosshair_editor.clicked.connect(self._open_crosshair_editor)
        self.panel.crosshair_list.itemClicked.connect(self._select_crosshair_item)
        self.panel.crosshair_scale.setValue(self.crosshair_scale)
        self.panel.crosshair_offset_x.setValue(self.crosshair_offset_x)
        self.panel.crosshair_offset_y.setValue(self.crosshair_offset_y)
        self.panel.crosshair_scale.valueChanged.connect(self._crosshair_scale_changed)
        self.panel.crosshair_offset_x.valueChanged.connect(self._crosshair_offset_changed)
        self.panel.crosshair_offset_y.valueChanged.connect(self._crosshair_offset_changed)
        self._refresh_crosshair_previews()
        self.panel.languageChanged.connect(self._set_language)
        self.hud_icon_paths = {}
        self.hud_icon_pixmaps = {}
        self.panel.hudIconsReady.connect(self._handle_hud_icon_request)

        # Reuse previously downloaded HUD icons on every launch; no repeat download needed.
        self.hud_icon_paths = _load_cached_hud_icon_assets()
        if self.hud_icon_paths:
            self.panel.setHudIcons(self.hud_icon_paths)

        # Restore each category's saved selector value after the HUD icon
        # model has been populated. The selector widgets are created with
        # default shapes, so without this step the UI looks unassigned until
        # the user presses Assign Icons, even though the renderer has the
        # saved values. Never run auto-matching here: restore the exact icon
        # the user had selected when the app was closed.
        for tkey in self.type_order:
            saved_shape = str(self.types.get(tkey, {}).get("shape", self.type_specs[tkey].get("shape", "circle")))
            if not saved_shape.startswith("icon:"):
                continue
            _chk, _chip, combo = self.panel.type_widgets[tkey]
            idx = combo.findData(saved_shape)
            if idx < 0:
                # Keep the saved assignment visible even if the cached icon
                # list is temporarily unavailable or the wiki renamed it.
                label = os.path.splitext(os.path.basename(saved_shape[5:]))[0].replace("_", " ")
                item = QtGui.QStandardItem(label or "Saved icon")
                item.setData(saved_shape, QtCore.Qt.UserRole)
                combo.model().appendRow(item)
                idx = combo.findData(saved_shape)
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)
            self.panel.refreshCategoryIconPreview(tkey, combo)

        # Seed GUI with current state.
        self.panel.chk_nums.setChecked(self.num_sw)
        self.panel.setMarkerSizeScale(self.marker_size_scale)
        self.panel.setIconSizeScale(self.icon_size_scale)
        self.panel.category_icon_sizes = {k:int(self.types[k].get("icon_size",1)) for k in self.type_order}
        for k in self.type_order:
            sw = self.panel.type_icon_switches.get(k)
            if sw:
                sw.blockSignals(True)
                sw.setChecked(bool(self.types[k].get("display_icon", False)))
                sw.blockSignals(False)
        self.panel.chk_tint_icons.setChecked(self.tint_icons)
        self.panel.btn_toggle_icons.blockSignals(True)
        self.panel.btn_toggle_icons.setChecked(self.icons_enabled)
        self.panel.btn_toggle_icons.setText("Icons: On" if self.icons_enabled else "Icons: Off")
        self.panel.btn_toggle_icons.blockSignals(False)
        self._ensure_default_crosshairs()
        self._refresh_crosshair_previews()
        self.panel.setMap(self.prof)
        self.panel.setPresets(sorted(self.presets.keys()))
        self.panel.setPresetKeyLabel(self._preset_bind_label(self.panel.preset_combo.currentText()) if self.panel.preset_combo.currentText() else "not set")
        for k in self.type_order:
            self.panel.setTypeState(k, self.types[k]["enabled"], rgb2q(self.types[k]["color"], self.type_specs[k]["default_fill"]))
            self.panel.type_widgets[k][1].dot_size = int(self.types[k].get("size", self.type_specs[k].get("radius_px", 6)))
            self.panel.type_widgets[k][1].border = rgb2q(self.types[k].get("outline"), self.type_specs[k]["border"])
            self.panel.type_widgets[k][1]._paint()
            si = self.panel.type_widgets[k][2].findData(self.types[k].get("shape", "circle"))
            if si >= 0: self.panel.type_widgets[k][2].setCurrentIndex(si)

        self.panel.move(40, 40)

        # System tray setup.
        self.tray = None
        if self.minimize_to_tray:
            self._ensure_tray()

        # Make overlay click through and topmost on primary monitor.
        click_through(int(self.winId()))
        self._sync_overlay_window()
        topmost(int(self.winId()))

        # Edge detection for hotkeys so they do not toggle repeatedly while held.
        self.p_toggle_master = False
        self.p_hide = False
        self.p_toggle_overlay = False
        self.p_hide_hovered = False

        # Hover state is computed each tick when visible.
        self.hover = None
        self.hover_radius = 10

        # Cache computed point lists per map to avoid rebuilding every frame.
        self.cache = {}
        self._rebuild_all_caches()

        # Save once at the end to ensure config contains any missing keys we added.
        self._save()
        
        # Start with the control panel minimized to tray.
        if self.minimize_to_tray:
            self._hide_panel_to_tray()
        else:
            self.panel.show()
        # Timer tick drives input polling and hover updates.
        self.t = QtCore.QTimer(self)
        self.t.timeout.connect(self._tick_safe)
        self.t.start(16)

        # Minimize to tray needs access to the panel state changes.
        self.panel.installEventFilter(self)

        # Wire data update signal and seed the label with last known timestamp.
        self._update_running = False
        self.dataUpdateFinished.connect(self._on_data_update_finished)
        self.panel.setLastUpdateText(format_last_update(load_update_meta().get("last_check", "")))
        self._start_update_check()

    def eventFilter(self, obj, ev):
        if obj is self.panel:
            if ev.type() == QtCore.QEvent.WindowStateChange:
                if self.minimize_to_tray and self.panel.isMinimized():
                    self._hide_panel_to_tray()
                    return True
        return super().eventFilter(obj, ev)

    def _ensure_tray(self):
        """
        Creates tray icon and menu once.
        Tray is only used when minimize_to_tray is enabled, but we keep it available.
        """
        if self.tray is not None:
            return

        self.tray = QtWidgets.QSystemTrayIcon(self)
        if ICON:
            self.tray.setIcon(QtGui.QIcon(ICON))
        else:
            self.tray.setIcon(self.style().standardIcon(QtWidgets.QStyle.SP_ComputerIcon))

        menu = QtWidgets.QMenu()
        act_restore = QtGui.QAction(tr("Restore panel"), menu)
        act_quit = QtGui.QAction(tr("Quit"), menu)
        menu.addAction(act_restore)
        menu.addSeparator()
        menu.addAction(act_quit)

        act_restore.triggered.connect(self._restore_panel_from_tray)
        act_quit.triggered.connect(QtWidgets.QApplication.quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.Trigger:
            self._restore_panel_from_tray()

    def _hide_panel_to_tray(self):
        self._ensure_tray()
        self.panel.hide()
        self.panel.setWindowState(QtCore.Qt.WindowNoState)
        try:
            self.tray.showMessage("HuntOverlay", tr("Panel minimized to tray"), QtWidgets.QSystemTrayIcon.Information, 1500)
        except:
            pass

    def _restore_panel_from_tray(self):
        self.panel.showNormal()
        self.panel.raise_()
        self.panel.activateWindow()

    def _set_minimize_to_tray(self, v: bool):
        self.minimize_to_tray = bool(v)
        self._save()
    def _set_hold_tab_mode(self, v: bool):
        self.hold_tab_mode = bool(v)
        self._save()

    def _set_block_shift_tab(self, v: bool):
        self.block_shift_tab = bool(v)
        self._save()

    def _set_language(self, code: str):
        if not i18n.is_valid(code):
            return
        self.language = code
        i18n.set_language(code)
        self._save()
        # Live re-translation of the panel plus runtime-dependent labels.
        self.panel.retranslate_ui()
        for action in self.binds:
            self.panel.setKeybindLabel(action, self._bind_label(action))
        self.panel.setLastUpdateText(format_last_update(load_update_meta().get("last_check", "")))
        self.update()

    def _create_manual_backup(self):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir = os.path.join(udir(), "backups", stamp)
        try:
            os.makedirs(backup_dir, exist_ok=True)
            copied = []
            for src in (DATA_PATH, STYLE_PATH, CONFIG_PATH):
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(backup_dir, os.path.basename(src)))
                    copied.append(os.path.basename(src))
            if not copied:
                raise RuntimeError("No data/config files were available to back up")
            QtWidgets.QMessageBox.information(self.panel, "Backup created", "Backup saved to:\n" + backup_dir)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self.panel, "Backup failed", str(exc))

    def _restore_manual_backup(self):
        root = os.path.join(udir(), "backups")
        folder = QtWidgets.QFileDialog.getExistingDirectory(self.panel, "Select backup folder", root)
        if not folder:
            return
        required = ("data.json", "poiData.json")
        missing = [name for name in required if not os.path.isfile(os.path.join(folder, name))]
        if missing:
            QtWidgets.QMessageBox.warning(self.panel, "Cannot restore backup", "Selected folder is missing: " + ", ".join(missing))
            return
        answer = QtWidgets.QMessageBox.question(self.panel, "Restore backup", "Replace current POI data and styles with this backup? A safety backup will be created first.")
        if answer != QtWidgets.QMessageBox.Yes:
            return
        try:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            safety = os.path.join(root, "before-restore-" + stamp)
            os.makedirs(safety, exist_ok=True)
            for src in (DATA_PATH, STYLE_PATH, CONFIG_PATH):
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(safety, os.path.basename(src)))
            for name in required + ("config.json",):
                src = os.path.join(folder, name)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(udir(), name))
            self.game_data = load_json(DATA_PATH)
            self.fmt = detect_data_format(self.game_data)
            self.poi_style = load_json(STYLE_PATH)
            self.type_specs = self._build_type_specs()
            self._rebuild_all_caches()
            self.update()
            QtWidgets.QMessageBox.information(self.panel, "Backup restored", "The selected backup has been restored.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self.panel, "Restore failed", str(exc))

    def _force_data_refresh(self):
        # Always permit a manual retry and make its state visible immediately.
        if getattr(self, "_update_running", False):
            self.panel.setLastUpdateText("Data: refresh already running")
            return
        self._update_running = True
        self.dataUpdateError = ""
        self.panel.setLastUpdateText("Data: downloading website POIs...")
        self.panel.btn_force_refresh.setEnabled(False)
        threading.Thread(target=self._run_data_update, args=(self.panel.chk_backup_before_update.isChecked(),), daemon=True).start()

    def _start_update_check(self):
        if needs_data_update() and not getattr(self, "_update_running", False):
            self._update_running = True
            self.panel.setLastUpdateText("Data: checking website POIs...")
            threading.Thread(target=self._run_data_update, daemon=True).start()

    def _write_update_diagnostic(self, lines):
        try:
            os.makedirs(udir(), exist_ok=True)
            path = os.path.join(udir(), "poi-update-diagnostics.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("HuntOverlay POI update diagnostics\n")
                f.write("Generated: " + datetime.now().isoformat(timespec="seconds") + "\n\n")
                f.write("\n".join(lines))
            return path
        except Exception as exc:
            return f"diagnostic log write failed: {exc}"

    def _run_data_update(self, backup_enabled=True):
        """Download, normalize, validate, and report all four Kamille maps."""
        import tempfile
        ts = ""
        lines = []
        map_stats = []
        try:
            with tempfile.TemporaryDirectory(prefix="huntoverlay-update-") as td:
                style_tmp = os.path.join(td, "poi-types.json")
                if not fetch_remote_file(STYLE_URL, style_tmp):
                    raise RuntimeError("poi-types.json download failed: " + LAST_FETCH_ERROR)
                new_style = load_json(style_tmp)
                if not isinstance(new_style, dict) or not new_style:
                    raise RuntimeError("Invalid POI type definitions in poi-types.json")
                lines.append(f"Style definitions: {len(new_style)}")
                new_maps = []
                for map_id, map_name in enumerate(MAPS, start=1):
                    data_tmp = os.path.join(td, f"data-{map_id}.json")
                    url = DATA_URL_TEMPLATE.format(map_id=map_id)
                    if not fetch_remote_file(url, data_tmp):
                        raise RuntimeError(f"data-{map_id}.json download failed: {LAST_FETCH_ERROR}")
                    records = load_json(data_tmp)
                    stats = {}
                    normalized = normalize_kamille_map(records, map_id, map_name, new_style, stats)
                    map_stats.append(stats)
                    lines.append(json.dumps(stats, ensure_ascii=False, sort_keys=True))
                    if stats.get("categorized_poi_total", 0) == 0:
                        raise RuntimeError(f"{map_name}: downloaded {stats.get('records')} records, "
                                           f"{stats.get('valid_coordinates')} valid coordinates, "
                                           f"{stats.get('assignment_entries')} assignments, "
                                           f"but ZERO matched categories. See diagnostics.")
                    new_maps.append(normalized)
                # Validate map blocks through the same format/category access path used at render time.
                detected = detect_data_format(new_maps)
                lines.append(f"Normalized format detected by renderer: {detected}")
                if detected != "named":
                    raise RuntimeError(f"Renderer does not recognize normalized data format ({detected})")
                for block, stat in zip(new_maps, map_stats):
                    missing = [c for c, n in stat["category_counts"].items() if c not in block]
                    if missing:
                        raise RuntimeError(f"{stat['map']}: normalized categories missing from map block: {missing}")
                # Backup current data and style before replacement.
                if backup_enabled:
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    backup_dir = os.path.join(udir(), "backups", stamp)
                    os.makedirs(backup_dir, exist_ok=True)
                    for path in (DATA_PATH, STYLE_PATH, CONFIG_PATH):
                        if os.path.isfile(path):
                            shutil.copy2(path, os.path.join(backup_dir, os.path.basename(path)))
                data_tmp_final = os.path.join(td, "overlay-data.json")
                style_tmp_final = os.path.join(td, "overlay-style.json")
                with open(data_tmp_final, "w", encoding="utf-8") as f:
                    json.dump(new_maps, f, ensure_ascii=False)
                shutil.copy2(style_tmp, style_tmp_final)
                os.replace(data_tmp_final, DATA_PATH)
                os.replace(style_tmp_final, STYLE_PATH)
                ts = datetime.now().isoformat(timespec="seconds")
                meta = load_update_meta(); meta["last_check"] = ts; save_update_meta(meta)
                lines.append("RESULT: downloaded, normalized, and saved all four maps.")
        except Exception as exc:
            self.dataUpdateError = str(exc)
            lines.append("RESULT: FAILED: " + self.dataUpdateError)
        self._update_diag_path = self._write_update_diagnostic(lines)
        self.dataUpdateFinished.emit(ts)

    def _on_data_update_finished(self, ts: str):
        """Reload data on the GUI thread; never hide a cache/render failure."""
        self._update_running = False
        if ts:
            try:
                new_data = load_json(DATA_PATH)
                new_fmt = detect_data_format(new_data)
                if new_fmt != "named":
                    raise RuntimeError(f"Saved data format is {new_fmt}, expected named")
                self.game_data = new_data
                self.fmt = new_fmt
                self.poi_style = load_json(STYLE_PATH)
                self.type_specs = self._build_type_specs()
                self._rebuild_all_caches()
                rendered = {m: sum(len(v) for k, v in self.cache[m].items() if k != "possible_xp") for m in MAPS}
                with open(self._update_diag_path, "a", encoding="utf-8") as f:
                    f.write("\n\nRENDER CACHE COUNTS\n")
                    for m in MAPS:
                        f.write(f"{m}: {rendered[m]}\n")
                self.update()
                summary = ", ".join(f"{m.split()[0]}: {rendered[m]}" for m in MAPS)
                self.panel.setLastUpdateText("Refresh OK | " + summary)
            except Exception as exc:
                self.dataUpdateError = "Download succeeded but reload/render failed: " + str(exc)
                ts = ""
        if not ts:
            detail = getattr(self, "dataUpdateError", "Update failed")
            self.panel.setLastUpdateText("Refresh failed: " + detail[:110])
        self.panel.btn_force_refresh.setEnabled(True)

    def _build_type_specs(self):
        specs = {
            "possible_xp": {
                "label": "Possible XP Location",
                "border": QtGui.QColor("#FFFFFF"),
                "default_fill": QtGui.QColor("#FFD34D"),
                "radius_px": 6,
            }
        }
        for key, spec in (self.poi_style or {}).items():
            if not isinstance(spec, dict) or not spec.get("categories"):
                continue
            category = str(spec["categories"])
            label = str(spec.get("label") or category.replace("_", " ").title())
            palette = ["#E6A23C", "#4DA6FF", "#65C18C", "#D982B5", "#E06C5F", "#9B8AE6", "#D6C45A", "#42BFC1", "#E58B4A", "#8DBB62", "#C47BD6", "#6F9FE8"]
            fallback_fill = QtGui.QColor(palette[sum(ord(ch) for ch in category) % len(palette)])
            fallback_border = fallback_fill.darker(165)
            raw_fill = spec.get("fillColor")
            raw_border = spec.get("borderColor")
            fill = qcolor_from_any(raw_fill, fallback_fill)
            border = qcolor_from_any(raw_border, fallback_border)
            if not raw_fill or str(raw_fill).strip().lower() in {"#555555", "#55555555", "#b4b4b4", "#555"}:
                fill = fallback_fill
            if not raw_border or str(raw_border).strip().lower() in {"#555555", "#55555555", "#555"}:
                border = fallback_border
            radius_px = overlay_radius_from_spec(spec.get("radius", 12))
            shape = str(spec.get("shape") or spec.get("markerShape") or spec.get("iconShape") or "circle").lower()
            if shape not in {"circle", "square", "diamond", "triangle", "star"}: shape = "circle"
            specs[category] = {"label": label, "border": border, "default_fill": fill, "radius_px": radius_px, "shape": shape}
        # Seed definitions for categories introduced by Kamille's current dataset.
        fallback_labels = {
            "extractions": "Extraction", "bounty_clash_extractions": "Bounty Clash Extractions",
            "scout_towers": "Scout Towers", "crashed_balloons": "Crashed Balloons",
            "compounds": "Compounds", "supply_points": "Supply Points",
            "postal_supplies": "Postal Supplies", "clockmaker_supplies": "Clockmaker Supplies",
            "firefighter_supplies": "Firefighter Supplies", "medical_supplies": "Medical Supplies",
            "military_supplies": "Military Supplies", "bileweaver_compounds": "Bileweaver Compounds",
        }
        for category in getattr(self, "type_order", []):
            if category == "possible_xp" or category in specs:
                continue
            specs[category] = {
                "label": fallback_labels.get(category, category.replace("_", " ").title()),
                "border": QtGui.QColor(["#A66B22", "#286FA8", "#347C55", "#925477", "#98473E", "#6556A3", "#81752E", "#247B7D", "#995A2C", "#587B3B", "#824D90", "#42649A"][sum(ord(ch) for ch in category) % 12]),
                "default_fill": QtGui.QColor(["#E6A23C", "#4DA6FF", "#65C18C", "#D982B5", "#E06C5F", "#9B8AE6", "#D6C45A", "#42BFC1", "#E58B4A", "#8DBB62", "#C47BD6", "#6F9FE8"][sum(ord(ch) for ch in category) % 12]),
                "radius_px": 5,
                "shape": "circle",
            }
        return specs

    def _normalize_keybinds(self, binds: dict) -> dict:
        """
        Merges config keybinds with defaults and forces correct types.
        Unknown keys are ignored.
        """
        base = default_keybinds()
        merged = {k: dict(v) for k, v in base.items()}

        if isinstance(binds, dict):
            for k, v in binds.items():
                if k not in merged:
                    continue
                if not isinstance(v, dict):
                    continue
                for kk, vv in v.items():
                    merged[k][kk] = vv

        for k, v in merged.items():
            try:
                v["vk"] = int(v.get("vk", base[k]["vk"]))
            except:
                v["vk"] = int(base[k]["vk"])

            if k == "hide_hovered":
                v["ctrl"] = bool(v.get("ctrl", True))
                v["alt"] = bool(v.get("alt", True))
                v["shift"] = bool(v.get("shift", True))

        return merged

    def _load_state_from_config(self, d: dict):
        """
        Loads stateful runtime fields from the config dict.
        This is used at startup and after a full reset to default config.
        """
        st = d.get("settings", {}) if isinstance(d, dict) else {}
        if not isinstance(st, dict):
            st = {}

        # Apply language first so every widget built afterwards is localized.
        lang = st.get("language", "en")
        self.language = lang if i18n.is_valid(lang) else "en"
        i18n.set_language(self.language)

        self.num_sw = bool(st.get("enable_num_switch", True))
        sel = st.get("selected_map", MAPS[0])
        self.prof = sel if sel in MAPS else MAPS[0]
        self.visible = bool(st.get("visible_overlay", False))
        self.master = bool(st.get("master_on", True))

        self.global_scale = float(st.get("global_scale", 1.00))
        if self.global_scale < 0.10: self.global_scale = 0.10
        if self.global_scale > 5.00: self.global_scale = 5.00
        # New controls store percentage adjustments around the original size.
        # Convert legacy 1x..10x settings once when no new key exists.
        self.marker_size_scale = max(-90, min(100, int(st.get("marker_size_adjustment_pct", (int(st.get("marker_size_scale", 1)) - 1) * 100))))
        self.icon_size_scale = max(-90, min(100, int(st.get("icon_size_adjustment_pct", (int(st.get("icon_size_scale", 1)) - 1) * 100))))
        self.tint_icons = bool(st.get("tint_icons", False))
        self.icons_enabled = bool(st.get("icons_enabled", True))

        self.minimize_to_tray = bool(st.get("minimize_to_tray", False))
        self.hold_tab_mode = bool(st.get("hold_tab_to_show", False))
        self.block_shift_tab = bool(st.get("block_shift_tab", True))


        self.binds = self._normalize_keybinds(st.get("keybinds", {}))
        self.presets = st.get("presets", {}) if isinstance(st.get("presets", {}), dict) else {}
        self.preset_binds = st.get("preset_keybinds", {}) if isinstance(st.get("preset_keybinds", {}), dict) else {}
        self.preset_edges = {}
        self.crosshair_visible = bool(st.get("crosshair_visible", True))
        self.crosshair_file = str(st.get("crosshair_file", "default_green.png"))
        self.crosshair_scale = max(10, min(500, int(st.get("crosshair_scale", 100))))
        self.crosshair_offset_x = max(-1000, min(1000, int(st.get("crosshair_offset_x", 0))))
        self.crosshair_offset_y = max(-1000, min(1000, int(st.get("crosshair_offset_y", 0))))
        self.hide_crosshair_with_overlay = bool(st.get("hide_crosshair_with_overlay", False))
        panel_size = st.get("panel_size", [390, 650])
        if not isinstance(panel_size, (list, tuple)) or len(panel_size) != 2:
            panel_size = [390, 650]
        self.panel_size = (max(310, int(panel_size[0])), max(420, int(panel_size[1])))



        # Per type settings.
        self.types = st.get("types", {})
        if not isinstance(self.types, dict):
            self.types = {}
        # Keep icon assignments in their own config map as well as in each
        # category's shape field. This makes assignments survive icon-list
        # rebuilds and restarts even if the picker model is recreated.
        self.assigned_icons = st.get("assigned_icons", {})
        if not isinstance(self.assigned_icons, dict):
            self.assigned_icons = {}
        for k in self.type_order:
            if k not in self.types or not isinstance(self.types.get(k), dict):
                self.types[k] = {"enabled": True, "color": q2rgb(self.type_specs[k]["default_fill"])}
            if "enabled" not in self.types[k]:
                self.types[k]["enabled"] = True
            if "color" not in self.types[k]:
                self.types[k]["color"] = q2rgb(self.type_specs[k]["default_fill"])
            if "size" not in self.types[k]:
                self.types[k]["size"] = int(self.type_specs[k].get("radius_px", 6))
            if "outline" not in self.types[k]:
                self.types[k]["outline"] = q2rgb(self.type_specs[k]["border"])
            if "shape" not in self.types[k]:
                self.types[k]["shape"] = self.type_specs[k].get("shape", "circle")
            legacy_shape = str(self.types[k].get("shape", "circle"))
            if legacy_shape.startswith("icon:"):
                self.types[k].setdefault("assigned_icon", legacy_shape)
                self.types[k].setdefault("dot_shape", self.type_specs[k].get("shape", "circle"))
                self.types[k].setdefault("display_icon", True)
            else:
                self.types[k].setdefault("dot_shape", legacy_shape)
                self.types[k].setdefault("display_icon", False)
            self.types[k]["icon_size"] = max(1,min(10,int(self.types[k].get("icon_size",1))))
            saved_icon = self.assigned_icons.get(k)
            if isinstance(saved_icon, str) and saved_icon.startswith("icon:"):
                self.types[k]["assigned_icon"] = saved_icon
            elif isinstance(self.types[k].get("shape"), str) and self.types[k]["shape"].startswith("icon:"):
                self.types[k]["assigned_icon"] = self.types[k]["shape"]
                self.assigned_icons[k] = self.types[k]["shape"]

        # Hidden lists.
        self.hidden = st.get("hidden", {})
        if not isinstance(self.hidden, dict):
            self.hidden = {}
        for k in self.type_order:
            if k not in self.hidden or not isinstance(self.hidden.get(k), list):
                self.hidden[k] = []

        # Ensure default hidden possible_xp entries exist.
        px = self.hidden.get("possible_xp", [])
        if not isinstance(px, list):
            px = []
        for s in DEFAULT_HIDDEN_POSSIBLE_XP:
            if s not in px:
                px.append(s)
        self.hidden["possible_xp"] = px

        self.hidden_sets = {k: set(self.hidden.get(k, [])) for k in self.type_order}

        # Apply aspect aware rect.
        self.rect = None
        self._apply_rect()

    def _bind_pressed(self, name: str) -> bool:
        b = self.binds.get(name, {})
        try:
            vk = int(b.get("vk", 0))
        except:
            return False
        if vk == 0:
            return False
        if vk == VK_TAB and (key(VK_CONTROL) or key(VK_MENU)):
            return False
        if vk == VK_TAB and self.block_shift_tab and key(VK_SHIFT):
            return False

        if name == "hide_hovered":
            need_ctrl = bool(b.get("ctrl", True))
            need_alt = bool(b.get("alt", True))
            need_shift = bool(b.get("shift", True))
            if need_ctrl and not key(VK_CONTROL): return False
            if need_alt and not key(VK_MENU): return False
            if need_shift and not key(VK_SHIFT): return False
            return key(vk)

        return key(vk)

    def _bind_label(self, name: str) -> str:
        b = self.binds.get(name, {})
        try:
            vk = int(b.get("vk", 0))
        except:
            vk = 0

        if name == "hide_hovered":
            parts = []
            if bool(b.get("ctrl", True)): parts.append("Ctrl")
            if bool(b.get("alt", True)): parts.append("Alt")
            if bool(b.get("shift", True)): parts.append("Shift")
            parts.append(vk_to_label(vk))
            return " + ".join(parts)

        return vk_to_label(vk)

    def _save(self):
        st = self.data.setdefault("settings", {})
        self.data["version"] = CONFIG_VERSION

        st["language"] = self.language
        st["enable_num_switch"] = self.num_sw
        st["selected_map"] = self.prof
        st["visible_overlay"] = self.visible
        st["master_on"] = self.master
        st["global_scale"] = float(self.global_scale)
        st["marker_size_adjustment_pct"] = int(self.marker_size_scale)
        st["icon_size_adjustment_pct"] = int(self.icon_size_scale)
        st["tint_icons"] = bool(self.tint_icons)
        st["icons_enabled"] = bool(self.icons_enabled)
        st["minimize_to_tray"] = bool(self.minimize_to_tray)
        st["hold_tab_to_show"] = bool(self.hold_tab_mode)
        st["block_shift_tab"] = bool(self.block_shift_tab)

        st["types"] = self.types
        # Persist only actual icon assignments; ordinary marker shapes remain
        # stored in types[k].shape.
        self.assigned_icons = {
            k: str(v.get("assigned_icon")) for k, v in self.types.items()
            if isinstance(v, dict) and str(v.get("assigned_icon", "")).startswith("icon:")
        }
        st["assigned_icons"] = dict(self.assigned_icons)
        st["keybinds"] = self.binds
        st["presets"] = self.presets
        st["crosshair_visible"] = bool(self.crosshair_visible)
        st["crosshair_file"] = self.crosshair_file
        st["crosshair_scale"] = int(self.crosshair_scale)
        st["crosshair_offset_x"] = int(self.crosshair_offset_x)
        st["crosshair_offset_y"] = int(self.crosshair_offset_y)
        st["hide_crosshair_with_overlay"] = bool(self.hide_crosshair_with_overlay)
        st["panel_size"] = [int(self.panel.width()), int(self.panel.height())] if hasattr(self, "panel") else list(self.panel_size)

        st["preset_keybinds"] = self.preset_binds

        # Persist hidden sets.
        st["hidden"] = {k: sorted(list(self.hidden_sets.get(k, set()))) for k in self.type_order}

        save_json(CONFIG_PATH, self.data)

    def _apply_rect(self):
        """
        Uses detected aspect label to select the correct ratio for the current map.
        """
        pm = self.data.get("profiles", {}).get(self.prof, {})
        rra = pm.get("rect_ratio_by_aspect", {})
        rr = rra.get(self.aspect, None)
        if not isinstance(rr, dict):
            rr = default_rect_ratio_by_aspect().get(self.aspect, default_rect_ratio_16_9())

        W, H = screenWH()
        self.rect = QtCore.QRect(
            int(rr["rx"] * W),
            int(rr["ry"] * H),
            max(1, int(rr["rw"] * W)),
            max(1, int(rr["rh"] * H))
        )
    
    def _set_overlay_to_primary_monitor(self):

        ps = QtGui.QGuiApplication.primaryScreen()

        if ps is None:

            return

        self.setGeometry(ps.geometry())



    def _show_overlay_on_primary(self):

        self._set_overlay_to_primary_monitor()

        self.show()

        topmost(int(self.winId()))

    def _panel_resized(self, width: int, height: int):
        self.panel_size = (max(310, int(width)), max(420, int(height)))
        # Save after Qt has completed the resize event.
        if hasattr(self, "data") and hasattr(self, "panel"):
            self._save()

    def _set_hide_crosshair_with_overlay(self, enabled: bool):
        self.hide_crosshair_with_overlay = bool(enabled)
        self._save()
        self._sync_overlay_window()
        self.update()

    def _sync_overlay_window(self):
        keep_crosshair = self.crosshair_visible and not self.hide_crosshair_with_overlay
        if self.master and (self.visible or keep_crosshair):
            self._show_overlay_on_primary()
        else:
            self.hide()

    def _set_num_switch(self, v: bool):
        self.num_sw = bool(v)
        self._save()

    def _type_size(self, tkey: str, size: int):
        if tkey in self.types:
            self.types[tkey]["size"] = max(1, min(40, int(size)))
            self._save(); self.update()

    def _icon_visibility_changed(self, enabled: bool):
        self.icons_enabled = bool(enabled)
        self._save()
        self.update()

    def _marker_size_changed(self, value: int):
        self.marker_size_scale = max(-90, min(100, int(value))); self._save(); self.update()

    def _icon_size_changed(self, value: int):
        self.icon_size_scale = max(-90, min(100, int(value))); self._save(); self.update()

    def _category_icon_size_changed(self, tkey: str, value: int):
        if tkey in self.types:
            self.types[tkey]["icon_size"] = max(1,min(10,int(value)))
            self.panel.category_icon_sizes[tkey] = self.types[tkey]["icon_size"]
            self._save(); self.update()

    def _tint_icons_changed(self, enabled: bool):
        self.tint_icons = bool(enabled); self._save(); self.update()

    def _refresh_crosshair_previews(self):
        if not hasattr(self.panel, "crosshair_list"): return
        folder=os.path.join(udir(),"crosshairs"); os.makedirs(folder,exist_ok=True)
        self.panel.crosshair_list.clear()
        for filename in sorted(f for f in os.listdir(folder) if f.lower().endswith(".png")):
            path=os.path.join(folder,filename); pix=QtGui.QPixmap(path)
            if pix.isNull(): continue
            item=QtWidgets.QListWidgetItem(QtGui.QIcon(pix.scaled(48,48,QtCore.Qt.KeepAspectRatio,QtCore.Qt.FastTransformation)),os.path.splitext(filename)[0].replace("_"," "))
            item.setData(QtCore.Qt.UserRole,filename); item.setToolTip(filename)
            self.panel.crosshair_list.addItem(item)
            if filename==self.crosshair_file: self.panel.crosshair_list.setCurrentItem(item)
    def _select_crosshair_item(self,item):
        filename=item.data(QtCore.Qt.UserRole)
        if filename:
            self.crosshair_file=str(filename); self.crosshair_visible=True
            self._crosshair_pixmap_path=None; self._save(); self.update()
    def _crosshair_scale_changed(self,value):
        self.crosshair_scale=int(value); self._save(); self.update()
    def _crosshair_offset_changed(self,*args):
        self.crosshair_offset_x=int(self.panel.crosshair_offset_x.value())
        self.crosshair_offset_y=int(self.panel.crosshair_offset_y.value())
        self._save(); self.update()

    def _ensure_default_crosshairs(self):
        folder=os.path.join(udir(),"crosshairs"); os.makedirs(folder,exist_ok=True)
        defaults={"default_green.png":("#00ff66",False),"classic_white.png":("#ffffff",False),"dot_cyan.png":("#00ffff",True)}
        for filename,(color,dot) in defaults.items():
            path=os.path.join(folder,filename)
            if os.path.exists(path): continue
            img=QtGui.QImage(128,128,QtGui.QImage.Format_ARGB32); img.fill(QtCore.Qt.transparent); q=QtGui.QPainter(img); q.setPen(QtCore.Qt.NoPen); q.setBrush(QtGui.QColor(color))
            if dot: q.drawEllipse(61,61,6,6)
            else:
                q.drawRect(62,20,4,34); q.drawRect(62,74,4,34); q.drawRect(20,62,34,4); q.drawRect(74,62,34,4)
            q.end(); img.save(path,"PNG")

    def _open_crosshair_editor(self):
        d=CrosshairEditor(self.panel)
        if d.exec()!=QtWidgets.QDialog.Accepted: return
        name=(d.name.text().strip() or "Custom Crosshair")
        safe="".join(c for c in name if c.isalnum() or c in " _-").strip().replace(" ","_") or "crosshair"
        folder=os.path.join(udir(),"crosshairs"); os.makedirs(folder,exist_ok=True)
        filename=safe+".png"; path=os.path.join(folder,filename); d.canvas.image.save(path,"PNG")
        self.crosshair_file=filename; self.crosshair_visible=True; self._crosshair_pixmap_path=None; self._refresh_crosshair_previews(); self._save(); self.update()

    def _save_preset(self, name: str):
        name = (name or "").strip()
        if not name:
            name, ok = QtWidgets.QInputDialog.getText(self.panel, "Save preset", "Preset name:")
            if not ok: return
            name = name.strip()
        if not name: return
        self.presets[name] = {"types": json.loads(json.dumps(self.types)), "global_scale": self.global_scale, "marker_size_adjustment_pct": self.marker_size_scale, "icon_size_adjustment_pct": self.icon_size_scale, "tint_icons": self.tint_icons, "crosshair_file": self.crosshair_file, "crosshair_scale": self.crosshair_scale, "crosshair_offset_x": self.crosshair_offset_x, "crosshair_offset_y": self.crosshair_offset_y}
        self._save(); self.panel.setPresets(sorted(self.presets), name)
        QtWidgets.QMessageBox.information(self.panel, "Preset saved", f"Saved preset: {name}")

    def _delete_preset(self, name: str):
        if not name or name not in self.presets:
            return
        answer = QtWidgets.QMessageBox.question(self.panel, "Delete preset", f"Delete preset '{name}'?")
        if answer != QtWidgets.QMessageBox.Yes:
            return
        self.presets.pop(name, None)
        self.preset_binds.pop(name, None)
        self._save()
        self.panel.setPresets(sorted(self.presets))
        current = self.panel.preset_combo.currentText()
        self.panel.setPresetKeyLabel(self._preset_bind_label(current) if current else "not set")

    def _apply_preset(self, name: str):
        preset = self.presets.get(name)
        if not isinstance(preset, dict): return
        vals = preset.get("types", {})
        for k in self.type_order:
            if k in vals and isinstance(vals[k], dict):
                self.types[k]["enabled"] = bool(vals[k].get("enabled", True))
                self.types[k]["color"] = vals[k].get("color", self.types[k]["color"])
                self.types[k]["size"] = max(1, min(40, int(vals[k].get("size", self.types[k].get("size", 6)))))
                self.types[k]["outline"] = vals[k].get("outline", self.types[k].get("outline", q2rgb(self.type_specs[k]["border"])))
                self.types[k]["shape"] = vals[k].get("shape", self.types[k].get("shape", "circle"))
                self.types[k]["icon_size"] = max(1,min(10,int(vals[k].get("icon_size",self.types[k].get("icon_size",1)))))
                self.panel.setTypeState(k, self.types[k]["enabled"], rgb2q(self.types[k]["color"], self.type_specs[k]["default_fill"]))
                self.panel.type_widgets[k][1].dot_size = self.types[k]["size"]
                self.panel.type_widgets[k][1].border = rgb2q(self.types[k]["outline"], self.type_specs[k]["border"])
                self.panel.type_widgets[k][1]._paint()
                si = self.panel.type_widgets[k][2].findData(self.types[k]["shape"])
                if si >= 0: self.panel.type_widgets[k][2].setCurrentIndex(si)
        self.global_scale = float(preset.get("global_scale", self.global_scale))
        self.marker_size_scale = max(-90, min(100, int(preset.get("marker_size_adjustment_pct", (int(preset.get("marker_size_scale", self.marker_size_scale // 100 + 1)) - 1) * 100))))
        self.icon_size_scale = max(-90, min(100, int(preset.get("icon_size_adjustment_pct", (int(preset.get("icon_size_scale", self.icon_size_scale // 100 + 1)) - 1) * 100))))
        self.tint_icons = bool(preset.get("tint_icons", self.tint_icons))
        self.crosshair_file = str(preset.get("crosshair_file", self.crosshair_file))
        self.crosshair_scale = max(10,min(500,int(preset.get("crosshair_scale",self.crosshair_scale))))
        self.crosshair_offset_x = max(-1000,min(1000,int(preset.get("crosshair_offset_x",self.crosshair_offset_x))))
        self.crosshair_offset_y = max(-1000,min(1000,int(preset.get("crosshair_offset_y",self.crosshair_offset_y))))
        self.panel.crosshair_scale.setValue(self.crosshair_scale); self.panel.crosshair_offset_x.setValue(self.crosshair_offset_x); self.panel.crosshair_offset_y.setValue(self.crosshair_offset_y)
        self._refresh_crosshair_previews()
        self.panel.setMarkerSizeScale(self.marker_size_scale)
        self.panel.setIconSizeScale(self.icon_size_scale)
        self.panel.category_icon_sizes = {k:int(self.types[k].get("icon_size",1)) for k in self.type_order}
        self.panel.chk_tint_icons.setChecked(self.tint_icons)
        self.panel.scale_box.blockSignals(True); self.panel.scale_box.setValue(self.global_scale); self.panel.scale_box.blockSignals(False)
        self._save(); self.update()

    def _edit_preset_keybind(self, name: str):
        if not name or name not in self.presets:
            QtWidgets.QMessageBox.information(self.panel, "Preset keybind", "Save or select a preset first."); return
        d = KeyCaptureDialog("preset: " + name, self.panel)
        if ICON: d.setWindowIcon(QtGui.QIcon(ICON))
        if d.exec() != QtWidgets.QDialog.Accepted or not d.result_bind: return
        self.preset_binds[name] = d.result_bind
        self._save(); self.panel.setPresetKeyLabel(self._preset_bind_label(name))

    def _preset_bind_label(self, name):
        b = self.preset_binds.get(name, {})
        if not b: return "not set"
        parts = (["Ctrl"] if b.get("ctrl") else []) + (["Alt"] if b.get("alt") else []) + (["Shift"] if b.get("shift") else [])
        return " + ".join(parts + [vk_to_label(int(b.get("vk", 0)))])

    def _type_toggle(self, tkey: str, enabled: bool):
        if tkey in self.types:
            self.types[tkey]["enabled"] = bool(enabled)
            self._save()
            self.update()

    def _type_color(self, tkey: str, color: QtGui.QColor):
        if tkey in self.types:
            self.types[tkey]["color"] = q2rgb(QtGui.QColor(color))
            self._save()
            self.update()

    def _type_outline(self, tkey: str, color: QtGui.QColor):
        if tkey in self.types:
            self.types[tkey]["outline"] = q2rgb(QtGui.QColor(color))
            self._save(); self.update()

    def _handle_hud_icon_request(self, request):
        if isinstance(request, dict) and "done" in request:
            self.hud_icon_paths = dict(request["done"] or {})
            self.panel.setHudIcons(self.hud_icon_paths)
            self.update()
            return
        if isinstance(request, dict) and "error" in request:
            detail = str(request["error"])
            self.panel.lbl_hud_icons.setText("Download failed — click for details")
            self.panel.lbl_hud_icons.setToolTip(detail)
            self.panel.lbl_hud_icons.setWordWrap(True)
            self.panel.lbl_hud_icons.setMinimumWidth(220)
            self.panel.lbl_hud_icons.setMinimumHeight(36)
            self.panel.lbl_hud_icons.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.panel.btn_download_hud_icons.setEnabled(True)
            box = QtWidgets.QMessageBox(self.panel)
            box.setWindowTitle("Hunt HUD icon download failed")
            box.setIcon(QtWidgets.QMessageBox.Warning)
            box.setText("The HUD icons could not be downloaded.")
            box.setInformativeText("The complete error is shown below. You can select and copy it.")
            box.setDetailedText(detail)
            box.setStandardButtons(QtWidgets.QMessageBox.Ok)
            box.setMinimumWidth(560)
            box.exec()
            return
        if not isinstance(request, dict) or not request.get("start"):
            return
        self.panel.btn_download_hud_icons.setEnabled(False)
        self.panel.lbl_hud_icons.setText("Downloading from wiki...")
        def work():
            try:
                icons = _download_hud_icon_assets()
                self.panel.hudIconsReady.emit({"done": icons})
            except Exception as exc:
                self.panel.hudIconsReady.emit({"error": str(exc)})
        threading.Thread(target=work, daemon=True).start()

    def _type_shape(self, tkey: str, shape: str):
        if isinstance(shape, str) and (shape in {"circle", "square", "diamond", "triangle", "star"} or shape.startswith("icon:")) and tkey in self.types:
            self.types[tkey]["shape"] = shape
            if shape.startswith("icon:"):
                self.types[tkey]["assigned_icon"] = shape
                self.types[tkey]["display_icon"] = True
                self.assigned_icons[tkey] = shape
            else:
                self.types[tkey]["dot_shape"] = shape
                self.types[tkey]["display_icon"] = False
            sw = self.panel.type_icon_switches.get(tkey)
            if sw:
                sw.blockSignals(True); sw.setChecked(bool(self.types[tkey].get("display_icon"))); sw.blockSignals(False)
            self._save(); self.update()

    def _type_icon_mode(self, tkey: str, enabled: bool):
        if tkey not in self.types:
            return
        icon = self.types[tkey].get("assigned_icon") or self.assigned_icons.get(tkey)
        if enabled and not (isinstance(icon, str) and icon.startswith("icon:")):
            # No icon has been assigned yet; leave the category in dot mode.
            sw = self.panel.type_icon_switches.get(tkey)
            if sw:
                sw.blockSignals(True); sw.setChecked(False); sw.blockSignals(False)
            return
        self.types[tkey]["display_icon"] = bool(enabled)
        self._save(); self.update()

    def _scale_changed(self, scale: float):
        self.global_scale = float(scale)
        if self.global_scale < 0.10: self.global_scale = 0.10
        if self.global_scale > 5.00: self.global_scale = 5.00
        self._save()
        self.update()

    def _reset_colors(self):
        for k in self.type_order:
            self.types[k]["enabled"] = True
            self.types[k]["color"] = q2rgb(self.type_specs[k]["default_fill"])
            self.types[k]["size"] = int(self.type_specs[k].get("radius_px", 6))
            self.types[k]["outline"] = q2rgb(self.type_specs[k]["border"])
            self.types[k]["shape"] = self.type_specs[k].get("shape", "circle")
            self.panel.type_widgets[k][1].border = QtGui.QColor(self.type_specs[k]["border"])
            self.panel.type_widgets[k][1]._paint()
            si = self.panel.type_widgets[k][2].findData(self.types[k]["shape"])
            if si >= 0: self.panel.type_widgets[k][2].setCurrentIndex(si)
            self.panel.type_widgets[k][1].dot_size = self.types[k]["size"]
            self.panel.setTypeState(k, True, self.type_specs[k]["default_fill"])
        self._save()
        self.update()

    def _reset_config_to_defaults(self):
        """
        Overwrites config.json with fresh defaults and reloads state immediately.
        This does not touch data.json or poiData.json.
        """
        fresh = build_default_config()
        save_json(CONFIG_PATH, fresh)

        self.data = load_or_replace_config()
        self._load_state_from_config(self.data)

        # Re apply map selection and rectangle because the selected map may have changed.
        self._apply_rect()

        # Reset wiped the language back to default; reflect it in the selector and
        # re-translate the panel before pushing other state in.
        li = self.panel.cmb_lang.findData(self.language)
        if li >= 0:
            self.panel.cmb_lang.blockSignals(True)
            self.panel.cmb_lang.setCurrentIndex(li)
            self.panel.cmb_lang.blockSignals(False)
        self.panel.retranslate_ui()

        # Push state back into GUI widgets.
        self.panel.chk_nums.setChecked(self.num_sw)
        self.panel.chk_tray.setChecked(self.minimize_to_tray)
        self.panel.chk_hold_tab.setChecked(self.hold_tab_mode)
        self.panel.chk_block_shift_tab.setChecked(self.block_shift_tab)
        self.panel.scale_box.setValue(float(self.global_scale))
        self._ensure_default_crosshairs()
        self._refresh_crosshair_previews()
        self.panel.setMap(self.prof)

        for k in self.type_order:
            self.panel.setTypeState(k, self.types[k]["enabled"], rgb2q(self.types[k]["color"], self.type_specs[k]["default_fill"]))
            self.panel.type_widgets[k][1].dot_size = int(self.types[k].get("size", self.type_specs[k].get("radius_px", 6)))
            self.panel.type_widgets[k][1].border = rgb2q(self.types[k].get("outline"), self.type_specs[k]["border"])
            self.panel.type_widgets[k][1]._paint()
            si = self.panel.type_widgets[k][2].findData(self.types[k].get("shape", "circle"))
            if si >= 0: self.panel.type_widgets[k][2].setCurrentIndex(si)

        # Refresh keybind labels.
        for action in self.binds:
            self.panel.setKeybindLabel(action, self._bind_label(action))

        # Apply overlay visibility state.
        (self.show if self.visible and self.master else self.hide)()
        self._save()
        self.update()

    def switch(self, name: str):
        if name in MAPS and name != self.prof:
            self.prof = name
            self.panel.setMap(name)
            self._apply_rect()
            self._save()
            self.update()

    def _rebuild_all_caches(self):
        for m in MAPS:
            self.cache[m] = self._build_points_for_map(m)

    def _build_points_for_map(self, map_name: str):
        block = get_map_block(self.game_data, self.fmt, map_name)
        out = {k: [] for k in self.type_order}
        if not block:
            return out

        def build_for_category(cat: str):
            items = get_category_list(block, self.fmt, cat)
            pts = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                c = it.get("c")
                if not c or len(c) < 2:
                    continue
                try:
                    x, y = float(c[0]), float(c[1])
                except:
                    continue
                u, v = rotate90cw_norm(x, y)
                pts.append({"u": u, "v": v, "x": x, "y": y, "raw": it, "src": cat})
            return pts

        for cat in self.type_order:
            if cat == "possible_xp":
                continue
            out[cat] = build_for_category(cat)

        union = []
        for src in ("towers", "big_towers", "armories"):
            union.extend(out.get(src, []))
        out["possible_xp"] = union

        return out

    def _hidden_key(self, tkey: str, pt: dict) -> str:
        """
        Stable hide id.
        For possible_xp we include src so hiding only affects possible_xp entries.
        For other categories use xi:yi.
        """
        xi = int(round(float(pt.get("x", 0))))
        yi = int(round(float(pt.get("y", 0))))
        if tkey == "possible_xp":
            src = str(pt.get("src", ""))
            return f"{src}:{xi}:{yi}"
        return f"{xi}:{yi}"

    def _is_hidden(self, tkey: str, pt: dict) -> bool:
        return self._hidden_key(tkey, pt) in self.hidden_sets.get(tkey, set())

    def _hide_hovered(self):
        if self.hover is None:
            return
        tkey = self.hover["type"]
        pt = self.hover["pt_ref"]
        hk = self._hidden_key(tkey, pt)
        self.hidden_sets.setdefault(tkey, set()).add(hk)
        self._save()
        self.hover = None
        self.update()

    def _update_hover(self):
        self.hover = None
        if not (self.master and self.visible and self.rect):
            return

        gp = QtGui.QCursor.pos()
        lp = self.mapFromGlobal(gp)
        mx, my = float(lp.x()), float(lp.y())

        pts_by_type = self.cache.get(self.prof, {})
        best = None
        best_d2 = float(self.hover_radius * self.hover_radius)

        for tkey in self.type_order:
            if not self.types.get(tkey, {}).get("enabled", True):
                continue

            for idx, pt in enumerate(pts_by_type.get(tkey, [])):
                if self._is_hidden(tkey, pt):
                    continue
                cx = self.rect.left() + pt["u"] * self.rect.width()
                cy = self.rect.top() + pt["v"] * self.rect.height()
                dx = mx - cx
                dy = my - cy
                d2 = dx * dx + dy * dy
                if d2 <= best_d2:
                    best_d2 = d2
                    best = {"map": self.prof, "type": tkey, "index": idx, "pt_ref": pt}

        self.hover = best

    def _tick_safe(self):
        try:
            self._tick()
        except Exception:
            print("Overlay tick crashed:\n" + traceback.format_exc(), flush=True)

    def _tick(self):
        nm = self._bind_pressed("toggle_master")
        if nm and not self.p_toggle_master:
            self.master = not self.master
            if not self.master and self.visible:
                self.visible = False
                self._sync_overlay_window()
            self._save()
        self.p_toggle_master = nm

        nh = self._bind_pressed("hide_overlay")
        if nh and not self.p_hide and self.visible:
            self.visible = False
            self._sync_overlay_window()
            self._save()
        self.p_hide = nh

        # Always sample the overlay hotkey, even while the master switch is
        # disabled.  Previously the early return above left the edge state
        # stale; after returning to the game, TAB could then require several
        # presses before the next clean press/release edge was recognized.
        nt = self._bind_pressed("toggle_overlay")
        if not self.master:
            self.p_toggle_overlay = nt
            return

        if self.hold_tab_mode:
            next_visible = bool(nt)
            if self.visible != next_visible:
                self.visible = next_visible
                if self.visible:
                    self._show_overlay_on_primary()
                else:
                    self._sync_overlay_window()
                self._save()
            self.p_toggle_overlay = nt
        else:
            if nt and not self.p_toggle_overlay:
                # Recover if Windows/another fullscreen window hid the native
                # overlay while our logical visibility flag remained True.
                # In that case the first TAB press restores the window instead
                # of toggling the logical state off; subsequent presses toggle
                # normally.
                if self.visible and not self.isVisible():
                    self._show_overlay_on_primary()
                else:
                    self.visible = not self.visible
                    if self.visible:
                        self._show_overlay_on_primary()
                    else:
                        self._sync_overlay_window()
                    self._save()
            self.p_toggle_overlay = nt


        nc = self._bind_pressed("toggle_crosshair")
        if nc and not getattr(self, "p_toggle_crosshair", False):
            self.crosshair_visible = not self.crosshair_visible
            self._save(); self._sync_overlay_window(); self.update()
        self.p_toggle_crosshair = nc


        # Preset hotkeys are global while the overlay is enabled.
        if self.master:
            for pname, bind in list(self.preset_binds.items()):
                try: vk = int(bind.get("vk", 0))
                except: vk = 0
                down = bool(vk and key(vk) and (not bind.get("ctrl") or key(VK_CONTROL)) and (not bind.get("alt") or key(VK_MENU)) and (not bind.get("shift") or key(VK_SHIFT)))
                was = self.preset_edges.get(pname, False)
                if down and not was: self._apply_preset(pname)
                self.preset_edges[pname] = down

        # Map switching uses MAPS order. Since MAPS changed, 2 is Lawson and 3 is DeSalle.
        if self.visible and self.num_sw:
            if self._bind_pressed("map_1"): self.switch(MAPS[0])
            elif self._bind_pressed("map_2"): self.switch(MAPS[1])
            elif self._bind_pressed("map_3"): self.switch(MAPS[2])
            elif self._bind_pressed("map_4"): self.switch(MAPS[3])

        if self.visible:
            self._update_hover()

        hide_now = self._bind_pressed("hide_hovered")
        if hide_now and not self.p_hide_hovered:
            self._hide_hovered()
        self.p_hide_hovered = hide_now

        self.update()

    def _edit_keybind(self, action: str):
        """
        GUI initiated keybind edit.
        Captures next key press plus modifiers.
        Modifiers are only applied to hide_hovered by design.
        """
        d = KeyCaptureDialog(action, self.panel)
        if ICON:
            d.setWindowIcon(QtGui.QIcon(ICON))

        if d.exec() != QtWidgets.QDialog.Accepted:
            return

        b = d.result_bind
        if not isinstance(b, dict) or action not in self.binds:
            return

        self.binds[action]["vk"] = int(b.get("vk", self.binds[action]["vk"]))

        if action == "hide_hovered":
            self.binds[action]["ctrl"] = bool(b.get("ctrl", True))
            self.binds[action]["alt"] = bool(b.get("alt", True))
            self.binds[action]["shift"] = bool(b.get("shift", True))

        self._save()
        self.panel.setKeybindLabel(action, self._bind_label(action))

    def paintEvent(self, _):
        if not (self.master and self.rect):
            return

        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        if self.visible:
            pts_by_type = self.cache.get(self.prof, {})

            for tkey in self.type_order:
                if not self.types.get(tkey, {}).get("enabled", True):
                    continue

                fill = rgb2q(self.types[tkey].get("color"), self.type_specs[tkey]["default_fill"])
                border = rgb2q(self.types[tkey].get("outline"), self.type_specs[tkey]["border"])
                marker_shape = self.types[tkey].get("dot_shape", self.type_specs[tkey].get("shape", "circle"))
                assigned_icon = self.types[tkey].get("assigned_icon") or self.assigned_icons.get(tkey)
                is_icon_mode = bool(self.types[tkey].get("display_icon", False)) and isinstance(assigned_icon, str) and assigned_icon.startswith("icon:")

                base_rpx = int(self.types.get(tkey, {}).get("size", self.type_specs[tkey]["radius_px"]))
                is_icon_shape = self.icons_enabled and is_icon_mode
                size_adjustment = self.icon_size_scale if is_icon_shape else self.marker_size_scale
                size_factor = max(0.10, 1.0 + float(size_adjustment) / 100.0)
                if is_icon_shape:
                    size_factor *= int(self.types[tkey].get("icon_size", 1))
                scaled = int(round(base_rpx * float(self.global_scale) * size_factor))
                if scaled < 1: scaled = 1
                if scaled > 100: scaled = 100

                p.setPen(QtGui.QPen(border, 2))
                p.setBrush(fill)
                icon_pixmap = None
                if self.icons_enabled and is_icon_mode:
                    icon_file = assigned_icon[5:]
                    icon_path = os.path.join(udir(), "hud_icons", icon_file)
                    if icon_path not in self.hud_icon_pixmaps:
                        self.hud_icon_pixmaps[icon_path] = QtGui.QPixmap(icon_path)
                    icon_pixmap = self.hud_icon_pixmaps.get(icon_path)
                    if icon_pixmap is not None and not icon_pixmap.isNull() and getattr(self, "tint_icons", False):
                        tint_key = (icon_path, str(self.types[tkey].get("color")))
                        if not hasattr(self, "hud_tinted_pixmaps"):
                            self.hud_tinted_pixmaps = {}
                        if tint_key not in self.hud_tinted_pixmaps:
                            tinted = QtGui.QPixmap(icon_pixmap.size())
                            tinted.fill(QtCore.Qt.transparent)
                            painter = QtGui.QPainter(tinted)
                            painter.drawPixmap(0, 0, icon_pixmap)
                            painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
                            painter.fillRect(tinted.rect(), fill)
                            painter.end()
                            self.hud_tinted_pixmaps[tint_key] = tinted
                        icon_pixmap = self.hud_tinted_pixmaps[tint_key]

                for pt in pts_by_type.get(tkey, []):
                    if self._is_hidden(tkey, pt):
                        continue
                    center = QtCore.QPointF(
                        self.rect.left() + pt["u"] * self.rect.width(),
                        self.rect.top() + pt["v"] * self.rect.height()
                    )
                    r = scaled
                    if icon_pixmap is not None and not icon_pixmap.isNull():
                        target = QtCore.QRectF(center.x()-r, center.y()-r, 2*r, 2*r)
                        p.drawPixmap(target, icon_pixmap, QtCore.QRectF(icon_pixmap.rect()))
                    elif marker_shape == "square":
                        p.drawRect(QtCore.QRectF(center.x()-r, center.y()-r, 2*r, 2*r))
                    elif marker_shape == "diamond":
                        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(center.x(), center.y()-r), QtCore.QPointF(center.x()+r, center.y()), QtCore.QPointF(center.x(), center.y()+r), QtCore.QPointF(center.x()-r, center.y())]))
                    elif marker_shape == "triangle":
                        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(center.x(), center.y()-r), QtCore.QPointF(center.x()+r, center.y()+r), QtCore.QPointF(center.x()-r, center.y()+r)]))
                    elif marker_shape == "star":
                        import math
                        star = QtGui.QPolygonF()
                        for j in range(10):
                            a = -math.pi/2 + j*math.pi/5
                            rr = r if j % 2 == 0 else r*0.42
                            star.append(QtCore.QPointF(center.x()+math.cos(a)*rr, center.y()+math.sin(a)*rr))
                        p.drawPolygon(star)
                    else:
                        p.drawEllipse(center, r, r)

        # Custom crosshair PNG is independent of POI marker rendering.
        if getattr(self, "crosshair_visible", True):
            cross_path=os.path.join(udir(),"crosshairs",getattr(self,"crosshair_file","default_green.png"))
            if os.path.isfile(cross_path):
                if not hasattr(self,"_crosshair_pixmap_path") or self._crosshair_pixmap_path!=cross_path:
                    self._crosshair_pixmap=QtGui.QPixmap(cross_path); self._crosshair_pixmap_path=cross_path
                if not self._crosshair_pixmap.isNull():
                    sz=max(8,int(64*self.crosshair_scale/100)); center=QtCore.QPoint(self.width()//2+self.crosshair_offset_x,self.height()//2+self.crosshair_offset_y)
                    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform,False)
                    p.drawPixmap(center.x()-sz//2,center.y()-sz//2,sz,sz,self._crosshair_pixmap)


        # Map label at top right is only part of the POI overlay.
        if self.visible:

            m = 20
            txt = f"{tr(self.prof)}  ({self.aspect})"
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            tw, th = fm.horizontalAdvance(txt), fm.height()
            r = QtCore.QRectF(self.width() - m - tw - 16, m, tw + 16, th + 10)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 150))
            p.drawRoundedRect(r, 8, 8)
            p.setPen(QtGui.QPen(QtGui.QColor(230, 230, 230), 1))
            p.drawText(r.adjusted(8, 7, -8, -4), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, txt)
        p.end()

def _hide_attached_console():
    """Detach a directly launched .py process from its Windows console.

    This gives HuntOverlay.py the same no-console startup behaviour as a .pyw
    file. Set HUNTOVERLAY_SHOW_CONSOLE=1 to keep a console for debugging.
    """
    if os.name != "nt" or os.environ.get("HUNTOVERLAY_SHOW_CONSOLE") == "1":
        return
    try:
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass


if __name__ == "__main__":
    _hide_attached_console()
    app = QtWidgets.QApplication(sys.argv)
    QtWidgets.QApplication.setStyle("Fusion")

    # Consistent dark palette for the panel.
    pal = app.palette()
    for role, color in [
        (QtGui.QPalette.Window, QtGui.QColor(30, 31, 34)),
        (QtGui.QPalette.WindowText, QtGui.QColor(230, 230, 230)),
        (QtGui.QPalette.Base, QtGui.QColor(43, 45, 48)),
        (QtGui.QPalette.AlternateBase, QtGui.QColor(36, 38, 41)),
        (QtGui.QPalette.Text, QtGui.QColor(230, 230, 230)),
        (QtGui.QPalette.Button, QtGui.QColor(43, 45, 48)),
        (QtGui.QPalette.ButtonText, QtGui.QColor(230, 230, 230)),
        (QtGui.QPalette.Highlight, QtGui.QColor(90, 120, 200)),
        (QtGui.QPalette.HighlightedText, QtGui.QColor(255, 255, 255)),
    ]:
        pal.setColor(role, color)
    app.setPalette(pal)

    if ICON:
        app.setWindowIcon(QtGui.QIcon(ICON))

    try:
        w = Overlay()
    except Exception as e:
        QtWidgets.QMessageBox.critical(None, tr("HuntOverlay error"), str(e))
        sys.exit(1)

    sys.exit(app.exec())

