# PipBox-Style Deriv Multi Scanner — V4.5 Quant Lab workspace

This project preserves the existing PipBox-style Digit Transition Mesh, signal-scoring, contract-family selection, fresh-tick AUTO checks, and Deriv-matched paper verification. It adds account-balance compounding and a capped 1.20 Martingale progression to both AUTO and Manual order sizing.

## What's in the build

- Public market data uses Deriv's documented no-auth Options WebSocket: `wss://api.derivws.com/trading/v1/options/ws/public`.
- Connect uses the same browser tab to redirect to Deriv OAuth, then returns to `/callback`.
- OAuth uses state validation and PKCE; token exchange happens on the server. Tokens are kept in server memory and are not embedded in `index.html`.
- Opening the scanner starts a fresh scanner-side session. This does not sign the user out of Deriv itself; if Deriv keeps their existing web login, they may need to sign out on Deriv before authorizing a different identity.
- Trading remains DISARMED on load. To send any order, the user must authorize Deriv, select the correct account type and account, and explicitly arm execution. Real account execution is never armed by default.
- If the OAuth app is not configured yet, the public page tells visitors that setup belongs to the site owner. It does not ask them to paste an account ID, API token, password, or auth code.

## Deploy to Render (public HTTPS site)

1. Put `server.py`, `index.html`, `render.yaml`, and `.gitignore` at the root of a GitHub repository.
2. In Render, create a new Blueprint from that repository and apply the `render.yaml` configuration.
3. Wait for the first deploy, then copy the service's exact public HTTPS URL, e.g. `https://YOUR-SERVICE.onrender.com`.
4. In the Deriv developer dashboard, register an OAuth 2.0 application with this exact redirect URL: `https://YOUR-SERVICE.onrender.com/callback`. The callback must match exactly.
5. In Render → the service → Environment, set `DERIV_CLIENT_ID` to the OAuth Client ID from that Deriv developer app. Optionally set `DERIV_REDIRECT_URI` to the same full callback URL, including `/callback`, to make it explicit. Save and redeploy.
6. Open the public HTTPS URL. Public scanning should be usable without connecting an account. Click **Connect Deriv with OAuth** to be redirected to Deriv itself; after approval, Deriv returns to the scanner.
7. Verify `https://YOUR-SERVICE.onrender.com/health` returns JSON with `"ok": true`. Test the market-data WebSocket and OAuth in the browser before arming any execution.

The site owner needs to configure the OAuth app once, but visitors do not enter any app/account ID into the website. OAuth needs a registered client and an exact HTTPS redirect URI; these are required by Deriv's OAuth flow.

## Local smoke-test mode

Python 3.10+ is sufficient; the server uses only the Python standard library. Local mode opens `http://localhost:8000/`. For local OAuth, register `http://localhost:8000/callback` in the Deriv OAuth app and complete the one-time local setup. Public production mode uses Render environment variables instead and never writes a public shared Client ID to `config.json`.

## Limits / truthful status

Local syntax and HTTP route smoke tests can be run on the code bundle. Live Deriv WebSocket connectivity, actual OAuth consent, account listing and contract execution must be verified against the live hosted service. A Deriv/Cloudflare “unusual activity” security block can only be resolved with Deriv Support; this project does not bypass it. Scanner output and historical paper results are not guarantees of future profit.

## V2.2.1 — Ultra-fast AUTO and 404 hardening (20 December 2026)

- AUTO uses the existing single-request Deriv direct-buy path; the fixed 15-second global delay between eligible AUTO entries has been removed.
- Tick-based market/family cooldowns, stale-signal validation, one-order-in-flight locking, account checks, open-contract limits, session risk stops, and the uncertain-buy no-blind-retry safeguard remain in place.
- The backend now locates `index.html` beside `server.py` or in one extracted project subfolder. Startup logs show the selected project folder and whether the UI file was found.
- A missing UI now returns an actionable server diagnostic rather than the opaque `index.html missing` page.
- Faster dispatch does not remove network or Deriv processing latency and cannot guarantee that a moving quote remains available.


## V2.7 — Profit compounding + Martingale 1.20

