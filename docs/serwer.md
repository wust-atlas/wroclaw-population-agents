# Cały Wrocław na serwerze z Qwen3.8-27B

Instrukcja krok po kroku dla przebiegu `eksperymenty/wroclaw_qwen.toml`: 826 arkuszy ortofotomapy skośnej, ok. 70 tys. budynków
z BDOT10k (51 tys. mieszkalnych), ocena na 375 rejonach SRLM. Kolejność: próba na 3 arkuszach, cały Wrocław, ablacje, ocena.
Wszystko idzie przez `docker compose` (plik `docker-compose.yml` w katalogu repozytorium), a polecenia uruchamiamy przez SSH.

## Kto co uruchamia

Serwer z GPU ma prowadzący. Nasz `docker compose` stawia na nim dwa kontenery: serwer modelu `vllm-qwen` (Qwen3.8-27B przez API zgodne z OpenAI)
i `eksperyment` (nasz potok). Potok musi działać tam, gdzie leżą arkusze ortofotomapy: czyta je z dysku, wycina zdjęcia
budynków i wysyła do modelu tylko te wycinki. Jeśli prowadzący wystawia model sam, nie uruchamiamy serwera modelu, a jego adres
wpisujemy w `LOKALNY_URL` w `.env`.

Do ustalenia z prowadzącym:

- jakie GPU (BF16 potrzebuje karty 80 GB; na mniejszej `Qwen/Qwen3.8-27B-FP8`, krok 4),
- czy serwer ma ok. 360 GB wolnego miejsca, Dockera z NVIDIA Container Toolkit i dostęp do internetu,
- ile czasu możemy zajmować GPU (szacunek dla całego miasta daje próba, krok 5).

## Co gdzie pracuje

- **GPU** obsługuje model. Czas przebiegu zależy prawie wyłącznie od GPU.
- **CPU i RAM** obsługują potok: wczytanie budynków, wycinki ze zdjęć, rubryka, pętla. Potok zajmuje kilka do kilkunastu GB RAM.
- **Internet** jest potrzebny do pobrania arkuszy (GUGiK), kafli LiDAR-u (WCS GUGiK), punktów adresowych (Overpass OSM), wag
  modelu (Hugging Face) oraz dla szperacza, który szuka w sieci przez API Claude (Haiku).
- **Dysk:** zmierzone rozmiary są w tabeli. Wolne miejsce sprawdź poleceniem `df -h` przed pobieraniem.

| Dane | Pliki | Razem | Skąd |
| --- | --- | --- | --- |
| Arkusze ortofotomapy (826 godeł × 4 kierunki, nalot 2025) | 3304 | 247 GB | pobiera potok (krok 2) |
| LiDAR: NMPT i NMT, kafle 1 km z budynkami | 280 + 280 | 4 GB | pobiera potok (krok 3) |
| Punkty adresowe OSM, kafle 2 km | 109 | 34 MB | pobiera potok (krok 3) |
| BDOT10k, NSP 2021, SRLM | 9 | 162 MB | pobiera potok (krok 1) |
| Obraz Dockera potoku | | ok. 1,5 GB | `docker compose build` |
| Wagi Qwen3.8-27B w BF16 (27 mld parametrów × 2 B) | | 54 GB | wolumen `hf-cache` vLLM |
| Wyniki i log modelu (rozumowanie, prompty) | | kilka GB | `wyniki/` |

## 0. Kod, Docker i plik .env

```bash
git clone https://github.com/wust-atlas/wroclaw-population-agents.git && cd wroclaw-population-agents
docker run --rm --gpus all ubuntu nvidia-smi        # Docker widzi GPU
mkdir -p data wyniki                                # przed pierwszym `docker compose run`, inaczej Docker założy je jako root
docker compose build eksperyment                    # obraz potoku
docker compose run --rm --entrypoint pytest eksperyment   # testy w kontenerze
cat > .env <<EOF
UID=$(id -u)
GID=$(id -g)
ANTHROPIC_API_KEY=...
ROWNOLEGLE=32
COMPOSE_PROFILES=qwen
EOF
```

`.env` czyta `docker compose`: z `UID` i `GID` pliki w `wyniki/` należą do nas, a nie do roota. `ANTHROPIC_API_KEY` jest
potrzebny tylko szperaczowi (Haiku z wyszukiwarką, ok. 80 USD na całe miasto); konto musi mieć środki. `ROWNOLEGLE` to liczba
zapytań do vLLM naraz: vLLM łączy je w paczki, więc więcej znaczy szybciej, do granicy pamięci GPU. Szperacze idą osobno,
najwyżej 8 naraz (`ROWNOLEGLE` w `szperacz.py`). `COMPOSE_PROFILES` wybiera serwer modelu (`docs/modele.md`). Pliku `.env`
nie ma w gicie.

