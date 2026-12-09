"""Official news sources for the CA quiz (standard library only, no AI).

Every source is turned into the same "item" dict, so the rules never care where text came from:
  sid, src ('pib'|'air'|'dd'), src_name, src_name_hi, date (YYYY-MM-DD, India), title_en, title_hi,
  lead_en (first paragraph), body_en (next paragraphs), lead_hi, body_hi, ministry, ministry_hi,
  url_en, url_hi, fact_en, fact_hi

Sources (all official, all allow robots; nothing is worked around):
  * PIB (pib.gov.in)    - the day's full release list (allRel.aspx, Delhi region) + each release page (EN + HI).
                          data/news.json from fetch_news.py is read too (same release ids).
  * News On AIR         - Prasar Bharati's public WordPress API, English + Hindi (title + excerpt).
  * DD India            - Prasar Bharati's international channel, per-day RSS with full text (English).
The raw formats written by these fetchers are exactly what the backtest caches, so the backtest runs
the same parsing code as the daily job.
"""
import datetime as dt
import hashlib
import html
import http.cookiejar
import json
import re
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; cgl-study-ca-quiz/2.0; +https://github.com)"
PIB_PAGE = "https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID={id}&reg=48&lang={lang}"
PIB_PUBLIC = "https://pib.gov.in/PressReleasePage.aspx?PRID={id}"
PIB_ALLREL = "https://www.pib.gov.in/allRel.aspx?reg=3&lang=1"
AIR_API = ("https://newsonair.gov.in/wp-json/wp/v2/posts?per_page=100&page={page}&lang={lang}"
           "&after={a}T00:00:00&before={b}T00:00:00&_fields=id,date,link,title,excerpt")
DD_FEED = "https://ddindia.co.in/{y}/{m:02d}/{d:02d}/feed/"


