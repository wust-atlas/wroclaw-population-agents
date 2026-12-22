"""Pobieranie arkuszy przy serwerze, który zrywa połączenia: nic nie ginie i żaden urwany plik nie udaje gotowego."""

import os
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ortofoto import pobierz, siec

PLIK = os.urandom(300_000)


@pytest.fixture
def serwer(tmp_path, monkeypatch):
    zadania = Counter()

    class Zrywajacy(BaseHTTPRequestHandler):
        def do_GET(self):
            zadania[self.path] += 1
            if self.path == "/brak.tif":
                return self.send_error(404)
            od = int(self.headers["Range"][6:-1]) if "Range" in self.headers and self.path != "/bez_range.tif" else 0
            if od >= len(PLIK):
                return self.send_error(416)
            self.send_response(206 if od else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(PLIK) - od))
            self.end_headers()
            zerwij = zadania[self.path] <= 2 and self.path != "/dobry.tif"
            self.wfile.write(PLIK[od:od + 100_000] if zerwij else PLIK[od:])

        def log_message(self, *_):
            pass

    monkeypatch.setattr(pobierz, "DATA", tmp_path)
    monkeypatch.setattr(siec, "PRZERWY", (0, 0, 0))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Zrywajacy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path, zadania
    srv.shutdown()


def test_zerwane_pobieranie_dociaga_reszte_a_brak_pliku_nie_zatrzymuje_pozostalych(serwer):
    adres, data, zadania = serwer
    (data / "stary.czesc").write_bytes(PLIK[:150_000])  # zostało po przerwanym uruchomieniu
    (data / "caly.czesc").write_bytes(PLIK)  # przerwane tuż przed zmianą nazwy
    (data / "gotowy.tif").write_bytes(b"nie ruszac")
    nazwy = ["zerwany", "stary", "caly", "bez_range", "dobry"]
    with pytest.raises(SystemExit, match="Nie pobrano 1 plików.*brak.tif"):
        pobierz.pobierz_pliki([f"{adres}/{n}.tif" for n in ["brak", *nazwy, "gotowy"]])
    for n in nazwy:
        assert (data / f"{n}.tif").read_bytes() == PLIK, n
        assert not (data / f"{n}.czesc").exists()
    assert (data / "gotowy.tif").read_bytes() == b"nie ruszac" and zadania["/gotowy.tif"] == 0


def test_dwa_pobierania_naraz_nie_psuja_pliku(serwer):
    adres, data, _ = serwer
    watki = [threading.Thread(target=siec.pobierz_plik, args=(f"{adres}/zerwany.tif", data / "zerwany.tif")) for _ in range(6)]
    for w in watki:
        w.start()
    for w in watki:
        w.join()
    assert (data / "zerwany.tif").read_bytes() == PLIK and not list(data.glob("*.czesc"))