- Profit compounding is ON by default. The next base stake is calculated from the refreshed Deriv account balance; the default rate is 0.01% (about 1.00 on a 10,000 balance) and can be adjusted from 0.01% to 10%.
- Martingale is ON by default with a 1.20 multiplier. After a confirmed Deriv loss, the next stake is the previous accepted stake multiplied by 1.20. A confirmed win resets the Martingale step and returns to the balance-based base stake.
- AUTO and Manual use the same stake calculator. The sequence is updated only from a closed Deriv contract result, never from a simulated paper result.
- The default maximum is three Martingale increases. The fourth consecutive loss after those increases stops execution; the separate default consecutive-loss stop is four and the session loss stop is 5.00 account-currency units.
- The default maximum stake/order is 5.00. Any calculated stake above the cap is blocked rather than silently reduced. The cap, compounding percentage, multiplier, step limit, and session limits are configurable and saved in the browser.
- Compounding/Martingale require one concurrent open contract so each next stake follows the correct settled contract. If Deriv cannot refresh the account balance after settlement, the next order is paused.
- Stake progression is held in page memory and resets on a fresh page session; it is not resumed automatically after a reload because an open contract may still be unsettled. Execution remains DISARMED on load, DEMO remains the default account type, and REAL still requires explicit confirmation.
- These sizing systems do not guarantee recovery or profit. Martingale can grow losses quickly; use DEMO to validate sizing, balance refreshes, settlement ordering, and the hard stops before considering any real account.


## V2.8 — Ultra-fast AUTO dispatch (20 December 2026)

- AUTO continues to use one capped direct Deriv `buy` request with contract parameters; it does not wait for a proposal response before buying. Manual mode retains proposal review and confirmation.
- Removed the long post-buy market cooldown: non-Over/Under families now retain only a one-contract-horizon tick cooldown to prevent same-tick re-entry.
- AUTO now uses a single-flight gate. It does not stack signals while a buy request, queue drain, or required balance refresh is in progress; the next live tick is evaluated afresh instead of replaying an old queued signal.
- The order path keeps the open authenticated trading WebSocket ready before a signal, rechecks the latest tick and top-ranked eligible setup immediately before dispatch, and does not automatically retry an uncertain buy response.
- Added signal-age and Deriv BUY acknowledgement timing to the activity log so dispatch delay can be measured from live use. These timings include network and Deriv processing and cannot be guaranteed by browser code.
- When balance compounding is enabled, a single account-status request refreshes the selected Deriv balance after settlement before the next order. With compounding disabled, the display refresh is non-blocking and does not hold AUTO dispatch.
- DEMO remains the default, REAL still requires deliberate confirmation, and score/evidence gates, stale-tick checks, direct-buy price cap, concurrent-contract limits, session order/loss stops, Martingale limits, and no-blind-retry behavior remain in place.



## V2.9 — Family edge visibility and Over/Under tie handling (20 December 2026)

- Over/Under resolves equal-frequency MOST/LEAST digits deterministically by the most recent occurrence in the 300-digit window. The selected MOST and LEAST digits must still both be on the proposed winning side, and the exact three-tick no-skip cascade remains mandatory.
- Selecting Over/Under or Matches displays the best family candidate and its evidence reasons even when it is not AUTO-qualified. The interface distinguishes WATCH, evidence-qualified-below-floor, and AUTO-eligible states instead of showing a generic NO EDGE for every candidate below the execution floor.
- The 75/100 AUTO execution floor, family evidence gates, fresh-tick revalidation, 10-second Over/Under arm, direct capped BUY path, single-flight order lock, DEMO default, and explicit REAL confirmation remain unchanged. Showing a WATCH candidate does not authorize an order.
- Matches retains its shared five-window transition mesh and agreement/evidence requirements; no edge threshold was removed just to manufacture trades.


## Release verification notes — V2.9

- Release identifier is consistent across the browser UI and the backend `/health` response: `V2.9-ULTRA-FAST-AUTO`.
- Render is configured for automatic deploys from the `main` branch and uses `/health` as the health-check path.
- After the V2.9 commits, verify the newest Render deploy is live and `/health` returns the V2.9 build string before treating the public site as upgraded. A successful GitHub commit alone is not proof of a live deployment.


## V3.0 — Over/Under + Matches family gate diagnostics (20 December 2026)

