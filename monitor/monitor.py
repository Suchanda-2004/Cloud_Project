import os
import time
from datetime import datetime, timezone


import requests


# ---- CONFIGURATION (edit these) ----
SERVER_URL = os.environ.get("SERVER_URL", "http://YOUR_EC2_PUBLIC_IP:5000/api/report")
API_KEY = os.environ.get("API_KEY", "change-me-secret")  # must match the EC2 app
INTERVAL = 60   # seconds between rounds of checks
TIMEOUT = 10    # seconds before a site is considered unreachable
SITES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites.txt")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitor.log")
# ------------------------------------




def load_sites():
    with open(SITES_FILE) as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]




def check_site(url):
    """Return (status_code, response_ms, is_up)."""
    start = time.time()
    try:
        r = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": "AvailabilityMonitor/1.0"})
        ms = round((time.time() - start) * 1000, 1)
        return r.status_code, ms, r.status_code < 400
    except requests.RequestException:
        ms = round((time.time() - start) * 1000, 1)
        return 0, ms, False




def log(line):
    print(line, flush=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")




def send(result):
    try:
        r = requests.post(SERVER_URL, json=result, headers={"X-API-Key": API_KEY}, timeout=10)
        if r.status_code != 200:
            log(f"  ! server rejected report: {r.status_code} {r.text}")
    except requests.RequestException as e:
        log(f"  ! could not reach EC2 server: {e}")




def main():
    log(f"Monitor started. Reporting to {SERVER_URL}")
    while True:
        for url in load_sites():
            code, ms, up = check_site(url)
            ts = datetime.now(timezone.utc).isoformat()
            log(f"{ts} | {url} | {'UP' if up else 'DOWN'} | HTTP {code} | {ms} ms")
            send({"url": url, "status_code": code, "response_ms": ms, "is_up": up, "ts": ts})
        time.sleep(INTERVAL)




if __name__ == "__main__":
    main()
