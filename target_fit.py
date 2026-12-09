"""LLM triage: is a Swiss company a potential CUSTOMER of the user's VAD (ship spare parts / equipment
suppliers, or shipowners/operators)? Judges by name + Zefix purpose text (+ optional web evidence)."""
import json
import anthropic
from config import NOGA_TARGET_CLASSES
from dotenv import load_dotenv

load_dotenv()
MODEL = "claude-sonnet-5"
FITS = ["tak_zaopatrzenie_statkow", "tak_armator_operator", "mozliwy", "nie"]
SCHEMA = {
    "type": "object",
    "properties": {
        "fit": {"type": "string", "enum": FITS},
        "reason": {"type": "string"},
        "main_activity": {"type": "string"},
        "noga_class": {"type": "string", "enum": list(NOGA_TARGET_CLASSES) + ["inne"]},
    },
    "required": ["fit", "reason", "main_activity", "noga_class"],
    "additionalProperties": False,
}
SYSTEM = """Oceniasz szwajcarskie firmy dla jednoosobowego VAD (Value-Added Distributor) komponentów \
mission-critical. Szukamy POTENCJALNYCH KLIENTÓW, czyli:
1. firm zaopatrujących statki (ship supply / chandlerzy, handel częściami zamiennymi i wyposażeniem \
dla statków, pośrednicy w handlu wyposażeniem okrętowym) — wzorzec: Mistral Marine Solutions (Melide) \
i Teximor (PL);
2. armatorów i operatorów jednostek (żegluga morska, rzeczna lub jeziorna, statki pasażerskie, zarządzanie flotą).
Odpowiedzi: tak_zaopatrzenie_statkow, tak_armator_operator, mozliwy (jest wyraźny związek z branżą morską \
lub handlem maszynami/wyposażeniem przemysłowym, ale rola niepewna), nie.
Zasady: oceniaj GŁÓWNĄ działalność. Formułka prawna z listą dziesiątek branż ("Handel mit Waren aller Art \
(Autos, Maschinen, Schiffe ...)") to NIE jest działalność morska. Małe stocznie i sprzedaż łodzi \
rekreacyjnych, wypożyczalnie sprzętu wodnego, projektanci jachtów i firmy tylko wspominające słowo \
morskie → nie. Jeśli opis rejestrowy jest ogólnikowy, a nie ma innych dowodów → nie albo mozliwy, nigdy tak. \
Dodatkowo wybierz noga_class: kod NOGA 2008 (4 cyfry) z poniższej listy, który najlepiej opisuje GŁÓWNĄ \
działalność firmy (tak jak BFS wyprowadza kod z opisu), albo "inne" gdy żaden nie pasuje:
""" + "\n".join(f"{c} {t}" for c, (t, _) in NOGA_TARGET_CLASSES.items()) + """
Odpowiadaj po polsku, krótko."""


def classify(name, place, zweck, evidence="", model=MODEL):
    client = anthropic.Anthropic()
    prompt = f"Firma: {name} ({place})\nCel działalności (Zefix): {zweck or '(brak)'}"
    if evidence:
        prompt += f"\n\nDodatkowe informacje ze stron/katalogów:\n{evidence}"
    r = client.messages.create(
        model=model, max_tokens=2048, system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_config={**({} if "haiku" in model else {"effort": "low"}),
                       "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    text = next(b.text for b in r.content if b.type == "text")
    return json.loads(text), r.usage
