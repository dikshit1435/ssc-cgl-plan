#!/usr/bin/env python3
"""Daily health check of the free official news sources (standard library only).

One polite request per source. Writes data/source_status.json for the admin panel:
  {"updated", "runs":[{"at","sources":[{"id","name","ok","code","items","note"}],"quiz":"...","news_latest","ca_latest","ca_today"}]}
Keeps the last 30 runs so the admin can see when a source started failing.

Usage: python3 scripts/source_health.py [--quiz-log FILE] [--out data/source_status.json]
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (compatible; cgl-study-source-check/1.0; +https://github.com)"


def sources(today):
    y, m, d = today.year, today.month, today.day
    return [
        ("pib_en", "PIB English feed", "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=48", "rss"),
        ("pib_hi", "PIB Hindi feed", "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=2&Regid=3&reg=48", "rss"),
        ("pib_rel", "PIB release list", "https://www.pib.gov.in/allRel.aspx?reg=3&lang=1", "html"),
        ("air", "All India Radio", "https://newsonair.gov.in/wp-json/wp/v2/posts?per_page=20&page=1", "json"),
        ("dd_india", "DD India", f"https://ddindia.co.in/{y}/{m:02d}/{d:02d}/feed/", "rss"),
        ("dd_news", "DD News", "https://ddnews.gov.in/en/category/national/feed/", "rss"),
    ]


def probe(url, kind):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read().decode("utf-8", errors="replace")
            code = r.status
    except urllib.error.HTTPError as e:
        note = {403: "Blocked by the site (403)", 404: "Not found (404)", 429: "Too many requests (429)"}.get(e.code, f"HTTP error {e.code}")
        return {"ok": False, "code": e.code, "items": 0, "note": note}
    except Exception as e:
        return {"ok": False, "code": 0, "items": 0, "note": f"Not reachable: {type(e).__name__}"}
    if kind == "rss":
        n = len(re.findall(r"<item[\s>]", body))
    elif kind == "json":
        try:
            n = len(json.loads(body))
        except ValueError:
            n = 0
    else:
        n = len(re.findall(r"PRID=\d+", body))
    note = "Working" if n else "Opened, but no items found (page may have changed)"
    return {"ok": n > 0, "code": code, "items": n, "note": note}


def latest_dates(news_path, ca_path, today):
    news_latest = ca_latest = None
    ca_today = 0
    try:
        days = json.load(open(news_path, encoding="utf-8")).get("days", [])
        news_latest = max((d.get("date") for d in days if d.get("date")), default=None)
    except Exception:
        pass
    try:
        for mo in json.load(open(ca_path, encoding="utf-8")).get("months", []):
            for it in mo.get("items", []):
                dd = it.get("date")
                if dd:
                    ca_latest = max(ca_latest or dd, dd)
                    if dd == today.isoformat():
                        ca_today += 1
    except Exception:
        pass
    return news_latest, ca_latest, ca_today


def main():
    argv = sys.argv[1:]
    def opt(name, default):
        return argv[argv.index(name) + 1] if name in argv else default
    out = opt("--out", "data/source_status.json")
    quiz_log = opt("--quiz-log", "")
    now = dt.datetime.now(IST)
    run = {"at": now.strftime("%Y-%m-%d %H:%M IST"), "sources": []}
    news_log = opt("--news-log", "")
    pib = None
    if news_log and os.path.exists(news_log):
        m = re.search(r"PIB feed items: en (\d+), hi (\d+)", open(news_log, encoding="utf-8", errors="replace").read())
        if m:
            pib = (int(m.group(1)), int(m.group(2)))
    quiz_pib_news = 0
    if quiz_log and os.path.exists(quiz_log):
        mq = re.search(r"'pib_from_news_json': (\d+)", open(quiz_log, encoding="utf-8", errors="replace").read())
        quiz_pib_news = int(mq.group(1)) if mq else 0
    for sid, name, url, kind in sources(now.date()):
        if pib is not None and sid in ("pib_en", "pib_hi"):
            n = pib[0] if sid == "pib_en" else pib[1]
            run["sources"].append(dict(id=sid, name=name, ok=n > 0, code=200 if n else 403, items=n,
                                       note="Working (daily news job)" if n else "Blocked or empty for the daily news job"))
            continue
        res = probe(url, kind)
        if sid == "dd_news":
            res["backup"] = True
            if not res["ok"]:
                res["note"] += " - backup only, used when the PIB feed fails"
        if sid == "pib_rel" and not res["ok"] and (quiz_pib_news > 0 or (pib and pib[0] > 0)):
            res.update(ok=True, note="Pages blocked, so the quiz uses the daily-news copy of PIB items" + (f" ({quiz_pib_news} today)" if quiz_pib_news else ""))
        elif sid == "pib_rel" and not res["ok"]:
            res["note"] += " - the quiz cannot open PIB release pages"
        run["sources"].append(dict(id=sid, name=name, **res))
    if quiz_log and os.path.exists(quiz_log):
        lines = [l.strip() for l in open(quiz_log, encoding="utf-8", errors="replace") if l.startswith("sources ")]
        run["quiz"] = lines[-1][:400] if lines else "Quiz step printed no summary (it may have failed)"
    run["news_latest"], run["ca_latest"], run["ca_today"] = latest_dates("data/news.json", "data/ca_auto.json", now.date())
    try:
        old = json.load(open(out, encoding="utf-8")).get("runs", [])
    except Exception:
        old = []
    data = {"updated": run["at"], "runs": ([run] + old)[:30]}
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    for s in run["sources"]:
        print(f"{'OK ' if s['ok'] else 'BAD'} {s['name']}: {s['note']} ({s['items']} items)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
