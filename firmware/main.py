import network
import time
import urequests
import gc
import ntptime
import machine
import os
from machine import Pin, SPI, RTC
import ssd1322
import schedule_updater

# --- WIFI CREDENTIALS (loaded from local secrets.py, not committed to Git) ---
try:
    from secrets import WIFI_NETWORKS
except ImportError:
    WIFI_NETWORKS = [
        ("YOUR_WIFI_SSID", "YOUR_WIFI_PASSWORD"),
    ]

# --- STATION & WEATHER CONFIGURATION ---
STATION_TITLE = "Bad Schonborn"
STOP_ID = "7001862"
KVV_URL = (
    "https://www.kvv.de/tunnelEfaDirect.php"
    "?action=XSLT_DM_REQUEST&outputFormat=JSON&mode=direct"
    f"&type_dm=any&useRealtime=1&limit=5&name_dm={STOP_ID}"
)
LAT = "49.2208"
LON = "8.6469"
WEATHER_URL = (
    f"https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}&current_weather=true"
)

HTTP_HEADERS = {
    "User-Agent": "ESP32-KVV-Monitor/1.0",
    "Accept-Encoding": "identity",
    "Connection": "close",
}

wifi_next_idx = 0

# --- DISPLAY CONFIGURATION ---
SPI_PORT = 2
SCK_PIN = 18
MOSI_PIN = 23
CS_PIN = 5
DC_PIN = 17
RST_PIN = 16

# Display reset sequence
rst = Pin(RST_PIN, Pin.OUT)
rst.value(1)
time.sleep(0.1)
rst.value(0)
time.sleep(0.2)
rst.value(1)
time.sleep(0.5)

spi = SPI(SPI_PORT, baudrate=10000000, sck=Pin(SCK_PIN), mosi=Pin(MOSI_PIN))
display = ssd1322.SSD1322(256, 64, spi, Pin(RST_PIN), Pin(CS_PIN), Pin(DC_PIN))

# WiFi initialization
wlan = network.WLAN(network.STA_IF)
try:
    wlan.active(True)
    wlan.config(pm=0xa11140)
except Exception:
    pass

rtc = RTC()
last_weather = ""
update_done_today = False

# Import offline schedule data safely
try:
    import offline_data
except ImportError:
    offline_data = None

# Text replacement dictionary to fit station names on screen
REPLACEMENTS = {
    "Bahnhof": "Bhf",
    "Straße": "Str.",
    "Platz": "Pl.",
    "Kaiserslautern, Hauptbahnhof": "Kaiserslautern",
    "Kaiserslautern, Hbf": "Kaiserslautern",
    "Kaiserslautern Hbf": "Kaiserslautern",
    "Homburg (Saar) Hbf": "Homburg Hbf",
    "Homburg (Saar)": "Homburg",
    "Hauptbahnhof": "Hbf",
    ", ": " ",
}

# Bitmap for WiFi icon
WIFI_BITMAP = [
    "   XXXXXXX   ",
    "  X       X  ",
    " X  XXXXX  X ",
    "X  X     X  X",
    "  X  XXX  X  ",
    "    X   X    ",
    "      X      ",
]


def shorten_text(text):
    """Abbreviates station names using the REPLACEMENTS dictionary."""
    for full, short in REPLACEMENTS.items():
        text = text.replace(full, short)

    if len(text) > 19:
        text = text[:19] + "."
    return text


def draw_umlaut_o(x, y):
    """Draws custom umlaut dots over 'o'."""
    display.pixel(x + 2, y - 1, 15)
    display.pixel(x + 5, y - 1, 15)


def draw_umlaut_a(x, y):
    """Draws custom umlaut dots over 'a'."""
    display.pixel(x + 2, y - 1, 15)
    display.pixel(x + 5, y - 1, 15)


def draw_wifi_icon(x, y, connected):
    """Draws WiFi icon if connected, or a cross if disconnected."""
    if connected:
        for r, s in enumerate(WIFI_BITMAP):
            for c, char in enumerate(s):
                if char == "X":
                    display.pixel(x + c, y + r, 15)
    else:
        display.line(x, y, x + 9, y + 8, 15)
        display.line(x + 9, y, x, y + 8, 15)


