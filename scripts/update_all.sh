#!/bin/bash
# Odswieza baze firm: rejestr Zefix + nowe publikacje SHAB.
# Uruchamiany automatycznie co 2 tygodnie (patrz scripts/install_schedule.sh).
# Nie uzywa platnych API (Claude/Tavily) - koszt 0 zl.
cd "$(dirname "$0")/.." || exit 1
LOG=data/update.log
echo "=== $(date '+%Y-%m-%d %H:%M') start ===" >> "$LOG"
.venv/bin/python company_register.py update >> "$LOG" 2>&1   # firmy (ok. 3 min)
.venv/bin/python company_people.py update   >> "$LOG" 2>&1   # osoby: tylko nowe od ostatniego razu
echo "=== $(date '+%Y-%m-%d %H:%M') koniec ===" >> "$LOG"