Każde długie polecenie uruchamiaj w `tmux` (sesja przetrwa rozłączenie SSH; wyjście: Ctrl-b d, powrót: `tmux a -t nazwa`)
i z `tee`, bo `docker compose run --rm` usuwa kontener razem z jego logiem. `-T` wyłącza terminal, więc `tee` dostaje czysty tekst.

## 1. BDOT10k, NSP i SRLM (162 MB)

```bash
docker compose run --rm -T eksperyment ortofoto.dane
```

Pobiera trzy zbiory do `data/` i sprawdza każdy plik sumą SHA-256, więc na serwerze są te same dane co u nas (README,
sekcja „Instalacja i dane”). Robi to też samo `ortofoto.pobierz` z kroku 2, jeśli danych brak; ten krok tylko sprawdza je wcześniej.

## 2. Arkusze ortofotomapy (247 GB)

```bash
tmux new -s pobieranie
docker compose run --rm -T eksperyment ortofoto.pobierz --srlm --tylko-lista   # ile plików, bez pobierania
docker compose run --rm -T eksperyment ortofoto.pobierz --srlm 2>&1 | tee wyniki/pobieranie.log
```

`--srlm` bierze wszystkie arkusze, które przecinają rejony SRLM, z najnowszego nalotu, 4 pliki naraz (`--naraz 8` zmienia tę liczbę). Zerwane połączenie
kod ponawia sam. Plik, który mimo to się nie pobierze, nie zatrzymuje pozostałych, a na końcu jest lista nieudanych. Przerwane
pobieranie wznawia to samo polecenie: gotowe pliki są pomijane, a niedokończone (końcówka `.czesc`) dociągane od miejsca
przerwania. Skorowidz arkuszy zapisuje się w `data/skorowidz_ukosne.gpkg`.

Pliki idą arkusz po arkuszu: 4 kierunki jednego, potem następny. Przebieg całego miasta bierze tylko arkusze z kompletem
4 kierunków, więc może ruszyć na tych, które już są (krok 6). Ile ich jest:

```bash
ls data/*_[NESW].tif | sed 's/.*_\(.*\)_[NESW].tif/\1/' | sort | uniq -c | grep -c '^ *4 '
```

Próba z kroku 5 potrzebuje tylko trzech arkuszy, więc może ruszyć w trakcie pobierania. W drugim oknie:

```bash
docker compose run --rm -T eksperyment ortofoto.pobierz 6.148.12.04.2 6.148.12.04.4 6.148.12.05.1
```

## 3. Budynki, LiDAR i adresy, zanim ruszy model

Po pobraniu wszystkich arkuszy:

```bash
docker compose run --rm -T --entrypoint python eksperyment -c \
  "from ortofoto.budynki import wczytaj_budynki; b = wczytaj_budynki(); print(len(b), b.zrodlo_h.value_counts())"
```

Za pierwszym razem pobiera do `data/kafle/` 280 par kafli LiDAR-u i 109 kafli punktów adresowych OSM; to może trwać 1–3 godziny.
Postęp widać na ekranie. Oba serwery bywają przeciążone: kod ponawia wtedy zapytania przez ponad 5 godzin, a jeśli mimo to padnie,
uruchom polecenie jeszcze raz (gotowe kafle zostają).
Robimy to osobno, żeby GPU nie czekało na pobieranie.

## 4. Serwer modelu (vLLM)

```bash
docker compose up -d                         # serwer z COMPOSE_PROFILES; pierwszy start pobiera wagi (54 GB) do wolumenu hf-cache
docker compose logs -f                       # czekamy na "Application startup complete"
curl -s http://localhost:8000/v1/models      # zwraca nazwę modelu
```

Ustawienia są w `docker-compose.yml` i pochodzą z przepisu vLLM dla Qwen3.8 (obraz `vllm/vllm-openai:qwen38`, vLLM 0.17 lub nowszy):

- `--reasoning-parser qwen3`: rozumowanie modelu trafia do osobnego pola, a nie do JSON-a odpowiedzi. Potok zapisuje je
  w kolumnie `rozumowanie` logu.
- `--max-model-len 131072`: bilansujący w pętli wysyła do ok. 100 tys. tokenów i dostaje do 16 tys. (`MAX_TOKENS` w `llm.py`).
  Przy mniejszej wartości vLLM odrzuca zapytania, a w logu pojawia się `stop` = `odrzucone: ...`.
