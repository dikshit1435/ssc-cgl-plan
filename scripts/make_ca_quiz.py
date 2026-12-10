#!/usr/bin/env python3
"""Daily current-affairs quiz for the SSC CGL site, made by fixed rules (no AI, standard library only).

Sources (all official, see ca_sources.py): PIB (full day list + release pages, English + Hindi, plus
data/news.json), News On AIR (English + Hindi) and DD India (English, full text).

For every news item:
  1. Is it exam-worthy? (categories + signal words learnt from real SSC papers and coaching-site picks)
  2. The same story from several sources is merged into one cluster (best text kept).
  3. Every question rule (one rule = one SSC question shape) is tried. A rule fires only when its pattern
     matches cleanly, the answer has the right type (known country / state / ministry / person-looking
     name / rank / date ...), the answer is copied from the official text (never invented), and 3 wrong
     options of the same type exist that are not in the text. Otherwise it stays silent.
  4. Exam-worthy stories with no confident question become "must-read fact" cards (kind 'fact'),
     so nothing important is missed.

Output: data/ca_auto.json in the content/ca.json shape ({months:[{month, items:[...]}]}), last 12 months.
Each item: auto:true, kind 'q'|'fact', rule, id (stable), sid (source id), date, cat, fact_en, fact_hi, src.
The app never downloads ca_auto.json: write_slices() also writes data/ca_auto_recent.json (last 45 days)
and data/ca_auto/YYYY-MM.json (one per month) with only the fields the app and admin read.

Usage:
  python3 scripts/make_ca_quiz.py [--news data/news.json] [--out data/ca_auto.json] [--content content]
                                  [--days 3] [--no-pib] [--no-air] [--no-dd]
  python3 scripts/make_ca_quiz.py --out data/ca_auto.json --slices-only   # rewrite only the small app files
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ca_lexicon import (PEOPLE_BY_FIELD, COUNTRIES, COUNTRY_ALIASES, DEMONYMS, EXERCISE_PARTNERS, FIXED_DAYS, FOREIGN_CITIES,  # noqa: E402
                        HISTORIC_PERSONS, INDIAN_CITIES, MINISTRIES, MONTHS_EN, MONTHS_HI, PROFESSIONS, REPORT_ORG_ALIASES,
                        REPORT_ORGS, SPORT_WORDS, SPORTS_PEOPLE, STATE_ALIASES, STATES, UTS)
import ca_sources as S  # noqa: E402
from ca_translit import hindi_name  # noqa: E402

KEEP_MONTHS = 12
MAX_FACTS_PER_DAY = 30
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
clean, split_sents, first_sentence = S.text, S.split_sents, S.first_sentence

# The cat values the app already uses in content/ca.json.
SHAPE_CAT = {"appointment": "appointments", "award": "awards", "exercise": "defence", "defence": "defence", "rank": "reports",
             "report": "reports", "day": "days", "scheme": "schemes", "summit": "summits", "mou": "summits", "leader": "summits",
             "sports": "sports", "book": "books", "first_place": "states", "state": "states", "space": "science",
             "science": "science", "death": "deaths", "economy": "economy"}


# ------------------------------------------------------------------------------------------------
# Small helpers
# ------------------------------------------------------------------------------------------------
def norm(s):
    return re.sub(r"[^a-z0-9ऀ-ॿ]+", " ", (s or "").lower()).strip()


def month_en(d):
    return f"{MONTHS_EN[int(d[5:7]) - 1]} {d[:4]}"


def month_hi(d):
    return f"{MONTHS_HI[int(d[5:7]) - 1]} {d[:4]}"


def rng(seed):
    """Deterministic random numbers from a text seed (same input -> same question)."""
    state = int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big")

    def nxt(n):
        nonlocal state
        state = (state * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        return (state >> 33) % n
    return nxt


def ordinal(n):
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


WORD_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
            "ninth": 9, "tenth": 10, "top": 1}
Q = "['‘’\"“”]"


def indian_num(x):
    """84084 -> '84,084'; 127500 -> '1,27,500' (the way Indian releases write crores)."""
    s = str(int(x))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


# ------------------------------------------------------------------------------------------------
# Person names
# ------------------------------------------------------------------------------------------------
TITLES = (r"(?:Lt\.? Gen(?:eral)?\.?|Lieutenant General|Maj(?:or)?\.? Gen(?:eral)?\.?|General|Gen\.|Air Chief Marshal|"
          r"Air Marshal|Air Vice Marshal|Admiral|Vice Admiral|Rear Admiral|Justice|Dr\.?|Prof\.?|Professor|Brigadier|"
          r"Colonel|Col\.?|Captain|Capt\.?|Commodore|Cdr\.?|Commander)")
HONORIFIC = (r"(?:Shri|Smt\.?|Sushri|Mr\.?|Mrs\.?|Ms\.?|Kumari|Sir|Dame|H\.\s?E\.?|HE|His Excellency|Her Excellency|Sheikh|"
             r"Senior IAS officer|IAS officer|IPS officer|IAS|IPS|IRS|IFS|Retired|Retd\.?|\(Retd\.?\)|Former|former)")
NTOK = r"(?:(?:el|al|bin|ul|ud)-[A-Z][a-z]+|[A-Z][a-z’'`]+(?:-[A-Z][a-z]+)?|[A-Z]\.(?:\s?[A-Z]\.)*|[A-Z](?=\s[A-Z][a-z])|Mc[A-Z][a-z]+)"
DESC = (r"(?:India|Indian|Nation|World|Asian|Former|Veteran|Senior|Young|Teenage|Teenager|Ace|Star|Legendary|Noted|Renowned|"
        r"Eminent|Paralympian|Olympian|Artist|Journalist|Author|Writer|Poet|Shooter|Archer|Boxer|Wrestler|Athlete|Player|Paddler|Shuttler|Lifter|"
        r"Weightlifter|Swimmer|Sprinter|Grandmaster|GM|IM|Para|Cricketer|Footballer|Skater|Cyclist|Rower|Golfer|Jurist|"
        r"Scientist|Economist|Diplomat|Officer|Lecturer|Teacher|Filmmaker|Actor|Actress|Singer|Musician|Professor|Dancer|"
        r"Indian-origin|Indian-American|[A-Z][a-z]+-born|British|American|Canadian|Australian|French|German|Japanese|"
        r"Chinese|Russian|archer|shooter|boxer|wrestler|athlete|player|paddler|shuttler|weightlifter|swimmer|sprinter|"
        r"grandmaster|cricketer|footballer|skater|cyclist|golfer|jurist|scientist|economist|diplomat|officer|author|"
        r"writer|poet|journalist|artist|actor|actress|singer|filmmaker|professor|teenager|star|ace|veteran|former|senior|"
        r"young|noted|renowned|eminent|legendary|para)(?:’s|'s)?")
NAME = rf"(?<![\w.’'&-])(?:(?:{HONORIFIC})\s+)?(?:{TITLES}\s+)?{NTOK}(?:\s+(?:{NTOK}|(?:de|da|van|von|bin|bint|Al|al)\b)){{1,5}}"
NOT_PERSON = set("""Ministry Minister Government Govt India Indian Union Department National International Board Bank
Commission Council Authority Corporation Limited Ltd University Institute State States President Prime Secretary
Chief Committee Mission Scheme Yojana Programme Day Week Award Awards Prize Cup Trophy Championship Championships
Games Open League Team Army Navy Air Force Forces Police Court High Supreme Parliament Lok Sabha Rajya Assembly
Office Organisation Organization Agency Centre Center Company Foundation Society Trust Association Federation
Club FC Republic Kingdom Islands City District Airport Port Railway Railways Express Summit Conference Festival
Mela Expo Policy Act Bill Portal App Platform Diwas The This That These Those Today Yesterday Tomorrow Monday
Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June July August September
October November December ISRO DRDO NITI Aayog RBI SEBI BCCI NHAI PSU Group Global World Asian Asia Europe
African Africa Pacific Ocean Sea River Lake Hills Park Reserve Sanctuary Temple Fort Palace Museum Library
Bharat Swachh Digital Startup Make Smart Jan Hon Honourable Excellency Inc Directorate Enforcement Customs Taxes
Fellowship Scout Scouts Guide Guides Panchayat Panchayats Awardee Awardees School College Hospital Station Unit
Battalion Regiment Division Squad Corps Command Begins Commences Concludes Starts Ends Underway Held Kicks Gets
Launches Launched Signs Signed Wins Won Visit Visits Meets Holds Hosts Calls Says Opens New Next Interim Acting
Medal Gold Silver Bronze Medals Territory Sangh Samiti Sabha Nigam Mandal Parishad Vibhag Abhiyan Survey
Men Women Mens Womens Junior Youth Boys Girls Under Edition Phase Session Meeting Forum Mission Party Bureau
Directorate Laboratory Laboratories Embassy Consulate Secretariat Cabinet Delegation Media Studio Studios Films
Adviser Advisor Security Deputy Commissioner Director Chairman Chairperson Governor Ambassador Speaker Judge Officer Envoy
Mayor Leader Coach Skipper Captain Spokesperson Commander Chancellor Registrar Controller Auditor Inspector Superintendent
Diplomat Seasoned Veteran Senior Then Late Outgoing Incumbent Designate Elect Community Tribe Caste Recently""".split())


def strip_honorific(p):
    p = (p or "").strip()
    for _ in range(6):
        p2 = re.sub(rf"^(?:{HONORIFIC}|{DESC})\s+", "", p)
        if p2 == p:
            break
        p = p2
    return re.sub(r"\s+", " ", p).strip(" ,.")


def display_person(p):
    """Name as shown in options: no Shri/Dr/rank prefix (all four options then look alike)."""
    p = strip_honorific(p)
    for _ in range(3):
        p2 = re.sub(rf"^(?:{TITLES}|Prince|Princess|Sheikh|Sir|Dame|H\.\s?E\.?)\s+", "", p)
        if p2 == p:
            break
        p = p2
    return p.strip(" ,.")


def best_person(raw):
    """Longest tail of a captured name that is a clean person name ('Retired Air Marshal X Y' -> 'Air Marshal X Y')."""
    p = re.sub(r"(?:’s|'s)$", "", strip_honorific(raw))
    p = re.sub(r"(?:\s+(?:de|da|van|von|bin|Hold|Holds|Held|Bilateral|Talks|Meets|Met|Calls|Visits|Arrives|Departs|To|In|On|At))+$", "", p)
    toks = p.split()
    for k in range(0, min(4, len(toks) - 1)):
        cand = strip_honorific(" ".join(toks[k:]))
        if is_person(cand):
            return cand
    return None


def is_person(p):
    p = display_person(p)
    toks = [t for t in re.split(r"\s+", p) if t]
    if not 2 <= len(toks) <= 6:
        return False
    if any(t.strip(".,’'") in NOT_PERSON for t in toks):
        return False
    if canon_place(p)[0] or canon_place(toks[0])[0] == "country":
        return False
    if any(canon_place(t)[0] in ("icity", "state", "ut", "fcity") for t in toks if len(t) > 3):
        return False   # 'M Jammu' from 'CSIR-IIIM Jammu'
    if any(re.search(r"’s$|'s$", t) for t in toks):
        return False
    if not all(re.match(r"^(?:[A-Z][a-z’'`-]+|[A-Z]\.(?:[A-Z]\.)*|[A-Z]|de|da|van|von|bin|bint|Al|al|Mc[A-Z][a-z]+)$", t) for t in toks):
        return False
    return any(len(t) > 2 for t in toks)


# ------------------------------------------------------------------------------------------------
# Places
# ------------------------------------------------------------------------------------------------
GEO = {}
for _en, _hi in STATES.items():
    GEO[_en.lower()] = ("state", _en, _hi)
for _en, _hi in UTS.items():
    GEO[_en.lower()] = ("ut", _en, _hi)
for _a, _en in STATE_ALIASES.items():
    GEO[_a.lower()] = GEO[_en.lower()]
GEO["keralam"] = GEO["kerala"]
for _en, _hi in COUNTRIES.items():
    GEO.setdefault(_en.lower(), ("country", _en, _hi))
for _a, _en in COUNTRY_ALIASES.items():
    GEO.setdefault(_a.lower(), ("country", _en, COUNTRIES[_en]))
for _en, _hi in INDIAN_CITIES.items():
    GEO.setdefault(_en.lower(), ("icity", _en, _hi))
for _en, _hi in FOREIGN_CITIES.items():
    GEO.setdefault(_en.lower(), ("fcity", _en, _hi))
GEO["chandigarh"] = ("icity", "Chandigarh", "चंडीगढ़")
GEO["delhi"] = ("ut", "Delhi", "दिल्ली")
COUNTRY_NAMES = {k: v[1] for k, v in GEO.items() if v[0] == "country"}
for _d, _c in DEMONYMS.items():
    COUNTRY_NAMES.setdefault(_d.lower(), _c)
COUNTRY_RX = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in COUNTRY_NAMES), key=len, reverse=True)) + r")\b", re.I)
GEO_RX = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in GEO), key=len, reverse=True)) + r")\b", re.I)
STATES_RX = "|".join(sorted((re.escape(s) for s in list(STATES) + list(UTS) + ["Keralam", "J&K", "Jammu & Kashmir", "Orissa"]),
                            key=len, reverse=True))


def foreign_countries(t):
    """Countries named in the text (names, aliases or adjectives), India left out, in order."""
    out = []
    for m in COUNTRY_RX.finditer(t or ""):
        w = m.group(1)
        if w[0].islower() or (w.isupper() and len(w) <= 4 and w.lower() not in ("uk", "us", "uae", "usa") and w not in DEMONYMS):
            continue
        c = COUNTRY_NAMES[w.lower()]
        if c != "India" and c not in out:
            out.append(c)
    return out


def canon_place(s):
    s = (s or "").strip(" ,.;:’'\"")
    return GEO.get(s.lower()) or (None, s, None)


def places_in(t):
    return [GEO[m.group(1).lower()] for m in GEO_RX.finditer(t or "") if m.group(1)[0].isupper()]


def countries_in(t):
    out = []
    for kind, en, _ in places_in(t):
        if kind == "country" and en != "India" and en not in out:
            out.append(en)
    return out


# ------------------------------------------------------------------------------------------------
# Entity bank (wrong options). Built every run from the verified bank, real papers, our own past output
# and the typed lists in ca_lexicon.py. Every person may carry its Hindi spelling.
# ------------------------------------------------------------------------------------------------
# Kinds of people. Wrong options always come from the same kind (CM question -> other politicians).
ROLES = ("sport", "pol", "judge", "mil", "diplo", "police", "corp", "sci", "admin", "intl",
         "lit", "arts", "sci_award", "econ", "peace", "award", "gen")
FALLBACK = {"admin": ("admin", "sci", "corp", "police"), "corp": ("corp", "admin"), "police": ("police", "admin"),
            "sci": ("sci", "admin"), "award": ("award", "arts", "lit"), "gen": ("gen", "admin", "award")}


def post_field(post, sent=""):
    """Kind of person who holds this post."""
    p = post or ""
    if re.search(r"\b(?:Justice|Court|Judge|Lokpal|Tribunal|Solicitor|Attorney)\b", p):
        return "judge"
    if re.search(r"\b(?:Army|Navy|Naval|Air Staff|Air Force|IAF|Coast Guard|Command|Defence Staff|CDS|Military|Marshal|Admiral|"
                 r"Integrated Defence|Chiefs of Staff|Corps|Fleet)\b", p):
        return "mil"
    if foreign_countries(p) and not re.search(r"\bIndia", p) or re.search(r"\b(?:White House|UN|United Nations|IMF|World Bank|WHO|"
                                                                          r"UNESCO|NATO|ECOWAS|European|ASEAN|FATF|International|Interpol)\b", p):
        return "intl"
    if re.search(r"\b(?:Ambassador|High Commissioner|Envoy|Consul|Permanent Representative|Foreign Secretary)\b", p):
        return "diplo"
    if re.search(r"\b(?:Chief Minister|CM|Speaker|Governor|Leader of (?:the )?Opposition|Minister|Mayor|Legislative|Assembly|"
                 r"Rajya Sabha|Lok Sabha|Vice[- ]President|President of India)\b", p) and not re.search(r"\b(?:RBI|Reserve Bank)\b", p):
        return "pol"
    if re.search(r"\b(?:Police|DGP|CBI|NIA|BSF|CRPF|CISF|ITBP|NSG|SSB|Intelligence|Narcotics|Enforcement Directorate|ED)\b", p):
        return "police"
    if re.search(r"\b(?:Bank|CEO|Managing Director|CMD|Limited|Ltd|Corporation|Insurance|LIC|SEBI|RBI|Exchange|Company|"
                 r"Industries|Airlines|Oil|Petroleum|Power|NTPC|ONGC|GAIL|BHEL|SAIL|Coal)\b", p):
        return "corp"
    if re.search(r"\b(?:ISRO|DRDO|Scientific|Science|Sciences|CSIR|ICMR|ICAR|Space|Atomic|Research|Survey|Meteorolog\w*|IMD)\b", p):
        return "sci"
    return "admin"


def award_field(award, text=""):
    a, t = award or "", text or ""
    if re.search(r"Arjuna|Khel Ratna|Dronacharya|Dhyan Chand|Sports|Laureus|Ballon|Player of the|FIFA|Olympic", a):
        return "sport"
    if re.search(r"Physics|Chemistry|Medicine|Physiology|Bhatnagar|Abel|Fields Medal|Turing|Science|Vigyan|Lasker|Wolf", a):
        return "sci_award"
    if re.search(r"Econom", a):
        return "econ"
    if re.search(r"Peace|Gandhi|Human Rights|Magsaysay", a):
        return "peace"
    if re.search(r"Literature|Booker|Sahitya|Jnanpith|Pulitzer|Saraswati|Vyas|Kabir|Crossword|JCB|Poetry|Book", a):
        return "lit"
    if re.search(r"Film|Phalke|Music|Sangeet|Art|Grammy|Oscar|Academy Award|Cannes|Festival|Dance|Theatre|Kalidas|Lata|"
                 r"Director|Actor|Actress|Golden|Emmy|BAFTA|Platform|Bear|Lion|Palme", a):
        return "arts"
    if re.search(r"\b(?:film|actor|actress|filmmaker|singer|musician|dancer|artist|painter|director)\b", t[:300], re.I):
        return "arts"
    if re.search(r"\b(?:author|writer|poet|novelist|novel)\b", t[:300], re.I):
        return "lit"
    return "award"


OTHER_SPORTS = re.compile(r"\b(Skating|Fencing|Judo|Cycling|Rowing|Swimming|Gymnastics|Kabaddi|Hockey|Taekwondo|Karate|Wushu|"
                          r"Sailing|Yogasana|Kurash|Canoe|Kayak|Equestrian|Triathlon|Bridge|Sepaktakraw|Kho[- ]Kho)\b", re.I)


def sport_of(*texts):
    """The sport named first in the first text that names one (the medal sentence before the whole story)."""
    for t in texts:
        hits = []
        m = OTHER_SPORTS.search(t or "")
        if m:
            return m.group(1).lower()    # a sport without a people list ('sprint at the World Skating Games'): no question
        for sp, rx in SPORT_WORDS.items():
            m = re.search(rf"\b(?:{rx})", t or "", re.I)
            if m:
                hits.append((m.start(), sp))
        if hits:
            return min(hits)[1]
    return None


def gender_of(t):
    t = t or ""
    if re.search(r"\b(?:women(?:’s|'s)?|woman|girls?(?:’|')?|female|she|her)\b", t, re.I):
        if not re.search(r"\b(?:men(?:’s|'s)|boys?(?:’|')?|male|he|his)\b", t, re.I):
            return "f"
    if re.search(r"\b(?:men(?:’s|'s)|boys?(?:’|')?|male|he|his)\b", t, re.I):
        return "m"
    return None


class Bank:
    def __init__(self):
        self.persons = {r: {} for r in ROLES}       # kind -> name -> {"sport":..., "gender":...}
        self.hi = {}                                 # display name -> Hindi spelling (official text or verified bank)
        self.themes = set()
        self.ministries = dict(MINISTRIES)
        for sp, people in SPORTS_PEOPLE.items():
            for en, hi, g in people:
                self.add_person(en, "sport", hi, sp, g)
        for field, people in PEOPLE_BY_FIELD.items():
            for en, hi in people.items():
                self.add_person(en, field, hi)

    @staticmethod
    def role_of(name):
        if re.match(r"^(?:Lt\.? Gen|Lieutenant General|Gen\.?|General|Air (?:Chief )?Marshal|Air Vice Marshal|"
                    r"(?:Vice |Rear )?Admiral|Maj(?:or)? Gen)\b", name):
            return "mil"
        if re.match(r"^(?:Justice|Chief Justice)\b", name):
            return "judge"
        return None

    def add_person(self, name, role="gen", hi=None, sport=None, gender=None):
        raw = strip_honorific(name)
        disp = display_person(raw)
        if not is_person(raw) or len(disp) > 40 or disp in HISTORIC_PERSONS or role not in self.persons:
            return
        role = self.role_of(raw) or role
        if any(disp in self.persons[r] for r in self.persons if r != role):
            return     # first (curated / verified) kind wins: Magnus Carlsen stays a chess player
        info = self.persons[role].setdefault(disp, {})
        if sport and not info.get("sport"):
            info["sport"] = sport
        if gender and not info.get("gender"):
            info["gender"] = gender
        if hi and re.search(r"[ऀ-ॿ]", hi) and not re.search(r"[A-Za-z]", hi):
            self.hi.setdefault(disp, display_hi(hi))

    def learn_ca(self, path):
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception:
            return
        for m in data.get("months", []):
            for it in m.get("items", []):
                q = it.get("q") or {}
                en, hi = q.get("en") or {}, q.get("hi") or {}
                stem, opts, opts_hi = en.get("q", ""), en.get("o") or [], hi.get("o") or []
                if len(opts_hi) != len(opts):
                    opts_hi = [None] * len(opts)
                cat = it.get("cat")
                fact = it.get("fact_en", "")
                role = {"sports": "sport", "books": "lit", "summits": "intl"}.get(cat, "gen")
                if cat == "appointments":
                    role = post_field(stem)
                elif cat == "awards":
                    role = award_field(stem, fact)
                if it.get("auto") and it.get("ans_type") == "person":
                    self.add_person(it.get("ans", ""), it.get("ans_role") or "gen", it.get("ans_hi"), it.get("sport"),
                                    it.get("gender"))
                    continue
                if re.match(r"^(Who|Whom)\b", stem) or cat == "appointments":
                    sp = sport_of(stem + " " + it.get("fact_en", "")) if role == "sport" else None
                    for o, oh in zip(opts, opts_hi):
                        self.add_person(o, role, oh, sp)
                if re.search(r"\btheme\b", stem, re.I):
                    for o in opts:
                        if 8 <= len(o) <= 90:
                            self.themes.add(o.strip())

    def learn_pyq(self, path):
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception:
            return
        for paper in data:
            for q in paper.get("questions", []):
                if q.get("s") != "g":
                    continue
                en, hi = q.get("en") or {}, q.get("hi") or {}
                stem, topic = en.get("q", ""), q.get("topic", "")
                if not (re.match(r"^(Who|Whom)\b", stem) and topic.startswith(("Current", "Sports", "Static GK: books"))):
                    continue
                role = "sport" if topic == "Sports" else (
                    "lit" if re.search(r"\b(book|author|written)\b", stem, re.I) else
                    post_field(stem) if re.search(r"\b(appointed|chairman|chief|governor|secretary)\b", stem, re.I) else
                    award_field(stem) if re.search(r"\b(award|prize|conferred|honoured)\b", stem, re.I) else "gen")
                opts, opts_hi = en.get("o") or [], hi.get("o") or []
                if len(opts_hi) != len(opts):
                    opts_hi = [None] * len(opts)
                sp = sport_of(stem) if role == "sport" else None
                for o, oh in zip(opts, opts_hi):
                    self.add_person(o, role, oh, sp)

    def learn_news(self, items):
        for it in items:
            if it.get("ministry") and it.get("ministry_hi") and it["ministry"].startswith("Ministry of"):
                self.ministries.setdefault(it["ministry"], clean(it["ministry_hi"]))


def display_hi(h):
    h = re.sub(r"^(?:श्री|श्रीमती|सुश्री|डॉ\.?|डॉक्टर|प्रो\.?|न्यायमूर्ति|जस्टिस|लेफ्टिनेंट जनरल|ले\. जनरल|जनरल|एयर चीफ मार्शल|"
               r"एयर मार्शल|एडमिरल|वाइस एडमिरल)\s+", "", (h or "").strip())
    return h.strip(" ,.।")


INTL_ORG = re.compile(r"\b(UN|United Nations|World|International|Global|IMF|WHO|UNESCO|ILO|FAO|WTO|ASEAN|BRICS|SCO|G20|"
                      r"FIFA|IOC|ICC|FIDE|IAEA|Commonwealth|ECOWAS|African Union|European|NATO|Interpol)\b")


# ------------------------------------------------------------------------------------------------
# Wrong-option pickers: same type, plausible, distinct, never present in the source text.
# ------------------------------------------------------------------------------------------------
def pick(pool, answer, seed, text, n=3, avoid=(), prefer=None):
    """prefer: a set of pool members to use first (e.g. names whose Hindi spelling is known)."""
    pool = sorted({p for p in pool if p})
    tiers = [sorted(p for p in pool if p in prefer), pool] if prefer is not None else [pool]
    low_text = norm(text or "")
    for tier in tiers:
        r = rng(seed)
        out, bad = [], {norm(answer)} | {norm(a) for a in avoid}
        tries = 0
        while len(out) < n and tries < 500 and tier:
            tries += 1
            c = tier[r(len(tier))]
            k = norm(c)
            if k in bad or not k or (" " + k + " ") in (" " + low_text + " "):
                continue
            if any(k in norm(o) or norm(o) in k for o in out) or k in norm(answer) or norm(answer) in k:
                continue
            last = norm(answer).split()[-1:] or [""]
            if len(last[0]) > 3 and k.split()[-1:] == last and " " in k:
                continue  # same surname: could be a spelling variant of the answer
            if k.replace(" ", "") == norm(answer).replace(" ", ""):
                continue
            out.append(c)
            bad.add(k)
        if len(out) == n:
            return out
    return None


def person_distractors(bank, answer, role, seed, text, sport=None, gender=None, need_hi=False):
    """Three people of the same kind (same sport and gender for sports), Hindi-known ones first when needed.
    None when the bank has too few people of that kind: then no question is made (a fact card is shown)."""
    tiers = []
    if role == "sport":
        allsp = bank.persons["sport"]
        same = {n for n, i in allsp.items() if sport and i.get("sport") == sport}
        if gender:
            tiers.append({n for n in same if allsp[n].get("gender") == gender})
        if not gender or not sport:
            tiers.append(same)
    else:
        kinds = FALLBACK.get(role, (role,))
        for k in range(1, len(kinds) + 1):
            tiers.append(set().union(*[set(bank.persons.get(x, {})) for x in kinds[:k]]))
    for pool in tiers:
        pool = {p for p in pool if p not in HISTORIC_PERSONS}
        if len(pool) < 3:
            continue
        d = pick(pool, answer, seed, text, prefer=set(bank.hi) if need_hi else None)
        if d:
            return d
    return None


def geo_distractors(kind, answer, seed, text):
    pool = {"state": list(STATES), "ut": list(UTS), "country": [c for c in COUNTRIES if c != "India"],
            "icity": list(INDIAN_CITIES), "fcity": list(FOREIGN_CITIES)}.get(kind)
    return pick(pool, answer, seed, text) if pool else None


def geo_hi(name):
    g = GEO.get(name.lower())
    return g[2] if g else None


def number_distractors(value, seed, kind="int"):
    r = rng(seed)
    if kind == "int":
        v = int(value)
        cands = [x for x in (v - 3, v - 2, v - 1, v + 1, v + 2, v + 3, v + 4) if x > 0 and x != v]
    else:
        places = len(value.split(".")[1]) if "." in value else 0
        v = float(value)
        step = 0.25 if places == 2 and round(v * 4) == v * 4 else (0.1 if places >= 1 else 1)
        mult = [-3, -2, -1, 1, 2, 3, 4] if step != 0.1 else [-6, -4, -2, 2, 3, 5, 7]
        cands = [f"{v + m * step:.{max(places, 1) if step != 1 else 0}f}" for m in mult if v + m * step > 0]
    out = []
    while len(out) < 3 and cands:
        out.append(cands.pop(r(len(cands))))
    return out if len(out) == 3 else None


def amount_distractors(raw, seed):
    """'84,084' -> three amounts with the same look (same digits after rounding, same Indian commas)."""
    v = float(raw.replace(",", ""))
    if "." in raw:
        dec = len(raw.split(".")[1])
        fmt = lambda x: f"{x:,.{dec}f}" if x < 1000 else indian_num(int(x)) + f"{x - int(x):.{dec}f}"[1:]
    else:
        fmt = lambda x: indian_num(x)
    iv = int(v)
    zeros = len(str(iv)) - len(str(iv).rstrip("0")) if iv else 0
    r = rng(seed)
    mults = [0.62, 0.71, 0.78, 0.86, 1.17, 1.24, 1.33, 1.46]
    out = []
    while len(out) < 3 and mults:
        k = mults.pop(r(len(mults)))
        x = v * k
        if "." not in raw:
            q = 10 ** zeros
            x = int(round(x / q) * q)
            if zeros == 0 and x % 10 == 0:
                x += 3 + r(5)          # an exact answer like 84,084 gets exact-looking wrong options
        else:
            x = round(x, len(raw.split(".")[1]))
        s = fmt(x)
        if s != raw and s not in out and x > 0:
            out.append(s)
    return out if len(out) == 3 else None


# ------------------------------------------------------------------------------------------------
# Sentences of an item and small text guards
# ------------------------------------------------------------------------------------------------
# Sentences that recall older events ("Earlier this year, X was appointed ...") are never used for questions.
RETRO = re.compile(r"\b(?:then (?:[A-Z][a-z]+ )?(?:Prime Minister|President|Chief|Minister|Governor)|[Ee]arlier this (?:year|month)|[Ll]ast (?:year|month)|[Pp]reviously|[Ii]n the past|had (?:been|won|received|served)|"
                   r"[Ii]n (?:the )?(?:19|20)\d\d,|[Ss]ince (?:19|20)\d\d|[Ww]as earlier)\b")


def sents(it, body=4):
    """Title first, then the lead sentences, then a few body sentences: one fact per sentence."""
    if "_sents" not in it:
        title = clean(it.get("title_en", ""))
        lead = split_sents(it.get("lead_en", ""))
        rest = split_sents(it.get("body_en", ""))
        y0 = int(it.get("date", "2000")[:4])
        m0 = int(it.get("date", "2000-01")[5:7]) - 1
        mon = "|".join(MONTHS_EN) + "|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"

        def other_month(x):
            """A sentence dated in another month ('held in New Delhi on January 27') is about older news."""
            for mm in re.finditer(rf"\b(?:on|in|from|during|since)\s+(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?({mon})\.?(?:\s+\d{{1,2}}(?:st|nd|rd|th)?)?(?:,?\s+(20\d\d))?\b", x):
                k = next(i for i, n in enumerate(MONTHS_EN) if n.lower().startswith(mm.group(1).lower()[:3]))
                yr = int(mm.group(2)) if mm.group(2) else y0
                if (yr - y0) * 12 + (k - m0) < -1:
                    return True
            return False
        keep = lambda x: not RETRO.search(x) and not other_month(x) and \
            not any(int(y) < y0 for y in re.findall(rf"\b[Ii]n (?:early |late |mid-)?(?:(?:{mon})\.?\s+)?((?:19|20)\d\d)\b", x))
        lead, rest = [x for x in lead if keep(x)], [x for x in rest if keep(x)]
        it["_sents"] = ([title] if title else []) + lead + rest
        it["_nlead"] = 1 + len(lead)
    return it["_sents"][:it["_nlead"] + body]


def whole(it, n=4):
    return " ".join(sents(it, n))


def hindi_text(it):
    return " ".join(clean(it.get(k, "")) for k in ("title_hi", "lead_hi", "body_hi"))


def fact_for(it, sent, *keys):
    """The explanation line: the matched sentence, or the first lead sentence that holds the key words."""
    title = clean(it.get("title_en", ""))
    if sent and sent != title and len(sent) > 50:
        return first_sentence(sent, 320)
    for s in sents(it, 3)[1:]:
        if all(k and k.lower() in s.lower() for k in keys):
            return first_sentence(s, 320)
    return it.get("fact_en") or title


def quoted(s, start):
    """Text inside the quote that opens at or after s[start]; handles ’ used as an apostrophe."""
    m = re.compile(r"[\"“‘']").search(s, start)
    if not m or m.start() - start > 3:
        return None
    o = m.group(0)
    close = {"“": "”", "‘": "’", '"': '"', "'": "'"}[o]
    i = m.end()
    while True:
        j = s.find(close, i)
        if j < 0:
            if o == "“":
                j = s.find('"', i)
            if j < 0:
                return None
        if close in "’'" and j + 1 < len(s) and s[j + 1].isalpha():
            i = j + 1
            continue
        if re.match(r"\s*-?\s*(?:based|led|backed|enabled|powered|driven|linked|style)\b", s[j + 1:j + 12]):
            return None     # "the 'White Rabbit Technology'-based network": the quote is only part of the name
        return s[m.end():j].strip()


def no_list_around(sent, a, b):
    """True when the name at sent[a:b] is not one of several names ('X and Y won', 'X, Y and Z')."""
    before, after = sent[max(0, a - 6):a], sent[b:b + 6]
    return not re.search(r"(?:\band|,|&)\s*$", before) and not re.match(r"^\s*(?:and\b|&|,\s*[A-Z])", after)


FUTURE = re.compile(r"\b(?:to launch|will launch|to be launched|set to launch|to unveil|will unveil|to inaugurate|will inaugurate|"
                    r"to be inaugurated|tomorrow|next week|next month|proposed|plans to|planning to|likely to|to host|will host|"
                    r"to be held|will be held|to begin|will begin|to commence|will commence|to visit|will visit|curtain raiser)\b", re.I)


def is_future(it):
    return bool(FUTURE.search(clean(it.get("title_en", ""))))


def is_past_story(it):
    """A release that recalls an older event (anniversary, 'last year', earlier year) is not today's news."""
    t = clean(it.get("title_en", ""))
    return bool(re.search(r"\b(?:anniversary|years? of|decade of|recalls?|remembers?|tribute)\b", t, re.I))


