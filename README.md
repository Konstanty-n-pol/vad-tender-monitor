# VAD Monitor — przetargi i firmy GIS/MV-HV (DE/CH/PL)

Cotygodniowy agent monitorujący przetargi i nowe firmy w segmencie części zamiennych
GIS/MV-HV (rozdzielnice SN/WN) w Niemczech, Szwajcarii i Polsce. Generuje digest e-mail
i statyczny dashboard HTML.

## Status źródeł (2026-07-24)

| Źródło | Status | Uwagi |
|---|---|---|
| SIMAP (CH, przetargi) | ✅ działa, bez auth | `sources/simap.py`. Nazwa parametru pełnotekstowego nie w 100% potwierdzona — patrz komentarz w pliku. |
| TED (DE/PL, UE, przetargi) | ✅ działa, bez auth | `sources/ted.py`. Expert Query po słowach kluczowych + kraj kupującego. |
| Zefix (CH, nowe/pasujące firmy) | ✅ działa, bez auth | `sources/zefix.py`. Zamiast REST API (który wymaga danych logowania) używa publicznego **SPARQL endpointu LINDAS** (`https://lindas.admin.ch/query`) — oficjalnego serwisu danych powiązanych Konfederacji Szwajcarskiej, bez żadnej rejestracji. Zapytanie skanuje pełny opis celu działalności (`schema:description`) wszystkich firm w rejestrze regexem — to wolne (obserwowane 90–210s), ale w sam raz na zadanie tygodniowe. Używa zawężonej listy `COMPANY_MATCH_TERMS` (patrz `config.py`) zamiast pełnej listy słów kluczowych — ogólne terminy jak "ersatzteil"/"casting" dawały mnóstwo szumu (agencje castingowe, generyczne firmy handlowe) w wolnym tekście opisu działalności. Brak natywnego pola "data rejestracji" na poziomie firmy w tym zbiorze — "nowość" wykrywana wyłącznie przez nasz własny dedup w `storage.py`. |
| e-Zamówienia (PL) | ⏸️ zaimplementowane, wyłączone w `config.py` | Endpoint publiczny bez rejestracji (`mo-board/api/v1/notice`), ale wymaga parametru `NoticeType` (enum), którego wartości nie udało się ustalić metodą prób i błędów. Wartości są w Załączniku 3 do Regulaminu API, pobieranym z https://ezamowienia.gov.pl/pl/integracja/ — po ustaleniu, wpisz w `sources/ezamowienia.py::NOTICE_TYPE` i włącz w `config.py`. |
| DTVP, Patterno, CEIDG, KRS, Kompas Inwestycji itd. | ❌ nie zaimplementowane | Zgodnie z planem budowy — to scraping bez API, najniższy priorytet, do zrobienia na końcu. |

## Pełny rejestr firm CH (lokalna baza)

`company_register.py` pobiera **cały** szwajcarski rejestr handlowy (Zefix przez LINDAS, bez
logowania) do osobnego pliku `data/ch_companies.sqlite3`. To ok. 800 tys. firm z UID, nazwą,
innymi nazwami handlowymi, formą prawną, celem działalności, adresem, gminą i kantonem.
Pobieranie trwa ok. 3 minut, a plik ma ok. 1,3 GB, więc **nie jest commitowany** (jest w
`.gitignore`). Dzięki temu wyszukiwanie widzi cały rejestr, a nie losową próbkę jak zapytania
regex w `sources/zefix.py`.

```bash
.venv/bin/python company_register.py update     # pierwsze pobranie i każda aktualizacja
.venv/bin/python company_register.py stats
```

Wyszukiwanie (`search_companies.py`, ok. 0,5–2 s na cały rejestr) działa tak:

- każdy termin musi wystąpić (AND), a `a|b` w jednym terminie oznacza „a lub b”;
- dopasowanie to podciąg w nazwie, innych nazwach i celu działalności, bez rozróżniania
  wielkości liter i akcentów, więc `schaltanlag` znajdzie też „Mittelspannungsschaltanlagen”;
- firmy w likwidacji są domyślnie ukryte.

```bash
.venv/bin/python search_companies.py schaltanlag
.venv/bin/python search_companies.py robot "handel|vertrieb|distribu|commerce" --canton AG,ZH
.venv/bin/python search_companies.py transformator --not "immobilien|holding" --csv wynik.csv
.venv/bin/python search_companies.py --name "GE Vernova"
```

