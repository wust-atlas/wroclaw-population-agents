"""Wywołania modelu: jeden klient z pamięcią odpowiedzi w SQLite.

Model `claude-*` idzie do API Anthropic (klucz w ANTHROPIC_API_KEY). Każdy inny model (np. Qwen/Qwen3.8-27B, Mistral 5) idzie do
serwera zgodnego z API OpenAI pod adresem LOKALNY_URL (domyślnie vLLM na http://localhost:8000/v1); odpowiedź jest
ograniczona schematem JSON, a koszt to 0 USD. Wyszukiwarkę daje wtedy SearXNG pod SEARXNG_URL: model woła narzędzia
szukaj i otworz, a kod je wykonuje.

Każde wywołanie (prompt, odpowiedź, tokeny, koszt, czas) trafia do tabeli `wywolania`, razem z rozumowaniem modelu
(`rozumowanie`: tekst myślenia Qwena albo Claude'a, jeśli serwer go zwraca) i śladem wyszukiwarki (`narzedzia`: JSON z
zapytaniami szperacza i adresami znalezionych stron). To materiał do analizy jakościowej; do pamięci odpowiedzi nie wchodzi.
Identyczne zapytanie nie idzie drugi raz do API, więc powtórka przebiegu jest darmowa, o ile prompty i obrazy się nie zmieniły. Wywołanie bez poprawnego JSON-a (odmowa,
limit tokenów, zepsuty JSON) zostaje w logu, ale nie w pamięci: klient ponawia je do PROBY razy, a powtórka przebiegu znowu.
Zapytanie, które serwer odrzuca jako błędne (np. za długie dla --max-model-len), trafia do logu ze `stop` = `odrzucone: ...`
i daje brak odpowiedzi bez ponawiania.

Tryb na sucho nie łączy się z API i niczego nie zapisuje: zwraca odpowiedź zgodną ze schematem i szacuje koszt z rozmiaru
promptu. Służy do sprawdzenia, czy kod działa, i do wyceny przebiegu przed uruchomieniem.
"""

import base64
import hashlib
import io
import json
import os
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

import anthropic
import openai
import trafilatura
from PIL import Image

from agenci import BAZA, MAX_PX

