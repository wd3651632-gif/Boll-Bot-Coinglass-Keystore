# Bollinger Upper-Band Alert Bot (Coinglass proxy)

A continuously-running Python bot that scans the **top 100 futures coins by
USD open interest** every **2 minutes** and sends a Telegram alert when
**current price > current 1H Bollinger upper band(20, 2)**. After alerting
on a coin, that coin is silenced for **1 hour**.

```
🚨 Bollinger Upper Band Breakout
Symbol: BTC
Timeframe: 1H
Current Price: 104250
Upper Band: 103980
Open Interest Rank: #1

Signal: Current price is above the 1H Bollinger upper band.
```

## Data source: proxy provider, not official Coinglass

This version routes through a Coinglass-compatible proxy provider instead of
the official `open-api-v4.coinglass.com` domain. Why:

- **Different domain, different routing** — the bot stays reachable from
  Railway even when direct exchange APIs (Binance Futures) return HTTP 451.
- **Same response format** — request/response shapes are identical to the
  official Coinglass API.
- **Stricter rate limit** — the proxy plan caps at **10 requests/minute**,
  so the scan logic has been redesigned to fit (see *Rate-limit budget* below).

The proxy differs from the official API in two places:

| | Official Coinglass | Proxy provider |
|---|---|---|
| Base URL | `https://open-api-v4.coinglass.com` | `https://proxy.keystore.com.cn/api/v1/proxy/coinglass` (configurable) |
| Auth header | `CG-API-KEY` | `X-Api-Key` |
| Path prefix | `/api/...` | `/v4/api/...` (or `/v3/api/...`) |

The bot only ever talks to this one proxy. There are no Binance / Bybit / OKX
direct calls anywhere — `coinglass_client.py` is the only outbound network
module.

## How it works

1. **Universe** — `GET /v4/api/futures/coins-markets` returns aggregated
   futures metrics per coin including `open_interest_usd` and `current_price`.
   Sorted descending, top 100 kept. **1 request per cycle.**
2. **Bollinger refresh (batched)** — for each cycle, the next batch of
   stalest coins (default 13) gets their 1H OHLC fetched via
   `/v4/api/futures/price/history` and a fresh BB upper band stored in
   memory. **N requests per cycle.**
3. **Breakout evaluation (free)** — *every* coin in the universe is
   evaluated each cycle: if its fresh `current_price` (from step 1) exceeds
   its cached upper band and it's not in cooldown, an alert is fired and
   the coin is silenced for 3600s. **0 requests per cycle.**

The split between "rate-limited refresh" and "free evaluation" is what
keeps the bot inside the 10 req/min budget while still checking all 100
coins every 2 minutes.

### Trade-off

Cached upper bands are at most ~15 minutes stale (rotation refreshes 13/100
coins per 2-min cycle ≈ 15.4 min full pass). On a 1H chart, the upper band
typically moves only a few basis points over 15 minutes, so this is a small
approximation — not a structural change to the signal. The fresh price
comparison still happens every 2 minutes.

## Project layout