# ------------------------------------------------------------------------------------------------
# Rules. Each takes an item and returns question specs:
#   {rule, shape, type, key, stem_en, stem_hi, ans_en, ans_hi?, opts_en (3 wrong), opts_hi?, fact}
# Person answers return person={role, sport, gender, text}; build_q picks their wrong options (with Hindi).
# ------------------------------------------------------------------------------------------------
RULES = []


def rule(fn):
    RULES.append(fn)
    return fn


EX_STOP = (r"(?:Begins|Commences|Concludes|Starts|Kicks|Gets|Culminates|Underway|Held|Opens|Ends|Off|At|In|To|With|"
           r"Between|From|On|Of|And|The|Edition|Arrives|Departs|Closing|Opening|Ceremony|Phase)")


@rule
def r_exercise_partner(it, bank):
    """'India-Thailand Joint Military Exercise MAITREE', 'exercise X between the Indian Navy and the Royal Malaysian Navy'."""
    name_rx = rf"(?!{EX_STOP}\b)[A-Z][A-Za-z]+(?:[- ](?!{EX_STOP}\b)(?:[A-Z][A-Za-z0-9]*|[IVX]+|20\d\d|\d{{1,2}})){{0,3}}"
    for s in sents(it, 3):
        if not re.search(r"\b[Ee]xercise\b", s) or re.search(r"\b(?:multilateral|multinational|multi-nation|Table ?Top|tabletop|"
                                                             r"in exercise of|trilateral|exercise of (?:its|their|the) )\b", s, re.I):
            continue
        name = None
        mp = re.search(r"\b[Ee]xercise\s*\((?P<n>[A-Z][A-Za-z]{2,}(?:[- ](?:[A-Z0-9][A-Za-z0-9]*|[IVX]+)){0,2})\)", s)
        if mp:
            name = mp.group("n")
        for m in ([] if name else re.finditer(r"\b[Ee]xercise\b", s)):
            q = quoted(s, m.end() + 1) if s[m.end():m.end() + 3].strip(" ,-") == "" or s[m.end():m.end() + 2] in (" ‘", " '", " “", ' "', ", ") else None
            if q is None:
                q2 = re.search(r"[‘'“\"]([^’'”\"]{3,40})[’'”\"]\s*$", s[max(0, m.start() - 60):m.start()])
                q = q2.group(1) if q2 and re.search(r"(?:[Jj]oint|[Bb]ilateral|[Mm]ilitary|[Nn]aval|[Mm]aritime|[Aa]ir)\s*$", s[max(0, m.start() - 25):m.start()]) is None else q
            if q and 3 <= len(q) <= 40 and re.match(r"^[A-Z]", q):
                name = q
                break
            mm = re.match(rf",?\s*[-–]?\s*({name_rx})", s[m.end():])
            if mm and len(mm.group(1)) >= 3:
                name = mm.group(1)
                break
            mb = re.search(rf"({name_rx})[,\s]+(?:the\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)\s+edition\s+of\s+(?:the\s+)?)?(?:India\s*[-–]\s*[A-Z]\w*\s+)?(?:[Jj]oint|[Bb]ilateral)\s+(?:\w+\s+){{0,2}}$", s[:m.start()])
            if mb:
                name = mb.group(1)
                break
        if not name:
            continue
        name = re.sub(r"\s*\((?:20\d\d)\)$", "", name).strip(" -,")
        if name.split()[0] in ("The", "India", "Indian", "Joint", "Military", "Naval", "Air", "Army", "Exercise", "Bilateral") or canon_place(name)[0]:
            continue
        if re.search(r"\bIndia", name) or foreign_countries(name):
            continue
        seg = None
        for pat in (r"\bIndia\s*[-–]\s*([A-Z][A-Za-z ]{2,30}?)\s+(?:[Jj]oint|[Bb]ilateral|[Cc]ombined|[Mm]ilitary|[Nn]aval|[Mm]aritime|[Aa]ir|[Ee]xercise|[Aa]nnual)",
                    r"\b([A-Z][A-Za-z ]{2,30}?)\s*[-–]\s*India\s+(?:[Jj]oint|[Bb]ilateral|[Cc]ombined|[Mm]ilitary|[Nn]aval|[Mm]aritime|[Aa]ir|[Ee]xercise|[Aa]nnual)",
                    r"\bbetween\s+(?:the\s+)?(?:India|Indian [A-Z][\w ]{2,25}?)(?:\s+\([A-Z]+\))?\s+and\s+(?:the\s+)?(.{3,50}?)(?:[,.(]|\s+(?:at|in|from|on|to|will|is|was|began|commenced|concluded)\b|$)",
                    r"\b(?:Indian (?:Army|Navy|Air Force|Coast Guard)|IAF|IN)(?:\s+\([A-Z]+\))?\s+and\s+(?:the\s+)?(.{3,45}?)\s+(?:will\s+|have\s+|are\s+)?(?:conduct|participate|hold|took part|take part|begin|began|commence)",
                    r"\bwith\s+(?:the\s+)?(.{3,40}?)\s+(?:at|in|off|from)\b"):
            m = re.search(pat, s)
            if m:
                seg = m.group(1)
                break
        if not seg:
            continue
        cs = foreign_countries(seg)
        others = [x for x in foreign_countries(s) if x not in cs]
        if len(cs) != 1 or (others and not re.search(r"\bIndia\s*[-–]\s*", s)):
            continue
        country = cs[0]
        d = pick([x for x in EXERCISE_PARTNERS if x != country], country, it["sid"] + "ex", whole(it, 3))
        if not d or not COUNTRIES.get(country):
            return []
        ed = re.search(r"(\d{1,2})\s?(?:st|nd|rd|th)\s+edition", whole(it, 3))
        mo_en, mo_hi = month_en(it["date"]), month_hi(it["date"])
        ed_en = f", whose {ordinal(ed.group(1))} edition was held in {mo_en}," if ed else f", held in {mo_en},"
        ed_hi = f"जिसका {ed.group(1)}वाँ संस्करण {mo_hi} में आयोजित हुआ" if ed else f"जो {mo_hi} में आयोजित हुआ"
        key = re.sub(r"[- ]?(?:20\d\d|[IVX]+|\d+)$", "", name).strip()
        return [dict(rule="exercise_partner", shape="exercise", type="country", key=key, fact=fact_for(it, s, name.split()[0]),
                     stem_en=f"Exercise '{name}'{ed_en} is a joint exercise between India and which country?",
                     stem_hi=f"अभ्यास '{name}', {ed_hi}, भारत और किस देश के बीच संयुक्त अभ्यास है?",
                     ans_en=country, ans_hi=COUNTRIES[country], opts_en=d, opts_hi=[COUNTRIES[x] for x in d])]
    return []