- `--limit-mm-per-prompt {"image":8}`: świadek wysyła do 8 zdjęć (do 4 widoków i do 4 fasad, JPEG do 768 px).
- Na karcie mniejszej niż 80 GB: `QWEN_MODEL=Qwen/Qwen3.8-27B-FP8` w `.env` i ta sama nazwa w polu `model` wszystkich plików
  `eksperymenty/*qwen*.toml`. Przy kilku GPU: `QWEN_TP=<liczba kart>`.
- Inny model (Mistral 5 Nano albo Flash): `docs/modele.md`.

Potok wysyła zapytania funkcją `_wyslij_lokalnie` w `src/agenci/llm.py`: `chat.completions`, zdjęcia jako data URL w base64,
odpowiedź ograniczona schematem JSON, poziom rozumowania `EFFORT` (domyślnie `medium`) w postaci, jaką zna model (`_wysilek`).

## 5. Próba na trzech arkuszach

Najpierw zapisujemy, na czym liczymy (bez tego nie odtworzymy przebiegu):

```bash
mkdir -p wyniki/meta
git rev-parse HEAD > wyniki/meta/commit.txt
docker compose config --no-interpolate > wyniki/meta/compose.yml     # bez interpolacji, żeby klucz API nie trafił do pliku
docker compose images > wyniki/meta/obrazy.txt
curl -s http://localhost:8000/version > wyniki/meta/vllm_wersja.json
curl -s http://localhost:8000/v1/models > wyniki/meta/vllm_modele.json
nvidia-smi > wyniki/meta/gpu.txt
```

Potem próba, ok. 680 budynków:

```bash
tmux new -s proba
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/arkusze_qwen.toml 2>&1 | tee wyniki/arkusze_qwen.log
docker compose run --rm -T eksperyment agenci.kontrola arkusze_qwen
```

`agenci.kontrola` wypisuje stan przebiegu. Próba jest udana, gdy:

- **wynik zapasowy** jest bliski 0; przy wielu sprawdź „najczęstsze błędy” i „powody zakończenia bez odpowiedzi”,
- **odrzucone** = 0 we wszystkich rolach, zwłaszcza `bilansujacy` (najdłuższy prompt; polski tekst w tokenizerze Qwena bywa
  dłuższy niż w Haiku, na którym dobrano `PACZKA` w `petla.py`),
- **z_rozumowaniem** ≈ liczba wywołań Qwena, a **ze_sladem** ≈ liczba wywołań szperacza: log do analizy jakościowej się zapisuje,
- **typy i mnożniki mają sens:** rozkład typów podobny do `arkusze_haiku`, mediany udziału i gęstości blisko 1,
- **szperacz** znalazł liczbę dla akademików (w próbie na Haiku m.in. Dwudziestolatka 802, Labirynt 336, Kredka 503),
- **przepustowość:** ostatnia linia podaje budynki na godzinę i szacunek dla całego miasta. Ten czas ustalamy z prowadzącym.

Wynik porównaj z `wyniki/eksperymenty/arkusze_haiku.csv` (te same budynki, ten sam prompt). Na tych trzech rejonach SRLM niczego
nie stroimy: ocena na SRLM jest raz, na końcu.

## 6. Cały Wrocław

Przebieg wczytuje listę arkuszy raz, przy starcie, i liczy budynki na tych, które mają komplet 4 kierunków. Można go więc puścić
w trakcie pobierania, a po pobraniu reszty uruchomić to samo polecenie jeszcze raz. Budynki z tymi samymi zdjęciami biorą
odpowiedź świadka z pamięci, a model dostaje tylko nowe i te przy krawędzi, które miały niepełne widoki. Wynik końcowy to ten
z przebiegu na wszystkich arkuszach:

```bash
ls data/*.tif | wc -l              # 3304
ls data/*.czesc 2>/dev/null | wc -l   # 0
tmux new -s wroclaw
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/wroclaw_qwen.toml 2>&1 | tee -a wyniki/wroclaw_qwen.log
docker compose run --rm -T eksperyment agenci.kontrola wroclaw_qwen | tee wyniki/meta/kontrola_wroclaw_qwen.txt
```

- Każdy etap wypisuje postęp (świadek co 100 budynków), a pierwsze 5 błędów świadka od razu widać na ekranie. Gdy błędy są od
  początku, przerwij przebieg i sprawdź serwer modelu: bez niego budynki dostają wynik z samego rekordu.