def wifi_reset():
    """Hardware reset for the WiFi interface."""
    print("WiFi Interface Reset...")
    try:
        wlan.active(False)
        time.sleep(0.5)
        wlan.active(True)
        time.sleep(0.5)
    except Exception:
        pass


def safe_connect(silent=False):
    """
    Connects to WiFi.
    silent=False: Blocking loop with display updates (used on startup).
    silent=True: Background mode, tries one network and exits.
    """
    global wifi_next_idx

    if wlan.isconnected():
        return True

    if not WIFI_NETWORKS:
        return False

    # MODE 1: Startup (Blocking with display)
    if not silent:
        print("Starting WiFi Loop (Blocking)...")
        while True:
            for ssid, password in WIFI_NETWORKS:
                print(f"Trying: {ssid}")

                display_ssid = shorten_text(ssid)
                if len(display_ssid) > 19:
                    display_ssid = display_ssid[:19]

                display.fill(0)
                display.text("WiFi Connect...", 0, 2, 15)
                display.hline(0, 12, 256, 6)
                display.text(f"Try: {display_ssid}", 0, 30, 15)
                display.show()

                try:
                    wlan.disconnect()
                    time.sleep(0.5)
                    wlan.connect(ssid, password)
                except OSError:
                    continue

                for _ in range(8):
                    if wlan.isconnected():
                        display.text("OK!", 200, 30, 15)
                        display.show()
                        time.sleep(1)
                        return True
                    time.sleep(1)

            display.fill(0)
            display.text("No WiFi found", 0, 20, 15)
            display.text("Resetting...", 0, 35, 15)
            display.show()
            wifi_reset()

    # MODE 2: Background (Silent)
    else:
        if wifi_next_idx >= len(WIFI_NETWORKS):
            wifi_next_idx = 0

        ssid, password = WIFI_NETWORKS[wifi_next_idx]
        print(f"Background attempt: {ssid}")

        try:
            wlan.disconnect()
            time.sleep(0.1)
            wlan.connect(ssid, password)
        except OSError:
            pass

        wifi_next_idx += 1
        return False


def sync_time():
    """Syncs local time via NTP."""
    try:
        ntptime.settime()
        return True
    except Exception:
        return False


def get_cet_time():
    """
    Returns local time (tuple) for Germany (CET/CEST).
    Uses logical date comparison instead of mktime to avoid OS dependencies.
    """
    utc = time.gmtime()
    year, month, day, hour = utc[0], utc[1], utc[2], utc[3]

    march_last_sunday = 31 - (int(5 * year / 4 + 4) % 7)
    oct_last_sunday = 31 - (int(5 * year / 4 + 1) % 7)

    is_dst = (
        (month > 3 and month < 10)
        or (month == 3 and (day > march_last_sunday or (day == march_last_sunday and hour >= 1)))
        or (month == 10 and (day < oct_last_sunday or (day == oct_last_sunday and hour < 1)))
    )

    offset = 2 if is_dst else 1
    return time.gmtime(time.time() + offset * 3600)


def get_static_schedule(current_h, current_m):
    """Generates departures from offline data if API is unreachable."""
    if offline_data is None or not hasattr(offline_data, "SCHEDULE"):
        return []

    departures = []
    for h_offset in [0, 1]:
        check_h = (current_h + h_offset) % 24
        trains = offline_data.SCHEDULE.get(check_h, [])
        for minute, line, dest in trains:
            train_time_abs = check_h * 60 + minute
            now_time_abs = current_h * 60 + current_m

            if check_h < current_h:
                train_time_abs += 24 * 60

            diff = train_time_abs - now_time_abs
            if 0 <= diff <= 90:
                departures.append({
                    "line": line,
                    "direction": shorten_text(dest),
                    "time": "{:02d}:{:02d}".format(check_h, minute),
                    "countdown": diff,
                    "is_real": False,
                })
    departures.sort(key=lambda x: x["countdown"])
    return departures


