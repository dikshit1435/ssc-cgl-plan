#!/usr/bin/env python3
"""Daily exam news for the SSC CGL site, from PIB's official RSS feeds (no AI, standard library only).

Reads the English and Hindi "Press Releases" feeds of PIB Delhi, opens each release page for the
ministry, date and first lines, pairs the English and Hindi versions (each PIB page links to the
other language), keeps only items of the kinds SSC CGL General Awareness asks about, and merges
them into data/news.json, keeping the last 30 days.

Usage: python3 scripts/fetch_news.py [path/to/news.json] [--fallback]
If PIB cannot be read, DD News and All India Radio RSS are used instead (each item says its "source").
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.request

# ---------------------------------------------------------------------------------------------
# EDIT HERE: what counts as exam news.
# SSC_CGL_GA_TOPICS: category -> {"words": title/summary keywords (lower case, English or Hindi),
#                                 "ministries": ministries whose releases usually fit this category}.
# An item is kept when its title or summary has one of the words. The ministry list only helps
# pick the category when several match. ROUTINE_SKIP drops an item even when a word matched.
# ---------------------------------------------------------------------------------------------
SSC_CGL_GA_TOPICS = {
    "awards": {"words": ["award", "awarded", "honour", "honor", "padma", "bharat ratna", "prize", "medal", "puraskar",
                         "laureate", "conferred", "पुरस्कार", "सम्मान", "पदक"],
               "ministries": []},
    "appointments": {"words": ["appointed", "appointment of", "takes charge", "took charge", "assumes charge", "sworn in",
                               "new chief", "chairman", "chairperson", "director general", "chief of", "governor", "chief justice",
                               "नियुक्त", "पदभार", "शपथ"],
                     "ministries": ["Ministry of Personnel"]},
    "schemes": {"words": ["scheme", "yojana", "mission", "abhiyan", "programme launched", "launches", "portal",
                          "pradhan mantri", "initiative", "cabinet approves", "योजना", "मिशन", "अभियान"],
                "ministries": ["Ministry of Rural Development", "Ministry of Housing", "Ministry of Health"]},
    "defence": {"words": ["exercise", "joint military", "naval", "navy", "army", "air force", "iaf", "drdo", "missile",
                          "warship", "commissioned", "indigenous", "युद्धाभ्यास", "अभ्यास", "मिसाइल", "नौसेना", "सेना"],
                "ministries": ["Ministry of Defence"]},
    "sports": {"words": ["championship", "olympic", "cup", "tournament", "gold", "silver", "bronze", "khelo india",
                         "world record", "chess", "grand master", "चैंपियनशिप", "खेलो इंडिया", "स्वर्ण"],
               "ministries": ["Ministry of Youth Affairs and Sports"]},
    "space": {"words": ["isro", "satellite", "launch vehicle", "pslv", "gslv", "lvm3", "gaganyaan", "chandrayaan",
                        "aditya-l1", "space station", "spacecraft", "space mission", "rocket", "इसरो", "उपग्रह", "अंतरिक्ष", "गगनयान"],
              "ministries": ["Department of Space"]},
    "reports": {"words": ["index", "ranking", "ranked", "rank", "annual report", "global report", "survey", "indicator", "sdg",
                          "सूचकांक", "रिपोर्ट", "रैंक"],
                "ministries": ["NITI Aayog", "Ministry of Statistics"]},
    "summits": {"words": ["summit", "mou", "memorandum of understanding", "agreement", "bilateral", "g20", "brics",
                          "sco", "quad", "asean", "conference of parties", "cop", "signed", "समझौता", "शिखर सम्मेलन",
                          "समझौता ज्ञापन"],
                "ministries": ["Ministry of External Affairs"]},
    "days": {"words": ["day 20", "international day", "world day", "national day", " diwas", "jayanti", "observed",
                       "celebrates", "दिवस", "जयंती"],
             "ministries": []},
    "books": {"words": ["book", "authored", "author", "released the book", "pustak", "पुस्तक", "लेखक"],
              "ministries": []},
    "economy": {"words": ["rbi", "reserve bank", "gdp", "inflation", "repo rate", "fiscal deficit", "gst", "budget",
                          "export", "foreign exchange", "forex", "monetary policy", "growth rate", "जीडीपी", "रिज़र्व बैंक",
                          "मुद्रास्फीति", "जीएसटी"],
                "ministries": ["Ministry of Finance", "Ministry of Commerce", "Ministry of Statistics"]},
}
ROUTINE_SKIP = ["tender", "recruitment", "vacancy", "vacancies", "walk-in", "photo", "photograph", "visit of",
                "visits", "calls on", "graces", "suo motu", "to host", "deliberates", "called on", "meets", "met with", "courtesy call", "review meeting",
                "reviews progress", "chairs meeting", "chaired a meeting", "addresses", "inaugurates office",
                "question in lok sabha", "written reply", "rajya sabha", "lok sabha", "दौरा", "मुलाकात",
                "समीक्षा बैठक", "भर्ती", "निविदा", "लिखित उत्तर", "sensex", "nifty", "shares", "stocks"]
# ---------------------------------------------------------------------------------------------

FEEDS = {
    "en": "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=48",
    "hi": "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=2&Regid=3&reg=48",
}
# Used only when PIB cannot be read (PIB sometimes refuses automated requests). English only;
# the app shows the English text when there is no Hindi.
FALLBACK_FEEDS = [
    ("DD News", "https://ddnews.gov.in/en/category/national/feed/"),
    ("DD News", "https://ddnews.gov.in/en/category/business/feed/"),
    ("DD News", "https://ddnews.gov.in/en/category/sports/feed/"),
    ("DD News", "https://ddnews.gov.in/en/category/international/feed/"),
    ("All India Radio", "https://www.newsonair.gov.in/feed/"),
]
PAGE = "https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID={id}&reg=48&lang={lang}"
PUBLIC = "https://pib.gov.in/PressReleasePage.aspx?PRID={id}"
KEEP_DAYS = 30
# The first paragraphs of each PIB release ("body_en" / "body_hi") feed the daily quiz maker
# (make_ca_quiz.py), which cannot open PIB pages itself. Kept only for recent days so the file the
# app downloads stays small.
BODY_PARAS = 3
BODY_CHARS = 1500
BODY_DAYS = 4
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")


def get(url, tries=3):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8-sig", errors="replace")
        except Exception as e:  # network hiccup: wait and retry
            last = e
            time.sleep(2 * (k + 1))
    raise last


def text(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def feed(url):
    out = []
    for item in re.findall(r"<item>(.*?)</item>", get(url), re.S):
        t = re.search(r"<title>(.*?)</title>", item, re.S)
        link = re.search(r"PRID=(\d+)", item)
        if t and link:
            out.append({"id": link.group(1), "title": text(t.group(1))})
    return out


def page(prid, lang):
    """One release page -> title, ministry, date (YYYY-MM-DD), summary, id of the other-language version."""
    h = get(PAGE.format(id=prid, lang=1 if lang == "en" else 2))
    title = re.search(r'id="Titleh2"[^>]*>(.*?)</h', h, re.S)
    og = re.search(r'property="og:title" content="([^"]*)"', h)
    mini = re.search(r'id="MinistryName"[^>]*>(.*?)</div>', h, re.S)
    when = re.search(r'id="PrDateTime"[^>]*>(.*?)</div>', h, re.S)
    other = re.search(r'class="ReleaseLang"[^>]*>(.*?)</div>', h, re.S)
    other_ids = re.findall(r"PRID=(\d+)'[^>]*>\s*([^<]+?)\s*<", other.group(1)) if other else []
    want = "english" if lang == "hi" else "हिन्दी"
    pair = next((i for i, name in other_ids if name.strip().lower() in (want, "hindi")), None)
    date = None
    m = re.search(r"(\d{1,2}) ([A-Z]{3}) (\d{4})", text(when.group(1)) if when else "")
    if m:
        try:
            date = dt.datetime.strptime(" ".join(m.groups()), "%d %b %Y").date().isoformat()
        except ValueError:
            pass
    body = h[when.end():] if when else h
    paras = [text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)]
    paras = [p for p in paras if len(p) > 60 and not p.startswith("***")]
    summary = " ".join(paras[:2])
    if len(summary) > 420:
        summary = summary[:420].rsplit(" ", 1)[0] + "…"
    body = []
    for p in paras[:BODY_PARAS]:      # whole paragraphs only, so no sentence is cut in the middle
        if body and len("\n".join(body + [p])) > BODY_CHARS:
            break
        if len(p) > BODY_CHARS:      # one very long paragraph: keep its whole sentences up to the limit
            cut = max(p.rfind(". ", 0, BODY_CHARS), p.rfind("। ", 0, BODY_CHARS))
            p = p[:cut + 1] if cut > 0 else ""
        if p:
            body.append(p)
    return {"title": text(title.group(1)) if title else (html.unescape(og.group(1)) if og else ""),
            "ministry": text(mini.group(1)) if mini else "", "date": date, "summary": summary, "pair": pair,
            "body": "\n".join(body)}


def has(text, words):
    """Whole-word match for English words (so 'author' does not match 'Authority'), plain match for Hindi."""
    for w in words:
        w = w.strip()
        if w.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text):
                return True
        elif w in text:
            return True
    return False


def category(title, summary, ministry):
    head = title.lower()
    hay = head + " " + summary[:300].lower()
    if has(head, ROUTINE_SKIP):
        return None
    hits = [c for c, v in SSC_CGL_GA_TOPICS.items() if has(hay, v["words"])]
    if not hits:
        return None
    by_ministry = [c for c in hits if any(m.lower() in ministry.lower() for m in SSC_CGL_GA_TOPICS[c]["ministries"])]
    in_title = [c for c in hits if has(head, SSC_CGL_GA_TOPICS[c]["words"])]
    return (by_ministry or in_title or hits)[0]


def fallback_items(seen_ids):
    """Exam items from DD News / All India Radio RSS (title + description + date only)."""
    import hashlib
    out = []
    for source, url in FALLBACK_FEEDS:
        try:
            xml = get(url, tries=2)
        except Exception as e:
            print("fallback feed not reachable:", url, e)
            continue
        for raw in re.findall(r"<item>(.*?)</item>", xml, re.S):
            f = {k: text(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", v, flags=re.S))
                 for k, v in re.findall(r"<(title|link|pubDate|description)>(.*?)</\1>", raw, re.S)}
            link = f.get("link", "")
            iid = "n" + hashlib.sha1(link.encode()).hexdigest()[:12]
            if not link or iid in seen_ids:
                continue
            seen_ids.add(iid)
            summary = f.get("description", "")
            summary = summary[:420].rsplit(" ", 1)[0] + "…" if len(summary) > 420 else summary
            cat = category(f.get("title", ""), summary, "")
            if not cat:
                continue
            try:
                date = dt.datetime.strptime(f.get("pubDate", "")[:16], "%a, %d %b %Y").date().isoformat()
            except ValueError:
                date = dt.date.today().isoformat()
            out.append({"id": iid, "title_en": f.get("title", ""), "summary_en": summary, "cat": cat,
                        "url_en": link, "source": source, "date": date})
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out_path = args[0] if args else "data/news.json"
    try:
        old = json.load(open(out_path, encoding="utf-8"))
    except Exception:
        old = {"days": []}
    known = {}
    for d in old.get("days", []):
        for it in d.get("items", []):
            known[it.get("id")] = dict(it, date=d.get("date"))
    seen_ids = {i for it in known.values() for i in (it.get("id"), it.get("hi_id")) if i}

    try:
        en, hi = feed(FEEDS["en"]), feed(FEEDS["hi"])
    except Exception as e:
        print("PIB feeds not reachable:", e)
        en, hi = [], []
    if "--fallback" in sys.argv:  # test the fallback sources on purpose
        en, hi = [], []
    print(f"PIB feed items: en {len(en)}, hi {len(hi)}")

    pages = {}
    def load(prid, lang):
        if (prid, lang) not in pages:
            try:
                pages[(prid, lang)] = page(prid, lang)
            except Exception as e:
                print("skip page", prid, lang, e)
                pages[(prid, lang)] = None
            time.sleep(0.4)
        return pages[(prid, lang)]

    added = 0
    hi_ids = {x["id"] for x in hi}
    work = [(x["id"], "en") for x in en] + [(x["id"], "hi") for x in hi]
    for prid, lang in work:
        if prid in seen_ids:
            continue
        p = load(prid, lang)
        if not p:
            continue
        if lang == "en":
            e, h, eid, hid = p, None, prid, p["pair"]
            if hid:
                h = load(hid, "hi")
        else:
            h, hid, eid = p, prid, p["pair"]
            e = load(eid, "en") if eid else None
        seen_ids.update(i for i in (eid, hid) if i)
        base = e or h
        cat = category((e or {}).get("title", "") or h["title"], (e or {}).get("summary", "") or h["summary"],
                       (e or {}).get("ministry", "") or h["ministry"])
        if not cat:
            continue
        item = {"id": eid or ("h" + hid), "hi_id": hid,
                "title_en": e["title"] if e else "", "title_hi": h["title"] if h else "",
                "summary_en": e["summary"] if e else "", "summary_hi": h["summary"] if h else "",
                "body_en": e["body"] if e else "", "body_hi": h["body"] if h else "",
                "ministry": (e or h)["ministry"], "ministry_hi": h["ministry"] if h else "", "cat": cat,
                "url_en": PUBLIC.format(id=eid) if eid else "", "url_hi": PUBLIC.format(id=hid) if hid else "",
                "date": base["date"] or dt.date.today().isoformat()}
        item["source"] = "PIB"
        item = {k: v for k, v in item.items() if v}
        known[item["id"]] = item
        added += 1
        print(f"+ [{cat}] {item.get('title_en') or item.get('title_hi')}")

    if not en and not hi:
        for item in fallback_items(seen_ids):
            known[item["id"]] = item
            added += 1
            print(f"+ [{item['cat']}] ({item['source']}) {item['title_en']}")

    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    body_cutoff = (dt.date.today() - dt.timedelta(days=BODY_DAYS)).isoformat()
    days = {}
    for it in known.values():
        d = it.get("date") or ""
        if d >= cutoff:
            drop = ("date", "body_en", "body_hi") if d < body_cutoff else ("date",)
            days.setdefault(d, []).append({k: v for k, v in it.items() if k not in drop})
    out = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": "PIB (pib.gov.in) RSS; fallback DD News / All India Radio RSS",
           "days": [{"date": d, "items": sorted(days[d], key=lambda x: x["id"], reverse=True)}
                    for d in sorted(days, reverse=True)]}
    changed = json.dumps(out["days"], sort_keys=True) != json.dumps(old.get("days", []), sort_keys=True)
    if changed or not os.path.exists(out_path):
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"added {added}, kept {sum(len(d['items']) for d in out['days'])} items in {len(out['days'])} days,"
          f" {'written' if changed else 'no change'}: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
