# Architektura

VLM (model, który widzi obrazy) opisuje budynek, a liczbę mieszkańców liczy wzór. LLM to model, który dostaje sam tekst. Spis NSP 2021 wpływa na wynik tylko przez pytania agenta bilansującego. Wzór nie potrzebuje sumy kwadratu, więc działa też dla osiedli oddanych po spisie.

![Architektura systemu](architektura.png)

Ocenę robimy raz, na końcu: sumy szacunków w rejonach porównujemy z SRLM, szacowaną rzeczywistą liczbą mieszkańców w 375 rejonach komunikacyjnych (raport UWr dla UMW, 2023), której nie widzi żaden agent. SRLM liczy też niezameldowanych, więc jest o ok. 33% wyższy od spisu; oceniamy rejony, których co najmniej 95% powierzchni mieszkalnej z BDOT10k ma predykcję. Baseline objętość × BDOT dostaje tam ludność NSP rozłożoną według objętości. Przebieg na całym mieście opisuje [serwer.md](serwer.md).

*Estimator* to na rysunku wzór, nie pole `estymator` z TOML. Rysunek upraszcza trzy rzeczy: pierwsze przejście świadka jest przed opcjonalną pętlą, strzałka agent-świadek biegnie przez filtr w kodzie, a o budynek można pytać też bez flagi. Jeden budynek krok po kroku, pochodzenie rubryki i miary oceny opisuje README.

## Dane w kodzie

| Postać | Co zawiera |
| --- | --- |
| Budynek | wiersz GeoDataFrame o id `lokalnyId` z BDOT10k: obrys, `funkcja`, `kategoria` (stan), `kondygnacje`, `h` (wysokość) |
| Kwadrat | kod `CRS3035RES125mN3135000E4814125` (współrzędne narożnika), `ludnosc` |
| Karta | pola rekordu oraz `widoki` i `fasady`: kierunek → obraz RGB, najwyżej 768 px |
| Obserwacja | JSON świadka: `uzasadnienie`, `widac_mieszkania` (tak/nie), `typ`, `stan` (`uzytkowany`, `w_budowie`, `pustostan`), `udzial_mieszkalny` (0-1), `gestosc` (0,3-3), `pewnosc` |

Model dostaje do 8 obrazów, każdy z podpisem, np. `Widok N: kamera patrzy na północ, widać ścianę południową.` Rekord to powierzchnia, funkcje, kondygnacje, stan, wysokość z LiDAR-u i to, ile osób da wzór dla klasy z rekordu przy obu mnożnikach równych 1. Podstawa budynku leży na gruncie, więc bywa przykryta dachem sąsiada.

