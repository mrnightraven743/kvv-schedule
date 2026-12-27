import requests
from datetime import datetime
from zoneinfo import ZoneInfo

# --- НАСТРОЙКИ ---
STOP_ID = "7001862"  # Bad Schönborn Süd
BASE_URL = "https://www.kvv.de/tunnelEfaDirect.php"
TZ = ZoneInfo("Europe/Berlin")

REPLACEMENTS = {
    "Hauptbahnhof": "Hbf",
    "Bahnhof": "Bhf",
    "Straße": "Str.",
    "Platz": "Pl.",
}


def shorten_text(text):
    for full, short in REPLACEMENTS.items():
        text = text.replace(full, short)
    if len(text) > 22:
        text = text[:22] + "."
    return text


def main():
    print("🚀 Running KVV Update Action...")

    # Текущая дата по Германии (cron в 02:00 UTC = 03:00/04:00 CET/CEST)
    now_berlin = datetime.now(TZ)

    date_params = {
        "itdDateYear": f"{now_berlin.year}",
        "itdDateMonth": f"{now_berlin.month:02d}",
        "itdDateDay": f"{now_berlin.day:02d}",
        "itdDateTimeDepArr": "dep",
    }

    final_schedule = {}
    total_trains = 0
    headers = {"User-Agent": "KVV-Schedule-Updater/1.0"}

    # Проходим по часам 0-23
    for hour in range(24):
        print(f"Processing {hour:02d}:00...")
        params = {
            "action": "XSLT_DM_REQUEST",
            "outputFormat": "JSON",
            "mode": "direct",
            "type_dm": "any",
            "useRealtime": "0",
            "limit": "100",
            "name_dm": STOP_ID,
            "itdTimeHour": f"{hour:02d}",
            "itdTimeMinute": "00",
            **date_params,
        }

        try:
            resp = requests.get(BASE_URL, params=params, headers=headers, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            raw_list = data.get("departureList") or []
            if isinstance(raw_list, dict):
                raw_list = [raw_list]

            deps_for_hour = []

            for dep in raw_list:
                dt = dep.get("dateTime") or {}
                try:
                    d_day = int(dt.get("day", -1))
                    h = int(dt.get("hour", -1))
                    m = int(dt.get("minute", 0))
                except (TypeError, ValueError):
                    continue

                # Строгий фильтр по дню и часу (отсекаем переход через полночь)
                if d_day != now_berlin.day or h != hour:
                    continue

                sl = dep.get("servingLine") or {}
                # У KVV поле symbol часто пустое, номер линии лежит в number
                line = (sl.get("symbol") or sl.get("number") or "").strip()
                if not line.startswith("S"):
                    continue

                direction = (sl.get("direction") or "Unknown").strip()
                if ">" in direction:
                    direction = direction.split(">")[0].strip()

                entry = (m, line, shorten_text(direction))
                if entry not in deps_for_hour:
                    deps_for_hour.append(entry)

            deps_for_hour.sort(key=lambda x: x[0])
            final_schedule[hour] = deps_for_hour
            total_trains += len(deps_for_hour)

        except Exception as e:
            print(f"Error on hour {hour}: {e}")
            final_schedule[hour] = []

    print(f"Total trains collected: {total_trains}")
    if total_trains == 0:
        raise SystemExit("❌ Collected 0 trains — aborting so offline_data.py is not overwritten.")

    # Записываем файл offline_data.py
    with open("offline_data.py", "w", encoding="utf-8") as f:
        f.write(f"# Auto-generated via GitHub Actions: {now_berlin.strftime('%Y-%m-%d %H:%M:%S %Z')}\n")
        f.write("SCHEDULE = {\n")
        for h in range(24):
            f.write(f"    {h}: {repr(final_schedule[h])},\n")
        f.write("}\n")

    print("✅ Done. offline_data.py updated.")


if __name__ == "__main__":
    main()