- Over/Under keeps the 300-digit lookback, MOST + LEAST frequency requirements, exact latest-three-tick no-skip cascade, ten-second arm window, and fresh-tick revalidation before AUTO BUY.
- Frequency ties are now handled as ties: a candidate winning side qualifies the MOST test when it contains at least one tied maximum digit, and qualifies the LEAST test when it contains at least one tied minimum digit. The scanner reports all tied leaders and which ones are on the candidate side.
- Matches still uses five chronological 60-digit windows, requires all five windows to have a usable sample, and requires agreement in at least three of the five windows.
- Matches window minimum sample is now 15 observations per current digit per window (previously 25). Additional gates remain: pooled sample of at least 25, destination count above the 10% baseline, destination share at least 13%, lead over runner-up at least 0.5 percentage points, and research score at least 60.
- AUTO still requires the existing score of at least 75, a fresh matching market tick, an armed authorized account, one in-flight buy, and the existing session/open-contract/risk safeguards. The lower Matches research eligibility floor does not lower the AUTO floor.
- Family diagnostics now show complete-history market count, per-window current-digit samples, 3/5 agreement, destination count versus baseline, probability share, and lead over runner-up so data shortage can be distinguished from weak edge.
- These changes increase candidate visibility and loosen only the Matches per-window minimum modestly; they do not guarantee more trades or improve future outcomes. Validate in paper/DEMO before any REAL use.

## V4.0 — PipBox-style multi-page workspace (20 December 2026)

- Reorganized the browser app into PipBox-style workspace navigation: Home, Rise/Fall, Touch, Threads, Scanner, Bots, AI, and Quant Lab. Separate Even/Odd, Over/Under, and Matches views remain available as Scanner family tabs.
- Home/Scanner market cards show each live market's quote, last digit, family signal state, score, tick sample, and KAMA/ALMA cloud state.
- Added Scanner Settings for Trade Type, Lot Size/Base Stake, Duration (Auto by strategy, 1 tick, or 5 ticks), and Ticks unit. Lot Size syncs with the existing base stake. Duration selection is applied to the order request; Auto preserves the strategy's family horizon.
- Added KAMA (Period 10, Fast 7, Slow 21) and ALMA (Period 9, Sigma 6, Offset 0.85) calculations. Current values, settings and cloud-cross state appear on market cards and family calculation breakdowns. Indicator settings persist in the browser.
- Optional Trade on cloud change is an additional Rise/Fall KAMA/ALMA crossover gate when enabled. It is a stricter confirmation (not a signal generator) and does not bypass family evidence rules, fresh-tick validation, the 75-point AUTO floor, or existing risk controls.
- Touch is currently a price-distance research page only; Touch/No Touch order routing is not enabled. Threads displays paper and Deriv-linked trade records. AI reports deterministic research scores and is not represented as an external language-model agent. Quant Lab renders the live 10×10 digit-transition probability matrix and five-window coverage.
- Bots contains the existing Deriv OAuth accounts, DEMO/REAL selector, balance display, compounding, Martingale 1.20 controls, session risk limits, disarmed-by-default execution, P/L and trade verification.
- The live market-data WebSocket and authenticated execution channel remain shared across pages. Navigation does not create additional market subscriptions or reset the current scanner session.
- The backend /health build marker has been updated to V4.0. Confirm the newest Render deployment is live and /health returns V4.0-PIPBOX-STYLE-WORKSPACE before using the public site as the new workspace.

## V4.4 — AI Digit Mesh and on-page execution desk

- The AI page now renders the shared live Digit Transition Mesh as a complete 10 × 10 source-to-destination count/probability matrix, digit-frequency HOT/COLD bubbles, current-digit context, and five chronological 60-digit window summaries.
- The AI execution desk has its own DEMO/REAL account selector, authorized account selector, MANUAL/AUTO style, Connect, ARM ACCOUNT and DISARM controls. These call the existing OAuth and Deriv execution functions in place; AI ARM and TRADE actions do not route the user to the Bots page.
- The AI execution table is family-scoped (Rise/Fall, Even/Odd, Over/Under, or Matches). Manual trades require explicit row ARM, a family-qualified candidate with score at least 75, a fresh tick, the relevant Over/Under or Bubble arm, an authorized armed account, and final Deriv proposal confirmation.
- AI AUTO must be explicitly armed for one selected family. It cannot mix family candidates and stops when the user leaves the AI page or disarms the account. Accepted AI orders are identified separately in AI execution history and reconciled with Deriv settlement.
- The shared mesh is research context. It does not override or merge the four independent family strategy gates. The Quant Lab Xiaomi MiMo language-model research agent remains a separate Over/Under-only service and needs MIMO_API_KEY in Render Environment; the key must never be committed to the repository.