POST_WORDS = (r"(?:Commander-in-Chief|Secretary[- ]General|Chief Secretary|Chief|Chairman|Chairperson|Chair|Director|Governor|Secretary|Judge|Justice|Commissioner|President|"
              r"Vice[- ]President|Ambassador|High Commissioner|Head|CEO|Managing Director|Member|Controller|Auditor|"
              r"Advis[eo]r|Deputy|Comptroller|Solicitor|Attorney|Registrar|Ombudsman|Lokpal|Executive Director|"
              r"Vice[- ]Chancellor|Prime Minister|Speaker|Chancellor|Surveyor|Commandant|Director General|DG|DGP|"
              r"Chief Minister|Lt\.? Governor|Lieutenant Governor|Secretary[- ]General|Envoy|Consul General|Editor|"
              r"Leader of (?:the )?Opposition|Inspector General|Vice Chief|Chief of (?:the )?[A-Z][a-z]+ Staff|Principal Scientific Adviser|"
              r"Chief Economic Adviser|Chief Election Commissioner|Election Commissioner|Chief Justice|Chief Economist|Minister)\b")
GENERIC_POST = set("""new next first interim acting additional deputy vice general principal special senior executive the of
for and in to at a an chief chairman chairperson chair director governor secretary judge justice commissioner president
ambassador high head ceo managing member controller auditor adviser advisor comptroller solicitor attorney registrar
ombudsman vice chancellor prime minister speaker surveyor commandant dg dgp lt lieutenant envoy consul editor
officer full time part whole time independent governing body members council""".split())
PLURAL_POSTS = re.compile(r"\b(?:Governors|Judges|Chief Justices|Ambassadors|Secretaries|Members|Directors|Commissioners|"
                          r"appoints (?:\w+ ){0,2}(?:new|several|three|four|five|six|seven|eight|nine|ten|\d+))\b")


@rule
def r_appointment(it, bank):
    verbs = (r"(?:has\s+been\s+|was\s+|is\s+|have\s+been\s+|were\s+|been\s+)(?P<v>appointed|named|designated|sworn in|elected|"
             r"re-?appointed|re-?elected|nominated|selected)(?:\s+unopposed)?(?:\s+(?:on\s+\w+day|today|yesterday))?(?:\s+as|\s+to the post of|\s+to)?")
    title_verbs = r"(?P<v>[Aa]ppointed|[Nn]amed|[Ss]worn [Ii]n|[Ee]lected|[Rr]e-?appointed|[Rr]e-?elected)(?:\s+[Aa]s|\s+[Tt]o)?"
    charge = (r"(?P<v>takes|took|assumes|assumed|has assumed|has taken|took over|takes over|assumes office|assumed office|"
              r"takes oath|took oath|has taken oath)(?: over)?(?: the)?(?: charge| office| appointment)? (?:as|of)")
    post = (r"(?P<post>(?:the\s+)?(?:new\s+|next\s+|first\s+|\d{1,3}(?:st|nd|rd|th)\s+)?(?:[A-Z][\w&’'()-]*\s+|of\s+|for\s+|the\s+|and\s+|in\s+){0,7}?"
            + POST_WORDS + r"(?:\s+(?:of|for|to|in|on|and|the|&)?\s*(?:the\s+)?[A-Z][\w&’'()-]*){0,8}"
            r"(?:,\s+(?:the\s+)?[A-Z][\w&’'()-]*(?:\s+(?:of|for|and|&|the)?\s*[A-Z(][\w&’'()-]*){0,7})?)")
    if PLURAL_POSTS.search(clean(it.get("title_en", ""))) or is_future(it):
        return []
    for idx, s in enumerate(sents(it, 3)):
        is_title = idx == 0
        medals = r"(?:,?\s+(?:[A-Z]{2,5}(?:\*{1,2})?(?:\s*&\s*Bar)?,?\s*){1,6})?"
        pats = [rf"(?P<p>{NAME}){medals},?\s+(?:\([^)]*\),?\s+)?{verbs}\s+{post}", rf"(?P<p>{NAME}){medals},?\s+{charge}\s+{post}",
                rf"\b(?:has|have|had)\s+(?:today\s+)?(?P<v>appointed|named|elected)\s+(?:(?:senior\s+|retired\s+)?(?:{DESC}|IAS|IPS|IFS|\d{{4}}-[Bb]atch)\s+)*(?:officer\s+)?(?P<p>{NAME}){medals}(?:,[^,;]{{3,90}}?)?,?\s+as\s+{post}",
                rf"\b(?P<v>[Aa]ppoints|[Nn]ames|[Ee]lects)\s+(?:(?:[Ss]enior\s+|[Rr]etired\s+)?(?:{DESC}|IAS|IPS|IFS|\d{{4}}-[Bb]atch|[Ee]conomist)\s+)*(?:[Oo]fficer\s+)?(?P<p>{NAME}){medals},?\s+as\s+{post}"]
        if is_title:
            pats.append(rf"^(?:(?:[A-Z]{{2,6}}|Deputy|Senior|Veteran|Former|{DESC})\s+)*(?P<p>{NAME})\s+{title_verbs}\s+{post}")
        for p in pats:
            for m in re.finditer(p, s):
                person = best_person(m.group("p")) or ""
                if re.search(r"(?:[A-Z]|\b[A-Z]\.?\s)$", s[:m.start("p")]) or (person and not s[m.start("p"):].startswith(person) and
                                                                         re.match(r"[A-Z]{1,2}\.?\s", m.group("p"))):
                    continue
                pst = m.group("post").strip(" ,.;")
                pst = re.sub(r"^(?:the\s+)?(?:new\s+|next\s+)?", "", pst, flags=re.I)
                pst = re.sub(r"\s+(?:of|for|in|at|and|the|&)$", "", pst)
                pst = re.sub(r"\s+\([A-Z]{2,}\)$", "", pst)
                pst = re.split(r"\s+(?:amid|after|following|ahead|despite|replacing|succeeding|with|from|for a|for (?:the )?(?:second|third|fourth|another|\w+ consecutive|\w+-year)|till|until|in place of|at|w\.e\.f)\b", pst, flags=re.I)[0]
                if not is_person(person) or len(pst) < 5 or len(pst) > 110:
                    continue
                if re.search(r"\b(?:Department|Ministry|Division|Wing|Cell)$", pst) or \
                        re.search(r"\b(as|by|on|with|today|yesterday|from|who|which|after|said)\b", pst):
                    continue
                left = [w for w in re.findall(r"[A-Za-z’'&]+", pst) if w.lower() not in GENERIC_POST]
                if not left or (len(left) == 1 and left[0].lower() in {"commission", "board", "committee", "council", "authority",
                                                                       "company", "bank", "corporation", "body", "panel", "organisation"}):
                    continue  # a post without its organisation ("Chairman", "Vice Captain") is too vague
                if not no_list_around(s, m.start("p"), m.end("p")):
                    continue
                v = m.group("v").lower().replace("appoints", "appointed").replace("names", "named").replace("elects", "elected")
                role = bank.role_of(person) or post_field(pst)
                if role in ("admin", "pol", "corp") and foreign_countries(s) and not re.search(r"\bIndia", pst):
                    role = "intl"       # a post abroad: wrong options must be foreign people too
                the = "" if re.search(r"’s|'s", pst.split()[0]) or re.match(r"\d", pst) else "the "
                mo, mh = month_en(it["date"]), month_hi(it["date"])
                if "oath" in v:
                    st_en, st_hi = f"Who took oath as {the}{pst} in {mo}?", f"{mh} में {pst} के रूप में किसने शपथ ली?"
                elif re.match(r"take|took|assume|has (?:assumed|taken)", v):
                    st_en, st_hi = f"Who took charge as {the}{pst} in {mo}?", f"{mh} में किसने {pst} का पदभार ग्रहण किया?"
                elif "sworn" in v:
                    st_en, st_hi = f"Who was sworn in as {the}{pst} in {mo}?", f"{mh} में {pst} के रूप में किसने शपथ ली?"
                elif re.match(r"re-?elect", v):
                    st_en, st_hi = f"Who was re-elected as {the}{pst} in {mo}?", f"{mh} में किसे पुनः {pst} चुना गया?"
                elif re.match(r"re-?appoint", v):
                    st_en, st_hi = f"Who was re-appointed as {the}{pst} in {mo}?", f"{mh} में किसे पुनः {pst} नियुक्त किया गया?"
                elif "elect" in v:
                    st_en, st_hi = f"Who was elected as {the}{pst} in {mo}?", f"{mh} में किसे {pst} चुना गया?"
                else:
                    st_en, st_hi = f"Who was appointed as {the}{pst} in {mo}?", f"{mh} में किसे {pst} नियुक्त किया गया?"
                return [dict(rule="appointment", shape="appointment", type="person", key=pst, fact=fact_for(it, s, person.split()[-1]),
                             stem_en=st_en, stem_hi=st_hi, ans_en=person,
                             person=dict(role=role, text=whole(it, 6)))]
    return []


AWARD = (r"(?P<aw>(?:the\s+)?(?:\d{1,3}(?:st|nd|rd|th)\s+)?(?:\d{4}\s+)?[A-Z][\w’'.&-]*(?:\s+(?:[A-Z][\w’'.&-]*|of|for|in|and|\d{4}(?:-\d{2,4})?)){0,8}?"
         r"\s+(?:Award|Prize|Puraskar|Purashkar|Samman|Ratna|Vibhushan|Bhushan|Fellowship|Order of [A-Z][\w ]+)"
         r"(?:\s+in\s+(?:[Pp]hysics|[Cc]hemistry|[Ll]iterature|[Pp]hysiology or [Mm]edicine|[Mm]edicine|[Ee]conomic [Ss]ciences|[Ee]conomics|[Pp]eace))?"
         r"(?:\s+(?:for|of)\s+(?:the\s+)?(?:year\s+)?\d{4}(?:-\d{2,4})?|\s+\d{4}(?:-\d{2,4})?)?)")
GENERIC_AWARD = set("the national state award awards prize gold silver bronze first second third best special excellence for of in and year "
                    "lifetime achievement".split())
AMBIGUOUS_AWARD = re.compile(r"^(?:\d{4}\s+)?(?:Nobel Prize|Nobel Prizes?|Padma Awards?|National Awards?|Sahitya Akademi Award|"
                             r"Arjuna Awards?|Gallantry Awards?|Film Awards?|Lifetime Achievement Award)(?:\s+\d{4})?$", re.I)
# Given to many people at once: "who received the Padma Shri" has many right answers.
MULTI_AWARD = re.compile(r"Padma|Arjuna|Dronacharya|Dhyan Chand|Kirti Chakra|Shaurya Chakra|Vir Chakra|Sena Medal|Vayu Sena|Nao Sena|"
                         r"Police Medal|Jeevan Raksha|Sangeet Natak Akademi Award|Sahitya Akademi|Yuva Puraskar|Bal Puraskar|"
                         r"National Film Award|National Award|Teachers?(?:’|')? Award|Nari Shakti|Best |Fellowship|Excellence Award|"
                         r"Lalit Kala|Tenzing Norgay|National Sports Award|Gallantry|Vishisht Seva|Shramev|Vigyan Yuva", re.I)


@rule
def r_award_winner(it, bank):
    pats = [rf"(?P<p>{NAME}),?\s+(?:\([^)]*\),?\s+)?(?:has\s+been\s+|have\s+been\s+|was\s+|were\s+|is\s+|gets\s+|got\s+|been\s+)(?:conferred|honoured|honored|awarded|presented|bestowed|selected for|chosen for|named for)\s+(?:with\s+)?(?:the\s+)?{AWARD}",
            rf"(?P<p>{NAME}),?\s+(?:\([^)]*\),?\s+)?(?:wins|won|has won|receives|received|bags|bagged|clinches|clinched)\s+(?:the\s+)?{AWARD}",
            rf"{AWARD}\s+(?:\w+\s+){{0,2}}(?:was\s+|has\s+been\s+|is\s+)?(?:conferred|bestowed|presented|given|awarded)\s+(?:on|upon|to)\s+(?P<p>{NAME})"]
    if is_future(it):
        return []
    for s in sents(it, 3):
        if re.search(r"\b(nominations?|invit\w+|applications?|apply|last date|shortlist\w*|nominee)\b", s, re.I):
            return []
        for p in pats:
            for m in re.finditer(p, s):
                person = best_person(m.group("p")) or ""
                aw = re.sub(r"^the\s+", "", m.group("aw").strip(" ,."), flags=re.I).strip()
                aw = re.sub(r"\bNoble (Prize|Peace)", r"Nobel \1", aw)
                aw = re.sub(r"\bin ([a-z])", lambda x: "in " + x.group(1).upper(), aw)
                if not is_person(person) or AMBIGUOUS_AWARD.match(aw) or MULTI_AWARD.search(aw):
                    continue
                if not [w for w in re.findall(r"[A-Za-z]+", aw) if w.lower() not in GENERIC_AWARD]:
                    continue
                if not no_list_around(s, m.start("p"), m.end("p")):
                    continue
                if re.search(r"\b(?:directed|produced|written|authored|made)\s+by\b[^.]{0,40}$", s[:m.start("p")]) or \
                        re.match(r"\s*\([A-Z]", s[m.end("p"):]) or \
                        re.search(r"\b(?:film|movie|documentary|book|novel|album|series|play)\s*[‘'\"“]?$", s[:m.start("p")], re.I):
                    continue    # the prize went to a film or book ('Angh, directed by Theja Rio, has won'): its maker is not the winner
                role = award_field(aw, whole(it, 2))
                return [dict(rule="award_winner", shape="award", type="person", key=aw, fact=fact_for(it, s, person.split()[-1]),
                             stem_en=f"Who among the following received the {aw} in {month_en(it['date'])}?",
                             stem_hi=f"{month_hi(it['date'])} में निम्नलिखित में से किसे {aw} प्रदान किया गया?",
                             ans_en=person, person=dict(role=role, text=whole(it, 8)))]
    return []


DAY = (r"(?P<day>(?:(?:World|International|National|Global|UN)\s+(?:[A-Z][\w’'-]*\s+|of\s+|for\s+|the\s+|and\s+|on\s+|&\s+){0,6}?|"
       r"(?:\d{1,3}(?:st|nd|rd|th)\s+)?(?!(?:The|This|That|On|Every|Each|Last|Next|One|Day)\b)[A-Z][\w’'-]+\s+(?:[A-Z][\w’'-]*\s+){0,3}?)"
       r"(?:Day|Diwas|Divas)(?:\s+(?:of|for|against)\s+(?:the\s+)?[A-Z][\w’'-]*(?:\s+(?:[A-Z][\w’'-]*|and|of|the|for)){0,5})?)")
FIXED_DAY_RX = []
for _en, _al, _hi, _d, _m in FIXED_DAYS:
    for _nm in [_en] + _al:
        FIXED_DAY_RX.append((re.compile(r"(?<![\w’'-])(?P<pre>(?:[A-Z][\w’'.-]*\s+)?)" + re.escape(_nm).replace(r"\'", "['’]?").replace("'", "['’]?")
                                        + r"(?![\w-])", re.I), _en, _hi, _d, _m))
FIXED_DAY_RX.sort(key=lambda x: -len(x[0].pattern))
OK_BEFORE_DAY = re.compile(r"^(?:Indian|National|The|the|\d{1,3}(?:st|nd|rd|th)|20\d\d|On|on|Observing|Marking|Celebrating|Ahead|of|on)$")


def fixed_day_in(t):
    """The fixed-date day this text is about: (English, Hindi, day, month) or None."""
    for rx, en, hi, d, m in FIXED_DAY_RX:
        mm = rx.search(t or "")
        if not mm:
            continue
        pre = mm.group("pre").strip()
        if pre and not OK_BEFORE_DAY.match(pre) and (pre[0].isupper() and pre.lower() not in ("world", "international", "national")):
            if canon_place(pre.rstrip("’'s"))[0] or pre not in ("World", "International", "National", "Global"):
                continue      # 'Territorial Army Day', 'Bangladesh Navy Day' are other days
        return en, hi, d, m
    return None


def day_key(day):
    d = re.sub(r"^(?:the\s+)?(?:\d{1,3}(?:st|nd|rd|th)\s+)?", "", day.strip(), flags=re.I)
    d = re.sub(r"\s+20\d\d$", "", d)
    fd = fixed_day_in(d)
    return norm(fd[0] if fd else d)


@rule
def r_day_theme(it, bank):
    for s in sents(it, 6):
        m = re.search(DAY + r"(?:\s*\((?:IDY|[A-Z]{2,6})\))?(?:\s+20\d\d)?(?:[^.]|\.\d){0,160}?\btheme\b", s)
        if not m or re.search(r"\b(?:last year|previous|20(?:1\d|2[0-5]))\b", s):
            continue
        gap = s[m.end("day"):m.end()]
        if re.search(r"\b(?:programme|program|festival|samvad|campaign|conference|series|activities|pakhwada|yatra|mela|"
                     r"exhibition|event|competition|quiz|marathon|run|walk|seminar|workshop|organi[sz]e|pavilion|tableau)\w*", gap, re.I) or \
                re.search(r"\b(?:Festival|Samvad|Pakhwada|Yatra|Mela|Conclave|Summit|Programme|Campaign|Exhibition)\b", it.get("title_en", "")):
            continue
        tm = re.search(r"\btheme\b[^\"“‘']{0,50}", s[m.start():])
        th = quoted(s, tm.end() + m.start()) if tm else None
        if not th:
            continue
        th = re.sub(r"\s*\([^)]*[ऀ-ॿ][^)]*\)", "", th).strip(" .,")
        day = re.sub(r"\s+(?:20\d\d)$", "", m.group("day").strip())
        if re.fullmatch(r"(?:the\s+)?(?:\d+\w*\s+)?(?:Foundation|Raising|Formation|Establishment|Statehood|Annual|Sports|Founders?(?:’|')?s?|Anniversary)\s+Day", day, re.I):
            continue
        if len(th.split()) < 2 or len(th) > 110 or re.search(r"\btheme\b", th, re.I):
            continue
        fd = fixed_day_in(day)
        day_en = fd[0] if fd else re.sub(r"^(?:the\s+)?\d{1,3}(?:st|nd|rd|th)\s+", "", day)
        day_hi = fd[1] if fd else day_en
        d = pick(bank.themes, th, it["sid"] + "th", s)
        if d:
            y = it["date"][:4]
            return [dict(rule="day_theme", shape="day", type="theme", key=day_key(day_en), fact=fact_for(it, s, th[:20]),
                         stem_en=f"What was the theme of {day_en} {y}?", stem_hi=f"{day_hi} {y} का विषय (थीम) क्या था?",
                         ans_en=th, opts_en=d)]
        break
    return []


