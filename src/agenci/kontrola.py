"""Stan przebiegu po uruchomieniu: czy model odpowiadał, ile było wyników zapasowych i jak szybko szło.

    python -m agenci.kontrola arkusze_qwen     # nazwa pliku TOML bez .toml

Czyta <przebieg>.csv i wywołania tego przebiegu z wyniki/eksperymenty.sqlite. Odpowiedzi wzięte z pamięci (z innego przebiegu)
nie mają tu własnych wierszy, więc przepustowość i koszt dotyczą tylko wywołań, które ten przebieg naprawdę wysłał.
"""

import argparse
import sqlite3

import pandas as pd

from agenci import BAZA
from agenci.ewaluacja import wczytaj

BUDYNKI_MIASTA = 70_000  # tyle wywołań świadka ma przebieg na całym Wrocławiu (docs/serwer.md)


def kontrola(nazwa):
    p = wczytaj(nazwa)
    print(f"{nazwa}: {len(p)} budynków")
    if "zapasowy" in p:
        print(f"wynik zapasowy (świadek bez odpowiedzi): {int(p.zapasowy.sum())}")
        if p.blad.notna().any():
            print("najczęstsze błędy:\n" + p.blad.str[:120].value_counts().head(5).to_string())
        print("typy od świadka:\n" + p.typ.value_counts().to_string())
        m = p[p.mieszkancy_r0.gt(0) if "mieszkancy_r0" in p else p.mieszkancy.gt(0)]
        print(f"mediana udziału {m.udzial_mieszkalny.median():.2f} i gęstości {m.gestosc.median():.2f} w {len(m)} zamieszkanych budynkach")
    sumy = {k: round(p[k].sum()) for k in ("mieszkancy_r0", "mieszkancy_wzor", "mieszkancy") if k in p}
    print(f"suma mieszkańców po etapach: {sumy}")
    if "szukany" in p:
        s = p[p.szukany]
        print(f"szperacz: {len(s)} segmentów szukanych, liczba ze źródłem dla {int(s.zrodlo.fillna('').ne('').sum())} "
              f"(segmenty jednej grupy mają to samo źródło)")

    w = pd.read_sql("SELECT * FROM wywolania WHERE eksperyment = ?", sqlite3.connect(BAZA), params=(nazwa,), parse_dates=["czas"])
    w = w.reindex(columns=[*w.columns, *{"rozumowanie", "narzedzia"} - set(w.columns)])  # baza sprzed tych kolumn
    if w.empty:
        print("brak wywołań w logu (wszystko z pamięci albo baseline bez modelu)")
        return
    tabela = w.groupby("rola").agg(wywolan=("stop", "size"), bez_odpowiedzi=("odpowiedz", lambda o: o.isna().sum()),
                                   odrzucone=("stop", lambda s: s.astype(str).str.startswith("odrzucone").sum()),
                                   z_rozumowaniem=("rozumowanie", lambda r: r.notna().sum()),
                                   ze_sladem=("narzedzia", lambda n: n.notna().sum()), tokeny_we=("tokeny_we", "mean"),
                                   tokeny_wy=("tokeny_wy", "mean"), czas_s=("czas_s", "mean"), koszt_usd=("koszt_usd", "sum"))
    print(tabela.round(1).to_string())
    print("powody zakończenia bez odpowiedzi:\n" + w[w.odpowiedz.isna()].stop.astype(str).str[:100].value_counts().head(5).to_string())
    s = w[w.rola == "swiadek_wizualny"].czas
    if len(s) > 1 and s.max() > s.min():
        na_godz = len(s) / ((s.max() - s.min()).total_seconds() / 3600)
        print(f"świadek: {na_godz:.0f} budynków na godzinę, cały Wrocław ({BUDYNKI_MIASTA} budynków) ok. {BUDYNKI_MIASTA / na_godz:.0f} h")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Stan przebiegu: odpowiedzi modelu, wyniki zapasowe, przepustowość.")
    parser.add_argument("przebieg", help="nazwa pliku TOML bez .toml, np. arkusze_qwen")
    kontrola(parser.parse_args().przebieg)