| Wynik w `wyniki/` | Wiersz | Główne kolumny |
| --- | --- | --- |
| `eksperymenty/<przebieg>.csv` | budynek | `budynek`, `mieszkancy` (wynik; w baseline'ach `objetosc_m3`), `blad` (wyjątek); z modelem też obserwacja, `zapasowy` (wynik z samego rekordu, bo świadek nie odpowiedział) i `koszt_usd`; z pętlą też `typ_r0` itd. (przed pętlą), `mieszkancy_r0`, `_r1`, `_r2`, `dopytany`, `zmieniony`, `nowa_zabudowa`; ze szperaczem `mieszkancy_wzor`, `szukany`, `znalezione`, `liczba_z_sieci`, `zrodlo`, `cytat` |
| `eksperymenty/<przebieg>.czesc.csv` | budynek | gotowe wiersze świadka w trakcie przebiegu; służy do wznowienia i znika po zapisaniu wyniku |
| `…__bilans.csv` | kwadrat po rundzie | `kod`, `ludnosc`, `szacunek` (suma szacunków, bez skalowania), `iloraz`, `flaga`, `runda` (stan po tylu rundach, 0: przed pętlą) |
| `…__dialog.csv` | zdarzenie rozmowy | `runda`, `rodzaj` (`kwadrat`, `pytanie`, `nowa_zabudowa`), `kod`, `diagnoza`, `uzasadnienie`, `budynek`, `atrybut`, `pytanie`, `odpowiedz`, `zmiana`, `mieszkancy_przed`, `_po` |
| `eksperymenty.sqlite` | wywołanie modelu | `rola`, `prompt`, `odpowiedz`, `stop`, tokeny, koszt, czas, `rozumowanie` (myślenie modelu), `narzedzia` (zapytania szperacza i znalezione strony) |

## Agenci

Agent to jedno bezstanowe wywołanie modelu z odpowiedzią w JSON wymuszonym schematem; narzędzia ma tylko szperacz. Stan trzyma kod, a wszystkie role obsługuje jeden `model` z TOML; szperacz może mieć własny `model_szperacza`. Szperacz na Claude szuka wyszukiwarką API Anthropic, a na modelu lokalnym woła dwa narzędzia, które wykonuje nasz kod: `szukaj` (SearXNG, 5 wyników) i `otworz` (tekst strony); JSON daje osobne wywołanie końcowe z notatkami z szukania (`_szukaj_lokalnie` w `llm.py`). Wywołania idą przez `llm.Klient`: model `claude-*` do API Anthropic, każdy inny (np. `Qwen/Qwen3.8-27B` albo Mistral 5, `docs/modele.md`) do serwera vLLM zgodnego z API OpenAI (`LOKALNY_URL`). Klient zapisuje odpowiedzi w SQLite, więc każda zmiana promptu to nowe wywołania, a przerwany przebieg wznawia się od miejsca awarii.

| Agent | Kiedy | Dostaje | Zwraca |
| --- | --- | --- | --- |
| Świadek (VLM) | raz na budynek | obrazy i rekord BDOT10k | obserwację |
| Agent bilansujący (LLM) | raz w rundzie na paczkę kandydatów (do 25 kwadratów z flagą) | kwadraty z flagą (spis, szacunek, obserwacje i szacunki budynków), budynki sprzeczne z rekordem, historię pytań | `kwadraty` (diagnozy), `pytania`, `nowa_zabudowa` |
| Szperacz (LLM z wyszukiwarką) | raz na budynek (grupę segmentów) z listy: wszystkie akademiki, internaty i hotele z BDOT10k oraz kilka największych z arkusza, przy `szukaj = true` | adresy, rekord, powierzchnię brutto, typ od świadka | `znalezione` (`miejsca`, `mieszkania`, `brak`), `liczba`, `zrodlo`, `cytat` |
| Świadek, dopytanie (VLM) | raz na pytanie po filtrze | to co świadek, poprzednią odpowiedź, pytanie | całą obserwację od nowa |

Pełne prompty są w kodzie.

## Pętla

Świadek i wzór przechodzą najpierw raz przez każdy budynek. Przy `estymator = "petla"` rusza potem `petla.uzgodnij`, a każdą wiadomość przekazuje kod. Debaty agentów potrafią zbiec do złej odpowiedzi (Du i in. 2024), więc pętla może zostawić rozjazd ze spisem.

```mermaid
flowchart TD
    B["1 Bilans: flagi"] --> C{"2 Są kandydaci?"}
    C -- tak --> A["3 Agent bilansujący (LLM)"]
    A --> F{"4 Po filtrze są pytania?"}
    F -- tak --> S["5 Świadek (VLM)"]
    S --> W["6 Wzór: nowe szacunki"]
    W --> R{"Były 2 rundy?"}
    R -- nie --> B
    C -- nie --> K(["koniec"])
    A -- brak odpowiedzi --> K
    F -- nie --> K
    R -- tak --> K
```

1. `bilans` sumuje szacunki w kompletnych kwadratach (budynek na granicy kwadratów wnosi do każdego część proporcjonalną do obrysu) i porównuje je ze spisem wprost, bez skalowania: spis jest niemal na pewno niższy od rzeczywistej liczby mieszkańców i agent dostaje to w prompcie. Flaga to różnica ponad 1,5 raza w dowolną stronę i co najmniej 25 osób.
2. Kandydaci to budynki z kwadratów z flagą oraz, także spoza nich, budynki sprzeczne z rekordem (`sprzeczny`): świadek i BDOT10k różnią się co do tego, czy ktoś tu mieszka.
3. Agent stawia diagnozę (`blad_swiadka`, `nowa_zabudowa`, `rubryka`, `szum_spisu` albo `nieznana`) i wybiera, o co pytać. Diagnozy i lista `nowa_zabudowa` trafiają tylko do zapisu. Brak odpowiedzi to odmowa modelu albo limit tokenów.
4. `wazne_pytania` przepuszcza pytania o kandydatów i o `typ`, `stan`, `udzial_mieszkalny` albo `gestosc`, jedno na budynek w rundzie, najwyżej 20 z jednego wywołania, bez powtórki pary budynek i atrybut. Cyfry zmienia na `…`, żeby świadek nie poznał liczb ze spisu.
5. Odpowiedź świadka zastępuje poprzednią obserwację, więc pytanie o `typ` może zmienić też udział.
6. Wzór liczy od nowa wszystkie budynki. Tylko tak zmienia się szacunek.

## Klasy i rubryka

Rubryka to stałe w `estymatory.py`.

| Klasa (`estymatory.klasa`) | Typ od świadka | Rubryka | Źródło |
| --- | --- | --- | --- |
| `dom` | `dom_jednorodzinny`, `szeregowiec` | `OSOBY_NA_DOM` = 2,88 osoby na budynek | Pirowski i Bartos 2018, tab. 1, wariant 3; Pirowski i Szypuła 2024 |
| `wielorodzinny` | `kamienica`, `blok_prl`, `blok_nowy` | `M2_NA_OSOBE` = 37,08 m² na osobę | jak wyżej |
| `zbiorowy` | `zbiorowy` | `M2_NA_OSOBE` = 31 m² na miejsce | College Housing Report 2014, tab. 1 |
| brak, 0 osób | `uslugi`, `przemysl`, `garaz`, `inny` (wyjątek wyżej) | | |

Wynik rubryki mnożą `udzial_mieszkalny` i `gestosc` od świadka (1 to typowy budynek tej klasy). Stan inny niż `uzytkowany` daje 0. Budynek niemieszkalny w BDOT10k dostaje mieszkańców tylko przy `widac_mieszkania` i `pewnosc` od `PROG_PEWNOSCI` (0,6). Powierzchnia i kondygnacje pochodzą z BDOT10k; budynek bez kondygnacji w BDOT10k dostaje wysokość / 3. `z_rekordu` to ta sama rubryka z klasą z BDOT10k i mnożnikami 1, wynik zapasowy, gdy świadek nie odpowie. `pewnosc` czyta tylko agent bilansujący.

## Gdzie co jest w kodzie

| Plik (domyślnie w `src/agenci/`) | Co tam jest, co tu zmienisz |
| --- | --- |
| `src/ortofoto/` | `arkusze.py`: TIF-y (otwierane leniwie, osobno w każdym wątku); `pobierz.py`: arkusze ze skorowidza GUGiK (`--srlm`: cały Wrocław); `siec.py`: ponawianie i wznawianie po zerwanym połączeniu; `postep.py`: postęp długich etapów na ekranie; `budynki.py`: BDOT10k, wysokość z LiDAR-u i punkty adresowe OSM z kafli w `data/kafle/`; `wycinki.py`: wycinki, fasady, przesunięcie dachu `K` |
| `karta.py` | `Karta`, kolory obrysów |
| `llm.py` | `Klient`: Anthropic albo vLLM, pamięć odpowiedzi, `PROBY` (ponowienia), `CENY`, `ROWNOLEGLE` (zmienna środowiskowa) |
| `swiadkowie.py` | prompt i schemat świadka, `TYPY`, zakres `GESTOSC`, `dopytaj_swiadka` |
| `estymatory.py` | `ze_wzoru`, `z_rekordu` (też baseline), `klasa`, rubryka (`OSOBY_NA_DOM`, `M2_NA_OSOBE`), `PROG_PEWNOSCI`, baseline'y: tu dopisujesz nowy (funkcja karta → liczba) |
| `statystyka.py` | NSP 2021, kwadraty i udziały budynków w kwadratach |
| `petla.py` | `bilans`, `sprzeczny`, `wazne_pytania`, `uzgodnij`, prompt agenta; `PROG_ILORAZU` 1,5, `MIN_OSOB` 25, `RUNDY` 2, `MAX_PYTAN` 20, `PACZKA` 25 kwadratów i `PACZKA_SPRZECZNYCH` 50 budynków na wywołanie agenta |
| `szperacz.py` | `grupy` segmentów (stykające się, ta sama funkcja), wybór budynków (tylko z własnym punktem adresowym), prompt szperacza, `z_sieci`, `podzial` liczby między segmenty według szacunku wzoru; `ROWNOLEGLE` 8 szperaczy naraz; `ZAWSZE` (funkcje sprawdzane zawsze), `NA_ARKUSZ` 4 budynki na arkusz, `MAX_WYSZUKAN` 2 |
| `eksperyment.py` | `Konfiguracja` (pola TOML: `estymator`, `model`, `model_szperacza`, `szukaj`, `arkusze`), baseline `objetosc_bdot`, wynik zapasowy i wznawianie z `.czesc.csv` |
| `ewaluacja.py` | ocena na rejonach SRLM: poziom, Spearman, WAPE, rejony z największym rozjazdem; `POKRYCIE` 0,95 |
| `srlm.py` | rejony SRLM, udziały budynków w rejonach, `pokrycie` powierzchni mieszkalnej |