## V4.3 — Executable, isolated trade tables on all four family pages

- Rise/Fall, Even/Odd, Over/Under, and Matches each have their own live execution table inside their dedicated family page. There is no longer a single Scanner-wide family selector in place of the family tables.
- Each table shows that family’s native candidates only. Its TRADE NOW button sends one Deriv proposal, displays the quoted price, asks for final confirmation, and then submits that family’s mapped contract through the authenticated Deriv WebSocket.
- A table trade requires an authorized and armed account, a family-qualified score of at least 75, a fresh live tick, that family’s own special arm where applicable, and the existing stake/session/open-contract risk checks.
- The one-shot table trade is available by explicit user click even when the global execution style is set to AUTO. It still uses the manual proposal and confirmation flow. Clicking it stops AUTO for that same family before the one-shot order.
- AUTO is separately armed inside the family page with ARM AUTO FOR THIS FAMILY. Only the currently armed family can send AUTO orders; family scoring and the strategy gates remain independent. Leaving the armed family page or disarming the Deriv account stops family AUTO.
- Manual pre-BUY validation rechecks the same family, candidate, strategy, score, and tick after proposal confirmation. Over/Under native and Bubble 10-second arms are checked again before a BUY is sent.
- DEMO remains the recommended testing account. REAL still requires the existing explicit REAL confirmation and account-arm flow.

## V4.1 — Quant Lab autonomous Over/Under research agent

- Quant Lab now includes a server-side Xiaomi MiMo agent using ReAct tool calls and Reflexion-style evaluation, with shared research memory. The agent is scoped to Over/Under research only; it cannot send orders or edit the family execution engines.
- The Quant Lab AI master switch is OFF on every page load. Turning it ON is an explicit opt-in; the first research run starts when the 20-minute live capture gate passes. Further runs are started manually with the Run / Refresh Research button.
- A separate Quant Lab trade table lists only groups that pass the server-side Monte Carlo and multi-window/multi-timeframe gates. Arm manually only selects a candidate; it does not arm Deriv or place an order.
- Trade manually is enabled only when the same market and Over/Under pick also pass the existing native live scanner gates (score at least 75 and the fresh 10-second arm), the scanner is running, and the user has separately authorized and armed an account in MANUAL execution mode. It routes through the existing manual proposal and confirmation flow. The AI cannot arm AUTO or submit orders itself.
- Set the secret environment variable `MIMO_API_KEY` in Render → Environment. Never commit the key, paste it into the browser, or add it to index.html. The agent uses the official Xiaomi MiMo Chat Completions endpoint (`https://api.xiaomimimo.com/v1/chat/completions`) and the `mimo-v2.6-pro` model. The agent uses the `api-key` header and preserves `reasoning_content` across tool-call rounds.
- The research button remains unavailable until at least one market has 20 minutes of fresh live tick capture. Historical `ticks_history` rows do not count toward that live-capture gate. Live tick retention is capped at 3,600 rows per market.
- The server accepts only the scanner's 13 enabled Volatility symbols and rejects future-dated or stale live samples (last tick must be within 60 seconds). The research endpoint applies a five-minute global cooldown; the browser requires the scanner WebSocket to be running before enabling a new run. Quant Lab digit capture is cached for one second to avoid repeatedly processing thousands of rows during the scanner's live UI refresh.
- The fixed walk-forward sweep evaluates Under 6 (digits 0–5) and Over 4 (digits 5–9), rolling tick windows of 60/120/300, 1m/5m/15m time windows, and two predeclared features: rolling-side frequency and current-digit conditional transitions.
- Monte Carlo verification uses 1,000 simulations, a moving-block bootstrap confidence interval, and a baseline-null simulation. A window passes only with at least 80 signals, at least 1.5 percentage points of measured edge, a 95% bootstrap lower bound above its baseline, and a null Monte Carlo p-value no greater than 0.05.
- A research hypothesis is saved only when at least two tick windows pass in each of at least two timeframes for the same market, side, and feature. Failed hypotheses remain visible as unvalidated and are not promoted into live trading logic.
- Shared memory and reports are held in the running service process. They are shared across Quant Lab runs while that process stays alive, but clear when Render restarts or redeploys unless persistent storage is added separately.
- Quant Lab analysis is evidence for research, not a guarantee of future outcomes. The existing family strategies, paper verification, account authorization, AUTO/Manual order paths, and execution risk controls are not changed by this AI module.

