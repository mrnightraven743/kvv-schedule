import urequests
import gc
import os

GITHUB_RAW_URL = (
    "https://raw.githubusercontent.com/mrnightraven743/kvv-schedule/main/offline_data.py"
)


def update_from_github():
    print("--- GITHUB UPDATE START ---")
    gc.collect()
    print("Free RAM:", gc.mem_free())
    res = None
    try:
        headers = {
            "User-Agent": "ESP32-KVV-Monitor/1.0",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        res = urequests.get(GITHUB_RAW_URL, headers=headers)

        if res.status_code == 200:
            print("Download OK. Saving...")
            with open("offline_data.tmp", "wb") as f:
                while True:
                    chunk = res.raw.read(256)
                    if not chunk:
                        break
                    f.write(chunk)

            res.close()
            res = None
            gc.collect()

            if os.stat("offline_data.tmp")[6] > 100:
                with open("offline_data.tmp", "r") as f:
                    head = f.read(256)
                if "SCHEDULE" not in head:
                    print("Error: Invalid file content")
                    try:
                        os.remove("offline_data.tmp")
                    except OSError:
                        pass
                    return False

                try:
                    os.remove("offline_data.py")
                except OSError:
                    pass
                os.rename("offline_data.tmp", "offline_data.py")
                print("--- SUCCESS! File updated ---")
                return True
            else:
                print("Error: File too small")
                try:
                    os.remove("offline_data.tmp")
                except OSError:
                    pass
                return False
        else:
            print("HTTP Error:", res.status_code)
            return False

    except Exception as e:
        print("Update Failed:", repr(e))
        return False
    finally:
        if res:
            try:
                res.close()
            except Exception:
                pass
        gc.collect()