- **Wznawianie:** każdy gotowy budynek trafia od razu do `wyniki/eksperymenty/wroclaw_qwen.czesc.csv`, a każda odpowiedź modelu
  do `wyniki/eksperymenty.sqlite`. Po awarii (restart serwera, vLLM, rozłączenie) uruchom to samo polecenie: budynki z pliku
  `.czesc.csv` są pomijane, a pętla i szperacz dostają te same prompty, więc ich odpowiedzi przychodzą z pamięci.
- **W trakcie przebiegu nie zmieniaj kodu, promptów ani modelu.** Po takiej zmianie usuń `.czesc.csv`, bo jego wiersze pochodzą
  ze starego promptu.
- Budynek, dla którego model nie da poprawnej odpowiedzi po 5 próbach, dostaje wynik z samej rubryki i rekordu (`zapasowy`).
  Gdy vLLM był przez chwilę niedostępny, takich budynków jest dużo: uruchom przebieg jeszcze raz, a model dostanie tylko je.
- Grupa budynków, przy której szperacz dostał błąd API, ma `znalezione = brak` i błąd w `cytat`; powtórka przebiegu spróbuje znowu.
- Wynik: `wyniki/eksperymenty/wroclaw_qwen.csv` (jeden wiersz na budynek) oraz `__dialog.csv` i `__bilans.csv` z pętli.

## 7. Ablacje

Każda odpowiedź modelu zostaje w `wyniki/eksperymenty.sqlite` pod kluczem z modelu, `EFFORT`, promptu i zdjęć, a identyczne
zapytanie nie idzie drugi raz do modelu. Dlatego po kroku 6 ablacje prawie nie zajmują GPU:

```bash
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/wroclaw_objetosc_bdot.toml 2>&1 | tee wyniki/wroclaw_objetosc_bdot.log
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/wroclaw_z_rekordu.toml 2>&1 | tee wyniki/wroclaw_z_rekordu.log
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/wroclaw_qwen_szperacz.toml 2>&1 | tee wyniki/wroclaw_qwen_szperacz.log
```

| Wariant | Skąd wynik | Kolumna |
| --- | --- | --- |
| Baseline: objętość | `wroclaw_objetosc_bdot` (bez modelu) | `objetosc_m3`, ludność NSP rozłożona wg objętości |
| Wzór z rekordu | `wroclaw_z_rekordu` (bez modelu) | `mieszkancy` |
| Świadek | `wroclaw_qwen` | `mieszkancy_r0` |
| Świadek i pętla | `wroclaw_qwen` | `mieszkancy_wzor` |
| Świadek i szperacz | `wroclaw_qwen_szperacz` (świadek z pamięci, nowe są tylko zapytania szperacza o inne budynki) | `mieszkancy` |
| Pełny system | `wroclaw_qwen` | `mieszkancy` |

Ablacja po modelu albo po `EFFORT` byłaby pełnym nowym przebiegiem (`EFFORT` jest stałą w `llm.py`). Uruchamiaj przebiegi
po kolei, nie równolegle: wszystkie piszą do jednej bazy SQLite.

## 8. Ocena

```bash
docker compose run --rm -T eksperyment agenci.ewaluacja | tee wyniki/meta/ewaluacja.txt
```

Jedna tabela dla wszystkich przebiegów i etapów z tabeli wyżej: poziom, Spearman, WAPE na rejonach SRLM, sam NSP dla porównania,
a pod nią rejony z największym rozjazdem w obie strony. SRLM nie wchodzi do żadnego promptu ani do pętli; oglądamy go tylko tutaj.

## 9. Co zabrać z serwera

Zanim zwolnimy serwer albo usuniemy arkusze:

- `wyniki/` w całości: CSV przebiegów, `eksperymenty.sqlite` (prompty, odpowiedzi, rozumowanie, zapytania szperacza, czasy),
  logi i `wyniki/meta/`. Bazę kopiujemy po zakończeniu przebiegów, gdy nic do niej nie pisze.
- `data/kafle/` (4 GB): wysokości z LiDAR-u i adresy, żeby wyniki dało się analizować na laptopie bez ponownego pobierania.
- **Wycinki zdjęć**, jeśli będą potrzebne do analizy albo na stronę (`docs/strona.md`). W logu obrazy są tylko jako skrót,
  a odtworzyć je można wyłącznie z arkuszy, które leżą na serwerze. 8 obrazów po ok. 40 KB na budynek mieszkalny to ok. 16 GB
  dla całego miasta.

```bash
rsync -av serwer:ortofotomapa/wyniki/ wyniki_serwer/
rsync -av serwer:ortofotomapa/data/kafle/ data/kafle/
```