Rejestr w tym źródle nie ma daty rejestracji ani statusu „wykreślona”. Dlatego `first_seen`,
`last_seen` i `removed_on` (ustawiane tylko po kompletnym przebiegu wszystkich 26 kantonów)
pochodzą z naszych własnych przebiegów.

## Osoby w firmach CH (SHAB)

`company_people.py` pobiera publikacje rejestru handlowego z Dziennika Urzędowego Handlu
(SHAB/FOSC, `www.shab.ch/api/v1`, bez logowania; historia od grudnia 2018). Wyciąga z nich
członków zarządu, dyrektorów, wspólników, prokurentów i rewidentów i zapisuje je do tej samej
bazy `data/ch_companies.sqlite3`:

- `people_events` przechowuje każdą zmianę (dodanie albo odejście osoby);
- widok `company_people_current` pokazuje osoby, które są obecnie wpisane do danej firmy.

```bash
.venv/bin/python company_people.py update                      # nowe publikacje od ostatniego razu
.venv/bin/python company_people.py search schaltanlag --canton AG   # historia firm z wyszukiwania
.venv/bin/python company_people.py company CHE-106.055.075     # historia jednej firmy
.venv/bin/python company_people.py show CHE-106.055.075
.venv/bin/python company_people.py person "Müller Hans"        # w jakich firmach jest ta osoba
.venv/bin/python company_people.py llm                         # publikacje prozą (GE, VD, NE, ...)
```

Kantony niemiecko- i włoskojęzyczne zapisują osoby w stałych listach („Eingetragene
Personen…”, „Persone iscritte…”). `people_parser.py` czyta je regułami i ustala nazwisko,
imiona, pochodzenie, miejsce zamieszkania, funkcję i podpis w ok. 98–99% wpisów (sprawdzone na
1500 publikacjach). Kantony francuskojęzyczne (GE, VD, NE, FR, część VS i JU) piszą zwykłą
prozą. Takie publikacje czeka polecenie `llm`, które odczytuje je przez Claude (Message
Batches API) i wymaga `ANTHROPIC_API_KEY` w `.env`.

Ograniczenia:

- Firmy, które nie miały żadnej zmiany osób od grudnia 2018, nie będą miały w bazie nikogo.
- Tempo to ok. 26 publikacji na sekundę. Tydzień to ok. 10 tys. publikacji, czyli ok. 7 minut.

## Kontakty firm CH (strony www, Impressum)

`company_contacts.py` dla każdej firmy zgaduje domenę z nazwy (np. `beltech.ch`) i sprawdza,
czy strona naprawdę należy do tej firmy. Strona musi zawierać numer UID firmy albo nazwę razem
z adresem. Ze strony głównej i z Impressum/Kontakt odczytuje e-maile i telefony (bez faksów) i
zapisuje je w tabeli `company_contacts`. Jeśli zgadywanie nic nie znajdzie, a w `.env` jest
`TAVILY_API_KEY` (klucz z tavily.com), szuka strony przez Tavily i sprawdza wyniki tak samo.
Bez klucza działa samo zgadywanie.

```bash
.venv/bin/python company_contacts.py search schaltanlag --canton AG
.venv/bin/python company_contacts.py company CHE-100.839.121 --website https://www.beltech.ch
.venv/bin/python company_contacts.py export schaltanlag --canton AG --csv kontakty.csv
```

Plik z `export` zawiera firmę, stronę, e-maile, telefony i osoby z SHAB w jednym pliku CSV.

## Przeglądarka bazy (Datasette)

```bash
.venv/bin/python browse.py
```

Otwiera w przeglądarce prostą wyszukiwarkę http://127.0.0.1:8001/search (zatrzymanie:
Ctrl+C w Terminalu). Frazę wpisujesz **po angielsku**, np. „ship spare parts”. Claude
(`query_translate.py`, klucz `ANTHROPIC_API_KEY`) tłumaczy ją na słowa niemieckie, francuskie i
włoskie, a skrypt szuka we wszystkich naraz. Każda fraza jest tłumaczona tylko raz, bo wynik
trafia do pamięci podręcznej. Przycisk **Download Excel** pobiera wyniki (do 5000 firm) jako
`.xlsx`. Fraza zaczynająca się od `=` nie jest tłumaczona.