```
bollinger_bot/
├── main.py              # Entry point, scan loop, signal handling
├── config.py            # Env loading + tunables
├── coinglass_client.py  # Proxy REST client (only network I/O)
├── band_cache.py        # Per-symbol cached BB upper band
├── alert_cache.py       # 1-hour per-symbol alert cooldown
├── indicators.py        # Bollinger Bands math
├── scanner.py           # Universe / refresh-batch / evaluation phases
├── telegram_client.py   # Telegram Bot API wrapper
├── requirements.txt
├── Procfile             # Railway: worker: python main.py
├── .python-version      # 3.11
├── .env.example
└── README.md
```

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `COINGLASS_BASE_URL` | yes | Proxy base URL, e.g. `https://proxy.keystore.com.cn/api/v1/proxy/coinglass` |
| `COINGLASS_API_KEY` | yes | Proxy API key, sent as the `X-Api-Key` header |
| `TELEGRAM_BOT_TOKEN` | yes | From [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_CHAT_ID` | yes | Target chat or channel ID (negative for groups) |
| `COINGLASS_API_VERSION` | no | `v4` (default) or `v3` |
| `REQUEST_THROTTLE_SECONDS` | no | Default `7.0` (≈ 8.5 req/min) |
| `PRICE_HISTORY_BATCH_SIZE` | no | Default `13` BB refreshes/cycle |
| `PRICE_EXCHANGES` | no | Default `Binance`, comma-separated fallback list |
| `PRICE_QUOTE` | no | Default `USDT` |

The API key is **never** logged — `main.py` only logs the base URL and
version segment.

## Rate-limit budget

Proxy plan: **10 requests/minute**.

Per cycle (2 minutes):
- 1 × `coins-markets`
- 13 × `price/history` (one per coin in the BB refresh batch)
- = **14 requests**, paced at 7s apart → ~98s of HTTP, ~22s sleep

Per minute (sliding window): at most 9 requests → safely under 10/min.

Per coin: BB refreshed once every ~15 minutes (rotation).

| Knob | Effect | Default |
|---|---|---|
| `REQUEST_THROTTLE_SECONDS` ↑ | More headroom under rate limit, slower cycles | 7.0 |
| `PRICE_HISTORY_BATCH_SIZE` ↑ | Faster BB rotation, more requests/cycle | 13 |
| `PRICE_EXCHANGES` (multiple) | Better coverage, but each fallback costs an extra request — **lower batch size accordingly** | `Binance` only |

If you upgrade to a higher-rate plan, drop `REQUEST_THROTTLE_SECONDS` and/or
raise `PRICE_HISTORY_BATCH_SIZE` so the BB rotation completes faster.

## Local development

```bash
cd bollinger_bot
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                  # then fill in the four required vars
python main.py
```

You should see, in order:
- Console: `Coinglass target: https://proxy.keystore.com.cn/... [v4]`
- Console: `Schedule: scan every 120s | top 100 by OI | BB(20, 2.0) on 1H.`
- Console: `Rate limit: throttle=7.0s → ~8.6 req/min | 13 BB refreshes/cycle (full 100-coin pass ≈ 15.4 min).`
- Telegram: `✅ Bollinger Alert Bot started (Coinglass proxy).`

For the first ~15 minutes after startup, the BB cache is warming up — coins
that haven't been refreshed yet will be silently skipped during the
evaluation phase. After one full pass, all 100 coins are continuously evaluated.

## Deploying to Railway

This is a long-running worker (no HTTP server, no port). Railway auto-detects
Python via `requirements.txt` (nixpacks) and runs `python main.py` from the
`Procfile`.

### 1. Push the project to a Git repo

```bash
git init
git add .
git commit -m "Coinglass-proxy Bollinger alert bot"
git remote add origin git@github.com:<you>/bollinger-bot.git
git push -u origin main
```

### 2. Create the Railway service

1. In the [Railway dashboard](https://railway.app/), click **New Project →
   Deploy from GitHub repo** and pick your repo.
2. Railway detects Python from `requirements.txt`, installs dependencies via
   nixpacks, and runs `python main.py` per the `Procfile`.

### 3. Set service variables

Service → **Variables** → add:

| Variable | Example value |
|---|---|
| `COINGLASS_BASE_URL` | `https://proxy.keystore.com.cn/api/v1/proxy/coinglass` |
| `COINGLASS_API_KEY` | your proxy API key |
| `TELEGRAM_BOT_TOKEN` | from BotFather |
| `TELEGRAM_CHAT_ID` | the chat or channel ID |

Optional: `REQUEST_THROTTLE_SECONDS`, `PRICE_HISTORY_BATCH_SIZE`,
`COINGLASS_API_VERSION`, `PRICE_EXCHANGES`.

Click **Deploy** and watch the **Deploy Logs**.

### Notes for Railway

- The service does **not** open a port — do not enable a public domain
  or any HTTP-based health check.
- If Railway doesn't pick up `Procfile`, set the **Custom Start Command**
  to `python main.py`.
- Set **Restart Policy** to **Always**. The bot exits cleanly on SIGTERM
  so deploys / restarts are graceful.

## What the bot does *not* do

Per spec, deliberately omitted:

- Heartbeat / keep-alive monitoring
- EMA, MACD, OI-surge, volume-spike or any other signal
- Funding-rate filters
- Multi-timeframe scanning
- Direct Binance / Bybit / OKX API calls (everything routes through the proxy)

## Troubleshooting

- **`COINGLASS_BASE_URL is required`** — the env var isn't set in Railway.
- **HTTP 401 / 403 from proxy** — `COINGLASS_API_KEY` is missing or wrong.
  The bot sends it as `X-Api-Key`; if your proxy expects something
  different, the proxy is incompatible with this client.
- **`code=4XXXX msg='...'` errors** — the proxy / Coinglass envelope
  reported a non-success code. Common causes: the endpoint isn't on your
  plan, the symbol/exchange combo isn't supported, or the path prefix
  (`/v4/` vs `/v3/`) is wrong.
- **`429` warnings during steady state** — your effective rate is over
  10/min. Increase `REQUEST_THROTTLE_SECONDS` (e.g. to `8.0`) or lower
  `PRICE_HISTORY_BATCH_SIZE`.
- **Bot starts but no coins are evaluated** — wait ~15 minutes for the
  first full BB pass. Logs will show `BB refresh: N/13 coins this cycle.
  Cached total: M/100.` — once `M` reaches 100 the bot is fully warmed up.
- **Some coins consistently log "No 1H data"** — they don't have a
  `<COIN>USDT` perp on Binance via the proxy. Add fallbacks:
  `PRICE_EXCHANGES=Binance,Bybit` and lower `PRICE_HISTORY_BATCH_SIZE`
  accordingly to stay under the rate limit.
