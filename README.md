# Bot Forex/MT5 — Miner / Screener / Trader

Deterministyczny fundament bota do day tradingu na MT5: główne pary
walutowe i złoto, BTC/USD jako instrument testowy/weekendowy, interwały
M1/M5/M15/M30/H1 z kontekstem D1. Małe cele w pipsach, bez zachłanności:
TP1 = 1R (częściowa realizacja + breakeven), TP2 = 2R.

> **To nie jest gotowy bot do handlu realnego i nie obiecuje zysku.**
> Domyślnie działa wyłącznie w trybie dry-run. Przed kontem realnym
> wymagane są: walidacja na danych bid/ask, walk-forward, MT5 Strategy
> Tester, shadow mode i test na koncie demo (lista na końcu).

## Status: baza do dalszej walidacji, brak wykazanej przewagi

Publiczny backtest M15 (dane Yahoo OHLC, koszty typowe RAW) pokazał, że
pierwotna logika (SL 1×ATR, bez limitów częstotliwości) traci:
expectancy −0,168R na 620 transakcjach. Screening wariantów wykazał, że
szerszy SL i limity liczby transakcji zmniejszają stratę, a wymuszony
trigger cofnięcia do SMA20 ją pogarsza. Decyzją z 2026-12-19 przyjęto
jako **bazę do dalszej walidacji**:

- **SL = 1,5×ATR(M30/H1)**, ograniczony do 8–120 pipsów; TP1 = 1R
  (połowa + breakeven), TP2 = 2R od nowego R; wolumen nadal z limitu
  0,5% ryzyka, więc szerszy SL to mniejsza pozycja, nie większe ryzyko.
- **Cooldown 4h na symbol po zamknięciu** poprzedniej transakcji na
  tym symbolu (wejście najwcześniej 4h po zamknięciu).
- **Maks. 3 przyjęte nowe transakcje dziennie** w całym portfelu
  (dzień warszawski).

Powtórzony backtest tej bazy na tej samej próbie M15: 172 transakcje,
win rate 55,8%, **expectancy −0,001R, PF 1,00** (IS −0,084R,
OOS +0,159R na 59 transakcjach, maks. obsunięcie 10,2%). To wyjście na
zero w próbie, na której postawiono diagnozę — **screening, nie
walidacja i nie dowód przewagi**. Szczegóły:
`../backtest-baza-sl15-limity.md`. Kolejne kroki: walidacja na nowych
danych bid/ask spoza tej próby, typowe spready londyńskie z MT5,
dopiero potem shadow mode i konto demo.

## Jedna jasna decyzja

Każdy instrument dostaje dokładnie jedną decyzję, z sygnałami wzrostowymi
i spadkowymi pokazanymi razem:

- **GOTOWY** — wszystkie bramki jakości przeszły,
- **CZEKAJ NA TRIGGER** — układ istnieje, ale czegoś brakuje (np. cofnięcia,
  końca blackoutu publikacji, tańszego spreadu),
- **BRAK UKŁADU — NIE GRAJ** — twarda blokada (brak kierunku, zamknięty
  rynek, limit ryzyka, koszt zjada cel).

Pięć bramek: konfluencja D1→M5 (M1 tylko timing, nie głosuje),
lokalizacja względem wsparcia/oporu, koszt wejścia, publikacje makro,
sesja/świeżość danych/ryzyko konta. Brak transakcji nigdy nie obniża
poprzeczki.

## Architektura

