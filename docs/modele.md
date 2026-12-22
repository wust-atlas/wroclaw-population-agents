# Wybór modelu

Świadek i bilansujący mogą chodzić na trzech otwartych modelach. Każdy ma w `docker-compose.yml` własny serwer vLLM w osobnym
profilu. Wszystkie słuchają na porcie 8000, więc naraz działa tylko jeden. Każdy profil uruchamia też SearXNG, lokalną
wyszukiwarkę dla szperacza (niżej).

| Profil | Model (pole `model` w TOML) | GPU | Obraz |
| --- | --- | --- | --- |
| `qwen` | `Qwen/Qwen3.8-27B` | 1 × 80 GB (na mniejszej karcie wersja FP8, niżej) | gotowy `vllm/vllm-openai:qwen38` |
| `mistral-nano` | `mistralai/NemoChonk-Nano-95B-A7B-Preview` | 1 × H100 albo H200 | budowany z forka vLLM od Mistrala |
| `mistral-flash` | `mistralai/NemoChonk-Flash-422B-A24B-Preview` | 4 × H200, 8 × H100 albo 2–4 × B200 | ten sam co Nano |

## Jak zmienić model

1. Zatrzymaj obecny serwer: `docker compose down`.
2. Ustaw profil w `.env`, np. `COMPOSE_PROFILES=mistral-nano`.
3. Uruchom serwer: `docker compose up -d`, potem `docker compose logs -f` aż do "Application startup complete".
   `curl -s http://localhost:8000/v1/models` pokazuje, który model działa.
4. Uruchom przebieg z plikiem TOML, którego `model` to ten sam model:

```bash
docker compose run --rm -T eksperyment agenci.eksperyment eksperymenty/arkusze_mistral_nano.toml 2>&1 | tee wyniki/arkusze_mistral_nano.log
docker compose run --rm -T eksperyment agenci.kontrola arkusze_mistral_nano
```

Gotowe próby na 3 arkuszach to `arkusze_qwen.toml`, `arkusze_mistral_nano.toml` i `arkusze_mistral_flash.toml`. Dla całego
miasta są `wroclaw_qwen.toml` i `wroclaw_mistral_nano.toml`; dla Flasha skopiuj ten drugi pod nową nazwą i zmień w nim `model`.
Nazwa pliku jest nazwą przebiegu, więc wyniki różnych modeli nie nadpisują się. Log modelu (`wyniki/llm.sqlite`) też je rozróżnia, bo model jest częścią klucza.

Zmienne w `.env`, które dotyczą serwerów:

- `QWEN_MODEL=Qwen/Qwen3.8-27B-FP8` przy karcie mniejszej niż 80 GB (tę samą nazwę wpisz w `model` w TOML), `QWEN_TP` = liczba
  kart.
- `MISTRAL_FLASH_TP` = liczba kart dla Flasha (domyślnie 4).
- `HF_TOKEN`, jeśli Hugging Face każe zaakceptować licencję modelu przed pobraniem wag.

Różnice między modelami potok obsługuje sam (`_wysilek` w `src/agenci/llm.py`). Qwen dostaje poziom rozumowania przez
`chat_template_kwargs`, a Mistral w polu `reasoning_effort`, które zna tylko `low`, `high` i `max`. Nasze `medium` wysyłamy
mu jako `high`.

## Szperacz bez API Anthropic

Bez `model_szperacza` w TOML szperacz chodzi na tym samym modelu co świadek i szuka przez SearXNG (kontener `searxng`, tylko
na `localhost:8080`, ustawienia w `docker/searxng/settings.yml`). Model dostaje dwa narzędzia: `szukaj` (5 wyników: tytuł,
adres, fragment) i `otworz` (tekst strony, do 6 tys. znaków). Najwyżej 2 wyszukiwania i 3 strony na budynek; potem osobne
wywołanie daje JSON. Kosztuje 0 USD. Tak jest w `arkusze_mistral_nano.toml` i `arkusze_mistral_flash.toml`. Z
`model_szperacza = "claude-haiku-5-5"` (pliki `*qwen*.toml`) szperacz szuka przez API Anthropic i potrzebuje
`ANTHROPIC_API_KEY` w `.env`.

Sprawdzenie po `docker compose up -d`:

```bash
curl -s 'http://localhost:8080/search?q=akademik+Piastowska+1+Wroc%C5%82aw&format=json' | head -c 300   # JSON z wynikami
```

Po próbie `agenci.kontrola` pokazuje w tabeli ról `ze_sladem` (wywołania szperacza z zapisanymi wyszukiwaniami) i trafienia
szperacza. Wyszukiwarki za SearXNG mogą przy tysiącach zapytań z jednego adresu zacząć je odrzucać; wtedy w logu (`narzedzia`)
widać puste wyniki, a szperacz odpowiada brak.

## Mistral 5: czego jeszcze nie wiemy

- Modele są w wersji preview (od 2026-12-17) i nie mają gotowego obrazu. Pierwsze `docker compose up -d` buduje obraz
  z forka `github.com/mistral/Mistral5-NemoChonk-Preview` (commit przypięty w `docker-compose.yml`), co trwa dłużej.
- Fork działa tylko na kartach Hopper i Blackwell (H100, H200, B200), a sterownik musi obsługiwać CUDA 13.
- Nikt z nas tego jeszcze nie uruchomił. Dokumentacja Mistrala nie mówi, czy vLLM ogranicza odpowiedź schematem JSON
  (`response_format`). Dlatego zawsze zaczynamy od próby na 3 arkuszach i od `agenci.kontrola`: odpowiedzi bez JSON-a
  widać tam w kolumnie `bez_odpowiedzi`.
- Licencja to "Mistral 5 Ecosystem Open-Weight" (zmodyfikowane MIT), a nie Apache 2.0 jak u Qwena.