CENY = {  # USD za 1 mln tokenów (wejście, wyjście); cennik Anthropic z 2026-10, sprawdź przed dużym przebiegiem
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
WYSZUKANIE_USD = 0.01  # cena jednego zapytania do wyszukiwarki (10 USD za 1000); sprawdź przed dużym przebiegiem
Z_FALLBACKIEM = {"claude-opus-5-5", "claude-sonnet-5-5"}  # modele, dla których włączamy fallbacks: "default"
EFFORT = "medium"
MAX_TOKENS = 16000
PROBY = 5  # tyle razy najwyżej wysyłamy zapytanie, zanim uznamy, że model nie da odpowiedzi
ROWNOLEGLE = int(os.environ.get("ROWNOLEGLE", 4))  # tyle wywołań modelu naraz; dla lokalnego serwera więcej, np. 32
LOKALNY_URL = os.environ.get("LOKALNY_URL", "http://localhost:8000/v1")  # serwer zgodny z API OpenAI dla modeli spoza Claude
SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://localhost:8080")  # wyszukiwarka dla szperacza na modelu lokalnym
MAX_STRON = 3  # tyle stron najwyżej otwiera szperacz na modelu lokalnym
ZNAKOW_ZE_STRONY = 6000  # tyle znaków tekstu strony dostaje model
NARZEDZIA = [
    {"type": "function", "function": {
        "name": "szukaj", "description": "Wyszukiwarka internetowa. Zwraca 5 wyników: tytuł, adres i fragment strony.",
        "parameters": {"type": "object", "properties": {"zapytanie": {"type": "string"}}, "required": ["zapytanie"]}}},
    {"type": "function", "function": {
        "name": "otworz", "description": "Otwiera stronę z wyników wyszukiwania i zwraca jej tekst (początek). Użyj, gdy fragment "
                                         "nie podaje liczby, a strona (uczelni, dewelopera, zarządcy) może ją mieć.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
]


@dataclass
class Odpowiedz:
    dane: dict | None  # JSON zgodny ze schematem albo None, gdy po PROBY próbach nie było poprawnej odpowiedzi
    koszt_usd: float
    stop: str


def obraz(img):
    """Blok obrazu dla API z tablicy RGB: zmniejszony do MAX_PX na dłuższym boku, JPEG w base64."""
    pil = Image.fromarray(img)
    pil.thumbnail((MAX_PX, MAX_PX))
    bufor = io.BytesIO()
    pil.save(bufor, format="JPEG", quality=85)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(bufor.getvalue()).decode()}}


def tekst(t):
    return {"type": "text", "text": t}


def _do_logu(tresc):
    """Prompt w logu: tekst w całości, obrazy jako skrót (żeby baza nie puchła)."""
    return "\n".join(b["text"] if b["type"] == "text" else f"[obraz, sha1 {hashlib.sha1(b['source']['data'].encode()).hexdigest()[:10]}]"
                     for b in tresc)


def _json(t):
    """JSON z odpowiedzi modelu albo None, gdy się nie parsuje (np. ucięty)."""
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        return None


def _przyklad(schemat):
    """Najprostsza wartość zgodna ze schematem (dla trybu na sucho)."""
    if "enum" in schemat:
        return schemat["enum"][0]
    typ = schemat.get("type")
    if typ == "object":
        return {k: _przyklad(v) for k, v in schemat.get("properties", {}).items()}
    if typ == "array":
        return []
    return {"string": "", "integer": 1, "number": 0.5, "boolean": False}.get(typ)


def _searxng(zapytanie):
    """Pięć wyników z SearXNG jako tekst dla modelu i lista adresów do logu."""
    adres = f"{SEARXNG_URL}/search?" + urllib.parse.urlencode({"q": zapytanie, "format": "json", "language": "pl"})
    try:
        with urllib.request.urlopen(adres, timeout=30) as odp:
            wyniki = json.load(odp).get("results", [])[:5]
    except Exception as e:  # model zobaczy błąd i może spróbować inaczej
        return f"Błąd wyszukiwarki: {type(e).__name__}", []
    tekst_ = "\n\n".join(f"{w.get('title', '')}\n{w.get('url', '')}\n{w.get('content', '')}" for w in wyniki)
    return tekst_ or "Brak wyników.", [w.get("url") for w in wyniki]


def _strona(url):
    """Główny tekst strony (trafilatura), ucięty do ZNAKOW_ZE_STRONY; błąd jako krótki komunikat dla modelu."""
    try:
        html = trafilatura.fetch_url(url)
        tresc = trafilatura.extract(html) if html else None
    except Exception as e:
        return f"Nie udało się otworzyć strony: {type(e).__name__}"
    return (tresc or "Strona nie ma tekstu do odczytania (np. PDF albo strona z samym skryptem).")[:ZNAKOW_ZE_STRONY]


def _wysilek(model):
    """Poziom rozumowania dla vLLM: Mistral 5 zna tylko low/high/max w polu reasoning_effort, Qwen bierze go przez szablon czatu."""
    if "mistral" in model.lower():
        return {"reasoning_effort": "low" if EFFORT == "low" else "high"}
    return {"chat_template_kwargs": {"reasoning_effort": EFFORT}}


class Klient:
    """Jedno miejsce, przez które przechodzą wszystkie wywołania modelu w przebiegu."""

    def __init__(self, model, eksperyment, na_sucho=False):
        self.model, self.eksperyment, self.na_sucho = model, eksperyment, na_sucho
        self.koszt = 0.0  # suma z przebiegu; odpowiedź z pamięci liczy się tak, jakby przyszła z API
        self.blokada = threading.Lock()  # wywołania idą z wielu wątków
        self.lokalny = not model.startswith("claude-")
        if not na_sucho:
            self.api = (openai.OpenAI(base_url=LOKALNY_URL, api_key=os.environ.get("LOKALNY_KLUCZ", "brak"), timeout=3600, max_retries=4)
                        if self.lokalny else anthropic.Anthropic(max_retries=4))
            BAZA.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(BAZA, check_same_thread=False)
            self.db.execute("""CREATE TABLE IF NOT EXISTS wywolania (
                id INTEGER PRIMARY KEY, klucz TEXT, czas TEXT DEFAULT CURRENT_TIMESTAMP,
                eksperyment TEXT, budynek TEXT, rola TEXT, model TEXT, model_odpowiedzi TEXT,
                system TEXT, prompt TEXT, odpowiedz TEXT, stop TEXT, tokeny_we INTEGER, tokeny_wy INTEGER, koszt_usd REAL, czas_s REAL,
                rozumowanie TEXT, narzedzia TEXT)""")
            kolumny = {r[1] for r in self.db.execute("PRAGMA table_info(wywolania)")}
            for kol in ("rozumowanie", "narzedzia"):  # baza sprzed tych kolumn
                if kol not in kolumny:
                    self.db.execute(f"ALTER TABLE wywolania ADD COLUMN {kol} TEXT")
            self.db.execute("CREATE INDEX IF NOT EXISTS wywolania_klucz ON wywolania (klucz)")

    def zapytaj(self, *, rola, system, tresc, schemat, budynek=None, wyszukiwan=0):
        """Wysyła prompt (lista bloków tekst/obraz) i zwraca Odpowiedz z JSON-em zgodnym ze schematem.

        wyszukiwan > 0 daje modelowi wyszukiwarkę internetową z takim limitem zapytań.
        """
        if self.na_sucho:
            odp = self._na_sucho(system, tresc, schemat, wyszukiwan)
        else:
            odp = self._z_pamieci_albo_api(rola, system, tresc, schemat, budynek, wyszukiwan)
        with self.blokada:
            self.koszt += odp.koszt_usd
        return odp

    def _z_pamieci_albo_api(self, rola, system, tresc, schemat, budynek, wyszukiwan):
        # na_sucho i powtorzenie są stałe, ale klucze odpowiedzi już zapisanych w bazie je zawierają
        klucz = hashlib.sha256(json.dumps(
            {"model": self.model, "effort": EFFORT, "na_sucho": False, "system": system, "tresc": tresc, "schemat": schemat,
             "powtorzenie": 0} | ({"wyszukiwan": wyszukiwan} if wyszukiwan else {}), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.blokada:
            zapisana = self.db.execute("SELECT odpowiedz, koszt_usd, stop FROM wywolania WHERE klucz = ? AND odpowiedz IS NOT NULL "
                                       "LIMIT 1", (klucz,)).fetchone()
        if zapisana:
            odpowiedz, koszt, stop = zapisana
            return Odpowiedz(json.loads(odpowiedz), koszt, stop)

        wyslij = self._wyslij_lokalnie if self.lokalny else self._wyslij
        suma = 0.0
        for _ in range(PROBY):  # model losuje, więc ponowione zapytanie zwykle daje poprawną odpowiedź
            start = time.perf_counter()
            try:
                dane, we, wy, model_odp, stop, szukan, rozumowanie, narzedzia = wyslij(system, tresc, schemat, wyszukiwan)
            except (openai.BadRequestError, anthropic.BadRequestError) as e:  # ten sam prompt zostanie odrzucony znowu
                dane, we, wy, model_odp, stop, szukan, rozumowanie, narzedzia = None, 0, 0, self.model, f"odrzucone: {e}"[:500], 0, None, None
            czas = time.perf_counter() - start
            cena_we, cena_wy = CENY.get(model_odp, CENY.get(self.model, (0.0, 0.0)))
            koszt = (we * cena_we + wy * cena_wy) / 1e6 + (0.0 if self.lokalny else szukan * WYSZUKANIE_USD)  # SearXNG nic nie kosztuje
            suma += koszt
            with self.blokada:
                self.db.execute("""INSERT INTO wywolania (klucz, eksperyment, budynek, rola, model, model_odpowiedzi, system, prompt,
                                   odpowiedz, stop, tokeny_we, tokeny_wy, koszt_usd, czas_s, rozumowanie, narzedzia)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                (klucz, self.eksperyment, budynek, rola, self.model, model_odp, system, _do_logu(tresc),
                                 json.dumps(dane, ensure_ascii=False) if dane is not None else None, stop, we, wy, koszt, czas,
                                 rozumowanie, json.dumps(narzedzia, ensure_ascii=False) if narzedzia else None))
                self.db.commit()
            if dane is not None or str(stop).startswith("odrzucone"):
                break
        return Odpowiedz(dane, suma, stop)

    def _na_sucho(self, system, tresc, schemat, wyszukiwan=0):
        """Szacunek: ok. 3 znaki na token, ok. 800 tokenów na obraz, 1500 tokenów wyjścia z zapasem na myślenie, 10 tys. tokenów na wynik wyszukiwania."""
        znaki = len(system) + sum(len(b["text"]) for b in tresc if b["type"] == "text")
        we = znaki // 3 + 800 * sum(b["type"] == "image" for b in tresc) + 10000 * wyszukiwan
        cena_we, cena_wy = CENY.get(self.model, (0.0, 0.0))
        oplata = 0.0 if self.lokalny else wyszukiwan * WYSZUKANIE_USD
        return Odpowiedz(_przyklad(schemat), (we * cena_we + 1500 * cena_wy) / 1e6 + oplata, "na_sucho")

    def _wyslij(self, system, tresc, schemat, wyszukiwan=0):
        zapytanie = {"model": self.model, "max_tokens": MAX_TOKENS, "system": system, "messages": [{"role": "user", "content": tresc}],
                     "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": schemat}}}
        if wyszukiwan:  # nowsza wersja narzędzia działa tylko na Opusie i Sonnecie
            wersja = "web_search_20260209" if self.model in Z_FALLBACKIEM else "web_search_20250305"
            zapytanie["tools"] = [{"type": wersja, "name": "web_search", "max_uses": wyszukiwan}]
        we = wy = szukan = 0
        for _ in range(4):  # pause_turn: serwer przerwał długą turę z narzędziem, odsyłamy ją bez zmian i serwer ją kończy
            if self.model in Z_FALLBACKIEM:  # przy odmowie API samo ponawia zapytanie na innym modelu
                odp = self.api.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **zapytanie)
            else:
                odp = self.api.messages.create(**zapytanie)
            we, wy = we + odp.usage.input_tokens, wy + odp.usage.output_tokens
            szukan += getattr(getattr(odp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
            if odp.stop_reason != "pause_turn":
                break
            zapytanie["messages"] = [{"role": "user", "content": tresc}, {"role": "assistant", "content": odp.content}]
        dane = _json([b.text for b in odp.content if b.type == "text"][-1]) if odp.stop_reason == "end_turn" else None
        bloki = [b for m in zapytanie["messages"][1:] for b in m["content"]] + list(odp.content)  # z przerwanych tur też
        rozumowanie = "\n\n".join(b.thinking for b in bloki if b.type == "thinking" and b.thinking) or None
        narzedzia = [{"zapytanie": b.input.get("query")} if b.type == "server_tool_use" else
                     {"wyniki": [{"url": w.url, "tytul": w.title} for w in b.content] if isinstance(b.content, list) else str(b.content)}
                     for b in bloki if b.type in ("server_tool_use", "web_search_tool_result")]
        return dane, we, wy, odp.model, odp.stop_reason, szukan, rozumowanie, narzedzia

    def _wyslij_lokalnie(self, system, tresc, schemat, wyszukiwan=0):
        """To samo zapytanie do serwera zgodnego z API OpenAI (vLLM): obrazy jako data URL, odpowiedź ograniczona schematem.
        Z wyszukiwarką model najpierw sam woła narzędzia szukaj i otworz (_szukaj_lokalnie), a potem odpowiada w JSON."""
        bloki = [{"type": "text", "text": b["text"]} if b["type"] == "text" else
                 {"type": "image_url", "image_url": {"url": f"data:{b['source']['media_type']};base64,{b['source']['data']}"}} for b in tresc]
        we = wy = szukan = 0
        narzedzia = None
        if wyszukiwan:
            notatki, we, wy, szukan, narzedzia = self._szukaj_lokalnie(system, bloki, wyszukiwan)
            bloki = bloki + [{"type": "text", "text": "Wyniki twojego szukania:\n\n" + notatki +
                              "\n\nNa ich podstawie odpowiedz w JSON. Bez źródła o tym budynku odpowiedz brak."}]
        odp = self.api.chat.completions.create(
            model=self.model, max_tokens=MAX_TOKENS,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": bloki}],
            response_format={"type": "json_schema", "json_schema": {"name": "odpowiedz", "schema": schemat}},
            extra_body=_wysilek(self.model))
        wybor = odp.choices[0]
        dane = _json(wybor.message.content) if wybor.finish_reason == "stop" and wybor.message.content else None
        rozumowanie = getattr(wybor.message, "reasoning_content", None) or getattr(wybor.message, "reasoning", None)  # zależy od wersji vLLM
        return (dane, we + odp.usage.prompt_tokens, wy + odp.usage.completion_tokens, odp.model, wybor.finish_reason, szukan,
                rozumowanie, narzedzia)

    def _szukaj_lokalnie(self, system, bloki, wyszukiwan):
        """Model woła narzędzia, kod je wykonuje (SearXNG, pobranie strony), aż model skończy albo wyczerpie limity.
        Zwraca notatki (wszystkie wyniki narzędzi jako tekst), tokeny, liczbę wyszukiwań i ślad dla kolumny narzedzia.
        Odpowiedź JSON powstaje w osobnym wywołaniu, bo vLLM nie obiecuje schematu razem z narzędziami w jednej turze."""
        rozmowa = [{"role": "system", "content": system}, {"role": "user", "content": bloki}]
        limity = {"szukaj": wyszukiwan, "otworz": MAX_STRON}
        we = wy = 0
        notatki, slad = [], []
        for _ in range(wyszukiwan + MAX_STRON + 1):
            dostepne = [n for n in NARZEDZIA if limity[n["function"]["name"]] > 0]
            if not dostepne:
                break
            odp = self.api.chat.completions.create(model=self.model, max_tokens=MAX_TOKENS, messages=rozmowa, tools=dostepne,
                                                   tool_choice="auto", extra_body=_wysilek(self.model))
            we, wy = we + odp.usage.prompt_tokens, wy + odp.usage.completion_tokens
            msg = odp.choices[0].message
            if not msg.tool_calls:
                break
            rozmowa.append({"role": "assistant", "content": msg.content or "",
                            "tool_calls": [{"id": w.id, "type": "function", "function": {"name": w.function.name,
                                                                                          "arguments": w.function.arguments}}
                                           for w in msg.tool_calls]})
            for w in msg.tool_calls:
                nazwa, argumenty = w.function.name, _json(w.function.arguments) or {}
                if limity.get(nazwa, 0) <= 0:
                    wynik = "Limit tego narzędzia jest wyczerpany."
                elif nazwa == "szukaj":
                    wynik, adresy = _searxng(str(argumenty.get("zapytanie", "")))
                    slad.append({"zapytanie": argumenty.get("zapytanie"), "wyniki": adresy})
                else:
                    wynik = _strona(str(argumenty.get("url", "")))
                    slad.append({"otwarta": argumenty.get("url"), "znakow": len(wynik)})
                limity[nazwa] = limity.get(nazwa, 0) - 1
                notatki.append(f"[{nazwa} {w.function.arguments}]\n{wynik}")
                rozmowa.append({"role": "tool", "tool_call_id": w.id, "content": wynik})
        szukan = wyszukiwan - limity["szukaj"]
        return "\n\n".join(notatki) or "(nie użyłeś narzędzi)", we, wy, szukan, slad
