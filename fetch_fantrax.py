import csv, os, pickle, sys, time, traceback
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

def write_standings():
    with open("standings.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Team", "W", "L", "T", "Points",
                    "Points For", "Points Against", "Streak"])
        for rank, r in league.standings().ranks.items():
            w.writerow([rank, r.team.name, r.win, r.loss, r.tie, r.points,
                        r.points_for, r.points_against, r.streak])

def write_scores():
    with open("weekly_scores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Period", "Start", "End", "Complete",
                    "Away", "Away Score", "Home", "Home Score"])
        for num, p in league.scoring_period_results(playoffs=False).items():
            for m in p.matchups:
                w.writerow([num, p.start, p.end, p.complete,
                            m.away.name, m.away_score,
                            m.home.name, m.home_score])

failed = []
for label, fn in [("standings", write_standings),
                  ("weekly scores", write_scores)]:
    try:
        fn()
        print("OK:", label)
    except Exception:
        traceback.print_exc()
        failed.append(label)

if len(failed) == 2:
    sys.exit(1)
print("Done. Failed parts:", failed or "none")
