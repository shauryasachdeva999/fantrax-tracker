import csv, datetime, io, os, pickle, sys, time, traceback
from requests import Session
from selenium import webdriver
from selenium.webdriver import Keys
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager
from fantraxapi import League, NotLoggedIn, api

USERNAME = os.environ["FANTRAX_USER"]
PASSWORD = os.environ["FANTRAX_PASS"]
LEAGUE_ID = os.environ["FANTRAX_LEAGUE_ID"]
COOKIE_FILE = "fantraxloggedin.cookie"

# ---- Values copied from the download links in your browser ----------------
TEAM_ID = "vxu6scv6mseb76mz"      # your team's ID (teamId=... in the link)
SEASON_ID = "926"                 # the 2026-27 season code (SEASON_926 in the link)
SEASON_START = "2026-08-21"       # season start and end dates, as in the link
SEASON_END = "2027-05-30"
DOWNLOAD_URL = "https://www.fantrax.com/fxpa/downloadPlayerStats"
OUT_DIR = "players"
WINDOWS = {"L7": 7, "L14": 14, "L30": 30}   # "last N days" form windows
# ---------------------------------------------------------------------------

old_request = api.request

def new_request(league, methods):
    try:
        if not league.logged_in:
            add_cookie(league.session)
        return old_request(league, methods)
    except NotLoggedIn:
        add_cookie(league.session, ignore_cookie=True)
        return new_request(league, methods)

api.request = new_request

old_init = api.get_init_info

def new_init(league):
    r = old_init(league)
    try:
        r[2]["dates"] = []
    except Exception:
        pass
    return r

api.get_init_info = new_init

def add_cookie(session: Session, ignore_cookie=False):
    if not ignore_cookie and os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE, "rb") as f:
            for c in pickle.load(f):
                session.cookies.set(c["name"], c["value"])
        return
    options = Options()
    options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1600")
    service = Service(ChromeDriverManager().install())
    with webdriver.Chrome(service=service, options=options) as d:
        d.get("https://www.fantrax.com/login")
        wait = WebDriverWait(d, 20)
        u = wait.until(expected_conditions.presence_of_element_located(
            (By.XPATH, "//input[@formcontrolname='email']")))
        u.send_keys(USERNAME)
        p = wait.until(expected_conditions.presence_of_element_located(
            (By.XPATH, "//input[@formcontrolname='password']")))
        p.send_keys(PASSWORD)
        p.send_keys(Keys.ENTER)
        time.sleep(8)
        cookies = d.get_cookies()
    with open(COOKIE_FILE, "wb") as f:
        pickle.dump(cookies, f)
    for c in cookies:
        session.cookies.set(c["name"], c["value"])

# ======================= pure data helpers (no network) =====================
FIELDS = ["ID", "Player", "Team", "Pos", "Status", "Available", "Rank", "Opponent",
          "Season_FPts", "Season_FPG", "Ros", "Change"]
for _k in list(WINDOWS) + ["GW"]:
    FIELDS += [_k + "_FPts", _k + "_FPG"]

def download_params(status, mode, period, start=None, end=None):
    p = {"leagueId": LEAGUE_ID, "scoringCategoryType": "5", "teamId": TEAM_ID,
         "view": "STATS", "statusOrTeamFilter": status, "positionOrGroup": "ALL",
         "miscDisplayType": "1", "sortType": "SCORE",
         "transactionPeriod": str(period), "timeStartType": "PERIOD_ONLY"}
    if mode == "season":
        p["seasonOrProjection"] = "SEASON_" + SEASON_ID + "_YEAR_TO_DATE"
        p["timeframeTypeCode"] = "YEAR_TO_DATE"
    elif mode == "dates":
        p["seasonOrProjection"] = "SEASON_" + SEASON_ID + "_BY_DATE"
        p["timeframeTypeCode"] = "BY_DATE"
        p["startDate"], p["endDate"] = start, end
    else:  # one gameweek
        p["seasonOrProjection"] = "SEASON_" + SEASON_ID + "_BY_PERIOD"
        p["timeframeTypeCode"] = "BY_PERIOD"
        p["startDate"], p["endDate"] = SEASON_START, SEASON_END
    return p

def read_rows(text):
    rows = csv.DictReader(io.StringIO(text))
    return {r["ID"]: r for r in rows if r.get("ID")}

def looks_like_player_csv(text):
    return text.lstrip().lstrip('"').startswith("ID")

def build_players(season, avail_ids, windows):
    out = []
    for pid, r in season.items():
        row = {"ID": pid, "Player": r.get("Player", ""), "Team": r.get("Team", ""),
               "Pos": r.get("Position", ""), "Status": r.get("Status", ""),
               "Available": "Y" if pid in avail_ids else "N",
               "Rank": r.get("RkOv", ""),
               "Opponent": r.get("Opponent", "").replace("<br/>", " "),
               "Season_FPts": r.get("FPts", ""), "Season_FPG": r.get("FP/G", ""),
               "Ros": r.get("Ros", ""), "Change": r.get("+/-", "")}
        for key in list(WINDOWS) + ["GW"]:
            data = windows.get(key)
            w = data.get(pid) if data else None
            row[key + "_FPts"] = w.get("FPts", "0") if w else ("0" if data else "")
            row[key + "_FPG"] = w.get("FP/G", "0") if w else ("0" if data else "")
        out.append(row)
    return out
# ============================================================================

if __name__ == "__main__":
    league = League(LEAGUE_ID)
    os.makedirs(OUT_DIR, exist_ok=True)
    today = datetime.date.today()
    log = ["Run (UTC): " + datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
           "League: " + str(league.name)]

    # Work out which gameweek is current
    period = 1
    try:
        for num, p in sorted(league.scoring_period_results(playoffs=False).items()):
            if p.start <= today:
                period = num
    except Exception:
        traceback.print_exc()
    log.append("Current gameweek: " + str(period))

    def download(label, query):
        r = league.session.get(DOWNLOAD_URL, params=query, timeout=90)
        text = r.content.decode("utf-8-sig", errors="replace")
        ctype = r.headers.get("Content-Type", "")
        if r.status_code != 200 or not looks_like_player_csv(text):
            log.append("FAIL %s: HTTP %s, %s, starts: %r" % (label, r.status_code, ctype, text[:150]))
            raise RuntimeError(label + " did not return a player CSV")
        rows = read_rows(text)
        log.append("OK   %s: %d players" % (label, len(rows)))
        return rows

    season = avail = None
    windows = {}
    try:
        season = download("season, all players", download_params("ALL", "season", period))
        avail = download("season, available players", download_params("ALL_AVAILABLE", "season", period))
    except Exception:
        traceback.print_exc()
    for key, days in WINDOWS.items():
        try:
            start = (today - datetime.timedelta(days=days - 1)).isoformat()
            windows[key] = download("last %d days" % days,
                                    download_params("ALL", "dates", period, start, today.isoformat()))
        except Exception:
            traceback.print_exc()
    try:
        windows["GW"] = download("gameweek %d" % period, download_params("ALL", "period", period))
    except Exception:
        traceback.print_exc()

    if season is None or avail is None:
        with open(OUT_DIR + "/status.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
        print("\n".join(log))
        sys.exit(1)

    players = build_players(season, set(avail), windows)
    with open(OUT_DIR + "/players.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(players)
    with open(OUT_DIR + "/updated.txt", "w", encoding="utf-8") as f:
        f.write(datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))
    log.append("Wrote %d players" % len(players))
    with open(OUT_DIR + "/status.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(log) + "\n")
    print("\n".join(log))