def get_live_schedule():
    """Fetches weather and transport data from APIs."""
    global last_weather
    gc.collect()

    # --- 1. Weather Update ---
    res = None
    try:
        res = urequests.get(WEATHER_URL, headers=HTTP_HEADERS)
        if res.status_code == 200:
            js = res.json()
            temp = (js.get("current_weather") or {}).get("temperature")
            if temp is not None:
                last_weather = f"{temp}C"
        else:
            print("Weather HTTP:", res.status_code)
    except Exception as e:
        print("Weather err:", repr(e))
    finally:
        if res:
            try:
                res.close()
            except Exception:
                pass
        gc.collect()

    # --- 2. Transport Update ---
    for _ in range(2):
        res = None
        try:
            res = urequests.get(KVV_URL, headers=HTTP_HEADERS)
            if res.status_code == 200:
                data = res.json()
                res.close()
                res = None
                gc.collect()

                parsed = []
                dep_list = data.get("departureList") or []
                if isinstance(dep_list, dict):
                    dep_list = [dep_list]
                del data

                for dep in dep_list:
                    sl = dep.get("servingLine") or {}
                    # KVV often leaves 'symbol' empty; fall back to 'number'
                    line = (sl.get("symbol") or sl.get("number") or "?").strip()
                    direction = (sl.get("direction") or "Unknown").strip()

                    if ">" in direction:
                        direction = direction.split(">")[0].strip()

                    status = (dep.get("realtimeTripStatus") or "").upper()
                    is_cancelled = ("CANCEL" in status) or ("ENTF" in direction.upper())

                    real_dt = dep.get("realDateTime") or dep.get("dateTime") or {}
                    rh = int(real_dt.get("hour", 0))
                    rm = int(real_dt.get("minute", 0))

                    try:
                        cd = int(dep.get("countdown", 0))
                    except Exception:
                        cd = 0

                    parsed.append({
                        "line": line,
                        "direction": shorten_text(direction),
                        "time": "{:02d}:{:02d}".format(rh, rm),
                        "countdown": cd,
                        "is_real": True,
                        "cancelled": is_cancelled,
                    })
                del dep_list
                gc.collect()
                return parsed
            else:
                print("KVV HTTP:", res.status_code)
        except OSError as e:
            print("KVV OSError:", repr(e))
            error_code = e.args[0] if e.args else 0
            if error_code in [16, 118, -202]:
                wifi_reset()
            else:
                time.sleep(1)
        except Exception as e:
            print("KVV err:", repr(e))
            time.sleep(1)
        finally:
            if res:
                try:
                    res.close()
                except Exception:
                    pass
            gc.collect()
    return None


def update_display(deps, time_str, online):
    """Draws the main interface and departure list on the screen."""
    display.fill(0)
    display.text(STATION_TITLE, 0, 2, 15)
    draw_umlaut_o(56, 2)

    time_x = 190
    display.text(time_str, time_x + 26, 2, 15)

    cursor_x = 216
    if online and last_weather:
        w_len = len(last_weather) * 8
        cursor_x = 216 - w_len - 8
        display.text(last_weather, cursor_x, 2, 10)

    draw_wifi_icon(cursor_x - 21, 2, online)
    display.hline(0, 12, 256, 6)

    y = 16
    if not deps:
        display.text("Keine Daten...", 0, 20, 15)
        if not online:
            display.text("Warte auf WiFi...", 0, 30, 10)
    else:
        if not deps[0]["is_real"]:
            display.text("* OFFLINE PLAN *", 64, 56, 10)

        cnt = 0
        seen = {}
        for d in deps:
            if cnt >= 4:
                break
            dst = d["direction"]
            if seen.get(dst, 0) >= 2:
                continue
            seen[dst] = seen.get(dst, 0) + 1

            if d.get("cancelled", False):
                t = "entfallt"
            else:
                if d["countdown"] == 0:
                    t = "sofort"
                elif d["countdown"] <= 9:
                    t = f"in {d['countdown']} min"
                else:
                    t = d["time"]

            display.text(d["line"], 0, y, 15)
            display.text(dst, 35, y, 10)
            display.text(t, time_x, y, 15)

            if d.get("cancelled", False):
                draw_umlaut_a(time_x + 32, y)

            y += 10
            cnt += 1
    display.show()


