# Exchange-rate monitoring

The `/fx` page fits one screen on a desktop: five headline tiles (fixing,
one-year percentile, oscillation judgement, BOC board, this month's
conversion), the chart on the left, and one tabbed panel on the right —
周报 / 震荡 / 驱动 / 日历 / 计划 / 提醒. The last tab used is remembered per
browser.

The `/fx` page and a daily job track AUD/CNY: the official fixing, where it
sits in its own history, what Bank of China actually charges, and a staged
conversion plan that leans on all of that.

Nothing here forecasts. At the horizons a person converting money cares
about, exchange rates are close to a random walk; what the page does is place
today's rate against its history so a plan can convert more when the rate is
in the favourable end of its one-year range and less at the other end.

## Data

| What | Source | Stored in |
|---|---|---|
| Daily fixing | CFETS central parity (人民币中间价), 09:15 Beijing on business days | `FxFixing` |
| Bank board | Bank of China 外汇牌价, 现汇/现钞 buy and sell | `FxBankQuote` |
| Alerts | Rules evaluated on each new fixing | `FxAlert` |
| Conversion plan | Per user, edited on the page | `FxPlan` |

Both upstreams are undocumented public endpoints, configured in
`apps/data-service/config/providers.toml` as `cfets` and `boc` with courtesy
budgets. CFETS answers at most 50 rows per page, so the first backfill (from
2014) is about sixty requests and waits out the per-minute budget; after that
a refresh is one request. A backfill cut short resumes from the last stored
year.

The FX series is kept out of `Stock`/`StockPrice` deliberately: a fixing has
no open, high, low or volume, and filling them in would be fabricating bars.

## Signals

Computed in `apps/data-service/app/fx/signals.py` on the fixing series:

- percentile of the latest fixing within 1, 3 and 5 years and the whole record
- 20/60/250-day moving averages and the trend they describe
- annualised volatility, and the 10th–90th percentile of three-month moves —
  roughly the most that timing a conversion can win or lose

Alerts fire on a daily move beyond 2σ of the last 60 days, a new one-year high
or low, crossing into the bottom or top 20% of the one-year range, and the
20-day average crossing the 60-day one. Each is stored once per day and kind.

### What the data supports

Backtested on the CFETS fixings, 2014-01 to 2026-11, with signals fitted on
the first three years and evaluated out of sample after that:

- **Direction**: no signal built from the rate's own history called the 1- or
  3-month direction better than chance (hit rates 42–59%, ±10–17 points).
  Every signal correlates negatively with what follows — a range-bound
  pattern that would break in a trending market.
- **Staged conversion**: tilting monthly amounts by the one-year percentile
  converted 0.2–0.4% more on average than equal amounts, and did better from
  69–81% of start dates. Tilting with the trend did 0.2% worse. Converting
  everything at once averaged the same as staging, with a ±3% spread.
- **Ranges**: volatility persists (0.39 correlation between trailing and
  next-quarter volatility), so ranges are usable; EWMA's 80% band covered 88%,
  i.e. it runs wide.

These are in `service.FINDINGS` and travel with the brief's context.

### Oscillation reference indicators

Since 2022 AUD/CNY has traded in a 4.32–4.95 range, so the page judges where
it stands in that oscillation with four groups of close-only indicators
(`app/fx/indicators.py`; a fixing has no high or low, so ADX, KDJ and ATR are
out):

| Group | Indicators | What the backtest says |
|---|---|---|
| Regime | Kaufman efficiency ratio over 60 fixings, ranked against its own history; 1-year variance ratio; Bollinger bandwidth | After a steady fall (ER in the top 10%), 52% kept falling over the next month, 31% were still lower three months on (13 episodes) |
| Position | RSI(14), Bollinger %B, z-score vs 60-day mean, one-year range position; "oversold" when two of four agree | Oversold readings were followed by a rebound only 50–64% of the time; overbought by a fall 68–72%. Not a bottom signal |
| Break risk | VIX ≥ 25 or +50% in a month; iron ore −10% over 3 months; AU–US spread −0.5pp over 3 months | Every 3-month fall beyond 8% since 2014 came with iron ore down 11–23% or a VIX spike |
| PBOC | USD/CNY fixing ÷ ECB market rate − 1, 20-day average | Negative in 2015 and 2023–24 (defending the yuan), positive in 2026 (slowing its rise); ±0.3% is about half its σ |

