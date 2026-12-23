"""Postęp długich etapów na ekranie."""

import time


def z_postepem(wyniki, razem, co, co_ile=1):
    """Oddaje wyniki po kolei i wypisuje "co: n/razem, minuty": na starcie, co `co_ile` wyników i na końcu."""
    start = time.perf_counter()
    print(f"{co}: 0/{razem}", flush=True)
    for n, wynik in enumerate(wyniki, 1):
        yield wynik
        if n % co_ile == 0 or n == razem:
            print(f"{co}: {n}/{razem}, {(time.perf_counter() - start) / 60:.0f} min", flush=True)