## V4.3 — Xiaomi MiMo five-family autonomous Quant Lab

- The Quant Lab agent now uses Xiaomi MiMo V2.6 Pro through the official Chat Completions endpoint. Configure MIMO_API_KEY as a private Render environment variable; never commit or expose it to the browser.
- The agent research scope includes all five independent native families: Rise/Fall (RF), Even/Odd (EO), Over/Under (OU), Matches (MT), and Differs (DF). EO/OU Bubble variants are additional independent research strategies and never replace or blend into their native family engines.
- Matches uses only the five-window Digit Transition Mesh. No price-zone, price-touch, or technical-price confluence inputs are used by the Matches research calculation.
- The developer-style Quant Lab presentation includes PIPBOX::AGENT state, live calculation activity, an event-by-event Agent Chalkboard, family/timeframe result tables, and a live 3D-style Quant Surface that updates as timeframe calculations finish. The publicly visible developer workflow is emulated; its private source code and undisclosed proprietary formulas are not available to this repository.
- Research controls include market, period, focus timeframe and direction. The engine tests seven timeframes independently: 1m, 5m, 15m, 1h, 4h, 1d and 1w. The selected period is an upper bound; each report shows actual tick coverage. The current live capture payload is capped at 3,600 observations per market, so choosing one week does not mean a full week was actually captured. Longer timeframes remain unavailable until the supplied sample covers them.
- Every historical prediction is point-in-time: features use a time-filtered history ending strictly before the target tick. The newest observed tick is the current T0 anchor for current candidate snapshots. Future observations are used only for outcome verification, never as signal inputs.
- The deterministic engine is the numeric source of truth; MiMo selects and reviews research tools, compares family evidence, requests statistical verification, and summarizes results. Monte Carlo validation uses 1,000 simulations with block-bootstrap sizes 1, 5 and 10, plus a baseline-null test. A hypothesis must pass at least two independent timeframes; each timeframe needs at least 80 signals, at least 1.5 percentage-points of edge over its family baseline, bootstrap confidence above baseline, and null p-value no greater than 0.05.
- Research scores and historical correctness are not net-profit guarantees. The Quant Lab research agent never sends orders. Existing scanner family execution, AI AUTO latches, Deriv account authorization, DEMO default and explicit REAL confirmation remain separate and unchanged.
- Shared research notes held by the Render process are currently in-memory and can clear on restart/redeploy. A persistent store is needed for durable cross-deploy memory.


## V4.5 — Adjustable multi-timeframe Quant Lab candidates (25 December 2026)

- Quant Lab multi-timeframe analysis is ON by default and calculates M1, M5, M15, H1, H4, D1 and W1 as independent splits. The focus-timeframe selector becomes the calculation scope only when the multi-timeframe switch is turned OFF.
- Single-timeframe mode is explicitly labeled and cannot pass the independent two-timeframe statistical validation gate. Validation thresholds and family baselines are not weakened.
- Current T0 research candidates are displayed with market, independent family and strategy, contract/digit condition, heuristic score, timeframe, horizon, sample size, family gate state, calculation evidence and the reason a gate did not pass.
- Bubble remains a separate strategy within EO and OU only. Matches continues to use the five-window Digit Transition Mesh without price-zone or price-touch confluence.
- Existing 3-second live tick-buffer persistence and the fast 5-minute default for the separate adjustable AI Writing Board remain unchanged. Selecting ALL on that board is still an explicit longer-history request; Quant Lab does not wait for a week of new live ticks.
- The agent remains research-only. Its current candidate table does not place orders; the existing manual Quant Lab trade route remains limited to independently validated native Over/Under candidates and still requires the native live gate, fresh tick, explicit account authorization and manual confirmation.
- Header, footer, backend startup and /health report the V4.5 release marker.
