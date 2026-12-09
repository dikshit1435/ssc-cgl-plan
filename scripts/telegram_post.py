#!/usr/bin/env python3
"""Daily Telegram posts for the free SSC CGL study app (standard library only, no AI).

Post 1  5 current-affairs quiz polls (Bot API sendPoll, type=quiz), newest questions never posted before.
        Source: data/ca_auto.json when present, else data/ca.json (data/ca.json also tops up when
        ca_auto.json has fewer than 5 usable questions).
Post 2  One message "📰 Today's must-know news": top 5 items of data/news.json (English + Hindi) and the app link.

What was posted is kept in data/tg_posted.json (the workflow commits it), so nothing is sent twice.

Secrets (env): TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL (e.g. @sscplanfree). Missing -> prints a note, exits 0.

Usage:
  python3 scripts/telegram_post.py --dry-run     # print what would be posted, send nothing, change nothing
  python3 scripts/telegram_post.py               # post (skips when today's post is already done)
  python3 scripts/telegram_post.py --force       # post again today
Options: --data DIR (default data), --count N (default 5), --site-url URL
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import os
import sys
import time
import urllib.error
import urllib.request

SITE_URL = os.environ.get("SITE_URL") or "https://dikshit1435.github.io/ssc-cgl-plan/"
API = "https://api.telegram.org/bot{token}/{method}"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# Telegram limits (Bot API): poll question 1-300, option 1-100, explanation 0-200, message 4096
Q_MAX, OPT_MAX, X_MAX, MSG_MAX = 300, 100, 200, 4096
KEEP_IDS = 3000


# ------------------------------------------------------------------------------------------------
# Files
# ------------------------------------------------------------------------------------------------
def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def item_id(item):
    """Id from the English question text, so the same question in ca_auto.json and ca.json counts once."""
    q = (item.get("q") or {}).get("en", {}).get("q", "")
    return "q:" + hashlib.sha1(" ".join(q.lower().split()).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------
# Quiz polls
# ------------------------------------------------------------------------------------------------
def both(en, hi, limit, sep="\n"):
    """English + Hindi when it fits the limit, else English alone, else None."""
    en, hi = (en or "").strip(), (hi or "").strip()
    if not en:
        return None
    if hi and hi != en and len(en) + len(sep) + len(hi) <= limit:
        return en + sep + hi
    return en if len(en) <= limit else None


def make_poll(item):
    """Telegram-ready poll dict, or None when the item does not fit the limits."""
    q = item.get("q") or {}
    en, hi = q.get("en") or {}, q.get("hi") or {}
    opts_en = en.get("o") or []
    opts_hi = hi.get("o") or []
    a = q.get("a")
    if not isinstance(a, int) or not 2 <= len(opts_en) <= 10 or not 0 <= a < len(opts_en):
        return None
    question = both(en.get("q"), hi.get("q"), Q_MAX)
    if not question:
        return None
    options = []
    for i, o in enumerate(opts_en):
        text = both(str(o), str(opts_hi[i]) if i < len(opts_hi) else "", OPT_MAX, " / ")
        if not text:
            return None
        options.append(text)
    if len(set(options)) != len(options):
        return None
    explanation = ""
    if en.get("x"):
        explanation = both(en.get("x"), hi.get("x"), X_MAX)
        if explanation is None:
            return None              # Telegram would refuse it: skip the item, as the rules say
    return {"id": item_id(item), "date": item.get("date", ""), "question": question, "options": options,
            "correct_option_id": a, "explanation": explanation}


def ca_items(path, auto):
    data = read_json(path)
    if not data:
        return []
    items = []
    for m in data.get("months", []):
        for it in m.get("items", []):
            if auto and it.get("kind", "q") != "q":
                continue
            if it.get("q"):
                items.append(it)
    items.sort(key=lambda it: it.get("date", ""), reverse=True)   # newest first
    return items


def pick_polls(data_dir, posted, count):
    picked, seen, skipped = [], set(posted), 0
    sources = []
    auto = os.path.join(data_dir, "ca_auto.json")
    if os.path.exists(auto):
        sources.append(("ca_auto.json", ca_items(auto, True)))
    sources.append(("ca.json", ca_items(os.path.join(data_dir, "ca.json"), False)))
    for name, items in sources:
        for it in items:
            if len(picked) >= count:
                return picked, skipped
            iid = item_id(it)
            if iid in seen:
                continue
            poll = make_poll(it)
            if not poll:
                skipped += 1
                continue
            seen.add(iid)
            poll["source"] = name
            picked.append(poll)
    return picked, skipped


# ------------------------------------------------------------------------------------------------
# News message
# ------------------------------------------------------------------------------------------------
def cut(text, n):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def news_message(data_dir, count):
    news = read_json(os.path.join(data_dir, "news.json")) or {}
    items = []
    for day in news.get("days", []):                     # newest day first, then fill from older days
        for it in day.get("items", []):
            if it.get("title_en"):
                items.append(it)
        if len(items) >= count:
            break
    items = items[:count]
    if not items:
        return None
    today = dt.datetime.now(IST)
    lines = ["<b>📰 Today's must-know news</b> | <b>आज की ज़रूरी ख़बरें</b>",
             "<i>%s</i>" % today.strftime("%-d %b %Y"), ""]
    for k, it in enumerate(items, 1):
        en = html.escape(cut(it.get("title_en"), 220))
        link = it.get("url_en") or it.get("url_hi")
        if link:
            en = '<a href="%s">%s</a>' % (html.escape(link, quote=True), en)
        lines.append("%d. %s" % (k, en))
        if it.get("title_hi") and it.get("title_hi") != it.get("title_en"):
            lines.append("    %s" % html.escape(cut(it.get("title_hi"), 220)))
        lines.append("")
    lines.append("▶ Practise free — day-wise plan, tests, Hindi/English:")
    lines.append(html.escape(SITE_URL))
    text = "\n".join(lines)
    return text[:MSG_MAX]


# ------------------------------------------------------------------------------------------------
# Telegram
# ------------------------------------------------------------------------------------------------
def call(token, method, payload, tries=4):
    body = json.dumps(payload).encode("utf-8")
    for attempt in range(tries):
        req = urllib.request.Request(API.format(token=token, method=method), data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                res = json.load(e)
            except ValueError:
                res = {"ok": False, "description": "HTTP %d" % e.code}
        except (urllib.error.URLError, TimeoutError) as e:
            res = {"ok": False, "description": str(e)}
        if res.get("ok"):
            return res["result"]
        wait = (res.get("parameters") or {}).get("retry_after")
        if wait and attempt + 1 < tries:
            time.sleep(int(wait) + 1)
            continue
        if attempt + 1 < tries and not res.get("error_code") in (400, 401, 403, 404):
            time.sleep(3 * (attempt + 1))
            continue
        raise RuntimeError("%s failed: %s" % (method, res.get("description")))


# ------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print what would be posted; send and save nothing")
    ap.add_argument("--force", action="store_true", help="post even if today's post is already done")
    ap.add_argument("--data", default="data")
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--site-url")
    args = ap.parse_args()
    global SITE_URL
    if args.site_url:
        SITE_URL = args.site_url

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHANNEL", "").strip()
    if not args.dry_run and not (token and chat):
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHANNEL not set: nothing posted (see TELEGRAM_SETUP.md).")
        return 0

    state_path = os.path.join(args.data, "tg_posted.json")
    state = read_json(state_path, {}) or {}
    posted = state.get("quiz_ids", [])
    today = dt.datetime.now(IST).date().isoformat()
    if state.get("last_day") == today and not args.force and not args.dry_run:
        print("Already posted today (%s). Use --force to post again." % today)
        return 0

    polls, skipped = pick_polls(args.data, posted, args.count)
    message = news_message(args.data, 5)

    if args.dry_run:
        print("DRY RUN: nothing is sent. Channel: %s\n" % (chat or "(TELEGRAM_CHANNEL not set)"))
        print("== Post 1: %d quiz polls (skipped %d that break Telegram limits) ==" % (len(polls), skipped))
        for k, p in enumerate(polls, 1):
            print("\n[poll %d] id=%s date=%s from=%s" % (k, p["id"], p["date"], p["source"]))
            print("Q (%d chars): %s" % (len(p["question"]), p["question"]))
            for i, o in enumerate(p["options"]):
                print("  %s %s (%d)" % ("✔" if i == p["correct_option_id"] else "-", o, len(o)))
            print("Explanation (%d): %s" % (len(p["explanation"]), p["explanation"]))
        print("\n== Post 2: news message (%s chars) ==" % (len(message) if message else 0))
        print(message or "(no news items: message skipped)")
        return 0

    sent_polls = 0
    errors = []
    try:
        for p in polls:
            payload = {"chat_id": chat, "question": p["question"],
                       "options": [{"text": o} for o in p["options"]],
                       "type": "quiz", "correct_option_id": p["correct_option_id"], "is_anonymous": True}
            if p["explanation"]:
                payload["explanation"] = p["explanation"]
            call(token, "sendPoll", payload)
            posted.append(p["id"])
            sent_polls += 1
            time.sleep(1.2)
        if message:
            call(token, "sendMessage", {"chat_id": chat, "text": message, "parse_mode": "HTML",
                                        "link_preview_options": {"is_disabled": True}})
    except RuntimeError as e:
        errors.append(str(e))
    finally:
        state["quiz_ids"] = posted[-KEEP_IDS:]
        if sent_polls or (message and not errors):
            state["last_day"] = today
        state["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_json(state_path, state)
    print("Posted %d quiz polls%s." % (sent_polls, " and the news message" if message and not errors else ""))
    if errors:
        print("ERROR:", errors[0], file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