def date_options(dd, mi, seed):
    r = rng(seed)
    dist, seen = [], {(dd, mi)}
    cands = [(dd + k, mi) for k in (-9, -6, -4, -2, 3, 5, 8)] + [(dd, (mi + 1) % 12), (dd, (mi - 1) % 12)]
    cands = [(x if 1 <= x <= 28 else (x - 1) % 28 + 1, mm) for x, mm in cands]
    while len(dist) < 3 and cands:
        c = cands.pop(r(len(cands)))
        if c not in seen:
            seen.add(c)
            dist.append(c)
    return dist if len(dist) == 3 else None


@rule
def r_day_date(it, bank):
    """Fixed-date days from the table (exact date known), else 'X is observed every year on <date>' in the text."""
    title = clean(it.get("title_en", ""))
    head = title + " " + " ".join(sents(it, 1)[1:2])
    fd = fixed_day_in(head)
    d0 = dt.date.fromisoformat(it["date"])
    if fd:
        en, hi, dd, m = fd
        mi = m - 1
        if abs((dt.date(d0.year, m, dd) - d0).days) > 6:
            return []                     # only around the day itself
        src_line = None
    else:
        mon = "|".join(MONTHS_EN)
        src_line = None
        for s in sents(it, 4):
            mm = re.search(DAY + r"(?:\s*\([A-Z]{2,6}\))?,?\s+(?:is\s+|was\s+|has been\s+)?(?:observed|celebrated|marked|commemorated)\s+"
                           r"(?:every year\s+|annually\s+|each year\s+)?on\s+(?:the\s+)?(?:(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mo>"
                           + mon + r")|(?P<mo2>" + mon + r")\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?)\b(?:\s+(?:every year|annually|each year))?", s)
            if mm and re.search(r"every year|annually|each year", mm.group(0)):
                src_line = (s, mm)
                break
        if not src_line:
            return []
        s, mm = src_line
        en = re.sub(r"^(?:the\s+)?\d{1,3}(?:st|nd|rd|th)\s+", "", mm.group("day").strip())
        hi = en
        dd, mo = int(mm.group("d") or mm.group("d2")), mm.group("mo") or mm.group("mo2")
        mi = MONTHS_EN.index(mo)
        if abs((dt.date(d0.year, mi + 1, min(dd, 28)) - d0).days) > 7:
            return []
    dist = date_options(dd, mi, it["sid"] + "dd")
    if not dist:
        return []
    fe = lambda d_, m_: f"{d_} {MONTHS_EN[m_]}"
    fh = lambda d_, m_: f"{d_} {MONTHS_HI[m_]}"
    fact = fact_for(it, src_line[0] if src_line else "", en.split()[-2] if len(en.split()) > 1 else en)
    return [dict(rule="day_date", shape="day", type="date", key=day_key(en), fact=fact,
                 stem_en=f"{en} is observed every year on which date?", stem_hi=f"{hi} प्रत्येक वर्ष किस तारीख को मनाया जाता है?",
                 ans_en=fe(dd, mi), ans_hi=fh(dd, mi), opts_en=[fe(*x) for x in dist], opts_hi=[fh(*x) for x in dist])]


INDEX = (r"(?P<idx>(?:the\s+)?[A-Z][\w’'&.-]*(?:\s+(?:[A-Z][\w’'&().-]*|of|on|for|and|in|\d{4})){0,9}?\s+"
         r"(?:Index|Indices|Report|Ranking|Rankings|Survey|Indicator|Outlook|Barometer|Tracker|Scorecard|Atlas)(?:\s+\d{4}(?:-\d{2})?)?)")


@rule
def r_rank_index(it, bank):
    rk = r"(?:(?P<r>\d{1,3})(?:st|nd|rd|th)|(?P<w>first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|top))"
    pats = [rf"\bIndia(?:’s|'s)?\s+(?:has\s+)?(?:been\s+)?(?:is\s+|was\s+)?(?:ranked|ranks|placed|secured|retained|climbed to|"
            rf"improved (?:its )?(?:rank(?:ing)? )?to|moved up to|jumped to|stands at|stood at|slipped to|dropped to|fell to)\s+(?:at\s+)?(?:the\s+)?"
            rf"{rk}\s*(?:position|rank|place|spot)?\s*(?:,\s*)?(?:(?:among|out of|of)\s+(?P<n>\d{{2,3}})\s+\w+\s+)?"
            rf"(?:globally\s+|in the world\s+)?in\s+{INDEX}",
            rf"\bIndia(?:’s|'s)?\s+rank(?:ing)?\s+in\s+{INDEX}\s+(?:has\s+)?(?:improved|climbed|rose|moved|jumped|is|was|stands|slipped|fell)\s+"
            rf"(?:to\s+|at\s+)?{rk}",
            rf"\bIn\s+{INDEX}(?:\s+\d{{4}})?,\s+India\s+(?:has\s+been\s+|was\s+|is\s+)?(?:ranked|ranks|placed|secured|retained|stood|stands)\s+(?:at\s+)?{rk}"]
    for s in sents(it, 3):
        if re.search(r"\b(?:state|states|district|city|cities|university|institute)\b", s[:40], re.I):
            continue
        for p in pats:
            m = re.search(p, s)
            if not m:
                continue
            idx = re.sub(r"^the\s+", "", m.group("idx")).strip()
            v = int(m.group("r")) if m.group("r") else WORD_ORD[m.group("w").lower()]
            if v < 1 or v > 200 or len(idx.split()) < 2 or re.search(r"\b(?:projection|forecast|growth)\b", s, re.I):
                continue
            d = number_distractors(v, it["sid"] + "rk")
            if not d:
                return []
            return [dict(rule="rank_index", shape="rank", type="rank", key=idx, fact=fact_for(it, s, idx[:15]),
                         stem_en=f"What was India's rank in the {idx}, as reported in {month_en(it['date'])}?",
                         stem_hi=f"{month_hi(it['date'])} में जारी {idx} में भारत का स्थान क्या रहा?",
                         ans_en=ordinal(v), ans_hi=f"{v}वाँ", opts_en=[ordinal(x) for x in d], opts_hi=[f"{x}वाँ" for x in d])]
    return []


def report_org(name):
    for k in sorted(list(REPORT_ORGS) + list(REPORT_ORG_ALIASES), key=len, reverse=True):
        if re.fullmatch(re.escape(k), name.strip(), re.I):
            return REPORT_ORG_ALIASES.get(k, k)
    return None


ORG_RX = "|".join(sorted((re.escape(k) for k in list(REPORT_ORGS) + list(REPORT_ORG_ALIASES)), key=len, reverse=True))


@rule
def r_report_org(it, bank):
    """'... Global Gender Gap Report 2026 released by the World Economic Forum' -> which organisation."""
    rep = r"(?P<rep>(?:[A-Z][\w’'&-]*\s+){1,7}(?:Index|Report|Ranking|Rankings|Outlook|Yearbook|Survey|Prospects|Tracker)(?:\s+20\d\d(?:-\d\d)?)?)"
    pats = [rf"{rep}\s*(?:\([A-Z]+\)\s*)?(?:,\s*)?(?:was\s+|has been\s+|is\s+)?(?:released|published|prepared|compiled|brought out)\s+by\s+(?:the\s+)?(?P<org>{ORG_RX})\b",
            rf"(?:the\s+)?(?P<org>{ORG_RX})(?:’s|'s)\s+(?:latest\s+|annual\s+|new\s+|flagship\s+)?{rep}",
            rf"(?:the\s+)?(?P<org>{ORG_RX})\s+(?:\([A-Z]+\)\s+)?(?:has\s+)?(?:released|published|released its|published its|in its)\s+(?:the\s+)?(?:latest\s+|annual\s+)?{rep}"]
    for s in sents(it, 2):
        for p in pats:
            m = re.search(p, s)
            if not m:
                continue
            org = report_org(m.group("org"))
            rp = re.sub(r"^(?:The|Its|Latest|Annual|New)\s+", "", m.group("rep").strip())
            if not org or len(rp.split()) < 2 or re.match(r"(?:Annual|Monthly|Weekly|Quarterly|Status|Progress|Final|Draft)\s+Report", rp):
                continue
            if re.search(ORG_RX, rp):
                continue          # org name inside the report name gives the answer away
            rp_core = re.sub(r"\s+20\d\d(?:-\d\d)?$", "", rp)
            intl = org not in ("NITI Aayog", "Reserve Bank of India")
            pool = [o for o in REPORT_ORGS if (o not in ("NITI Aayog", "Reserve Bank of India")) == intl]
            d = pick(pool, org, it["sid"] + "ro", whole(it, 3))
            if not d:
                return []
            return [dict(rule="report_org", shape="report", type="org", key=rp, fact=fact_for(it, s, rp.split()[0]),
                         stem_en=f"Which organisation releases the '{rp_core}'?",
                         stem_hi=f"'{rp_core}' किस संगठन द्वारा जारी की जाती है?",
                         ans_en=org, ans_hi=REPORT_ORGS[org], opts_en=d, opts_hi=[REPORT_ORGS[x] for x in d])]
    return []


SCHEME_KW = (r"(?:Scheme|Yojana|Yojna|Mission|Abhiyan|Abhiyaan|Portal|App|Programme|Program|Campaign|Initiative|"
             r"Platform|Dashboard|Framework|Karyakram|Pariyojana|Kendra|Card|Fund|Challenge|Policy|Module|Registry|System)")
SCHEME = (r"(?P<s>(?:[A-Z][\w’'&+-]*|PM|e-[A-Z][\w-]*)(?:\s+(?:[A-Z0-9][\w’'&+.-]*|of|for|ka|ki|ke|se|\d\.0)){0,7}?"
          r"\s*" + SCHEME_KW + r"(?:\s*\d\.0)?)\b")
LAUNCH = r"(?P<lv>[Ll]aunch(?:es|ed)?|[Uu]nveil(?:s|ed)|[Rr]oll(?:s|ed) out|[Ii]ntroduc(?:es|ed)|[Ii]naugurat(?:es|ed))"
BAD_SCHEME_START = re.compile(r"^(?:First-Ever|First-ever|Guidelines|India(?:’s|'s)?|Month|Phase|New|National|Various|Several|Multiple|Major|Key|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|"
                              r"\d+|Its|The|A|An|First|Second|Special|Campaign|Scheme|Portal|Mission|Programme|Initiative|App|Draft|Revised|Pilot)$")
GENERIC_NAME_WORDS = set("""capacity building programme program training awareness campaign workshop special drive cleanliness
swachhata mission portal app scheme initiative platform dashboard system module policy framework national digital online
new revamped pilot project projects phase week fortnight month day series outreach registration certification
the of for and on in to a an""".split())


def scheme_name(s, m_end):
    """Quoted name right after the verb, else the capitalised name ending in a scheme word."""
    q = quoted(s, m_end)
    if q and 2 <= len(q.split()) <= 10 and not re.search(r"[\"“”‘]", q):
        name = q
    else:
        m = re.match(r"\s*(?:the\s+|a\s+|an\s+|its\s+|new\s+|national\s+|nationwide\s+){0,3}" + SCHEME, s[m_end:])
        if not m:
            return None
        name = m.group("s").strip()
        if re.match(r"\s+[A-Z][a-z]", s[m_end + m.end():]):
            return None
        if len(name.split()) < 2 or BAD_SCHEME_START.match(name.split()[0]) or re.search(r"\band\b", name):
            return None
    if all(w.lower() in GENERIC_NAME_WORDS or re.fullmatch(r"20\d\d|\d+(?:\.\d)?", w) for w in re.findall(r"[\w.]+", name)):
        return None        # 'Capacity Building Programme' exists in every ministry
    return name


# National campaigns: every ministry issues "X launches <campaign> in its offices" releases; only the owner counts.
CAMPAIGN_OWNER = [(r"Swachh Bharat|Swachhata Hi Seva|Swachh|Swachhata", ("Ministry of Jal Shakti", "Ministry of Housing & Urban Affairs")),
                  (r"Nasha Mukt", ("Ministry of Social Justice & Empowerment",)), (r"Fit India|Khelo India", ("Ministry of Youth Affairs and Sports",)),
                  (r"Poshan", ("Ministry of Women and Child Development",)), (r"Har Ghar Tiranga", ("Ministry of Culture",)),
                  (r"Yoga|Ayurveda", ("Ministry of AYUSH",)), (r"Special Campaign|Vigilance|Hindi|Rajbhasha|Ekta|Seva Pakhwada|Hi Seva", ())]


@rule
def r_scheme_ministry(it, bank):
    """PIB only: the issuing ministry is a structured field, so the answer is exact."""
    if it.get("src") != "pib" or is_future(it):
        return []
    mini = it.get("ministry", "")
    if not mini.startswith("Ministry of") or mini not in bank.ministries:
        return []
    title = clean(it.get("title_en", ""))
    lead = " ".join(sents(it, 2)[1:])
    m = re.search(LAUNCH + r"\s+", title)
    if not m:
        return []
    name = scheme_name(title, m.end())
    if not name or (name.lower() not in lead.lower() and len(name.split()) < 3):
        return []
    for rx, owners in CAMPAIGN_OWNER:
        if re.search(rx, name, re.I) and mini not in owners:
            return []
    mins = {x.lower() for x in re.findall(r"Ministry of [A-Z][\w,&]*(?:\s+(?:and|&|of|[A-Z][\w,&]*))*", lead)}
    key = re.sub(r"^ministry of ", "", mini.lower()).split()[0].strip(",&")
    if any(key not in x for x in mins) or re.search(r"\b(?:State Government|Government of [A-Z]|[A-Z][a-z]+ Government|"
                                                     r"[A-Z][a-z]+ government)\b", lead):
        return []
    lm = re.search(r"\b[Ll]aunch(?:es|ed)?\b|\b[Uu]nveil(?:s|ed)\b|\b[Ii]naugurat(?:es|ed)\b|\b[Rr]oll(?:s|ed) out\b", lead)
    before = lead[max(0, lm.start() - 260):lm.start()] if lm else ""
    if not lm or not (re.search(rf"\b{re.escape(key)}", before, re.I) and re.search(r"\b(?:Ministry|Minister|Department|Secretary)\b", before)):
        return []      # launched by an attached body (TRAI, NHAI, NCB ...) or not said who launched it
    for x in re.findall(r"Minister (?:of|for) (?:State (?:\(Independent Charge\) )?(?:of|for) )?([A-Z][\w&,]*)", lead):
        if x.lower().strip(",&") not in mini.lower():
            return []  # another Union Minister present: joint launch
    if re.search(r"\bChief Minister\b|\bCM\b|\bPrime Minister\b|\bPresident\b|\bVice[- ]President\b", title + " " + lead[:200]):
        return []      # PM / President launches belong to the whole government
    if re.search(r"\b(?:supported by|in (?:collaboration|partnership|association) with|jointly|WWF|NGO|Foundation)\b", lead):
        return []
    yrs = [int(y) for y in re.findall(r"\b(20\d\d)\b(?!-)", lead)]
    if any(y < int(it["date"][:4]) for y in yrs):
        return []  # a past launch being recalled
    verb = "inaugurated" if m.group("lv").lower().startswith("inaugur") else "launched"
    d = pick([x for x in bank.ministries if x != mini], mini, it["sid"] + "mi", lead)
    if not d:
        return []
    return [dict(rule="scheme_ministry", shape="scheme", type="ministry", key=name, fact=fact_for(it, "", name[:20]),
                 stem_en=f"Which ministry {verb} '{name}' in {month_en(it['date'])}?",
                 stem_hi=(f"{month_hi(it['date'])} में किस मंत्रालय ने '{name}' का उद्घाटन किया?" if verb == "inaugurated" else
                          f"{month_hi(it['date'])} में किस मंत्रालय ने '{name}' शुरू किया?"),
                 ans_en=mini, ans_hi=bank.ministries.get(mini), opts_en=d, opts_hi=[bank.ministries.get(x) for x in d])]


@rule
def r_scheme_state(it, bank):
    if is_future(it):
        return []
    for s in sents(it, 2):
        m = re.search(rf"\b(?P<st>{STATES_RX})(?:’s|'s)?(?:\s+(?:[Gg]overnment|[Gg]ovt|Cabinet|state government|CM\s+[A-Z][\w. ]+?|"
                      rf"Chief Minister\s+[A-Z][\w. ]+?))?\s+(?:has\s+|today\s+)?{LAUNCH}\s+", s)
        if not m:
            continue
        name = scheme_name(s, m.end())
        if not name:
            continue
        w = whole(it, 3)
        if re.match(r"(?:Bharat|India|PM|Pradhan Mantri|Rashtriya|National|Namo)\b", name) and "Namo" not in name[:4] or \
                re.search(r"\bservice in\b|\brolled out in\b", s):
            continue
        if re.search(r"\b(?:Union|Centre(?:’s|'s)?|Central|national|nationwide|PM-|Pradhan Mantri|Prime Minister)\b", name + " " + w[:400]) \
                and not re.search(r"\b(?:state-wide|statewide|state government|State Government)\b", w[:400]):
            continue  # a Union scheme rolled out in a state: "which state launched" would mislead
        if [p for p in places_in(s) if p[0] in ("state", "ut") and p[1] != canon_place(m.group("st"))[1]]:
            continue
        kind, en, hi = canon_place(m.group("st"))
        if kind not in ("state", "ut"):
            continue
        d = geo_distractors("state", en, it["sid"] + "ss", w) if kind == "state" else geo_distractors("ut", en, it["sid"] + "ss", w)
        if not d:
            return []
        kw, kw_hi = ("state", "राज्य") if kind == "state" else ("Union Territory", "केंद्र शासित प्रदेश")
        return [dict(rule="scheme_state", shape="scheme", type=kind, key=name, fact=fact_for(it, s, name[:20]),
                     stem_en=f"Which {kw} launched '{name}' in {month_en(it['date'])}?",
                     stem_hi=f"{month_hi(it['date'])} में किस {kw_hi} ने '{name}' शुरू की?",
                     ans_en=en, ans_hi=hi, opts_en=d, opts_hi=[geo_hi(x) for x in d])]
    return []


EVENT = (r"(?P<ev>(?:[A-Z0-9][\w’'&.-]*\s+|of\s+|on\s+|for\s+|and\s+|the\s+|in\s+){0,8}?(?:Summit|Conference|Conclave|"
         r"Congress|Forum|Expo|Dialogue|Session|Plenary|Assembly|Meeting|Biennale|Festival|Mela|Olympiad|Fair|Games))")
EVENT_GENERIC = {"sub", "defence", "policy", "dialogue", "working", "ministers", "ministers’", "ministers'", "joint", "commission",
                 "review", "consultations", "bilateral", "strategic", "security", "trade", "economic", "foreign", "office",
                 "consultative", "mechanism", "steering", "expert", "experts", "level", "plenary", "inter", "governmental",
                 "committee", "senior", "officials", "official", "meeting", "council", "ministers", "minister", "working", "group",
                 "conference", "summit", "forum", "of", "the", "and", "edition", "annual", "joint", "session", "level", "high",
                 "national", "international", "regional", "for", "on", "in", "st", "nd", "rd", "th", "global", "world"}


@rule
def r_event_host(it, bank):
    for s in sents(it, 2):
        m = re.search(rf"(?:the\s+)?(?P<ord>\d{{1,3}}(?:st|nd|rd|th)\s+(?:edition of (?:the )?)?|20\d\d\s+){EVENT}\s+(?:\(\w+\)\s+)?(?:\d{{4}}\s+)?"
                      rf"(?:was\s+|is\s+|being\s+|has been\s+)?(?:held|hosted|organi[sz]ed|begins|began|commenced|commences|kicks off|"
                      rf"kicked off|concluded|concludes|opened|opens|inaugurated|underway|got underway|starts|started)\s+"
                      rf"(?:\w+\s+){{0,2}}?(?:in|at)\s+(?P<pl>[A-Z][\w-]+(?:\s+[A-Z][\w-]+)?)", s)
        if not m:
            continue
        kind, place, p_hi = canon_place(m.group("pl"))
        if kind is None:
            m2 = re.match(r"(?P<pl>[A-Z][\w-]+)", m.group("pl"))
            kind, place, p_hi = canon_place(m2.group("pl")) if m2 else (None, None, None)
        if kind not in ("icity", "fcity", "country", "state", "ut"):
            continue
        ev = (re.sub(r"edition of (?:the )?", "", m.group("ord")) + m.group("ev")).strip()
        core = [w for w in re.findall(r"[A-Za-z]+", ev) if w.lower() not in EVENT_GENERIC]
        if len(ev.split()) < 3 or not core or re.search(r"\b(?:virtual|online|video)\b", s, re.I):
            continue
        d = geo_distractors(kind, place, it["sid"] + "ev", whole(it, 4))
        if not d:
            return []
        return [dict(rule="event_host", shape="summit", type=kind, key=ev, fact=fact_for(it, s, place),
                     stem_en=f"Where was the {ev} held in {month_en(it['date'])}?",
                     stem_hi=f"{month_hi(it['date'])} में {ev} कहाँ आयोजित हुआ?",
                     ans_en=place, ans_hi=p_hi, opts_en=d, opts_hi=[geo_hi(x) for x in d])]
    return []


