# wroclaw-population-agents

Szacujemy, ile osób naprawdę mieszka w każdym budynku we Wrocławiu. Celem jest dokładność na poziomie pojedynczego budynku.
Zacznij od `README.md` (całość na jednym przykładzie) i `docs/architektura.md` (agenci, pętla, który plik za co odpowiada).
Przebieg na serwerze z GPU krok po kroku: `docs/serwer.md`, wybór modelu: `docs/modele.md`.

## Polecenia

```bash
uv run pytest                                                                   # testy, bez sieci i bez modelu
uv run python -m agenci.eksperyment eksperymenty/arkusze_haiku.toml --na-sucho  # cały potok bez API i bez zapisu
docker compose build eksperyment                                                # na serwerze: po każdym `git pull`
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/arkusze_mistral_nano.toml   # 3 arkusze
docker compose run --rm -T eksperyment agenci.kontrola arkusze_mistral_nano     # czy przebieg jest zdrowy
```

## Przebieg na serwerze

- Kod siedzi w obrazie Dockera, a `data/`, `wyniki/` i `eksperymenty/` są zamontowane z dysku. Sam `git pull` nie zmienia kodu w kontenerze.
- Kolejność: adresy OSM i wysokości z LiDAR-u do `data/kafle/` (pierwszy raz może trwać godziny), świadek, pętla, szperacz.
  Każdy etap wypisuje postęp.
- Przerwany przebieg wznawia to samo polecenie. Nie usuwaj `data/kafle/`, `wyniki/eksperymenty/*.czesc.csv`
  ani `wyniki/eksperymenty.sqlite` (odpowiedzi modelu): to one pozwalają nie liczyć od nowa.
- W trakcie przebiegu nie zmieniaj promptów, modelu ani wzoru.
- Gdy model nie odpowiada, przebieg się nie zatrzymuje: budynek dostaje wynik z samego rekordu (`zapasowy`, powód w kolumnie `blad`).
  Dużo błędów na początku znaczy, że trzeba przerwać i sprawdzić `LOKALNY_URL`, `LOKALNY_KLUCZ` i nazwę modelu w pliku TOML.
- Ustawienia serwera i klucze idą do `.env`, a nie do `docker-compose.yml`. Pliku `.env` nie ma w gicie, a repozytorium jest publiczne.

## Zasady

- Stałe wzoru są z literatury (`docs/rubryka.md`). Nie dopasowujemy ich do spisu ani do SRLM.
- SRLM służy tylko do oceny, raz, na końcu. Nie wchodzi do promptów, pętli ani strojenia.
- Spis NSP 2021 to tylko sygnał dla agenta bilansującego, a nie wartość docelowa: jest niższy od rzeczywistej liczby mieszkańców.
- Kod ma być krótki: tylko to, czego używa prawdziwy przebieg. Nazwy, komentarze i dokumentacja są po polsku.
- Dokumentacja opisuje stan obecny, prostym językiem dla nowej osoby, bez historii zmian.
