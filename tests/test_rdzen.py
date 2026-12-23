"""Reguły, których złamanie po cichu psuje wyniki: wzór, flaga rozjazdu, odcięcie świadka od liczb ze spisu i podział liczby szperacza."""

from dataclasses import replace

import pandas as pd

from agenci.estymatory import z_rekordu, ze_wzoru
from agenci.karta import Karta
from agenci.petla import bilans, wazne_pytania
import geopandas as gpd
from shapely.geometry import box

from agenci.szperacz import podzial, z_sieci

KARTA = Karta(id="a", pow_zabudowy_m2=100.0, h_m=12.0, zrodlo_h="z kondygnacji", kondygnacje=4.0, funkcja="budynek wielorodzinny",
              funkcje="budynek wielorodzinny", kategoria="eksploatowany", mieszkalny_bdot=True)


def obs(typ, udzial=1.0, stan="uzytkowany", gestosc=1.0, widac=True, pewnosc=0.8):
    return {"typ": typ, "udzial_mieszkalny": udzial, "gestosc": gestosc, "stan": stan, "widac_mieszkania": widac, "pewnosc": pewnosc}


def test_wzor():
    assert ze_wzoru(obs("kamienica", 0.5), KARTA) == 100 * 4 * 0.5 / 37.08  # kondygnacje z BDOT10k
    assert ze_wzoru(obs("blok_nowy", gestosc=2.0), KARTA) == 100 * 4 * 2.0 / 37.08  # mikrokawalerki: gęściej niż typowo
    assert ze_wzoru(obs("zbiorowy"), KARTA) == 100 * 4 / 31.0
    assert ze_wzoru(obs("dom_jednorodzinny", gestosc=2.0), KARTA) == 2.88 * 2  # dom z dwoma mieszkaniami
    assert z_rekordu(KARTA) == 100 * 4 / 37.08  # wynik zapasowy: klasa z BDOT10k, mnożniki 1


def test_budynek_niemieszkalny_wymaga_sladow_mieszkan_i_pewnosci():
    uczelnia = replace(KARTA, funkcja="szkoła wyższa", funkcje="szkoła wyższa", mieszkalny_bdot=False)
    assert ze_wzoru(obs("kamienica", 0.5, widac=True, pewnosc=0.8), uczelnia) == 100 * 4 * 0.5 / 37.08
    assert ze_wzoru(obs("kamienica", 0.5, widac=True, pewnosc=0.5), uczelnia) == 0.0  # za mało pewny
    assert ze_wzoru(obs("kamienica", 0.5, widac=False, pewnosc=0.9), uczelnia) == 0.0  # nie widać mieszkań
    assert ze_wzoru(obs("kamienica", widac=False, pewnosc=0.3), KARTA) == 100 * 4 / 37.08  # budynek mieszkalny: bez progu
    assert ze_wzoru(obs("uslugi"), KARTA) == 0.0
    assert ze_wzoru(obs("kamienica", stan="pustostan"), KARTA) == 0.0
    assert ze_wzoru(obs("inny"), KARTA) == 100 * 4 / 37.08  # typ "inny" w budynku mieszkalnym: klasa z BDOT10k


def test_bilans_porownuje_ze_spisem_bez_skalowania():
    u = pd.Series({("a", "k1"): 0.5, ("a", "k2"): 0.5}).rename_axis(["id", "kod"])  # budynek leży po połowie w dwóch kwadratach
    b = bilans(pd.Series({"a": 400.0}), u, pd.Series({"k1": 100, "k2": 300}))
    assert b.szacunek.sum() == 400
    assert b.flaga.tolist() == [True, False]  # 200 wobec 100 to rozjazd, 200 wobec 300 jest na progu ilorazu 1,5


def test_pytanie_do_swiadka_nie_ma_liczb_ze_spisu():
    pytania = [{"budynek": "a", "atrybut": "typ", "pytanie": "Spis ma 33,5 os., a BDOT10k 8 kond. Co widać?"},
               {"budynek": "a", "atrybut": "stan", "pytanie": "drugie o ten budynek"}, {"budynek": "x", "atrybut": "typ", "pytanie": "spoza listy"}]
    wynik = wazne_pytania(pytania, {"a"}, set())
    assert [p["pytanie"] for p in wynik] == ["Spis ma … os., a BDOT10k … kond. Co widać?"]


def test_szperacz_zmienia_szacunek_tylko_ze_zrodlem():
    znalezione = {"znalezione": "mieszkania", "liczba": 100, "zrodlo": "https://przyklad.pl", "cytat": "100 mieszkań"}
    assert z_sieci(znalezione) == 171.0  # 1,71 osoby na mieszkanie
    assert z_sieci(znalezione | {"znalezione": "miejsca"}) == 100.0
    assert z_sieci(znalezione | {"zrodlo": ""}) is None
    assert z_sieci(znalezione | {"znalezione": "brak"}) is None
    assert z_sieci(None) is None  # odmowa modelu