CHAMP = (r"(?P<ch>(?:the\s+)?(?:\d{4}\s+)?[A-Z0-9][\w’'&.-]*(?:\s+(?:[A-Z0-9][\w’'&().-]*|of|and|U-?\d{2})){0,7}?\s+"
         r"(?:Championships?|Games|Cup|Olympics|Open|Grand Prix|Tournament|League|Trophy|Series|Olympiad|Masters|Tour)"
         r"(?:\s+(?:Stage\s+\d|Final|\d{4}))?)")
SPORTS = r"(?:Shooting|Archery|Boxing|Wrestling|Badminton|Tennis|Table Tennis|Athletics|Weightlifting|Chess|Squash|Hockey|Judo|Wushu|Skating|Cycling|Rowing|Swimming|Gymnastics|Kabaddi|Golf|Fencing|Para[- ]athletics|Taekwondo|Karate|Kurash|Sailing)"
SPORTS_HI = {"gold": "स्वर्ण", "silver": "रजत", "bronze": "कांस्य"}


@rule
def r_sports_medal(it, bank):
    for s in sents(it, 2):
        m = re.search(rf"(?P<p>{NAME})\s+(?:\(\w+\)\s+)?(?:clinched|won|wins|bagged|bags|claimed|claims|secured|secures|struck|clinches|grabbed|"
                      rf"has won|settled for)\s+(?:a |the |India(?:’s|'s) (?:first |maiden )?|her |his |a historic )?(?P<m>gold|silver|bronze)(?: medal)?\s+"
                      rf"in\s+(?:the\s+)?(?P<ev>[\w’'×x .-]{{3,50}}?)\s+(?:event\s+|category\s+|final\s+|competition\s+)?at\s+{CHAMP}", s)
        if not m:
            continue
        person = best_person(m.group("p")) or ""
        if not is_person(person) or not no_list_around(s, m.start("p"), m.end("p")):
            continue
        if re.search(r"\b(?:team|pair|duo|trio|doubles|relay|mixed|squad|fours?|quadruple)\b", m.group("ev"), re.I):
            continue  # several winners: more than one right answer
        ch = re.sub(r"^the\s+", "", m.group("ch")).strip()
        ev = m.group("ev").strip()
        # the event must be one exact event ('women's 53kg', 'men's long jump'), not just a sport:
        # 'silver in weightlifting at CWG' has several right answers.
        ev_core = re.sub(rf"\b(?:men(?:’s|'s)?|women(?:’s|'s)?|boys(?:’)?|girls(?:’)?|event|category|final|competition|{SPORTS})\b", "", ev, flags=re.I)
        if not (re.search(r"\d", ev) or len(ev_core.split()) >= 1 and re.search(r"[a-z]{4,}", ev_core, re.I)):
            continue
        w2 = whole(it, 2)
        sp = re.search(SPORTS, w2, re.I)
        when = "" if re.search(r"\d{4}", ch) else f" ({month_en(it['date'])})"
        sport = f" ({sp.group(0).lower()})" if sp and sp.group(0).lower() not in ev.lower() and sp.group(0).lower() not in ch.lower() else ""
        med = m.group("m").lower()
        return [dict(rule="sports_medal", shape="sports", type="person", key=ch + " " + ev + " " + med,
                     fact=fact_for(it, s, person.split()[-1]),
                     stem_en=f"Who won the {med} medal in {ev}{sport} at the {ch}{when}?",
                     stem_hi=f"{ch}{when.replace(month_en(it['date']), month_hi(it['date']))} में {ev}{sport} स्पर्धा में {SPORTS_HI[med]} पदक किसने जीता?",
                     ans_en=person, person=dict(role="sport", sport=sport_of(s, w2), gender=gender_of(ev) or gender_of(whole(it, 8)),
                                                text=whole(it, 8)))]
    return []


@rule
def r_sports_title(it, bank):
    """'Lakshya Sen clinches Kumamoto Masters Japan men's singles title' -> who won."""
    title = clean(it.get("title_en", ""))
    for s in [title] + sents(it, 1)[1:]:
        m = re.search(rf"(?P<p>{NAME})\s+(?:clinches|clinched|wins|won|lifts|lifted|claims|claimed|bags|bagged|secures|secured|retains|retained)\s+"
                      rf"(?:the\s+|her\s+|his\s+|maiden\s+|first\s+|second\s+|third\s+|\d+(?:st|nd|rd|th)\s+)*{CHAMP}\s+"
                      rf"(?P<cat>(?:men(?:’s|'s)?|women(?:’s|'s)?|boys(?:’)?|girls(?:’)?)\s+singles\s+)?(?:title|crown|trophy)\b", s, re.I)
        if not m:
            continue
        person = best_person(m.group("p")) or ""
        if not is_person(person) or not no_list_around(s, m.start("p"), m.end("p")):
            continue
        ch = re.sub(r"^the\s+", "", m.group("ch"), flags=re.I).strip()
        if re.fullmatch(r"(?:\d{4}\s+)?(?:BWF|ATP|WTA|PSA|ITTF|WTT|FIDE)?\s*(?:World\s+)?Tour(?:\s+Super\s+\d+)?", ch, re.I):
            continue
        if not re.search(r"[A-Z]", ch) or re.fullmatch(r"(?:\d{4}\s+)?(?:championship|tournament|title|open|cup|event)s?", ch, re.I):
            continue
        if re.search(r"\b(?:doubles|team|pair)\b", s, re.I) and not m.group("cat"):
            continue
        cat = (m.group("cat") or "").strip()
        when = "" if re.search(r"\d{4}", ch) else f" ({month_en(it['date'])})"
        when_hi = "" if not when else f" ({month_hi(it['date'])})"
        label = f"{ch} {cat} title".replace("  ", " ")
        w2 = whole(it, 2)
        return [dict(rule="sports_title", shape="sports", type="person", key=label, fact=fact_for(it, "", person.split()[-1]),
                     stem_en=f"Who won the {label}{when}?", stem_hi=f"{ch} {cat} खिताब{when_hi} किसने जीता?".replace("  ", " "),
                     ans_en=person, person=dict(role="sport", sport=sport_of(w2), gender=gender_of(cat) or gender_of(w2[:300]),
                                                text=whole(it, 8)))]
    return []


@rule
def r_sports_venue(it, bank):
    """'... at the World Shooting Championships in Doha, Qatar' -> the championship was held in which country."""
    title = clean(it.get("title_en", ""))
    if not re.search(r"\b(?:gold|silver|bronze|medals?|title|wins?|won|clinch\w*|bags?|bagged|podium)\b", title, re.I):
        return []
    for s in sents(it, 2):
        if re.search(r"\b(?:qualif\w*|next year|will|upcoming|scheduled|to be held|ahead of|selected|preparation|bid)\b", s, re.I):
            continue
        m = re.search(rf"\bat\s+{CHAMP}\s+(?:\d{{4}}\s+)?(?:held\s+)?in\s+(?P<city>[A-Z][\w-]+(?:\s+[A-Z][\w-]+)?)(?:,\s*(?P<c>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))?", s)
        if not m:
            continue
        ch = re.sub(r"^the\s+", "", m.group("ch")).strip()
        if len(ch.split()) < 2 or not re.search(r"\b(?:World|Asian|Commonwealth|Olympic|Youth|Junior|Para|Grand Prix|Open|Masters|Cup|Championships?|Games)\b", ch):
            continue
        core = [w for w in re.findall(r"[A-Za-z]{3,}", ch) if w.lower() not in ("the", "championship", "championships", "cup", "games", "open", "world")]
        if core and not all(w.lower() in title.lower() for w in core[:2]):
            continue      # the headline must be about this championship
        kc, city, city_hi = canon_place(m.group("city"))
        country = c_hi = None
        if m.group("c"):
            k2, country, c_hi = canon_place(m.group("c"))
            if k2 != "country":
                country = None
        if not country and kc == "country":
            country, c_hi = city, city_hi
        if not country or country == "India":
            continue
        sp = re.search(SPORTS, title + " " + s, re.I)
        sport = f" ({sp.group(0).lower()})" if sp and sp.group(0).lower() not in ch.lower() else ""
        y = "" if re.search(r"\d{4}", ch) else f" ({month_en(it['date'])})"
        d = geo_distractors("country", country, it["sid"] + "sv", whole(it, 4))
        if not d:
            return []
        return [dict(rule="sports_venue", shape="sports", type="country", key="venue " + ch, fact=fact_for(it, s, ch.split()[-1]),
                     stem_en=f"The {ch}{sport}{y} was held in which country?",
                     stem_hi=f"{ch}{sport}{y.replace(month_en(it['date']), month_hi(it['date']))} किस देश में आयोजित हुई?",
                     ans_en=country, ans_hi=COUNTRIES.get(country), opts_en=d, opts_hi=[COUNTRIES.get(x) for x in d])]
    return []


@rule
def r_book_author(it, bank):
    for s in sents(it, 4):
        for m in re.finditer(r"\b(?:book|novel|autobiography|memoir|biography|anthology|coffee table book)\b\s*,?\s*(?:titled|entitled|named|called)?\s*", s):
            b = quoted(s, m.end())
            if not b or len(b) < 3 or len(b) > 90:
                continue
            rest = s[m.end():]
            k = rest.find(b)
            tail = rest[k + len(b) + 1:k + len(b) + 140] if k >= 0 else ""
            am = re.match(rf"\W*\s*(?:\w+\s+){{0,3}}?(?:authored|written|penned|co-authored)\s+by\s+(?P<p>{NAME})", tail)
            if not am:
                continue
            person = best_person(am.group("p")) or ""
            if not is_person(person) or re.match(r"^\s*(?:and\b|&|,\s*[A-Z])", tail[am.end():am.end() + 8]):
                continue  # several authors
            return [dict(rule="book_author", shape="book", type="person", key=b, fact=fact_for(it, s, b[:15]),
                         stem_en=f"Who is the author of the book '{b}', released in {month_en(it['date'])}?",
                         stem_hi=f"{month_hi(it['date'])} में विमोचित पुस्तक '{b}' के लेखक कौन हैं?",
                         ans_en=person, person=dict(role="lit", text=whole(it, 8)))]
    return []


LV = r"(?P<lv>(?:PSLV|GSLV|LVM3|SSLV|HLVM3)(?:[- ](?:Mk[- ]?III|XL))?[- ]?(?:C|F|M|D|G)?\d{1,3})\b"


@rule
def r_space_launcher(it, bank):
    for s in sents(it, 3):
        m = re.search(rf"{LV}\s+(?:rocket\s+|mission\s+)?(?:successfully\s+)?(?:launched|launches|placed|places|lifted off|lifts off|carrying|"
                      rf"carried|injected|put)\s+(?:\w+\s+){{0,4}}?(?P<sat>(?:[A-Z]{{2,}}[A-Za-z]*)(?:-\d{{1,3}}[A-Z]?|-[A-Z]\d?)?)\b", s)
        if not m:
            m = re.search(rf"(?P<sat>[A-Z]{{2,}}[A-Za-z]*(?:-\d{{1,3}}[A-Z]?)?)\s+(?:satellite\s+)?(?:was\s+|is\s+)?(?:successfully\s+)?"
                          rf"(?:launched|placed)\s+(?:\w+\s+){{0,5}}?(?:on\s+)?(?:board\s+|aboard\s+|by\s+|onboard\s+)(?:the\s+)?{LV}", s)
        if not m or re.search(r"\b(?:will|scheduled|to be launched|countdown)\b", s, re.I):
            continue
        lv, sat = m.group("lv").replace(" ", "-"), m.group("sat")
        if sat.upper() in ("ISRO", "NASA", "PSLV", "GSLV", "LVM3", "SSLV", "THE", "INDIA", "SHAR", "SDSC", "NSIL"):
            continue
        fam = re.match(r"([A-Z0-9]+(?:-Mk-?III|-XL)?)-?([A-Z]?)(\d+)$", lv)
        if not fam:
            continue
        base, letter, num = fam.group(1), fam.group(2), int(fam.group(3))
        lv = f"{base}-{letter}{num}"
        cands = {f"{base}-{letter}{x}" for x in (num - 3, num - 2, num - 1, num + 1, num + 2) if x > 0}
        d = pick(cands, lv, it["sid"] + "lv", whole(it, 6))
        if not d:
            return []
        return [dict(rule="space_launcher", shape="space", type="launcher", key=sat, fact=fact_for(it, s, sat),
                     stem_en=f"Which launch vehicle was used to launch {sat} in {month_en(it['date'])}?",
                     stem_hi=f"{month_hi(it['date'])} में {sat} को प्रक्षेपित करने के लिए किस प्रक्षेपण यान का उपयोग किया गया?",
                     ans_en=lv, ans_hi=lv, opts_en=d, opts_hi=list(d))]
    return []


BAD_AREA = re.compile(r"^(?:various|several|multiple|key|important|different|many|a number of|a range of|other|new|areas?|"
                      r"sectors?|subjects?|fields?|advance|strengthen|enhance|boost|promote|deepen|expand|facilitate|support|"
                      r"develop|establish|set up|implement|further|bilateral|cooperation in various)\b", re.I)


@rule
def r_mou_country(it, bank):
    c_rx = r"(?P<c>[A-Z][a-z]+(?: [A-Z][a-z]+){0,2})"
    for s in sents(it, 2):
        m = re.search(rf"\bIndia(?:\s+and|\s*,|\s*[-–]|\s*&)\s+(?:the\s+)?{c_rx}\s+(?:have\s+|today\s+)?(?:sign(?:ed|s)?|ink(?:ed|s)?|exchang(?:ed|es)|seal(?:ed|s)?)\s+"
                      rf"(?:an?\s+|the\s+|\w+\s+){{0,2}}(?P<k>MoUs?|Memorand(?:um|a) of Understanding(?:s)?|[Aa]greements?|[Pp]acts?|[Tt]reaty)\s+"
                      rf"(?:\(MoUs?\)\s+)?(?:on|for|in(?: the field of)?|to)\s+(?P<a>[^.;:]{{5,90}})", s)
        if not m:
            continue
        kind, country, c_hi = canon_place(m.group("c"))
        if kind != "country" or country == "India" or [x for x in countries_in(s) if x != country]:
            continue
        if re.match(r"[^,]{3,60},\s*[\w\s]{3,40}\band\b", m.group("a")):
            continue    # 'projects in education, health and agriculture': cutting at the comma would misstate it
        area = re.split(r"\s+(?:between|during|in the presence|at|with|which|that|under|signed|and other|among others|after|following|ahead of|on the sidelines|as part of)\b|,", m.group("a"))[0].strip()
        area = re.sub(r"^(?:the\s+|cooperation\s+(?:in|on)\s+(?:the\s+)?(?:fields?\s+of\s+)?|(?:the\s+)?fields?\s+of\s+)", "", area)
        if len(area) < 5 or len(area.split()) > 10 or BAD_AREA.match(area) or \
                re.search(r"\b(?:different|various|several|multiple|diverse|key|many)\s+(?:fields|areas|sectors|domains|subjects)\b", area, re.I) or \
                re.search(rf"\b{re.escape(country)}\b|{re.escape(m.group('c'))}", area):
            continue
        d = geo_distractors("country", country, it["sid"] + "mo", whole(it, 4))
        if not d:
            return []
        kw = "an MoU" if m.group("k").lower().startswith(("mou", "memorand")) else "an agreement"
        kw_hi = "समझौता ज्ञापन (MoU)" if kw == "an MoU" else "समझौता"
        return [dict(rule="mou_country", shape="mou", type="country", key=area, fact=fact_for(it, s, country),
                     stem_en=f"In {month_en(it['date'])}, India signed {kw} on {area} with which country?",
                     stem_hi=f"{month_hi(it['date'])} में भारत ने {area} पर किस देश के साथ {kw_hi} किया?",
                     ans_en=country, ans_hi=c_hi, opts_en=d, opts_hi=[COUNTRIES[x] for x in d])]
    return []


SITE_KINDS = r"(?P<k>Ramsar [Ss]ites?|UNESCO World Heritage Site|World Heritage Site|UNESCO World Heritage List|World Heritage List|Tiger Reserve|Biosphere Reserve|Elephant Reserve)"
SITE_NAME = r"(?P<site>[A-Z][\w’'-]*(?:\s+(?:[A-Z][\w’'-]*|\([^)]{3,60}\))){0,5})"


@rule
def r_site_state(it, bank):
    """'Surha Tal ... in Ballia, Uttar Pradesh became India's 100th Ramsar site' -> which state."""
    title = clean(it.get("title_en", ""))
    if not re.search(r"Ramsar|World Heritage|Tiger Reserve|Biosphere Reserve|Elephant Reserve", title, re.I):
        return []
    lead = " ".join(sents(it, 1)[:2])
    states = {p[1] for p in places_in(lead) if p[0] in ("state", "ut")}
    if len(states) != 1:
        return []
    st = states.pop()
    for s in sents(it, 2):
        m = (re.search(rf"\bdesignation of (?:the\s+)?{SITE_NAME}(?:\s+in\s+[^,.]{{3,60}})?,?\s+as\s+(?:a\s+|the\s+|India(?:’s|'s)\s+)?(?:\d+\w*\s+|newest\s+|new\s+)?{SITE_KINDS}", s)
             or re.search(rf"{SITE_NAME}\s*(?:,\s*[^,]{{3,60}},?)?\s+(?:in\s+[^.]{{3,70}}?\s+)?(?:has\s+)?(?:becomes?|became|has become|declared|designated|"
                          rf"notified|named|added|inscribed|recognised|recognized)\s+(?:as\s+)?(?:a\s+|the\s+|India(?:’s|'s)\s+|on the\s+)?(?:\d+\w*\s+|newest\s+|new\s+)?{SITE_KINDS}", s))
        if not m:
            continue
        site = re.sub(r"^(?:The|PM|Prime|Minister|India|Union|Government)\s+.*?(?=[A-Z][a-z])", "", m.group("site")).strip()
        if len(site) < 4 or canon_place(site)[0] or site.split()[0] in ("The", "India", "Indian", "Union", "Minister", "Prime", "PM",
                                                                        "Centre", "Government", "Designation", "Two", "Three", "Four"):
            continue
        if re.search(r"\b(?:and|sites|wetlands)\b", site, re.I):
            continue      # several sites at once
        kind, en, hi = canon_place(st)
        k = re.sub(r"s$", "", m.group("k")).replace("UNESCO World Heritage List", "UNESCO World Heritage Site").replace("World Heritage List", "World Heritage Site")
        k_hi = {"Ramsar site": "रामसर स्थल", "Ramsar Site": "रामसर स्थल", "Tiger Reserve": "बाघ अभयारण्य", "Biosphere Reserve": "जैवमंडल रिज़र्व",
                "Elephant Reserve": "हाथी रिज़र्व"}.get(k, "विश्व धरोहर स्थल")
        d = geo_distractors(kind, en, it["sid"] + "si", whole(it, 4))
        if not d:
            return []
        return [dict(rule="site_state", shape="first_place", type=kind, key=site, fact=fact_for(it, s, site.split()[0]),
                     stem_en=f"{site}, which became a {k} in {month_en(it['date'])}, is located in which state/UT?",
                     stem_hi=f"{month_hi(it['date'])} में {k_hi} बना {site} किस राज्य/केंद्र शासित प्रदेश में स्थित है?",
                     ans_en=en, ans_hi=hi, opts_en=d, opts_hi=[geo_hi(x) for x in d])]
    return []


