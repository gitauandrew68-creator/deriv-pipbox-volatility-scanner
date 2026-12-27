# PipBox-Style Deriv Multi Scanner — V5.0 PIPBOX Native Research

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
- The shared digit mesh is research context only. It does not override or merge independent family strategy gates. Quant Lab now runs the self-contained PIPBOX Native research agent described in V5.0 and does not require an external AI API key.

## V4.3 — Executable, isolated trade tables on all four family pages

- Rise/Fall, Even/Odd, Over/Under, and Matches each have their own live execution table inside their dedicated family page. There is no longer a single Scanner-wide family selector in place of the family tables.
- Each table shows that family’s native candidates only. Its TRADE NOW button sends one Deriv proposal, displays the quoted price, asks for final confirmation, and then submits that family’s mapped contract through the authenticated Deriv WebSocket.
- A table trade requires an authorized and armed account, a family-qualified score of at least 75, a fresh live tick, that family’s own special arm where applicable, and the existing stake/session/open-contract risk checks.
- The one-shot table trade is available by explicit user click even when the global execution style is set to AUTO. It still uses the manual proposal and confirmation flow. Clicking it stops AUTO for that same family before the one-shot order.
- AUTO is separately armed inside the family page with ARM AUTO FOR THIS FAMILY. Only the currently armed family can send AUTO orders; family scoring and the strategy gates remain independent. Leaving the armed family page or disarming the Deriv account stops family AUTO.
- Manual pre-BUY validation rechecks the same family, candidate, strategy, score, and tick after proposal confirmation. Over/Under native and Bubble 10-second arms are checked again before a BUY is sent.
- DEMO remains the recommended testing account. REAL still requires the existing explicit REAL confirmation and account-arm flow.

## V5.0 — PIPBOX Native reasoning and out-of-sample research

- The previous external language-model dependency has been removed from the Quant Lab runtime. PIPBOX Native is our own self-contained quantitative reasoning agent; it does not require a paid API, external key, or language-model subscription.
- This is an auditable quantitative agent, not a generative LLM. It performs explicit Observe → Plan → Calculate → Rank → Critique → Verify → Reflect steps over public Deriv observations. The Chalkboard shows decisions, measurements, coverage gaps, rejection reasons, and validation results. It does not fabricate a private chain-of-thought transcript.
- The agent consumes only the scanner's public Deriv tick observations for the 13 allowed Volatility symbols. It rejects unsupported markets, malformed digits, stale final ticks and future-dated observations. It does not read Deriv account credentials or trading tokens.
- RF, EO, OU, MT and DF stay independent. The EO and OU Bubble variants are separately ranked research strategies; they do not replace or merge with native strategies. Matches uses only the five-window Digit Transition Mesh.
- Candidate discovery and verification are chronologically separated. The first 70% of the selected evaluation period is the development sample used to rank hypotheses. The final 30% is a reserved out-of-sample holdout used only after the shortlist is selected. Development labels whose expiry crosses the split boundary are purged.
- Holdout verification uses at least 80 signals per timeframe, a minimum 1.5 percentage-point edge over the family-specific baseline, three moving-block bootstrap checks (block lengths 1, 5 and 10), and a baseline-null Monte Carlo test. A run-wide Holm-Bonferroni correction is applied across selected timeframe tests before a finding can be saved.
- Different timeframe splits can contain overlapping observations. The agent therefore reports distinct holdout sequences but does not claim that M1, M5, M15, H1, H4, D1 and W1 are automatically statistically independent. A single timeframe cannot satisfy the multi-timeframe gate.
- The agent may save only statistically accepted findings and structured rejection lessons. Memory can prioritise future investigations but cannot change family formulas, baselines, qualification gates, AUTO settings, account permissions or live execution.
- The Quant Lab research endpoint is research-only. It cannot place orders, arm an account, choose DEMO/REAL or bypass the scanner's separate trading safeguards. DEMO remains the recommended testing account and REAL still requires the existing explicit confirmation.
- The default fresh live-capture requirement remains at least 20 minutes. Historical backfill can supply longer timeframe context for one selected market; in ALL-market mode the agent uses the current multi-market live sample and reports any timeframe with insufficient history rather than inventing coverage.
- Shared research memory on the Render process is currently in memory and may clear after a process restart or redeploy. Browser-local research notes can also be stored in the user's browser; durable cross-device shared memory needs a persistent database.

## V4.5 — Adjustable multi-timeframe Quant Lab candidates (25 December 2026)

- Quant Lab multi-timeframe analysis is ON by default and calculates M1, M5, M15, H1, H4, D1 and W1 as independent splits. The focus-timeframe selector becomes the calculation scope only when the multi-timeframe switch is turned OFF.
- Single-timeframe mode is explicitly labeled and cannot pass the independent two-timeframe statistical validation gate. Validation thresholds and family baselines are not weakened.
- Current T0 research candidates are displayed with market, independent family and strategy, contract/digit condition, heuristic score, timeframe, horizon, sample size, family gate state, calculation evidence and the reason a gate did not pass.
- Bubble remains a separate strategy within EO and OU only. Matches continues to use the five-window Digit Transition Mesh without price-zone or price-touch confluence.
- Existing 3-second live tick-buffer persistence and the fast 5-minute default for the separate adjustable AI Writing Board remain unchanged. Selecting ALL on that board is still an explicit longer-history request; Quant Lab does not wait for a week of new live ticks.
- The agent remains research-only. Its current candidate table does not place orders; the existing manual Quant Lab trade route remains limited to independently validated native Over/Under candidates and still requires the native live gate, fresh tick, explicit account authorization and manual confirmation.
- Header, footer, backend startup and /health report the V4.5 release marker.


## V5.1 — Quant Lab readiness and MTF research bootstrap (27 December 2026)

- The Quant Lab default research scope is now one selected Volatility market with seven-timeframe MTF enabled. This avoids requesting a 13-market × seven-timeframe history payload that can exceed browser/server payload and memory limits.
- A selected-market research run now requires a current Deriv public stream and at least 100 recent live ticks. The agent then checks the locally cached history and pages only the missing selected-market range from Deriv before submitting the research sample. The 20-minute backend span check applies to the assembled research history ending at a fresh tick, not to 20 minutes of newly captured live ticks.
- ALL-market mode remains available for a single selected focus timeframe when MTF is OFF and the current live sample fully covers the selected research period plus timeframe. Full seven-timeframe MTF research is performed one market at a time.
- The UI explains this data-scope rule, disables incompatible ALL + MTF requests with an actionable message, and reports live-tick readiness separately from historical coverage.
- No changes were made to contract-family formulas, statistical acceptance rules, or execution. Quant Lab remains research-only; Demo/Real execution remains separately armed and disarmed by default.
- These changes remove a UI gate that prevented historical backfill from starting. Live Deriv connectivity, historical pagination, and real-world out-of-sample results still require verification in the user's browser session.
