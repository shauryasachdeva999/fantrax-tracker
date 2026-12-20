import csv, datetime, os, pickle, sys, time, traceback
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

# ---- YOUR LEAGUE RULES (change these numbers if the rules change) ----
REGULAR_SEASON_LAST_GW = 35   # gameweeks 36-38 are playoffs and are ignored
WIN_MARGIN = 10               # a team wins only if it leads by MORE than this
WIN_PTS, DRAW_PTS, LOSS_PTS = 3, 1, 0
COUNT_CURRENT_GAMEWEEK = True # True = the gameweek in progress is included
                              # in the table using its scores so far
                              # (False = only finished gameweeks count)
# -----------------------------------------------------------------------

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

# Fix: the library expects daily scoring dates and crashes on weekly
# gameweek leagues. We skip that daily-dates part because we don't need it.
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

league = League(LEAGUE_ID)
print("League loaded:", league.name)

def tname(t):
    return getattr(t, "name", str(t))

def result(a, h):
    diff = a - h
    if diff > WIN_MARGIN:
        return "W", "L"
    if diff < -WIN_MARGIN:
        return "L", "W"
    return "D", "D"

def write_scores_and_table():
    periods = league.scoring_period_results(playoffs=False)
    today = datetime.date.today()
    stats = {}

    def row(team):
        return stats.setdefault(team, {"P": 0, "W": 0, "D": 0, "L": 0,
                                       "Pts": 0, "PF": 0.0, "PA": 0.0})

    pts = {"W": WIN_PTS, "D": DRAW_PTS, "L": LOSS_PTS}
    with open("weekly_scores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Gameweek", "Start", "End", "Status", "Away", "Away Score",
                    "Home", "Home Score", "Margin", "Away Result", "Home Result"])
        for num in sorted(periods):
            p = periods[num]
            if p.playoffs or num > REGULAR_SEASON_LAST_GW:
                continue
            finished = p.end < today
            started = p.start <= today
            status = "Complete" if finished else ("Live" if started else "Future")
            done = finished or (started and COUNT_CURRENT_GAMEWEEK)
            for m in p.matchups:
                away, home = tname(m.away), tname(m.home)
                a, h = m.away_score, m.home_score
                margin = res_a = res_h = ""
                if done and (finished or a or h):
                    margin = round(abs(a - h), 2)
                    res_a, res_h = result(a, h)
                    for team, res, pf, pa in ((away, res_a, a, h),
                                              (home, res_h, h, a)):
                        s = row(team)
                        s["P"] += 1
                        s[res] += 1
                        s["Pts"] += pts[res]
                        s["PF"] += pf
                        s["PA"] += pa
                w.writerow([num, p.start, p.end, status, away, a,
                            home, h, margin, res_a, res_h])

    ranked = sorted(stats.items(), key=lambda kv: (-kv[1]["Pts"], -kv[1]["PA"], -kv[1]["PF"]))
    with open("custom_standings.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Team", "P", "W", "D", "L", "Pts",
                    "Points For", "Points Against"])
        for i, (team, s) in enumerate(ranked, 1):
            w.writerow([i, team, s["P"], s["W"], s["D"], s["L"], s["Pts"],
                        s["PF"], s["PA"]])

def write_standings():
    with open("standings.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Team", "W", "L", "T", "Points",
                    "Points For", "Points Against", "Streak"])
        for rank, r in league.standings().ranks.items():
            w.writerow([rank, r.team.name, r.win, r.loss, r.tie, r.points,
                        r.points_for, r.points_against, r.streak])

failed = []
for label, fn in [("Fantrax standings", write_standings),
                  ("weekly scores + custom table", write_scores_and_table)]:
    try:
        fn()
        print("OK:", label)
    except Exception:
        traceback.print_exc()
        failed.append(label)

if len(failed) == 2:
    sys.exit(1)
print("Done. Failed parts:", failed or "none")
