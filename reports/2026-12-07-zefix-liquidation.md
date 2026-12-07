# Filtr firm w likwidacji (Zefix): raport z 2026-12-07

Firmy w likwidacji są teraz pomijane w `sources/zefix.py`. W grupie Robotyka zostało 761 firm z 815 (odfiltrowano 54).

## Zmiana
- Dodane wyrażenie `LIQUIDATION_NAME_RE` i funkcja `is_in_liquidation()`. Rozpoznają m.in. „in Liquidation”, „en liquidation”, „in liquidazione”, „in Liq.”, „Liquidation”/„liquidazione” na końcu nazwy oraz skrót „i.L.”.
- Nazwy takie jak „Liquidationen Müller GmbH”, „Liquid Robotics AG” czy „Inline Liquids SA” nie są pomijane.
- Funkcja `fetch()` pomija takie firmy i wypisuje w logu `[zefix] skipped N company(ies) in liquidation`.
- `zefix_distributors.py` jest bez zmian, bo zawiera Twoje niezacommitowane zmiany i filtr wszedłby z nimi w konflikt.

## Weryfikacja na żywych danych (bez zapisu do bazy)
- **Robotyka:** 761 rekordów, 54 pominięte. Przykłady: Robofix AG in Liquidation, Harsofin S.A. en liquidation, Asbesto Holding SA in liquidazione, Piraya SA en liquidation, D&M Technology System SA in liquidazione.
- **Pełne `fetch()`:** 927 rekordów, 126 pominiętych. To wynik częściowy, bo w 4 z 6 grup zapytania do LINDAS przekroczyły limit czasu.
- Żadna z nazw, które zostały w wynikach, nie zawiera „liquid”.

## Git
- Commit `e0680b0` „Skip Zefix companies in liquidation”.
- Branch `zefix-liquidation` jest wypchnięty na GitHub i zawiera też commit z robotyką (`4ac3a5f`).
- PR nie jest otwarty: https://github.com/Konstanty-n-pol/vad-tender-monitor/pull/new/zefix-liquidation