Zaawansowane widoki Datasette (http://127.0.0.1:8001):

- **Szukaj firm**: słowa jak w `search_companies.py` (`a|b` = lub, `-słowo` = bez), kanton,
  opcja „tylko z kontaktem”. Wyniki pokazują stronę, e-maile, telefony i osoby z zarządu.
- **Szukaj osób**: w jakich firmach dana osoba ma dziś funkcję.
- **Tabele `firmy` i `osoby`**: filtry, fasety (np. kanton) i eksport do CSV.

## Uruchomienie lokalne

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

Bez żadnych zmiennych środowiskowych pipeline i tak zadziała: SIMAP, TED i Zefix nie wymagają
żadnych kluczy, e-Zamówienia po prostu się pomija (wyłączone w configu, patrz tabela wyżej).
Wynik: `docs/index.html` (dashboard) + próba wysyłki maila (pominięta bez SMTP). Zefix (SPARQL)
jest zauważalnie wolny (do ~3-4 minut) — normalne, nie przerywaj.

## Zmienne środowiskowe

| Zmienna | Do czego |
|---|---|
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` | wysyłka e-maila z istniejącej skrzynki |
| `DIGEST_TO` | adres, na który ma iść cotygodniowy digest |
| `DASHBOARD_URL` | link do dashboardu wstawiany w stopce maila (np. URL GitHub Pages) |

### Gmail: hasło aplikacji

Zwykłe hasło do konta **nie zadziała** przy włączonym 2FA (a powinno być włączone).
Wygeneruj "hasło aplikacji" na https://myaccount.google.com/apppasswords i użyj go jako
`SMTP_PASS` (host: `smtp.gmail.com`, port: `587`).

## Architektura

- `config.py` — słowa kluczowe (rdzenie, nie pełne formy — patrz komentarz w pliku o
  odmianie/złożeniach), kody CPV, włączanie/wyłączanie źródeł.
- `filters.py` — wspólna logika dopasowania (substring na rdzeniu, żeby złapać odmiany
  polskie i złożenia niemieckie; frazy wielowyrazowe jako krotki z logiką "wszystkie muszą
  wystąpić").
- `sources/*.py` — jeden moduł na źródło, każdy zwraca listę znormalizowanych `Record`.
- `storage.py` — SQLite (`data/records.sqlite3`) do deduplikacji i historii; przetargi po
  terminie oznaczane jako `expired`, nie usuwane.
- `generate.py` + `templates/*.j2` — te same dane renderowane do e-maila i dashboardu.
- `mailer.py` — wysyłka SMTP.
- `main.py` — spina wszystko w jeden przebieg.
- `.github/workflows/weekly.yml` — harmonogram: co poniedziałek 06:00 UTC, commituje
  zaktualizowaną bazę + dashboard z powrotem do repo (Pages serwuje `docs/`).

## Żeby to zaczęło realnie działać, brakuje jeszcze

1. **Repo na GitHubie** (publiczne lub prywatne) + włączony GitHub Pages wskazujący na branch
   `main`, folder `/docs`.
2. **Sekrety w repo** (Settings → Secrets and variables → Actions): `SMTP_HOST`, `SMTP_PORT`,
   `SMTP_USER`, `SMTP_PASS`, `DIGEST_TO`.
3. **Zmienna repo** `DASHBOARD_URL` (Settings → Secrets and variables → Actions → Variables)
   ustawiona na finalny adres GitHub Pages.
4. Wartość `NoticeType` dla e-Zamówienia z dokumentacji integracyjnej — opcjonalne, źródło
   jest wyłączone dopóki tego nie ma.

## Znane ograniczenia MVP

- Filtrowanie branżowe dla nowych firm (Zefix, ewentualnie CEIDG/KRS w przyszłości) korzysta
  z prostych fraz brzmieniowych — może przepuścić firmy z opisem działalności inaczej
  sformułowanym (np. całkowicie po francusku/włosku zamiast niemiecku — obecnie filtrujemy
  po `lang(?name) = "de"`).
- Zefix (SPARQL) nie ma pola "data rejestracji firmy" — "nowość" to wyłącznie "nowe w naszej
  bazie", nie "faktycznie zarejestrowane w tym tygodniu". Przy pierwszym uruchomieniu wszystkie
  pasujące firmy pokażą się jako nowe (baza startuje pusta); kolejne tygodnie już tylko realne
  przyrosty/zmiany dopasowania.
- TED Expert Query ogranicza liczbę słów kluczowych w jednym zapytaniu (obecnie pierwsze 8 z
  `ALL_KEYWORDS`) — do dostrojenia, jeśli okaże się zbyt wąskie lub zbyt szerokie.
- Brak jeszcze faktycznego tygodnia produkcyjnego działania — pipeline przetestowany ręcznie
  z realnymi zapytaniami do SIMAP/TED/Zefix, ale nie uruchamiany jeszcze w GitHub Actions.

## Shortlist i zbieranie danych o wybranych firmach

1. Na stronie `/search` zaznacz ptaszkiem firmy, które Cię interesują.
2. Otwórz **Shortlist** (prawy górny róg) i kliknij **Collect data for N new**.
3. Dla każdej wybranej firmy skrypt zbiera:
   - strona WWW, e-maile, telefony (za darmo; Tavily tylko jako zapas),
   - zarząd z SHAB (za darmo),
   - newsy / wzmianki w sieci (Tavily, 1 wyszukiwanie),
   - krótki profil: co robi, produkty, klienci, sygnały sprzedażowe (Claude Haiku, 1 zapytanie).
4. Każda firma jest sprawdzana tylko raz, więc nie płacisz drugi raz. Wszystko jest w Excelu: `Download Excel`.

Z Terminala: `python company_enrich.py list`, `python company_enrich.py run`, `python company_enrich.py run --refresh` (ponownie wszystko, płatne).

### Deep research (głębszy raport o wybranej firmie)

Na karcie firmy w **Shortlist** kliknij **Deep research**. Skrypt `company_research.py` zbiera:

- historię z rejestru: wpis w rejestrze, obecny zarząd i wszystkie publikacje SHAB (zmiany kapitału, zarządu, adresu, fuzje) – za darmo, z lokalnej bazy,
- stronę firmy: strona główna i do 6 podstron (o nas, produkty, referencje, newsy) – za darmo,
- 4 wyszukiwania Tavily z pełnym tekstem stron: newsy, projekty i przetargi, właściciele i finanse, oferty pracy,

a potem Claude Sonnet pisze raport w stałych sekcjach (podsumowanie, czym się zajmują, klienci i referencje, właściciele i zarząd, historia z rejestru, ostatnie wydarzenia, sygnały sprzedażowe, ryzyka, otwarte pytania). Każde stwierdzenie ma odnośnik do źródła [S1], [S2] …, a lista źródeł z linkami jest na końcu. Koszt to szacunkowo 0,10–0,20 USD na firmę.

Raport zapisuje się w bazie (tabela `company_research`) i jako plik Markdown w `data/research/` (tylko lokalnie, nie trafia na GitHub). Otwierasz go przyciskiem **Open research report** albo pod `/shortlist/research/CHE…`; jest też przycisk pobrania pliku .md i kolumna w Excelu. Raport powstaje ponownie tylko po kliknięciu **redo**.

Z Terminala: `python company_research.py run CHE-294.833.942` (`--lang Polish` daje raport po polsku, `--refresh` robi go od nowa), `python company_research.py list`, `python company_research.py show CHE-294.833.942`.

## AI check (sprawdzanie przez Claude Haiku)

Na `/search`: przefiltruj listę, wpisz w polu **AI check**, co sprawdzić (np. `integrates industrial robots`),
kliknij **Check visible with AI**. Haiku ocenia każdą widoczną firmę: yes / maybe / no + powód.
25 firm na jedno zapytanie, 12 zapytań naraz, maks. 500 firm na kliknięcie.
Odpowiedzi są zapisane (tabela `ai_checks`): to samo pytanie dla tej samej firmy nie kosztuje drugi raz.
Potem wpisz `yes` w filtrze pod kolumną "AI check".

## Tygodniowe podsumowanie newsletterów (lokalnie, prywatnie)

`newsletter_digest.py` czyta skrzynkę z newsletterami przez IMAP **tylko do odczytu**, wycina sam tekst
(bez linków, adresów e-mail i telefonów) i prosi Claude o 1-stronicowe podsumowanie dla CEO.
Wynik: `raporty/RRRR-MM-DD.md` (nie trafia na GitHub). Hasło do skrzynki jest tylko w `.env` na Macu.

1. Google: włącz weryfikację dwuetapową na koncie newsletterów, potem utwórz „Hasło do aplikacji”.
2. Wpisz do `.env`: `NEWSLETTER_IMAP_USER=...` i `NEWSLETTER_IMAP_PASSWORD=...` (opcjonalnie `DIGEST_MAIL_TO=` adres CEO).
3. Test bez kosztów: `python newsletter_digest.py --dry-run`
4. Pełne podsumowanie: `python newsletter_digest.py`
5. Automatycznie co poniedziałek 7:54: `bash scripts/install_newsletter_schedule.sh`