| Warstwa | Moduł | Rola |
|---|---|---|
| Miner (offline) | `src/forex_bot/miner.py` | Propozycje czynników jako dane; walidacja IC/RankIC/hit ratio; rewalidacja i wycofywanie po degradacji. LLM może proponować, nie może handlować ani uruchamiać kodu. |
| Screener | `src/forex_bot/screener.py`, `technical.py`, `fundamental.py` | Reżim rynku, konfluencja interwałów, siła walut, pięć bramek jakości, jedna decyzja. |
| Trader | `screener.py` (plan), `risk.py`, `costs.py` | Plan TP1/TP2, wielkość pozycji z limitu ryzyka, koszt spread+prowizja względem TP1. |
| Wykonawca | `src/forex_bot/executor.py` | Dry-run domyślnie, idempotencja sygnałów, kill-switch, dziennik decyzji. |
| Adapter MT5 | `src/forex_bot/mt5_adapter.py` | Lazy import MetaTrader5 (Windows); na Linuxie/CI ładuje się i odmawia wykonania. |
| Dziennik | `src/forex_bot/journal.py` | JSONL decyzji i wykonań; metryki pipsy/R/expectancy/profit factor. |
| Backtest | `src/forex_bot/backtest.py` | Walk-forward okna + konserwatywny backtest barowy z kosztami. |

Rdzeń używa wyłącznie biblioteki standardowej Pythona (≥3.11) — bez
pandas, numpy i SDK LLM. Dzięki temu testy działają offline wszędzie.

## Koszty: QUO Markets RAW

Konto RAW: spread od 0,1 pipsa na głównych parach + **prowizja 3 USD za
stronę za lot** (6 USD za pełną transakcję; potwierdzone zrzutem MT5:
0,08 lota XAU/USD → −0,48 USD). Na EUR/USD i złocie sama prowizja to
około **0,6 pipsa**. Bramka kosztu liczy:

```
koszt = spread (z kwotowania) + prowizja w pipsach + poślizg (domyślnie 0,2 pipsa)
```

i pokazuje go jako procent TP1 oraz TP1 netto. Ofertowe „od 0,1 pipsa”
nie jest podstawiane jako typowy spread — typowe spready trzeba zmierzyć
w MT5 w sesji londyńskiej i zweryfikować specyfikacje symboli
(wartość pipsa, kontrakt, min/step/max wolumenu), zwłaszcza dla
XAU/USD, BTC/USD i par z PLN. Domyślne specyfikacje są w
`src/forex_bot/models.py` (`DEFAULT_SPECS`) i są przybliżeniem.

## Instalacja

```bash
cd forex-mt5-bot
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
# Rdzeń nie ma zależności. Opcjonalnie, tylko na Windows z terminalem MT5:
pip install MetaTrader5
```

## Konfiguracja

- `config/settings.toml` — instrumenty, interwały, koszty RAW,
  `[trader] sl_atr_multiplier = 1.5` oraz limity ryzyka (domyślnie
  0,5% na transakcję, max 3 pozycje, dzienny limit straty 2%, limit
  obsunięcia 10%, max 2 pozycje na walutę, cooldown 4h po zamknięciu
  na symbolu, max 3 nowe transakcje dziennie).
- Sekrety wyłącznie w zmiennych środowiskowych (patrz `.env.example`):
  `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`. Nigdy nie commituj `.env`.
- Kill-switch: `kill_switch = true` w konfiguracji, zmienna
  `FOREX_BOT_KILL=1` albo plik `KILL` w katalogu roboczym.

## Uruchomienie

```bash
# Demo na danych syntetycznych (bez MT5, bez zleceń, dziennik w logs/)
python3 main.py --demo

# Testy jednostkowe (offline)
python3 -m unittest discover -s tests -v
```

Własny cykl w kodzie:

```python
from forex_bot.config import load_config
from forex_bot.pipeline import run_cycle

config = load_config()
result = run_cycle(config, bars, quotes, account, events=events)
for a in result.assessments:
    print(a.symbol, a.decision.value, a.grade, a.score)
```

`bars` to słownik symbol → interwał → lista `Bar`, `quotes` to symbol →
`Quote(bid, ask, time)`, a `account` to `AccountState`. Dane mogą
pochodzić z adaptera MT5 na Windows albo z własnego źródła.

## Bezpieczeństwo

- **LLM nie wysyła zleceń.** Nie ma ścieżki z modelu językowego do
  wykonawcy. Miner przyjmuje propozycje czynników jako dane i waliduje
  je deterministycznie.