# ------------------------------------------------------------------------------------------------
# Text helpers
# ------------------------------------------------------------------------------------------------
def text(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ").replace("[…]", "").replace("[&hellip;]", "")
    return re.sub(r"\s+", " ", s).strip()


ABBR = re.compile(r"\b(Dr|Mr|Ms|Mrs|Lt|Gen|Col|Maj|St|No|Smt|Shri|Prof|Jr|Sr|vs|Hon|Rs|Govt|Dept|Capt|Cdr|Adm|Brig|Sqn|Ldr|"
                  r"Wg|Fig|Ltd|Co|Inc|Nos|Sh|Km|Mt|Ft|Pvt|Retd|Gp|Cmde|Hav|Sub|Nb|H\.E|U\.S|U\.K|Kum)\.")


def split_sents(t):
    t = text(t)
    if not t:
        return []
    t = ABBR.sub(lambda m: m.group(1) + "\u2024", t)
    t = re.sub(r"\b([A-Z])\.(?=\s?[A-Z])", "\\1\u2024", t)          # initials: A. B. Name
    t = re.sub(r"(\d)\.(\d)", "\\1\u2024\\2", t)                      # 7.8
    parts = re.split(r"(?<=[.!?।])\s+(?=[A-Z0-9“\"‘'(\u0900-\u097f])", t)
    return [p.replace("\u2024", ".").strip() for p in parts if len(p.strip()) > 3]


def first_sentence(s, limit=320):
    ss = split_sents(s)
    out = ss[0] if ss else text(s)
    if len(out) < 60 and len(ss) > 1:
        out = out + " " + ss[1]
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "…"
    return out


def ist_date(iso_utc):
    """'2026-09-09T22:33:26' (UTC or naive local) -> India date string."""
    try:
        t = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    except ValueError:
        return iso_utc[:10]
    return t.date().isoformat()


# ------------------------------------------------------------------------------------------------
# HTTP (polite: one request at a time, small pause, retries)
# ------------------------------------------------------------------------------------------------
class Http:
    def __init__(self, pause=0.4):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.pause = pause
        self.count = 0

    def get(self, url, data=None, tries=3, timeout=45):
        last = None
        for k in range(tries):
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.8"})
                with self.op.open(req, timeout=timeout) as r:
                    self.count += 1
                    time.sleep(self.pause)
                    return r.read().decode("utf-8-sig", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code in (403, 404, 410):
                    raise
                last = e
            except Exception as e:
                last = e
            time.sleep(2 * (k + 1))
        raise last


# ------------------------------------------------------------------------------------------------
# PIB
# ------------------------------------------------------------------------------------------------
def pib_parse_page(h):
    """Release page HTML -> {title, ministry, date, paras, pairs{'english'|'हिन्दी': prid}}."""
    title = re.search(r'id="Titleh2"[^>]*>(.*?)</h', h, re.S)
    og = re.search(r'property="og:title" content="([^"]*)"', h)
    mini = re.search(r'id="MinistryName"[^>]*>(.*?)</div>', h, re.S)
    when = re.search(r'id="PrDateTime"[^>]*>(.*?)</div>', h, re.S)
    other = re.search(r'class="ReleaseLang"[^>]*>(.*?)</div>', h, re.S)
    ids = re.findall(r"PRID=(\d+)'[^>]*>\s*([^<]+?)\s*<", other.group(1)) if other else []
    date = None
    m = re.search(r"(\d{1,2}) ([A-Z]{3}) (\d{4})", text(when.group(1)) if when else "")
    if m:
        try:
            date = dt.datetime.strptime(" ".join(m.groups()), "%d %b %Y").date().isoformat()
        except ValueError:
            pass
    body = h[when.end():] if when else h
    paras = [text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)]
    paras = [p for p in paras if len(p) > 40 and not p.startswith("***")][:8]
    return {"title": text(title.group(1)) if title else (html.unescape(og.group(1)) if og else ""),
            "ministry": text(mini.group(1)) if mini else "", "date": date, "paras": paras,
            "pairs": {n.strip().lower(): i for i, n in ids}}


def canon_ministry(m):
    m = re.sub(r"\s+", " ", m or "").strip()
    m = re.sub(r"\s+-\s+Department of .*$", "", m)
    return {"AYUSH": "Ministry of AYUSH", "Ministry of Ayush": "Ministry of AYUSH"}.get(m, m)


def pib_hindi_id(page_en):
    p = page_en.get("pairs") or {}
    return p.get("हिन्दी") or p.get("hindi") or p.get("हिंदी")


def norm_pib(prid, page_en, page_hi=None, list_date=None):
    paras = page_en.get("paras") or []
    lead = paras[0] if paras else ""
    if len(lead) < 160 and len(paras) > 1:
        lead = lead + " " + paras[1]
        rest = paras[2:6]
    else:
        rest = paras[1:6]
    hid = pib_hindi_id(page_en)
    it = {"sid": "pib" + str(prid), "src": "pib", "src_name": "PIB", "src_name_hi": "पीआईबी",
          "date": page_en.get("date") or list_date, "title_en": text(page_en.get("title", "")), "title_hi": "",
          "lead_en": lead, "body_en": " ".join(rest), "lead_hi": "", "body_hi": "",
          "ministry": canon_ministry(page_en.get("ministry", "")), "ministry_hi": "",
          "url_en": PIB_PUBLIC.format(id=prid), "url_hi": PIB_PUBLIC.format(id=hid) if hid else "", "hid": hid,
          "fact_en": first_sentence(lead) if lead else text(page_en.get("title", "")), "fact_hi": ""}
    if page_hi:
        add_pib_hindi(it, page_hi)
    return it


def add_pib_hindi(it, page_hi):
    hp = page_hi.get("paras") or []
    it["title_hi"] = text(page_hi.get("title", ""))
    it["lead_hi"] = hp[0] if hp else ""
    it["body_hi"] = " ".join(hp[1:5])
    it["ministry_hi"] = page_hi.get("ministry", "")
    if it["lead_hi"]:
        it["fact_hi"] = first_sentence(it["lead_hi"])


def pib_day_list(http, day):
    """All Delhi-region English releases of one day: [(prid, title, ministry)] (ASP.NET date selector)."""
    def hidden(h):
        return {m.group(1): html.unescape(m.group(2))
                for m in re.finditer(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', h)}
    h = http.get(PIB_ALLREL)
    for target in ("ddlYear", "ddlMonth", "ddlday"):
        f = hidden(h)
        f.update({"__EVENTTARGET": "ctl00$ContentPlaceHolder1$" + target, "__EVENTARGUMENT": "",
                  "ctl00$Bar1$ddlregion": "3", "ctl00$Bar1$ddlLang": "1", "ctl00$ContentPlaceHolder1$ddlMinistry": "0",
                  "ctl00$ContentPlaceHolder1$ddlYear": str(day.year), "ctl00$ContentPlaceHolder1$ddlMonth": str(day.month),
                  "ctl00$ContentPlaceHolder1$ddlday": str(day.day if target == "ddlday" else 1),
                  "ctl00$ContentPlaceHolder1$hydregionid": "3", "ctl00$ContentPlaceHolder1$hydLangid": "1"})
        h = http.get(PIB_ALLREL, urllib.parse.urlencode(f).encode())
    i = h.find("content-area")
    body = h[i:h.find("</section>", i)] if i >= 0 else ""
    out = []
    for blk in re.findall(r"<h3 class='font104'>(.*?)</h3>(.*?)</ul></li></ul>", body, re.S):
        for prid, t in re.findall(r"PRID=(\d+)' target=\"_blank\">(.*?)</a>", blk[1], re.S):
            out.append((prid, text(t), text(blk[0])))
    return out


def whole_sentences(s):
    """Text cut with '…' (the news.json summary) -> only its complete sentences, so no rule reads half a sentence."""
    s = text(s)
    if not s.endswith("…"):
        return s
    s = s[:-1]
    cut = max(s.rfind(". "), s.rfind("। "), s.rfind("? "), s.rfind("! "))
    return s[:cut + 1].strip() if cut > 0 else ""


def news_json_paras(item, lang):
    """Paragraphs of one news.json PIB item: the kept 'body' paragraphs, else the whole sentences of the summary."""
    body = item.get("body_" + lang) or ""
    paras = [text(p) for p in body.split("\n") if text(p)]
    if not paras:
        summary = whole_sentences(item.get("summary_" + lang) or "")
        paras = [summary] if summary else []
    return [p for p in paras if len(p) > 40 and not p.startswith("***")][:8]


def news_json_pib_items(path):
    """{prid: normalised item} for the PIB releases in data/news.json (written by fetch_news.py).
    Used when a PIB page cannot be opened from here: fetch_news.py already read it, so its title,
    first paragraphs, ministry and the Hindi version are taken from the file instead of being dropped."""
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for d in data.get("days", []):
        for x in d.get("items", []):
            prid = str(x.get("id", ""))
            if not prid.isdigit() or x.get("source", "PIB") != "PIB" or not x.get("title_en"):
                continue      # DD/AIR fallback rows and Hindi-only rows: those sources are read directly
            page_en = {"title": x["title_en"], "ministry": x.get("ministry", ""), "date": d.get("date"),
                       "paras": news_json_paras(x, "en"), "pairs": {"हिन्दी": x["hi_id"]} if x.get("hi_id") else {}}
            it = norm_pib(prid, page_en, list_date=d.get("date"))
            if x.get("title_hi"):
                add_pib_hindi(it, {"title": x["title_hi"], "ministry": x.get("ministry_hi", ""),
                                   "paras": news_json_paras(x, "hi")})
            it["from_news_json"] = True
            out[prid] = it
    return out


def news_json_ids(path):
    """(prid, title, ministry, date) of every PIB item in data/news.json (written by fetch_news.py)."""
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return []
    out = []
    for d in data.get("days", []):
        for it in d.get("items", []):
            iid = str(it.get("id", ""))
            if iid.isdigit():
                out.append((iid, it.get("title_en", "") or it.get("title_hi", ""), it.get("ministry", ""), d.get("date")))
    return out


# ------------------------------------------------------------------------------------------------
# News On AIR
# ------------------------------------------------------------------------------------------------
def norm_air(p, lang="en"):
    title = text(p.get("title", {}).get("rendered", ""))
    ex = text(p.get("excerpt", {}).get("rendered", ""))
    ex = re.sub(r"\s*\[?…\]?\s*$", "", ex)
    en = lang == "en"
    return {"sid": "air" + str(p["id"]), "src": "air", "src_name": "News On AIR", "src_name_hi": "न्यूज़ ऑन एआईआर",
            "date": ist_date(p.get("date", "")), "title_en": title if en else "", "title_hi": "" if en else title,
            "lead_en": ex if en else "", "lead_hi": "" if en else ex, "body_en": "", "body_hi": "",
            "ministry": "", "ministry_hi": "", "url_en": p.get("link", "") if en else "",
            "url_hi": "" if en else p.get("link", ""), "fact_en": first_sentence(ex) if (en and ex) else (title if en else ""),
            "fact_hi": "" if en else (first_sentence(ex) if ex else title)}


def air_day(http, day, lang):
    a, b = day, day + dt.timedelta(days=1)
    posts, page = [], 1
    while page <= 4:
        j = json.loads(http.get(AIR_API.format(page=page, lang=lang, a=a, b=b)))
        posts += j
        if len(j) < 100:
            break
        page += 1
    return posts


# ------------------------------------------------------------------------------------------------
# DD India (RSS with full text)
# ------------------------------------------------------------------------------------------------
def parse_dd_feed(xml):
    out = []
    for raw in re.findall(r"<item>(.*?)</item>", xml or "", re.S):
        def tag(t):
            m = re.search(rf"<{t}>(.*?)</{t}>", raw, re.S)
            return re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(1), flags=re.S) if m else ""
        content = tag("content:encoded") or tag("description")
        content = re.sub(r"<p>The post <a.*$", "", content, flags=re.S)
        paras = [text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", content, re.S)]
        paras = [p for p in paras if len(p) > 40][:8] or [text(content)]
        cats = [text(c) for c in re.findall(r"<category>(.*?)</category>", raw, re.S)]
        out.append({"title": text(tag("title")), "link": text(tag("link")), "pub": text(tag("pubDate")),
                    "guid": text(tag("guid")), "paras": paras, "cats": cats})
    return out


def norm_dd(p):
    try:
        t = dt.datetime.strptime(p["pub"][:25].strip(), "%a, %d %b %Y %H:%M:%S")
        date = (t + dt.timedelta(hours=5, minutes=30)).date().isoformat()
    except ValueError:
        date = ""
    pid = re.search(r"p=(\d+)", p.get("guid", ""))
    sid = "dd" + (pid.group(1) if pid else hashlib.sha1(p["link"].encode()).hexdigest()[:10])
    paras = p["paras"]
    lead = paras[0] if paras else ""
    rest = paras[1:6]
    if len(lead) < 160 and len(paras) > 1:
        lead, rest = lead + " " + paras[1], paras[2:6]
    return {"sid": sid, "src": "dd", "src_name": "DD India", "src_name_hi": "डीडी इंडिया", "date": date,
            "title_en": p["title"], "title_hi": "", "lead_en": lead, "body_en": " ".join(rest), "lead_hi": "", "body_hi": "",
            "ministry": "", "ministry_hi": "", "url_en": p["link"], "url_hi": "", "cats": p.get("cats", []),
            "fact_en": first_sentence(lead) if lead else p["title"], "fact_hi": ""}


def dd_day(http, day):
    xs = []
    for page in range(1, 10):
        url = DD_FEED.format(y=day.year, m=day.month, d=day.day) + (f"?paged={page}" if page > 1 else "")
        try:
            x = http.get(url)
        except urllib.error.HTTPError:
            break
        xs.append(x)
        if x.count("<item>") < 10:
            break
    return xs


# ------------------------------------------------------------------------------------------------
# Pairing Hindi AIR posts with English items (numbers, acronyms and names that sound the same)
# ------------------------------------------------------------------------------------------------
def anchors(s):
    s = s or ""
    return {x.replace(",", "") for x in re.findall(r"\d[\d,.]*\d|\d", s) if len(x) >= 2 and not re.fullmatch(r"20\d\d", x)} | \
        set(re.findall(r"\b[A-Z]{3,}\b", s))