@rule
def r_gi_tag_state(it, bank):
    """"Tripura's traditional Sarinda receives GI tag" -> which state."""
    title = clean(it.get("title_en", ""))
    if not re.search(r"\bGI\b|Geographical Indication", title):
        return []
    if re.search(r"\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten|several|multiple)\s+(?:\w+\s+){0,3}(?:products|items|crafts|GI tags)\b", title, re.I):
        return []
    lead = " ".join(sents(it, 1)[:2])
    states = {p[1] for p in places_in(lead) if p[0] in ("state", "ut")}
    if len(states) != 1:
        return []
    st = states.pop()
    pats = [rf"(?:{STATES_RX})(?:’s|'s)\s+(?:traditional\s+|famous\s+|iconic\s+|indigenous\s+|unique\s+)*(?P<prod>[A-Z][\w’'-]*(?:\s+[A-Z][\w’'-]*){{0,4}})\s+"
            rf"(?:gets|receives|received|granted|awarded|earns|bags|secures|wins)\s+(?:the\s+)?(?:coveted\s+)?(?:GI|Geographical Indication)",
            rf"(?:GI|Geographical Indication)\s+(?:\(GI\)\s+)?tag\s+(?:for|to)\s+(?:the\s+)?(?:traditional\s+|famous\s+)?(?P<prod>[A-Z][\w’'-]*(?:\s+[A-Z][\w’'-]*){{0,4}})\s+of\s+(?:{STATES_RX})"]
    for s in sents(it, 1):
        for p in pats:
            m = re.search(p, s)
            if not m:
                continue
            prod = m.group("prod").strip()
            if canon_place(prod)[0] or re.search(r"\b(?:and|Products|Items)\b", prod) or len(prod) < 3:
                continue
            kind, en, hi = canon_place(st)
            d = geo_distractors(kind, en, it["sid"] + "gi", whole(it, 4))
            if not d:
                return []
            return [dict(rule="gi_tag_state", shape="first_place", type=kind, key="gi " + prod, fact=fact_for(it, s, prod.split()[0]),
                         stem_en=f"'{prod}', which received a Geographical Indication (GI) tag in {month_en(it['date'])}, belongs to which state/UT?",
                         stem_hi=f"{month_hi(it['date'])} में भौगोलिक संकेत (GI) टैग पाने वाला '{prod}' किस राज्य/केंद्र शासित प्रदेश से संबंधित है?",
                         ans_en=en, ans_hi=hi, opts_en=d, opts_hi=[geo_hi(x) for x in d])]
    return []


@rule
def r_first_state(it, bank):
    for s in sents(it, 2):
        m = re.search(rf"\b(?P<st>{STATES_RX})\s+(?:has\s+)?(?:becomes|became|emerged as|emerges as|is now|has become)\s+(?:the\s+)?"
                      rf"(?:India(?:’s|'s)\s+|country(?:’s|'s)\s+)?first\s+(?P<k>state|State|UT|Union Territory)\s+(?:in (?:India|the country)\s+)?"
                      rf"to\s+(?P<x>[^.;]{{8,110}})", s)
        if not m:
            continue
        kind, en, hi = canon_place(m.group("st"))
        x = re.split(r",|\s+(?:said|says|according|after|with|under|in a|as part)\b", m.group("x"))[0].strip()
        if re.search(r"\b(?:such|this|that|these|those|it|the same|similar)\b", x, re.I):
            continue
        d = geo_distractors("state" if kind == "state" else "ut", en, it["sid"] + "fs", whole(it, 4))
        if not d:
            return []
        kw = "state" if m.group("k").lower() == "state" else "Union Territory"
        kw_hi = "राज्य" if kw == "state" else "केंद्र शासित प्रदेश"
        return [dict(rule="first_state", shape="first_place", type=kind, key=x, fact=fact_for(it, s, en),
                     stem_en=f"Which {kw} became the first {kw} in India to {x} ({month_en(it['date'])})?",
                     stem_hi=f"कौन-सा {kw_hi} '{x}' करने वाला भारत का पहला {kw_hi} बना ({month_hi(it['date'])})?",
                     ans_en=en, ans_hi=hi, opts_en=d, opts_hi=[geo_hi(y) for y in d])]
    return []


@rule
def r_india_first_place(it, bank):
    for s in sents(it, 2):
        m = re.search(r"\bIndia(?:’s|'s)\s+first\s+(?P<x>[\w’' -]{4,60}?)\s+(?:was\s+|has been\s+|is\s+|gets\s+)?(?:inaugurated|launched|commissioned|"
                      r"set up|opened|unveiled|established|dedicated|operationali[sz]ed)\s+(?:\w+\s+){0,2}?(?:in|at)\s+"
                      r"(?P<pl>[A-Z][\w-]+(?:\s+[A-Z][\w-]+)?)", s)
        if not m or re.search(r"\b(?:will|to be|proposed)\b", s):
            continue
        kind, place, p_hi = canon_place(m.group("pl"))
        if kind is None:
            m2 = re.match(r"[A-Z][\w-]+", m.group("pl"))
            kind, place, p_hi = canon_place(m2.group(0)) if m2 else (None, None, None)
        if kind not in ("icity", "state", "ut"):
            continue
        x = m.group("x").strip()
        d = geo_distractors(kind, place, it["sid"] + "if", whole(it, 4))
        if not d:
            return []
        return [dict(rule="india_first_place", shape="first_place", type=kind, key=x, fact=fact_for(it, s, place),
                     stem_en=f"India's first {x}, opened in {month_en(it['date'])}, is located in:",
                     stem_hi=f"{month_hi(it['date'])} में शुरू हुआ भारत का पहला {x} कहाँ स्थित है?",
                     ans_en=place, ans_hi=p_hi, opts_en=d, opts_hi=[geo_hi(y) for y in d])]
    return []


PROF_RX = "|".join(sorted((re.escape(p) for p in PROFESSIONS), key=len, reverse=True))
PROF_CLUSTERS = [{"actor", "actress", "comedian", "filmmaker", "film director", "director", "producer", "screenwriter", "dancer", "classical dancer"},
                 {"singer", "playback singer", "classical vocalist", "composer", "music composer", "musician", "lyricist"},
                 {"writer", "author", "novelist", "poet", "lyricist", "playwright", "journalist", "historian"},
                 {"painter", "artist", "sculptor", "cartoonist", "photographer", "architect"}]
PROF_FAMILY = {"actress": "actor", "author": "writer", "novelist": "writer", "playback singer": "singer", "classical vocalist": "singer",
               "film director": "filmmaker", "director": "filmmaker", "composer": "music composer", "lyricist": "poet"}


@rule
def r_obituary(it, bank):
    for s in sents(it, 2):
        m = re.search(rf"\b(?P<f>{PROF_RX})(?:\s+and\s+[\w-]+)?,?\s+(?P<p>{NAME})\s*,?\s+(?:\([^)]*\)\s+)?(?:has\s+)?(?:passed away|passes away|died|dies|is no more)", s, re.I)
        if not m:
            m = re.search(rf"(?P<p>{NAME}),\s+(?:the\s+|a\s+|an\s+)?(?:[\w-]+\s+){{0,3}}?(?P<f>{PROF_RX}),?\s+(?:[\w,]+\s+){{0,6}}?(?:has\s+)?(?:passed away|passes away|died|dies)", s)
        if not m:
            continue
        person = best_person(m.group("p")) or ""
        if not is_person(person):
            continue
        f = m.group("f").lower()
        if f in ("director", "officer", "leader", "politician"):
            continue  # "Director of NSD" is a post; politicians have many roles
        near = set().union(*[c for c in PROF_CLUSTERS if f in c]) if any(f in c for c in PROF_CLUSTERS) else set()
        grp = PROF_FAMILY.get(f, f)
        same = {f, grp} | {k for k, v in PROF_FAMILY.items() if v == grp}
        pool = [p for p in PROFESSIONS if p not in same and PROF_FAMILY.get(p, p) not in same and p not in near and p != "actress"]
        d = pick(pool, f, it["sid"] + "ob", whole(it, 8).lower())
        if not d:
            return []
        cap = lambda x: x[0].upper() + x[1:]
        disp = display_person(person)
        return [dict(rule="obituary_field", shape="death", type="profession", key=disp, fact=fact_for(it, s, person.split()[-1]),
                     stem_en=f"{disp}, who passed away in {month_en(it['date'])}, was a well-known:",
                     stem_hi=f"{month_hi(it['date'])} में दिवंगत {{hi:{disp}}} किस क्षेत्र से जुड़े प्रसिद्ध व्यक्ति थे?",
                     ans_en=cap(f), ans_hi=PROFESSIONS[f], opts_en=[cap(x) for x in d], opts_hi=[PROFESSIONS[x] for x in d])]
    return []


@rule
def r_economy_rate(it, bank):
    out = []
    ss = sents(it, 3)
    w = " ".join(ss)
    mon = "|".join(MONTHS_EN)
    for s in ss:
        m = re.search(r"(?:policy\s+)?repo rate\s+(?:unchanged\s+)?(?:at|to|by \d+ basis points to)\s+(?P<v>\d\.\d{1,2})\s?(?:per\s?cent|%)", s)
        if m and re.search(r"\bRBI|Reserve Bank|Monetary Policy Committee|MPC\b", w) and not re.search(r"\b(?:expect|forecast|likely|may|could)\b", s):
            v = m.group("v")
            d = number_distractors(v, it["sid"] + "re", "dec")
            if d:
                out.append(dict(rule="repo_rate", shape="economy", type="percent", key="repo" + it["date"][:7], fact=fact_for(it, s, v),
                                stem_en=f"At what level did the RBI set the policy repo rate in its {month_en(it['date'])} monetary policy?",
                                stem_hi=f"{month_hi(it['date'])} की मौद्रिक नीति में RBI ने नीतिगत रेपो दर किस स्तर पर रखी?",
                                ans_en=v + "%", ans_hi=v + "%", opts_en=[x + "%" for x in d], opts_hi=[x + "%" for x in d]))
            break
    for s in ss:
        m = re.search(rf"(?:CPI|[Cc]onsumer [Pp]rice [Ii]ndex|[Rr]etail)[^.]{{0,50}}?inflation(?:\s+rate)?\s+(?:for|in)\s+(?:the month of\s+)?"
                      rf"(?P<mo>{mon})(?:\s+(?P<y>20\d\d))?\s+(?:\w+\s+){{0,2}}?(?:stood at|was|is|rose to|eased to|declined to|increased to|"
                      rf"came in at|at|fell to|dropped to|accelerated to|moderated to)\s+(?P<v>\d{{1,2}}\.\d{{1,2}})\s?(?:per\s?cent|%)", s)
        if not m:
            m = re.search(rf"(?:CPI|[Cc]onsumer [Pp]rice [Ii]ndex|[Rr]etail)[^.]{{0,40}}?inflation\s+(?:\w+\s+){{0,3}}?(?:at|to)\s+(?P<v>\d{{1,2}}\.\d{{1,2}})\s?"
                          rf"(?:per\s?cent|%)\s+in\s+(?P<mo>{mon})(?:\s+(?P<y>20\d\d))?", s)
        if not m or re.search(r"\b(?:rural|urban|food)\s+inflation\b", s[:m.start("v")][-60:], re.I):
            continue
        v, mo = m.group("v"), m.group("mo")
        y = m.group("y") or (it["date"][:4] if MONTHS_EN.index(mo) + 1 <= int(it["date"][5:7]) else str(int(it["date"][:4]) - 1))
        d = number_distractors(v, it["sid"] + "cpi", "dec")
        if d:
            out.append(dict(rule="cpi_inflation", shape="economy", type="percent", key=f"cpi{mo}{y}", fact=fact_for(it, s, v),
                            stem_en=f"What was India's CPI-based retail inflation for {mo} {y}?",
                            stem_hi=f"{MONTHS_HI[MONTHS_EN.index(mo)]} {y} में भारत की CPI आधारित खुदरा मुद्रास्फीति कितनी रही?",
                            ans_en=v + "%", ans_hi=v + "%", opts_en=[x + "%" for x in d], opts_hi=[x + "%" for x in d]))
        break
    for s in ss:
        m = re.search(r"(?:GDP|[Gg]ross [Dd]omestic [Pp]roduct)[^.]{0,40}?(?:grew|growth(?:\s+rate)?(?:\s+(?:was|stood at|of|at))?|expanded)\s+(?:by\s+|at\s+)?"
                      r"(?P<v>\d{1,2}\.\d)\s?(?:per\s?cent|%)\s+in\s+(?:the\s+)?(?P<q>(?:first|second|third|fourth)\s+quarter|Q[1-4])"
                      r"(?:\s+\(\w+\))?(?:\s+of)?\s*(?:the\s+)?(?:FY\s?|[Ff]inancial [Yy]ear\s+)?(?P<fy>20\d\d-\d\d)?", s)
        if not m:
            m = re.search(r"(?P<v>\d{1,2}\.\d)\s?(?:per\s?cent|%)\s+(?:real\s+)?GDP growth\s+(?:rate\s+)?(?:in|for)\s+(?:the\s+)?"
                          r"(?P<q>(?:first|second|third|fourth)\s+quarter|Q[1-4])\s+(?:of\s+)?(?:the\s+)?(?:FY\s?|[Ff]inancial [Yy]ear\s+)?(?P<fy>20\d\d-\d\d)", s)
        if not m or re.search(r"\b(?:projected|projection|forecast|estimate[sd]? to|expected)\b", s, re.I):
            continue
        v, q, fy = m.group("v"), m.group("q"), m.group("fy") or ""
        if not fy:
            break
        d = number_distractors(v, it["sid"] + "gdp", "dec")
        if d:
            qn = {"first": "first", "second": "second", "third": "third", "fourth": "fourth", "Q1": "first", "Q2": "second",
                  "Q3": "third", "Q4": "fourth"}[q.split()[0]]
            q_hi = {"first": "पहली", "second": "दूसरी", "third": "तीसरी", "fourth": "चौथी"}[qn]
            out.append(dict(rule="gdp_growth", shape="economy", type="percent", key=f"gdp{qn}{fy}", fact=fact_for(it, s, v),
                            stem_en=f"What was India's GDP growth rate in the {qn} quarter of {fy}?",
                            stem_hi=f"{fy} की {q_hi} तिमाही में भारत की GDP वृद्धि दर कितनी रही?",
                            ans_en=v + "%", ans_hi=v + "%", opts_en=[x + "%" for x in d], opts_hi=[x + "%" for x in d]))
        break
    return out


@rule
def r_cabinet_outlay(it, bank):
    """'Cabinet approves X ... with an outlay of Rs 23,731 crore' -> amount question."""
    title = clean(it.get("title_en", ""))
    if not re.search(r"\b(?:Cabinet|CCEA)\b.{0,20}\bapprov", title):
        return []
    for s in sents(it, 2):
        m = re.search(r"(?:total\s+)?(?:financial\s+)?(?:budgetary\s+)?(?:outlay|cost|corpus|allocation|expenditure)\s+of\s+(?:about\s+|around\s+|over\s+)?"
                      r"(?:Rs\.?|₹|INR)\s?(?P<v>\d{1,3}(?:,\d{2,3})*(?:\.\d+)?)\s*(?P<u>crore|lakh crore)", s)
        if not m:
            continue
        name = re.sub(r"^(?:Union\s+)?Cabinet(?:\s+Committee on Economic Affairs)?\s+(?:\(CCEA\)\s+)?approves\s+(?:the\s+)?", "", title, flags=re.I)
        name = re.split(r",?\s+(?:with|at|worth|for an?|for the|to)\s+(?:a\s+|an\s+)?(?:total\s+|combined\s+|estimated\s+|financial\s+)*(?:outlay|cost|Rs|₹)", name)[0].strip(" ,.")
        name = re.sub(r"^(?:Rs\.?\s?|₹\s?)[\d,.]+\s*(?:lakh\s+)?crore\s+", "", name).strip(" ,.")
        name = re.split(r"\s+[-–—:]\s+", name)[0].replace("“", "").replace("”", "").replace('"', "").strip(" ,.")
        name = re.sub(r"^'([^']+)'", r"\1", name).strip(" ,.")
        name = re.sub(r"^(?:the\s+)?(?:proposal\s+(?:of|for)\s+)?", "", name, flags=re.I)
        # a headline tail is not part of the name: 'X, expands disability pension eligibility', 'X to boost ...'
        name = re.split(r",\s+(?=[a-z]+s\b)|\s+to\s+(?:boost|strengthen|enhance|promote|improve|accelerate|support|transform|ensure)\b", name)[0].strip(" ,.")
        if re.search(r"\d[\d,]*\s*(?:lakh\s+)?crore|Rs\.?\s?\d|₹|:|\b(?:Moves|Delivers|Gets|Boosts?|Paves|Set to)\b", name):
            continue
        if len(name) < 8 or len(name) > 120 or re.search(r"\b(?:and|&)\b.*\b(?:and|&)\b", name):
            continue
        if re.match(r"(?:Cabinet|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|Several|Multiple|\d+)\b", name, re.I) or \
                re.search(r"\bprojects\b", name, re.I):
            continue    # 'Four railway multitracking projects': no single named decision
        raw, unit = m.group("v"), m.group("u")
        d = amount_distractors(raw, it["sid"] + "co")
        if not d:
            return []
        unit_hi = {"crore": "करोड़", "lakh crore": "लाख करोड़"}[unit]
        name = name[0].upper() + name[1:]
        return [dict(rule="cabinet_outlay", shape="scheme", type="amount", key=name, fact=fact_for(it, s, raw),
                     stem_en=f"In {month_en(it['date'])}, the Union Cabinet approved '{name}' with an outlay of about how much?",
                     stem_hi=f"{month_hi(it['date'])} में केंद्रीय मंत्रिमंडल ने '{name}' को लगभग कितने परिव्यय के साथ मंज़ूरी दी?",
                     ans_en=f"₹{raw} {unit}", ans_hi=f"₹{raw} {unit_hi}", opts_en=[f"₹{x} {unit}" for x in d],
                     opts_hi=[f"₹{x} {unit_hi}" for x in d])]
    return []


LEADER = r"(?P<role>President|Prime Minister|PM|King|Queen|Chancellor|Emir|Crown Prince|Foreign Minister|Vice President|Defence Minister)"
ROLE_HI = {"President": "राष्ट्रपति", "Prime Minister": "प्रधानमंत्री", "King": "राजा", "Queen": "रानी", "Chancellor": "चांसलर",
           "Emir": "अमीर", "Crown Prince": "युवराज", "Foreign Minister": "विदेश मंत्री", "Vice President": "उपराष्ट्रपति",
           "Defence Minister": "रक्षा मंत्री"}