def show_status(msg):
    """Displays system status messages."""
    display.fill(0)
    display.text("System Info", 0, 2, 15)
    display.hline(0, 12, 256, 6)
    display.text(msg, 0, 30, 15)
    display.show()


def save_update_date():
    """Saves current date (YYYYMMDD) to file to track offline data updates."""
    try:
        t = get_cet_time()
        date_str = "{}{:02d}{:02d}".format(t[0], t[1], t[2])
        with open("last_upd.txt", "w") as f:
            f.write(date_str)
    except Exception:
        pass


def check_if_updated_today():
    """Checks if schedule update was already performed today."""
    try:
        t = get_cet_time()
        current_date_str = "{}{:02d}{:02d}".format(t[0], t[1], t[2])

        with open("last_upd.txt", "r") as f:
            if f.read().strip() == current_date_str:
                return True
    except Exception:
        pass
    return False


def main():
    global update_done_today

    display.fill(0)
    display.text("System Start...", 0, 30, 15)
    display.show()
    print("Start")
    time.sleep(1)

    # --- 1. INITIAL CONNECTION ---
    if not safe_connect():
        while not wlan.isconnected():
            show_status("Waiting for WiFi...")
            wifi_reset()
            time.sleep(5)

    show_status("Syncing Time...")
    sync_time()

    if check_if_updated_today():
        print("Already updated today.")
        update_done_today = True

    # --- 2. FILE CHECK ---
    try:
        os.stat("offline_data.py")
    except OSError:
        show_status("Downloading Data...")
        if schedule_updater.update_from_github():
            save_update_date()
            for i in range(10, 0, -1):
                show_status(f"Success! Reboot {i}s")
                time.sleep(1)
            machine.reset()
        else:
            show_status("Download Failed!")
            time.sleep(2)

    # Trigger first screen refresh immediately after boot
    last_update = time.ticks_add(time.ticks_ms(), -30000)
    reconnect_timer = 0
    last_retry_time = 0

    # --- 3. MAIN LOOP ---
    while True:
        now = time.ticks_ms()

        t = get_cet_time()
        h = t[3]
        m = t[4]
        time_str = "{:02d}:{:02d}".format(h, m)

        online = wlan.isconnected()

        if h == 2:
            update_done_today = False

        # --- UPDATE LOGIC ---
        if h >= 3 and online and not update_done_today:
            if time.ticks_diff(now, last_retry_time) > 600000 or last_retry_time == 0:
                show_status("Updating Schedule...")
                if schedule_updater.update_from_github():
                    save_update_date()
                    for i in range(10, 0, -1):
                        show_status(f"Updated! Reboot {i}s")
                        time.sleep(1)
                    machine.reset()
                else:
                    last_retry_time = now
                    show_status("Update Fail. Retry later.")
                    time.sleep(2)

        # --- WIFI MANAGEMENT ---
        if not online:
            if time.ticks_diff(now, reconnect_timer) > 15000:
                reconnect_timer = now
                safe_connect(silent=True)
        else:
            if t[4] == 0 and t[5] < 5:
                sync_time()

        # --- DISPLAY UPDATE ---
        if time.ticks_diff(now, last_update) > 30000:
            print("Upd...", end=" ")
            gc.collect()

            deps = None
            if online:
                deps = get_live_schedule()

            if deps:
                update_display(deps, time_str, True)
                print("Online")
            else:
                print("Offline")
                deps = get_static_schedule(h, m)
                update_display(deps, time_str, online)

            last_update = now

        time.sleep(0.5)


if __name__ == "__main__":
    main()