def test_suma_w_rejonach_dzieli_budynek_na_granicy():
    import geopandas as gpd
    from shapely.geometry import box

    from agenci.srlm import suma_w_rejonach

    rejony = gpd.GeoDataFrame({"nazwa": ["A", "B"], "ludnosc": [1.0, 1.0]}, geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10)], crs=2177)
    rejony.index = pd.Index([30, 31], name="NR_REJ")
    bud = gpd.GeoDataFrame(geometry=[box(2, 2, 4, 4), box(8, 2, 12, 4)], index=pd.Index(["w", "g"], name="id"), crs=2177)
    s = suma_w_rejonach(pd.Series({"w": 10.0, "g": 100.0}), bud, rejony)
    assert s.to_dict() == {30: 10.0 + 50.0, 31: 50.0}  # "g" leży po połowie w obu rejonach
    assert s.sum() == 110.0


def test_paczki_dziela_kwadraty_i_sprzeczne():
    from agenci.petla import PACZKA, PACZKA_SPRZECZNYCH, _paczki

    assert _paczki(["k1", "k2"], ["s1"]) == [(["k1", "k2"], ["s1"])]  # mały przebieg: jedno wywołanie
    kody, sprz = [f"k{i}" for i in range(PACZKA + 1)], [f"s{i}" for i in range(PACZKA_SPRZECZNYCH + 1)]
    p = _paczki(kody, sprz)
    assert [len(k) for k, _ in p] == [PACZKA, 1, 0] and [len(s) for _, s in p] == [0, PACZKA_SPRZECZNYCH, 1]
    assert _paczki([], []) == []


def test_liczba_szperacza_idzie_do_segmentow_wedlug_wzoru():
    b = gpd.GeoDataFrame({"kondygnacje": [8.0, 2.0]}, geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10)], index=["wiezowiec", "pawilon"])
    wzor = pd.Series({"wiezowiec": 378.0, "pawilon": 0.0})  # świadek: pawilon to usługi
    assert podzial(802, wzor, b).to_dict() == {"wiezowiec": 802.0, "pawilon": 0.0}
    assert podzial(802, wzor * 0, b).to_dict() == {"wiezowiec": 641.6, "pawilon": 160.4}  # wzór daje 0: według powierzchni brutto


def test_przebieg_calego_miasta_bierze_tylko_arkusze_z_4_kierunkami(monkeypatch):
    from ortofoto import arkusze

    def arkusz(godlo, x):
        return arkusze.Arkusz(f"{godlo}.tif", godlo, (x, 0, x + 10, 10))

    monkeypatch.setattr(arkusze, "ARKUSZE", {k: [arkusz("pelny", 0)] for k in "NEW"} | {"S": [arkusz("pelny", 0), arkusz("tylko_S", 10)]})
    assert arkusze.zasieg.__wrapped__().bounds == (0, 0, 10, 10)


def test_przygotowanie_budynkow_przetrwa_awarie_serwera(monkeypatch, tmp_path):
    """Pusta odpowiedź, odpowiedź bez części danych i długa awaria nie wywracają przebiegu, a kafel bez adresów jest poprawny."""
    import io
    import json

    import rasterio

    from ortofoto import budynki, siec

    pytane = []

    def serwer(*odpowiedzi):
        kolejka = iter(odpowiedzi)

        def urlopen(zapytanie, timeout=None):
            pytane.append(getattr(zapytanie, "full_url", zapytanie))
            odp = next(kolejka)
            if isinstance(odp, Exception):
                raise odp
            return io.BytesIO(odp)

        monkeypatch.setattr(budynki.urllib.request, "urlopen", urlopen)

    monkeypatch.setattr(siec.time, "sleep", lambda s: None)
    monkeypatch.setattr(budynki, "KAFLE", tmp_path / "kafle")

    urwane = json.dumps({"elements": [], "remark": "runtime error: Query timed out"}).encode()
    serwer(b"", urwane, json.dumps({"elements": []}).encode())
    assert budynki.wczytaj_adresy(box(0, 0, 10, 10)).empty
    assert pytane == [budynki.OVERPASS[0], budynki.OVERPASS[1], budynki.OVERPASS[0]]

    raster = b"ncols 2\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\n10 20\n"
    serwer(*[TimeoutError("The read operation timed out")] * 20, b"<ServiceException/>", b"--wcs\n\n" + raster + b"--wcs--")
    with rasterio.open(budynki.model_wysokosci("nmpt", 0, 0)) as r:
        assert r.read(1).tolist() == [[10, 20]]