- **Dry-run domyślnie.** CLI nie wystawia trybu live. Wykonanie realne
  wymaga jednocześnie: `Executor(live=True)` w kodzie, zmiennej
  `FOREX_BOT_LIVE=1`, podłączonego adaptera MT5 i wyłączonego
  kill-switcha — sprawdzanych w momencie zlecenia.
- **Idempotencja:** każdy plan ma deterministyczny `signal_id`;
  rejestr wykonanych sygnałów (`logs/executed_signals.json`) blokuje
  ponowne wysłanie tego samego sygnału po restarcie lub retry.
- **Limity twarde:** ryzyko na transakcję, dzienny limit straty, limit
  obsunięcia, max pozycji, max ekspozycji na walutę, brak drugiej
  pozycji na tym samym symbolu, cooldown 4h po zamknięciu na symbolu
  i max 3 nowe transakcje dziennie (dzień warszawski). Limity
  częstotliwości są egzekwowane w bramce ryzyka i ponownie w pipeline
  przed każdym wykonaniem; przyjęte transakcje i zamknięcia są
  odczytywane z dziennika, więc działają po restarcie, a odrzucenia
  trafiają do dziennika z powodem. Wielkość pozycji nigdy nie jest
  zaokrąglana w górę do minimum brokera — za mała pozycja = brak transakcji.
- **Dziennik decyzji:** każda ocena trafia do `logs/decisions.jsonl`
  z bramkami, sygnałami obu stron i planem.

## Backtest, walk-forward, shadow, demo

Kolejność walidacji przed jakimkolwiek handlem realnym:

1. **Backtest barowy** (`backtest.py`) — wejście na następnym barze,
   koszty na każdej transakcji, SL przed TP przy kolizji w jednym barze.
   To narzędzie badawcze, nie dowód skuteczności.
2. **Walk-forward** — okna train/test z embargo (`walk_forward_windows`);
   parametry dobierane tylko na train, oceniane na test.
3. **Dane bid/ask** — powtórzyć walidację na tickach z realnym spreadem
   RAW, swapem i poślizgiem; stres kosztów ×2.
4. **MT5 Strategy Tester** — zweryfikować specyfikacje symboli i
   zachowanie zleceń u brokera.
5. **Shadow mode** — bot liczy decyzje na żywych danych i zapisuje
   dziennik, ale nie wysyła zleceń; porównać z panelem i ręcznymi decyzjami.
6. **Konto demo** — minimum kilka tygodni, w tym dni publikacji makro,
   przy docelowym ryzyku; dopiero potem ewentualnie realne z małym ryzykiem.

## Czego jeszcze brakuje przed realnym handlem

- Typowe spready RAW zmierzone w sesji londyńskiej dla każdego symbolu
  oraz zweryfikowane specyfikacje MT5 (tick value/size, swap, margin).
- Źródło żywych barów/kwotowań podpięte do pipeline'u (adapter MT5 na
  Windows albo zewnętrzny feed) wraz z obsługą przerw i świeżości danych.
- Zarządzanie otwartą pozycją: częściowe zamknięcie na TP1, breakeven,
  trailing, zamknięcie awaryjne, synchronizacja stanu po restarcie.
- Import historii MT5 do dziennika i statystyki per ocena układu.
- Walidacja czynników Minera na danych Forex intraday (progi z rynków
  akcji nie przenoszą się 1:1) oraz kalendarz świąt brokera.
- Testy integracyjne adaptera MT5 na Windows i konto demo.

## Pochodzenie kodu

Projekt łączy najlepsze części repozytorium
[pitkaw5-design/turbotrading](https://github.com/pitkaw5-design/turbotrading)
(PR #1 agent MT5, PR #2 scaffolding, PR #3 poprawki i BTC/USD),
przepisane deterministycznie i bez zależności LLM przy decyzjach.
Architektura Miner/Screener/Trader inspirowana AlphaCrafter; kod
AlphaCrafter nie był kopiowany. Licencja Apache 2.0 — patrz `LICENSE`
i `NOTICE`.