The ECB rate is struck hours after the 09:15 fixing, so one day's gap is
noisy; the 20-day average is what is read. Each group's measured reliability
travels with the readings to the page and the brief.

## Context: drivers, calendar, official releases

Measured over 2014–2026, practically all of AUD/CNY's monthly variance comes
from the AUD/USD leg; USD/CNY moves against it (correlation −0.51) and nets
out. So the page watches what moves the Australian dollar.

| Series / feed | Source | Table |
|---|---|---|
| AUD/USD | ECB reference rate (api.frankfurter.app) | `FxDriver` |
| USD/CNY | CFETS central parity | `FxDriver` |
| RBA cash rate, AU 2-year yield | RBA statistical tables F1, F2 | `FxDriver` |
| US 2-year yield | US Treasury daily par yield curve | `FxDriver` |
| Iron ore (DCE main continuous) | Sina futures | `FxDriver` |
| VIX | CBOE | `FxDriver` |
| RBA decision dates | RBA board meeting schedule page | `FxEvent` |
| Economic calendar (AUD, USD, CNY) | Forex Factory weekly feed | `FxEvent` |
| RBA media releases, speeches, SMP; Fed monetary policy | RSS | `FxHeadline` |

The AU–US two-year spread is derived when read. Each source is refreshed by
the daily job and fails on its own: one upstream down costs its own panel and
nothing else. FRED would have covered the US side in one place but refuses
connections from this machine. The EastMoney futures path returns nothing for
any contract, which is why iron ore comes from Sina.

The daily notification adds a line for high-impact events in the next 36
hours.

## Weekly brief

A Markdown brief per week, stored in `FxReport` and shown at the top of the
page. The numbers come from the app; the reading of the week's news is
written by whoever runs it — in practice a scheduled Claude session:

```bash
cd apps/data-service
../../python-venv/bin/python -m app.fx.brief context --refresh > /tmp/fx-context.json
#   …write brief.md from the context plus a news search…
../../python-venv/bin/python -m app.fx.brief save --file brief.md --title "…"
```

`context` carries the backtested findings above, so a brief states what the
data supports rather than a forecast it does not. Saving the same week again
replaces it.

The brief is built to fit one screen: a one-sentence lead, then five fixed
`##` sections — 数据, 驱动, 事件, 换汇, 对照 — that the page shows as tabs, at
most four one-line bullets each and 500 characters in all
(`scripts/fx-weekly-brief.md` has the template). A brief without `##`
sections still renders, whole. The page renders a safe subset of Markdown
(headings, lists, bold, code, links, quotes); tables are not supported.

## Running it

```bash
# Refresh, evaluate, and post a macOS notification. Needs only Postgres.
cd apps/data-service && ../../python-venv/bin/python -m app.fx.daily
#   --no-notify     print the result only
#   --only-alerts   notify only when an alert fires
```

The page's "立即更新" button calls the same refresh through
`POST /api/fx/refresh`.

### Scheduling

```bash
apps/data-service/scripts/install-fx-daily.sh                # weekdays 12:30 local
apps/data-service/scripts/install-fx-daily.sh --only-alerts  # same, but quiet unless an alert fires or a source fails
apps/data-service/scripts/install-fx-daily.sh --remove
```

This installs a launchd agent that runs `scripts/fx-daily.sh`. When Postgres
is down the wrapper asks the local runtime to start the `db` stack (just
`.pgdata`), so the rest of the app does not have to be running. 12:30 suits a
machine on Australian eastern time, where the 09:15 Beijing fixing lands at
12:15 AEDT / 11:15 AEST. Log: `~/Library/Logs/stockviewer-fx-daily.log`.

## Adding a pair

Add an entry to `PAIRS` in `apps/data-service/app/fx/pairs.py` with the CFETS
currency code and the Bank of China row label. The page is written for
AUD/CNY; its labels would need generalising.