@rule
def r_leader_country(it, bank):
    """'Swiss President Guy Parmelin' / 'X elected President of Peru' -> which country."""
    ss = sents(it, 3)
    for s in ss:
        m = re.search(rf"(?P<p>{NAME})\s+(?:has\s+been\s+|was\s+|is\s+)?(?P<v>elected|re-elected|sworn in|takes oath|took oath|wins?|won)\s+"
                      rf"(?:as\s+)?(?:the\s+)?(?:new\s+)?(?:\w+\s+)?(?P<role>President|Prime Minister)\s+of\s+(?:the\s+)?(?P<c>[A-Z][a-z]+(?: [A-Z][a-z]+)?)", s)
        if m and not re.search(r"\b(?:Vice|Deputy|party|Party|Club|Federation|Association|Council|Assembly|Committee|Board|Union)\b", s[m.start("role") - 12:m.end("c") + 12]):
            country = COUNTRY_NAMES.get(m.group("c").lower())
            person = best_person(m.group("p")) or ""
            if country and country != "India" and is_person(person) and len(foreign_countries(s)) == 1:
                d = geo_distractors("country", country, it["sid"] + "le", whole(it, 4))
                if d:
                    disp, role = display_person(person), m.group("role")
                    v = "was sworn in as" if "sworn" in m.group("v") or "oath" in m.group("v") else "was elected"
                    return [dict(rule="leader_elected", shape="leader", type="country", key=f"{role} of {country} {it['date'][:7]}",
                                 fact=fact_for(it, s, person.split()[-1]),
                                 stem_en=f"{disp} {v} {role} of which country in {month_en(it['date'])}?",
                                 stem_hi=(f"{month_hi(it['date'])} में {{hi:{disp}}} ने किस देश के {ROLE_HI[role]} के रूप में शपथ ली?"
                                          if "sworn" in v else f"{month_hi(it['date'])} में {{hi:{disp}}} किस देश के {ROLE_HI[role]} चुने गए?"),
                                 ans_en=country, ans_hi=COUNTRIES.get(country), opts_en=d, opts_hi=[COUNTRIES[x] for x in d])]
    for s in ss[1:]:  # body only: Title Case headlines glue verbs onto names
        if not re.search(r"\b(?:visit|talks|call(?:s|ed)? on|meets|met|arrive[sd]?|summit|bilateral|telephone|conversation)\b", s, re.I):
            continue
        m = re.search(rf"(?<!Deputy )(?<!Vice )(?<!Former )(?<!former )(?<!Acting )(?<!deputy )(?<!then )(?<!Then )(?<!late )(?<!ex-)(?:(?P<c1>[A-Z][a-z]+(?: [A-Z][a-z]+)?)(?:’s|'s)?\s+{LEADER}\s+(?P<p>{NAME})|{LEADER.replace('role', 'role2')}\s+of\s+(?:the\s+)?(?P<c2>[A-Z][a-z]+(?: [A-Z][a-z]+)?),?\s+(?P<p2>{NAME}))", s)
        if not m:
            continue
        if re.search(r"\b(?:Deputy|Vice|Former|former|Acting|ex-|First|then|Then|late|Late|outgoing|Outgoing|erstwhile)\s*(?:[A-Z][a-z]+\s+){0,3}$", s[:m.start("role") if m.group("role") else m.start("role2")]):
            continue
        cname = m.group("c1") or m.group("c2")
        country = COUNTRY_NAMES.get((cname or "").lower())
        raw = re.sub(r"(?:’s|'s)$", "", strip_honorific(m.group("p") or m.group("p2")))
        person = best_person(raw) or ""
        if person != raw or display_person(person) in HISTORIC_PERSONS:
            continue    # 'the King of Bhutan, Prime Minister Tshering Tobgay': the name belongs to another title
        if m.group("c1") and re.search(r"\b(?:to|in|from|with|and|of|for|at|on)\s*$", s[:m.start("c1")]):
            continue    # 'Visit to Canada Prime Minister Narendra Modi': a headline glued to the next sentence
        role = m.group("role") or m.group("role2")
        if not country or country == "India" or not is_person(person) or country.lower() in person.lower():
            continue
        if len(foreign_countries(s)) > 1:
            continue
        role = {"PM": "Prime Minister"}.get(role, role)
        d = geo_distractors("country", country, it["sid"] + "lc", whole(it, 4))
        if not d:
            return []
        disp = display_person(person)
        return [dict(rule="leader_country", shape="leader", type="country", key=f"{role} of {country}", fact=fact_for(it, s, person.split()[-1]),
                     stem_en=f"{disp}, who was in the news in {month_en(it['date'])}, is the {role} of which country?",
                     stem_hi=f"{month_hi(it['date'])} में समाचारों में रहे {{hi:{disp}}} किस देश के {ROLE_HI[role]} हैं?",
                     ans_en=country, ans_hi=COUNTRIES.get(country), opts_en=d, opts_hi=[COUNTRIES[x] for x in d])]
    return []


# ------------------------------------------------------------------------------------------------
# Question building: options, Hindi side, final checks
# ------------------------------------------------------------------------------------------------
def resolve_hi(bank, name, it):
    """Hindi spelling of a person: from the verified bank, else copied from the official Hindi text."""
    if name in bank.hi:
        return bank.hi[name]
    h = hindi_name(name, it.get("_hi_all") or hindi_text(it))
    return display_hi(h) if h else None


def fill_hi(stem_hi, bank, it):
    return re.sub(r"\{hi:([^}]+)\}", lambda m: resolve_hi(bank, m.group(1), it) or m.group(1), stem_hi)


def build_q(it, spec, bank):
    spec = dict(spec)
    if spec["type"] == "person":
        p = spec["person"]
        ans = display_person(spec["ans_en"])
        ans_hi = resolve_hi(bank, ans, it)
        role = bank.role_of(strip_honorific(spec["ans_en"])) or p["role"]
        d = person_distractors(bank, ans, role, it["sid"] + spec["rule"], p.get("text", ""), p.get("sport"), p.get("gender"),
                               need_hi=bool(ans_hi))
        if not d:
            return None
        d_hi = [bank.hi.get(x) for x in d]
        spec.update(ans_en=ans, opts_en=d, role=role)
        if ans_hi and all(d_hi):
            spec.update(ans_hi=ans_hi, opts_hi=d_hi)
        else:
            spec.update(ans_hi=ans, opts_hi=list(d))      # all four in Latin letters: none stands out
            ans_hi = None
        spec["_ans_hi_found"] = ans_hi
    opts_en = [spec["ans_en"]] + list(spec["opts_en"])
    hi_ok = spec.get("ans_hi") and spec.get("opts_hi") and all(spec["opts_hi"]) and len(spec["opts_hi"]) == 3
    opts_hi = [spec["ans_hi"]] + list(spec["opts_hi"]) if hi_ok else list(opts_en)
    stem_en, stem_hi = spec["stem_en"], fill_hi(spec["stem_hi"], bank, it)
    # Final gate: 4 distinct options, none inside another, none given away by the stem, sane length.
    keys = [norm(o) for o in opts_en]
    if len(set(keys)) != 4 or any(not k for k in keys) or len({norm(o) for o in opts_hi}) != 4:
        return None
    if any(a != b and (" " + a + " ") in (" " + b + " ") for a in keys for b in keys):
        return None
    if any(len(k) > 3 and (" " + k + " ") in (" " + norm(stem_en) + " ") for k in keys):
        return None
    if spec["type"] in ("country", "state", "ut", "icity", "fcity"):
        low = norm(stem_en)
        if any(len(w) > 3 and w in low for w in norm(spec["ans_en"]).split()) or spec["ans_en"] in foreign_countries(stem_en):
            return None   # 'L70 guns for Lankan Air Force' gives away Sri Lanka
    if len(stem_en) > 260 or len(stem_hi) > 300:
        return None
    r = rng(it["sid"] + spec["rule"] + "order")
    order = [0, 1, 2, 3]
    for i in range(3, 0, -1):
        j = r(i + 1)
        order[i], order[j] = order[j], order[i]
    fact_en = spec.get("fact") or it["fact_en"]
    fact_hi = it.get("fact_hi") or ""
    x_en = f"{fact_en} (Source: {it['src_name']}, {it['date']})"
    x_hi = f"सही उत्तर: {opts_hi[0]}। {fact_hi} (स्रोत: {it['src_name_hi']}, {it['date']})".replace("  ", " ")
    out = base_item(it, "q", spec["shape"], spec["rule"], spec.get("key", ""), fact_en,
                    fact_hi or f"{stem_hi.rstrip('?:')} — {opts_hi[0]}")
    out.update({"ans": spec["ans_en"], "ans_type": spec["type"], "ans_role": spec.get("role", ""),
                "q": {"a": order.index(0),
                      "en": {"q": stem_en, "o": [opts_en[k] for k in order], "x": x_en},
                      "hi": {"q": stem_hi, "o": [opts_hi[k] for k in order], "x": x_hi.strip()}}})
    if spec["type"] == "person":
        if spec.get("_ans_hi_found"):
            out["ans_hi"] = spec["_ans_hi_found"]
        if spec["person"].get("sport"):
            out["sport"] = spec["person"]["sport"]
        if spec["person"].get("gender"):
            out["gender"] = spec["person"]["gender"]
    return out


def base_item(it, kind, shape, rule_id, key, fact_en, fact_hi):
    sid = it["sid"]
    return {"id": hashlib.sha1(f"{sid}|{rule_id}|{norm(key)}".encode()).hexdigest()[:12], "date": it["date"],
            "cat": SHAPE_CAT.get(shape, shape), "kind": kind, "auto": True, "rule": rule_id, "shape": shape, "sid": sid,
            "title": clean(it.get("title_en", "")), "key": key, "fact_en": fact_en, "fact_hi": fact_hi,
            "src": it.get("url_en", ""), "src_hi": it.get("url_hi", ""), "src_name": it.get("src_name", "")}


def build_fact(it, cat):
    fe = it.get("fact_en") or clean(it.get("title_en", ""))
    title = clean(it.get("title_en", ""))
    if title and len(fe) < 60:
        fe = title
    return base_item(it, "fact", CAT_SHAPE.get(cat, cat), "fact_" + cat, title[:60], fe, it.get("fact_hi") or clean(it.get("title_hi", "")))


# ------------------------------------------------------------------------------------------------
# Is it exam news? (topic words copied from fetch_news.py, plus signals learnt from papers and coaching picks)
# ------------------------------------------------------------------------------------------------
TOPICS = [
    ("deaths", r"passe[sd] away|demise|dies at|died at|is no more|breathes? (?:his|her) last|condol\w*|obituary"),
    ("awards", r"award\w*|honou?r(?:ed)?|padma|bharat ratna|prize|puraskar|laureate|conferred|crowned|Miss (?:Universe|World|India)"),
    ("appointments", r"appointed|appointment of|takes charge|took charge|assumes? (?:charge|office)|sworn in|new chief|"
                     r"chairman|chairperson|director general|chief of|governor|chief justice|elected (?:as|unopposed)|named (?:as|new)|"
                     r"re-?elected|takes over as|took over as|nominated as"),
    ("sports", r"championships?|olympi\w+|paralympi\w+|world cup|cup|tournament|gold|silver|bronze|khelo india|world record|chess|"
               r"grand ?master|grand prix|formula one|f1|title|medal\w*|trophy|masters|open|beats?|defeats?|clinch\w*|wins?|won|"
               r"cricket|hockey|football|badminton|wrestl\w+|boxing|shoot\w+|archery|athletics|javelin"),
    ("science", r"isro|satellite|launch vehicle|pslv|gslv|lvm3|sslv|gaganyaan|chandrayaan|aditya|space station|spacecraft|"
                r"space mission|rocket|telescope|nasa|rover|reactor|criticality|vaccine|genome|supercomputer|quantum|semiconductor|"
                r"indigenous(?:ly)? (?:built|developed)|first-ever|maiden|missile|test-fired|flight-tested|drdo"),
    ("defence", r"exercise|joint military|naval|navy|army|air force|iaf|warship|commissioned|frigate|submarine|corvette|"
                r"coast guard|border roads"),
    ("reports", r"index|ranking|ranked|ranks?|annual report|global report|report|survey|indicator|sdg"),
    ("summits", r"summit|mou|memorandum of understanding|agreement|bilateral|g20|brics|sco|quad|asean|conference of parties|"
                r"cop\d*|signed|signs|treaty|pact|state visit|plenary|chairship|presidency|elected to|joins|membership"),
    ("days", r"day 20\d\d|international day|world day|national day|diwas|divas|jayanti|observed|celebrates|"
             r"(?:world|international|national)\s+[\w’' -]{2,30}\s+(?:week|month)|awareness week|week 20\d\d|saptah|pakhwada|"
             r"(?:world|international|national)\s+[\w’' -]{2,40}\s+day"),
    ("books", r"book|authored|author|released the book|novel|memoir|autobiography"),
    ("economy", r"rbi|reserve bank|gdp|inflation|repo rate|fiscal deficit|gst|budget|exports?|imports?|foreign exchange|forex|"
                r"monetary policy|growth rate|fta|free trade|cepa|fdi|credit rating|unemployment|pmi|iip|tariff|"
                r"cabinet approves|ccea|crore"),
    ("schemes", r"bill|amendment|act,? 20\d\d|ordinance|passes|passed|scheme|yojana|yojna|mission|abhiyan|abhiyaan|programme launched|launch(?:es|ed)?|portal|pradhan mantri|"
                r"initiative|cabinet approves|unveil\w*|policy"),
    ("states", r"ramsar|unesco|world heritage|gi tag|geographical indication|tiger reserve|biosphere|wetland|national park|"
               r"wildlife sanctuary|cyclone|landfall|literate|literacy|statehood|first state|first district|first ut|"
               r"india(?:’s|'s) (?:first|largest|biggest|highest|longest|tallest)|world(?:’s|'s) (?:first|largest|biggest|highest|"
               r"longest|tallest)|guinness"),
]
TOPIC_RX = [(c, re.compile(r"(?<![a-z0-9])(?:" + rx + r")(?![a-z0-9])", re.I)) for c, rx in TOPICS]
MINISTRY_CAT = {"Ministry of Defence": "defence", "Department of Space": "science", "Ministry of Youth Affairs and Sports": "sports",
                "Ministry of External Affairs": "summits", "Ministry of Finance": "economy", "Ministry of Commerce and Industry": "economy",
                "Ministry of Personnel, Public Grievances & Pensions": "appointments", "Ministry of Statistics & Programme Implementation": "economy"}
CAT_SHAPE = {v: k for k, v in SHAPE_CAT.items()}
CAT_SHAPE.update({"defence": "exercise", "summits": "summit", "states": "state", "science": "science", "reports": "rank"})
SKIP_TITLE = re.compile(
    r"\b(?:tender|recruitment|vacanc\w+|walk-in|photo(?:graph)?s?|suo motu|courtesy call|review meeting|reviews? (?:progress|the)|"
    r"chairs? (?:a |the )?meeting|chaired a meeting|question in (?:lok|rajya) sabha|written reply|in (?:lok|rajya) sabha|"
    r"sensex|nifty|shares|stocks|gold,? silver prices|rupee (?:opens|closes|settles)|weather|rainfall|heatwave|cold wave|fog|"
    r"drone attack|killed|arrested|seized|busts?|accident|fire breaks|encounter|terrorists?|militants?|stock market|fuel prices|"
    r"bullion|ipo|cyber fraud|congratulat\w+|greets|greetings|wishes|condoles|pays? (?:tribute|homage)|bows|salutes|"
    r"text of|transcript|statement by|media briefing|press conference|curtain raiser|to visit|will visit|"
    r"interacts|interaction|addresses|address(?:ed)? (?:the|a)|says|said|urges|stresses|emphasi[sz]es|calls for|lauds|"
    r"highlights|appeals|asks|directs|reviews|visits|visited|meets|met with|calls on|called on|graces|attends|"
    r"participates|holds talks with|deliberates|webinar|workshop|training programme|orientation|awareness|quiz|essay|"
    r"rally|cleanliness drive|swachhata|yoga session|celebrated in|organi[sz]es|organi[sz]ed|week-long|fortnight|"
    r"live updates|highlights:|explained|explainer|opinion|editorial|weekly|roundup|top news|news bulletin)\b", re.I)
KEEP_ANYWAY = re.compile(r"\b(?:appointed|sworn in|takes charge|elected|passe[sd] away|demise|wins?|won|gold|silver|bronze|"
                         r"award\w*|conferred|launch(?:es|ed)|signs?|signed|mou|exercise|ranked|index|record|first|"
                         r"commissioned|approves|ramsar|gi tag|heritage|theme|achiev\w+|literacy|literate|declared|passes|passed|"
                         r"bill|crown\w*|title)\b", re.I)


SPORT_STRONG = re.compile(r"\b(?:gold|silver|bronze)(?: medal)?\b.*\b(?:wins?|won|clinch\w*|bags?|bagged|secures?|claims?)\b|"
                          r"\b(?:wins?|won|clinch\w*|bags?|bagged|secures?|claims?|lifts?|retains?)\b.*\b(?:gold|silver|bronze|medals?|title|trophy|"
                          r"crown|championship|cup)\b|\bmedal (?:tally|table)\b|\b(?:tops?|haul|tally)\b.*\bmedals?\b|\bmedals?\b.*\b(?:tops?|haul|tally)\b|"
                          r"\bof the Year\b|\bPlayer of\b|\bgrandmaster\b|\bworld record\b|\bnational record\b|\bchampions?\b", re.I)
SPORT_NOISE = re.compile(r"\b(?:semi-?finals?|quarter-?finals?|pre-quarter|enters?|reach(?:es)?|advances?|moves? into|draw|drawn|warm-up|preview|"
                         r"squad|jerseys?|to face|to play|vs\.?|v/s|abandoned|rain|wickets?|innings|bowl(?:s|ed)? out|series lead|"
                         r"prices?|smuggl\w*|bullion|jewell?ery|hallmark\w*)\b", re.I)
INDIA_CTX = re.compile(r"\b(?:India|Indian|Indians|Bharat|PM Modi|" + STATES_RX + r")\b")
MAJOR_EVENT = re.compile(r"\b(?:Olympics?|Paralympics?|World Cup|World Championships?|Grand Slam|Wimbledon|US Open|French Open|"
                         r"Australian Open|Davis Cup|Formula One|F1|Grand Prix|Ballon d|FIFA|Asian Games|Commonwealth Games|"
                         r"Tour de France|Miss Universe|Miss World|Champions League|Euro 20\d\d|Copa)\b")
WORLD_STRONG = re.compile(r"\b(?:elected|sworn|appointed|summit|award|prize|index|report|ranking|passes away|passed away|dies|died|"
                          r"launch\w*|first|record|treaty|agreement|accord|declaration|chair|presidency|joins|member|Nobel|Booker|"
                          r"Olympics?|World Cup|champion\w*|title|crown|clinch\w*|wins?|won)\b", re.I)


def exam_category(it):
    """ca.json category for an exam-worthy item, else None."""
    title = clean(it.get("title_en", ""))
    if not title:
        return None
    cat = _exam_category(it, title)
    if cat == "sports" and (SPORT_NOISE.search(title) and not SPORT_STRONG.search(title) or
                            not (INDIA_CTX.search(title) or MAJOR_EVENT.search(title))):
        return None
    if cat and foreign_countries(title) and not INDIA_CTX.search(title) and not WORLD_STRONG.search(title):
        return None        # foreign news without an exam angle
    return cat


def _exam_category(it, title):
    if SKIP_TITLE.search(title) and not KEEP_ANYWAY.search(title):
        return None
    if re.search(r"\b(?:Lok Sabha|Rajya Sabha)\b", title) and re.search(r"\b(?:reply|question|informs|informed)\b", title, re.I) and \
            not re.search(r"\bBill\b", title):
        return None
    lead = clean(it.get("lead_en", ""))[:300]
    hits_t = [c for c, rx in TOPIC_RX if rx.search(title)]
    if hits_t:
        mc = MINISTRY_CAT.get(it.get("ministry", ""))
        return mc if mc in hits_t else hits_t[0]
    hits_l = [c for c, rx in TOPIC_RX if rx.search(lead)]
    strong = [c for c in hits_l if c in ("deaths", "appointments", "awards", "states", "days")]
    return strong[0] if strong else None


STRONG_TITLE = re.compile(r"\b(appoint\w*|takes charge|took charge|assumes charge|sworn|award|prize|puraskar|conferred|"
                          r"exercise|index|rank(?:ed|s)?|report|first|largest|launch(?:es|ed)?|unveil\w*|mou|agreement|"
                          r"pact|summit|day|diwas|mission|isro|satellite|gold|silver|bronze|medal|wins|won|title|"
                          r"championship|cup|trophy|approves|approved|inaugurat\w*|commission(?:s|ed)|declared|"
                          r"ramsar|unesco|heritage|record|book|passes away|passed away|repo|inflation|gdp|"
                          r"yojana|abhiyan|scheme|portal|policy|treaty|signs|signed|champion\w*|crowned|demise|retire\w*|"
                          r"elected|grandmaster|world cup|grand prix|landfall|cyclone|fta|criticality|maiden|gi tag|"
                          r"inaugural|first-ever|highest|biggest|youngest|theme|test-fired|flight-tested)\b", re.I)
