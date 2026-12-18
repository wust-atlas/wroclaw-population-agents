"""Pobiera do data/ trzy zbiory, których potok nie ściąga po drodze: BDOT10k, NSP 2021 i SRLM.

    python -m ortofoto.dane

Każdy plik ma sumę SHA-256 tej wersji, na której liczymy, więc na każdym komputerze dane są te same. Gotowe pliki
z dobrą sumą są pomijane. NSP i SRLM idą prosto ze źródła (GUS, BIP UMW). BDOT10k GUGiK udostępnia tylko w bieżącej
wersji, więc naszą (2026-06-19) trzymamy w wydaniu repozytorium na GitHubie.
"""

import hashlib
import io
import urllib.request
import zipfile

from ortofoto import DATA

ZBIORY = [  # (adres paczki zip, {nazwa pliku w paczce: (ścieżka w data/, SHA-256)})
    ("https://github.com/wust-atlas/wroclaw-population-agents/releases/download/dane-bdot-2026-06-19/"
     "BDOT10k_0264_OT_BUBD_A_2026-06-19.zip", {
        "PL.PZGiK.337.0264__OT_BUBD_A.xml": ("0264_powiat_m.Wrocław/BDOT10K/PL.PZGiK.337.0264__OT_BUBD_A.xml",
                                             "25bc5bc16b0ff04a99e133ef59416dcb425cff7811687aec82f44bbea9a6333c")}),
    ("https://geo.stat.gov.pl/atom-web/download/?fileId=219f0aa4aad8ef6a3058001b73ddf3ed&name=Grid_125_XLS.zip", {
        "Grid_125_1.xlsx": ("populacja/Grid_125_1.xlsx", "4084c6ef7d08aa6b6f01d57aa6824bc37d9199daf6b5d2dbc6a5edf4c76d6c9a"),
        "Grid_125_2.xlsx": ("populacja/Grid_125_2.xlsx", "b904857e33a3f0b01d61b935d98fae578cc6a64f3895c5708ae1803310b80b96")}),
    ("https://bip.um.wroc.pl/attachments/download/139320", {  # załączniki raportu UWr dla UMW
        f"SRLM_Wroclaw_20221231.{k}": (f"SRLM/SRLM_Wroclaw_20221231.{k}", s) for k, s in {
            "shp": "acd4064ad3fe9a331e85c238c8049f93d1c65e95422c83ced432e4952792fc15",
            "shx": "66a0e1cf3b42fb620c40aaf5feb01e433ed3f884f84e718d0898b7020d79505d",
            "dbf": "4d7a6464ef81c3d47229044bb2671de402d5364ed946facd852f62bb3f83cfd4",
            "prj": "d747e87ee8b2387389829020bac16865adcdd4016fa365f469c30cd5ebf23737",
            "cpg": "3ad3031f5503a4404af825262ee8232cc04d4ea6683d42c5dd0a2f2a27ac9824",
            "xlsx": "b5a6586ebb51d8f2be20b394323fef081387c644484fe7f71311b62f08d3f155"}.items()}),
]


def _suma(dane):
    return hashlib.sha256(dane).hexdigest()


def pobierz_dane():
    for adres, pliki in ZBIORY:
        brak = {n: (DATA / sciezka, suma) for n, (sciezka, suma) in pliki.items()
                if not (DATA / sciezka).exists() or _suma((DATA / sciezka).read_bytes()) != suma}
        if not brak:
            continue
        print(f"pobieram {adres}")
        with urllib.request.urlopen(adres, timeout=600) as odp:
            paczka = zipfile.ZipFile(io.BytesIO(odp.read()))
        w_paczce = {n.rsplit("/", 1)[-1]: n for n in paczka.namelist()}  # SRLM leży w podkatalogu paczki
        for nazwa, (cel, suma) in brak.items():
            dane = paczka.read(w_paczce[nazwa])
            if _suma(dane) != suma:
                raise ValueError(f"{nazwa} z {adres} ma inną sumę SHA-256 niż nasza wersja; źródło zmieniło plik")
            cel.parent.mkdir(parents=True, exist_ok=True)
            cel.write_bytes(dane)
            print(f"  {cel.relative_to(DATA)}")
    print("dane w porządku")


if __name__ == "__main__":
    pobierz_dane()
