"""Pobieranie z sieci odporne na zerwane połączenia: ponowienia z przerwami, a duże pliki od miejsca zerwania."""

import fcntl
import http.client
import os
import shutil
import ssl
import time
import urllib.error
import urllib.request

PRZERWY = (5, 15, 60, 180, 300)  # [s] czekanie przed kolejnymi próbami jednego pobrania, razem ok. 9 minut
DLUGIE_PRZERWY = (*PRZERWY, *[600] * 30)  # gdy awaria serwera zatrzymałaby cały przebieg: potem co 10 minut przez 5 godzin
BLEDY_SIECI = (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, ssl.SSLError)  # bez np. pełnego dysku


def ponawiaj(proba, nazwa, przerwy=PRZERWY):
    """Wynik proba(); po błędzie sieci czeka i próbuje znowu, a po ostatniej próbie albo gdy pliku nie ma (404), oddaje błąd."""
    for przerwa in (*przerwy, None):
        try:
            return proba()
        except BLEDY_SIECI as e:
            if przerwa is None or getattr(e, "code", None) in (404, 410):
                raise
            print(f"{nazwa}: {type(e).__name__}: {e}; ponawiam za {przerwa} s", flush=True)
            time.sleep(przerwa)


def pobierz_bajty(adres, timeout=600):
    """Cała odpowiedź serwera w pamięci (małe pliki i zapytania)."""
    def proba():
        with urllib.request.urlopen(adres, timeout=timeout) as odp:
            return odp.read()

    return ponawiaj(proba, adres.split("?")[0])


def pobierz_plik(adres, cel):
    """Duży plik zapisany w cel. Do końca pobierania ma końcówkę .czesc, a po zerwaniu kolejna próba (także w następnym
    uruchomieniu) dopisuje do niej resztę. Blokada pilnuje, żeby dwa pobierania naraz nie dopisywały do tego samego pliku."""
    czesc = cel.with_suffix(".czesc")

    def proba():
        with open(czesc, "ab") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            if cel.exists():  # w czasie czekania na blokadę skończył go inny proces
                czesc.unlink(missing_ok=True)
                return
            mam = os.fstat(f.fileno()).st_size
            zapytanie = urllib.request.Request(adres, headers={"Range": f"bytes={mam}-"} if mam else {})
            try:
                odp = urllib.request.urlopen(zapytanie, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code == 416:  # część nie jest krótsza od pliku na serwerze: następna próba zacznie od zera
                    f.truncate(0)
                raise
            with odp:
                if odp.headers.get_content_type() == "text/html":
                    raise urllib.error.URLError("serwer odesłał stronę HTML zamiast pliku")
                if odp.status != 206:  # całość od początku
                    f.truncate(0)
                    mam = 0
                razem = mam + int(odp.headers["Content-Length"])
                shutil.copyfileobj(odp, f, 1 << 20)
            f.flush()
            if (jest := os.fstat(f.fileno()).st_size) != razem:
                raise urllib.error.URLError(f"połączenie zerwane po {jest} z {razem} bajtów")
            czesc.rename(cel)

    ponawiaj(proba, cel.name)