WEAK_TITLE = re.compile(r"\b(reviews?|addresses|interacts|chairs|attends|lauds|highlights|emphasi[sz]es|urges|says|stresses|"
                        r"recalls|remembers|extends|expresses|felicitat\w*|participates|visit\w*|meeting|discuss\w*|"
                        r"calls for|underlines|asks|stakeholder|consultation|outreach|camp|drive|awareness|programme on|"
                        r"workshop|seminar|webinar|conclave|session)\b", re.I)


def fact_score(it, nsrc=1):
    title = clean(it.get("title_en", ""))
    s = 1 + (2 if STRONG_TITLE.search(title) else 0) + (1 if re.search(r"\d", title) else 0)
    if WEAK_TITLE.search(title) and not KEEP_ANYWAY.search(title):
        s -= 3
    s += min(2, nsrc - 1)                          # covered by several official sources = bigger news
    if it.get("cat") in ("deaths", "appointments", "awards", "sports", "days", "states", "reports"):
        s += 1
    return s


# ------------------------------------------------------------------------------------------------
# Same story from several sources -> one cluster
# ------------------------------------------------------------------------------------------------
STOP = set("""with from that this have been will their which after over into under about also more than were they them
amid says said india indian india’s india's govt government union minister ministry national state first today held
year years during between other among towards along new day""".split())
SRC_ORDER = {"pib": 0, "air": 1, "dd": 2}


def words_of(it):
    t = norm(clean(it.get("title_en", "")))
    return {w for w in t.split() if len(w) > 3 and w not in STOP}


def cluster(items):
    by_day = {}
    clusters = []
    for it in sorted(items, key=lambda x: (x["date"], SRC_ORDER.get(x["src"], 9), x["sid"])):
        w, an = words_of(it), S.anchors(clean(it.get("title_en", "")) + " " + clean(it.get("lead_en", ""))[:300])
        d0 = dt.date.fromisoformat(it["date"])
        best, bs = None, 0.0
        for k in range(-2, 1):
            for c in by_day.get((d0 + dt.timedelta(days=k)).isoformat(), []):
                if any(m["src"] == it["src"] for m in c["m"]) and it["src"] == "pib":
                    continue  # two PIB releases are two stories
                inter = len(w & c["w"])
                j = inter / max(1, len(w | c["w"]))
                a = len(an & c["an"])
                score = j + 0.15 * a
                if (j >= 0.45 or (j >= 0.25 and a >= 2) or (inter >= 4 and j >= 0.3)) and score > bs:
                    best, bs = c, score
        if best:
            best["m"].append(it)
            best["w"] |= w
            best["an"] |= an
        else:
            c = {"m": [it], "w": set(w), "an": set(an)}
            clusters.append(c)
            by_day.setdefault(it["date"], []).append(c)
    return clusters


# ------------------------------------------------------------------------------------------------
# De-duplication keys (the same fact is asked once, whatever the spelling)
# ------------------------------------------------------------------------------------------------
KEY_STOP = {"the", "of", "and", "in", "for", "to", "at", "new", "next", "india", "indian", "india’s", "s", "union", "government"}


def q_keys(shape, ans, key, rule_id, date):
    key = re.sub(r"\([^)]*\)|['‘’“”\"]", " ", key or "")
    k = " ".join(w for w in norm(key).split() if w not in KEY_STOP and not re.fullmatch(r"\d+(?:st|nd|rd|th)|20\d\d", w))
    ks = [("k", rule_id, norm(ans), k[:40])]
    if rule_id in ("day_theme", "day_date"):
        ks.append(("d", rule_id, day_key(key), date[:4]))
    if rule_id == "day_theme":
        ks.append(("t", norm(ans)[:40]))
    if rule_id == "cabinet_outlay":
        ks.append(("o", norm(ans), date[:7]))
    if rule_id in ("site_state", "gi_tag_state"):
        ks.append(("g", rule_id, norm(ans), date[:7]))
    if rule_id in ("sports_medal", "sports_title"):
        ks.append(("m", (norm(ans).split() or [""])[-1], " ".join(k.split()[:3])))
    if rule_id in ("exercise_partner", "event_host", "rank_index", "report_org", "cabinet_outlay", "gi_tag_state", "site_state",
                   "sports_venue", "repo_rate", "cpi_inflation", "gdp_growth"):
        ks.append(("e", rule_id, k[:30], date[:7] if rule_id in ("exercise_partner", "event_host") else ""))
    if shape in ("appointment", "award", "sports", "book", "death"):
        last = norm(ans).split()[-1:] or [""]
        ks.append(("a", rule_id, last[0], k[:25]))   # same person + same post/award: once
    if rule_id == "appointment":
        ks.append(("p", k[:50], date[:7]))
    if rule_id in ("leader_country", "leader_elected"):
        ks.append(("l", norm(key)))
    return ks


def run_rules(it, bank):
    specs = []
    for fn in RULES:
        try:
            specs.extend(fn(it, bank) or [])
        except re.error:
            raise
        except Exception as e:  # one bad rule must never stop the daily job
            print("rule error", fn.__name__, it["sid"], repr(e), file=sys.stderr)
    return specs


def generate(items, bank, seen_sids, seen_q, recent=None, max_facts=MAX_FACTS_PER_DAY):
    """Normalised items -> new output entries (questions first, then must-read facts)."""
    out, per_day = [], {}
    recent = recent if recent is not None else []
    fresh = [it for it in items if it.get("date") and it["sid"] not in seen_sids]
    for it in fresh:
        it["cat"] = exam_category(it)
    for c in cluster(fresh):
        mem = c["m"]
        for it in mem:
            seen_sids.add(it["sid"])
        cats = [it["cat"] for it in mem if it.get("cat")]
        if not cats and all(SKIP_TITLE.search(clean(x.get("title_en", ""))) and not KEEP_ANYWAY.search(clean(x.get("title_en", "")))
                            for x in mem):
            continue
        hi_all = " ".join(hindi_text(x) for x in mem)
        results = []
        for it in mem:
            it["_hi_all"] = hi_all
            if True:   # a rule that fires is itself proof of an exam fact
                specs = run_rules(it, bank)
                if specs:
                    results.append((len(specs), it, specs))
        results.sort(key=lambda x: (-x[0], SRC_ORDER.get(x[1]["src"], 9), 0 if x[1].get("fact_hi") else 1))
        made, dup, used = 0, False, set()
        for _, it, specs in results:
            for sp in specs:
                if made >= 2 or sp["rule"] in used:
                    continue
                ks = q_keys(sp["shape"], sp["ans_en"], sp.get("key", ""), sp["rule"], it["date"])
                if any(k in seen_q for k in ks):
                    dup = True
                    continue
                q = build_q(it, sp, bank)
                if q:
                    seen_q.update(ks)
                    used.add(sp["rule"])
                    q["cat"] = SHAPE_CAT.get(sp["shape"], (cats or ["states"])[0])
                    q["also"] = [m["url_en"] for m in mem if m is not it and m.get("url_en")][:3]
                    out.append(q)
                    made += 1
                    if q["ans_type"] == "person":
                        bank.add_person(q["ans"], q.get("ans_role") or "gen", q.get("ans_hi"), q.get("sport"), q.get("gender"))
        rep = sorted(mem, key=lambda x: (0 if x.get("cat") else 1, SRC_ORDER.get(x["src"], 9), 0 if x.get("fact_hi") else 1,
                                         -len(x.get("lead_en", ""))))[0]
        k = words_of(rep) | c["w"]
        if made or dup:
            recent.append((rep["date"], k))
            continue
        if not cats:
            continue
        if is_future(rep) and not re.search(r"\b(?:to host|to be held)\b", rep.get("title_en", ""), re.I):
            continue
        d0 = dt.date.fromisoformat(rep["date"])
        if any(abs((dt.date.fromisoformat(d) - d0).days) <= 3 and len(k & w) / max(1, len(k | w)) >= 0.5 for d, w in recent[-600:]):
            continue
        sc = fact_score(rep, len({m["src"] for m in mem}))
        if sc < 1:
            continue
        recent.append((rep["date"], k))
        if not rep.get("fact_hi"):
            for m in mem:
                if m.get("fact_hi"):
                    rep = dict(rep, fact_hi=m["fact_hi"], url_hi=m.get("url_hi", ""))
                    break
        per_day.setdefault(rep["date"], []).append((sc, rep, rep.get("cat") or cats[0], mem))
    for d, lst in per_day.items():
        lst.sort(key=lambda x: (-x[0], SRC_ORDER.get(x[1]["src"], 9), x[1]["sid"]))
        for sc, rep, cat, mem in lst[:max_facts]:
            f = build_fact(rep, cat)
            f["also"] = [m["url_en"] for m in mem if m is not rep and m.get("url_en")][:3]
            out.append(f)
    return out


# ------------------------------------------------------------------------------------------------
# Hindi for News On AIR English items (a Hindi post with the same numbers / acronyms / names)
# ------------------------------------------------------------------------------------------------
TITLE_NAME = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2}\b")


def pair_air_hindi(air_en, air_hi):
    from ca_translit import skel_dev, skel_latin
    by_day = {}
    for h in air_hi:
        ht = h["title_hi"] + " " + h["lead_hi"]
        sk = {skel_dev(w) for w in re.findall(r"[ऀ-ॿ]+", ht)}
        by_day.setdefault(h["date"], []).append((S.anchors(ht), sk, ht, h))
    for e in air_en:
        ae = S.anchors(e["title_en"] + " " + e["lead_en"])
        names = [n for n in TITLE_NAME.findall(e["title_en"]) if not canon_place(n)[0]][:3]
        nsk = [[skel_latin(w) for w in n.split()] for n in names]
        best, score = None, 0
        for dd in (e["date"], (dt.date.fromisoformat(e["date"]) + dt.timedelta(days=1)).isoformat()):
            for ah, sk, ht, h in by_day.get(dd, []):
                sc = len(ae & ah)
                for n, ks in zip(names, nsk):
                    if any(len(k) >= 3 and k in sk for k in ks) and hindi_name(n, ht):
                        sc += 2
                if sc > score:
                    best, score = h, sc
        if best and score >= 2 and (not ae or score / (len(ae) + 2 * len(names)) >= 0.5):
            e["fact_hi"] = first_sentence(best["lead_hi"] or best["title_hi"])
            e["title_hi"] = best["title_hi"]
            e["lead_hi"] = best["lead_hi"]
            e["url_hi"] = best["url_hi"]


# ------------------------------------------------------------------------------------------------
# Live collection (the daily job). Every source fails soft: one site down never stops the run.
# ------------------------------------------------------------------------------------------------
def collect_live(news_path, days, seen_sids, use_pib=True, use_air=True, use_dd=True, today=None):
    today = today or dt.datetime.now(IST).date()
    http = S.Http(pause=0.4)
    items, log = [], {}
    span = [today - dt.timedelta(days=k) for k in range(days)]
    if use_pib:
        ids, blocked = {}, False
        for d in span:
            try:
                for prid, title, mini in S.pib_day_list(http, d):
                    ids.setdefault(prid, (title, mini, d.isoformat()))
            except urllib.error.HTTPError as e:
                print("PIB refused the request; PIB is skipped this run:", repr(e), file=sys.stderr)
                blocked = True    # PIB said no: respect it, do not keep asking
                break
            except Exception as e:
                print("PIB list not reachable for", d, repr(e), file=sys.stderr)
        for prid, title, mini, d in S.news_json_ids(news_path):
            ids.setdefault(prid, (title, mini, d))
        from_file = S.news_json_pib_items(news_path)
        n = n_file = 0
        for prid, (title, mini, d) in sorted(ids.items()):
            if "pib" + prid in seen_sids or (SKIP_TITLE.search(title) and not KEEP_ANYWAY.search(title)):
                continue
            if blocked:
                if prid in from_file:     # the page was read by fetch_news.py: use its copy, do not ask PIB again
                    items.append(from_file[prid])
                    n_file += 1
                continue
            try:
                pe = S.pib_parse_page(http.get(S.PIB_PAGE.format(id=prid, lang=1)))
                it = S.norm_pib(prid, pe, list_date=d)
                if exam_category(it) and it.get("hid"):
                    try:
                        S.add_pib_hindi(it, S.pib_parse_page(http.get(S.PIB_PAGE.format(id=it["hid"], lang=2))))
                    except Exception:
                        pass
                items.append(it)
                n += 1
            except urllib.error.HTTPError as e:
                print("PIB refused the request; PIB pages are skipped this run (news.json copies used):", repr(e), file=sys.stderr)
                blocked = True
                if prid in from_file:
                    items.append(from_file[prid])
                    n_file += 1
            except Exception as e:
                print("PIB page failed", prid, repr(e), file=sys.stderr)
                if prid in from_file:
                    items.append(from_file[prid])
                    n_file += 1
        log["pib"] = n + n_file
        log["pib_from_news_json"] = n_file
    if use_air:
        en, hi = [], []
        for d in span:
            for lang, bucket in (("en", en), ("hi", hi)):
                try:
                    bucket += [S.norm_air(p, lang) for p in S.air_day(http, d, lang)]
                except Exception as e:
                    print("News On AIR not reachable", d, lang, repr(e), file=sys.stderr)
        pair_air_hindi(en, hi)
        items += en
        log["air"] = len(en)
    if use_dd:
        n = 0
        for d in span:
            try:
                for x in S.dd_day(http, d):
                    for p in S.parse_dd_feed(x):
                        items.append(S.norm_dd(p))
                        n += 1
            except Exception as e:
                print("DD India not reachable", d, repr(e), file=sys.stderr)
        log["dd"] = n
    return items, log, http.count


# ------------------------------------------------------------------------------------------------
# Output file
# ------------------------------------------------------------------------------------------------
def load_out(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {"months": []}


def old_state(old, today):
    seen_sids, seen_q, recent = set(old.get("seen", {})), set(), []
    for m in old.get("months", []):
        for i in m.get("items", []):
            seen_sids.add(i["sid"])
            if i.get("kind") == "q":
                seen_q.update(q_keys(i.get("shape", ""), i.get("ans", ""), i.get("key", ""), i["rule"], i["date"]))
            recent.append((i["date"], {w for w in norm(i.get("title", "") or i.get("fact_en", "")).split() if len(w) > 3 and w not in STOP}))
    return seen_sids, seen_q, recent


def write_out(path, old, new_items, seen_sids_new, today=None):
    today = today or dt.datetime.now(IST).date()
    cutoff = f"{today.year - 1}-{today.month:02d}"
    allitems = {}
    for i in [i for m in old.get("months", []) for i in m.get("items", [])] + new_items:
        allitems.setdefault(i.get("id") or i["sid"] + i["rule"], i)
    months = {}
    for i in allitems.values():
        if i["date"][:7] >= cutoff:
            months.setdefault(i["date"][:7], []).append(i)
    seen = dict(old.get("seen", {}))
    for s in seen_sids_new:
        seen.setdefault(s, today.isoformat())
    lim = (today - dt.timedelta(days=10)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= lim}
    data = {"updated": old.get("updated"),
            "source": "Made by fixed rules (no AI) from official releases: PIB, News On AIR, DD India",
            "months": [{"month": m, "items": sorted(months[m], key=lambda x: (x["date"], x["kind"] == "q", x["id"]), reverse=True)}
                       for m in sorted(months, reverse=True)],
            "seen": dict(sorted(seen.items()))}
    changed = json.dumps(data["months"], sort_keys=True, ensure_ascii=False) != \
        json.dumps(old.get("months", []), sort_keys=True, ensure_ascii=False)
    if changed or not os.path.exists(path):
        data["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    return changed


# Small files the app downloads, so a phone never fetches the whole ca_auto.json (that file stays the bot's own state).
#   data/ca_auto_recent.json  last RECENT_DAYS days: every question + up to RECENT_FACTS_PER_DAY fact cards a day
#   data/ca_auto/YYYY-MM.json one file per month, every item (opened only when an older month is asked for)
SLICE_KEYS = ("date", "cat", "kind", "auto", "fact_en", "fact_hi", "src", "q")
RECENT_DAYS = 45
RECENT_FACTS_PER_DAY = 10


def _slim(item):
    return {k: item[k] for k in SLICE_KEYS if item.get(k) not in (None, "", [], {})}


def _dump_small(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_slices(path, recent_days=RECENT_DAYS, facts_per_day=RECENT_FACTS_PER_DAY):
    """Writes ca_auto_recent.json and ca_auto/YYYY-MM.json next to the ca_auto.json at `path`."""
    data = load_out(path)
    months = [m for m in data.get("months", []) if m.get("month") and m.get("items")]
    base = os.path.dirname(path) or "."
    month_dir = os.path.join(base, "ca_auto")
    index = []
    for m in months:
        items = [_slim(i) for i in m["items"]]
        nq = sum(1 for i in items if i.get("kind") == "q")
        index.append({"month": m["month"], "q": nq, "facts": len(items) - nq})
        _dump_small(os.path.join(month_dir, m["month"] + ".json"),
                    {"updated": data.get("updated"), "months": [{"month": m["month"], "items": items}]})
    keep = {m["month"] + ".json" for m in months}
    if os.path.isdir(month_dir):
        for f in os.listdir(month_dir):
            if re.fullmatch(r"\d{4}-\d{2}\.json", f) and f not in keep:
                os.remove(os.path.join(month_dir, f))
    dates = [i["date"] for m in months for i in m["items"] if i.get("date")]
    recent = []
    if dates:
        newest = dt.date.fromisoformat(max(dates))
        start = (newest - dt.timedelta(days=recent_days - 1)).isoformat()
        for m in months:
            facts_on = {}
            items = []
            for i in m["items"]:
                if i.get("date", "") < start:
                    continue
                if i.get("kind") == "fact":
                    facts_on.setdefault(i["date"], []).append(i)
                else:
                    items.append(_slim(i))
            for day, facts in facts_on.items():
                # facts with Hindi first, then the generator's own order
                picked = {id(f) for f in sorted(facts, key=lambda f: not f.get("fact_hi"))[:facts_per_day]}
                items += [_slim(f) for f in facts if id(f) in picked]
            if items:
                items.sort(key=lambda x: (x["date"], x.get("kind") == "q"), reverse=True)
                recent.append({"month": m["month"], "items": items})
        recent_from = start
    else:
        recent_from = None
    _dump_small(os.path.join(base, "ca_auto_recent.json"),
                {"updated": data.get("updated"), "source": data.get("source"), "from": recent_from,
                 "months": recent, "all_months": index})


def make_bank(content_dir, out_path, news_items=()):
    bank = Bank()
    for d in (content_dir, "data"):
        bank.learn_ca(os.path.join(d, "ca.json"))
        for f in ("pyq.json", "pyq_more.json"):
            bank.learn_pyq(os.path.join(d, f))
    bank.learn_ca(out_path)
    bank.learn_news(news_items)
    return bank


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--news", default="data/news.json")
    ap.add_argument("--out", default="data/ca_auto.json")
    ap.add_argument("--content", default="content")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--no-pib", action="store_true")
    ap.add_argument("--no-air", action="store_true")
    ap.add_argument("--no-dd", action="store_true")
    ap.add_argument("--slices-only", action="store_true", help="only rewrite the small app files from --out")
    a = ap.parse_args()
    if a.slices_only:
        write_slices(a.out)
        print(f"slices written next to {a.out}")
        return 0

    today = dt.datetime.now(IST).date()
    old = load_out(a.out)
    seen_sids, seen_q, recent = old_state(old, today)
    items, log, nreq = collect_live(a.news, a.days, seen_sids, not a.no_pib, not a.no_air, not a.no_dd, today)
    items = [i for i in items if i.get("date") and i["date"] <= today.isoformat()]
    bank = make_bank(a.content, a.out, items)
    before = set(seen_sids)
    new = generate(items, bank, seen_sids, seen_q, recent)
    changed = write_out(a.out, old, new, seen_sids - before, today)
    write_slices(a.out)
    nq = sum(1 for x in new if x["kind"] == "q")
    print(f"sources {log} ({nreq} requests); new questions {nq}, new fact cards {len(new) - nq}; "
          f"{'written' if changed else 'no change'}: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
