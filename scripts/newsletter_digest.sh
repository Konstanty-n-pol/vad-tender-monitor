#!/bin/bash
# Tygodniowe podsumowanie newsletterow (uruchamiane w poniedzialek rano przez launchd).
cd "$(dirname "$0")/.." || exit 1
mkdir -p data
echo "=== $(date '+%Y-%m-%d %H:%M') ===" >> data/newsletter.log
.venv/bin/python newsletter_digest.py >> data/newsletter.log 2>&1
