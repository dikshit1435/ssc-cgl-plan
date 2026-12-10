#!/usr/bin/env bash
# Daily job: fetch exam news, then make the rule-based current-affairs quiz (no AI, standard library only).
# Run from the repository root. A failing news fetch does not stop the quiz: the quiz reads the official
# sources itself (PIB, News On AIR, DD India) and every source fails soft.
set -u
cd "$(dirname "$0")/.."

python3 scripts/fetch_news.py data/news.json 2>&1 | tee /tmp/news.log || echo "fetch_news failed; the quiz continues without news.json"

# Also writes the small app files data/ca_auto_recent.json + data/ca_auto/YYYY-MM.json (the app never downloads ca_auto.json).
python3 scripts/make_ca_quiz.py --news data/news.json --out data/ca_auto.json --content content --days 3 2>&1 | tee /tmp/ca_quiz.log

# Source health for the admin panel (which sources worked today, which were blocked).
python3 scripts/source_health.py --quiz-log /tmp/ca_quiz.log --news-log /tmp/news.log --out data/source_status.json || echo "source check failed"
