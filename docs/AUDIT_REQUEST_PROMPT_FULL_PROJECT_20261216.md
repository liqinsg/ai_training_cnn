# Full-Project Audit Request — `ai_training_cnn` (English)

> **How to use:** Paste everything from `## 0. Your role` to the end of this file into the target LLM.
> If the LLM has repository access, give it the repo path `/home/ubuntu/projects/ai_training_cnn` (branch `v2026d`) and instruct it to cite **real file paths and line numbers**. If it has no access, it should request the specific files/`git diff`s it needs.
> This file is an audit request only — it contains no executable order-placing code.

---

## 0. Your role

You are a **principal engineer and senior auditor for algorithmic FX trading systems** (quant infra + production reliability + ML systems). Your job is to **independently and critically audit the entire project below**. Do not flatter, do not restate my conclusions, do not assume the code is correct. Find real defects, money-safety risks, and structural decay — and say plainly when you cannot verify something.

---

## 1. Project under audit

- **Repository:** `/home/ubuntu/projects/ai_training_cnn`  · **Branch:** `v2026d` · **Scale:** ~217 Python files (plus legacy copies, notebooks, backups).
- **What it is:** A multi-profile FX trading bot for OANDA (v6.8.x). It combines a **currency-strength matrix + technical indicators (RSI/ADX/MACD/ATR)** with an **XGBoost ML model** and a **Monte-Carlo (MC) forecast** to decide entries, size positions, and manage exits (SL/TP, trailing, time-expiry, direction-flip).
- **Runtime model:** Driven by `cron` (every 15 min on weekdays). Four profiles (`PF-A/B/C/D` → profile `1/2/3/4`) map to distinct accounts: `-p 1→-001`, `-p 2→-002`, `-p 3→-003`, `-p 4→-004` (live prefix `001-003-21515688-00X`; demo prefix `101-003-39389016-00X`). Both **real-money (live)** and **demo** accounts share the same code, separated by `--live` and profile.
- **Stated parameter priority (project convention):** **CLI args > `run.env` (`os.getenv`) > config profile (`config_profile.json` via `config_bot.py`) > code defaults.**

### Key modules (starting map)

| Area | Files | Role |
| --- | --- | --- |
| Main runtime | `fx_trade_bot_v685.py` | Entry point: fetch data → score candidates → gates → open/close |
| Config | `config_bot.py`, `config_profile.json`, `config.py`, `config_oanda.py`, `oanda_config.py`, `bot_config.py`, `trade_config.py`, `fx_trade_bot_config.py` | Profiles, credentials, account IDs (⚠ multiple sources) |
| OANDA I/O & state | `fx_trade_bot_utils_v1.py`, `utils/oanda_execution.py`, `utils/quota_guard.py` | Orders, positions, cooldowns, dynamic position manager |
| Strategy/scoring | `strategy_decision.py`, `utils/strategy_helpers.py`, `utils/calc_weighted_score.py`, `utils/currency_strength.py` | Strength matrix, gates, direction |
| ML | `ml/feature_contract.py`, `ml/features.py`, `ml/live_prediction_engine.py`, `ml/prediction_adapter.py`, `ml/shadow_runner.py`, `data_pipeline.py`, `fx_model_xgb.py` | Feature contract, train/inference, parity |
| Sizing/risk | `utils/wide_range_sizing.py`, `utils/prob_zone_sizing.py`, `utils/fib_zone_sizing.py`, `utils/risk_parity_sizing.py`, `utils/dynamic_risk_manager.py`, `utils/sl_tp_helper.py` | Position sizing & SL/TP |
| Regime/cluster | `utils/regime_detector.py`, `utils/range_detector.py`, `utils/pyramid_cluster.py`, `utils/cooldown_tp.py` | Regime detection, clusters, cooldowns |
| Offline analysis | `attribution_v2/` | Attribution/backtest toolkit |
| Ops | `run.env`, `crontab*`, `.crontab_fcv2_new.txt`, `scripts/*.sh`, `Dockerfile`, `docker-compose.yml`, `fx-trade-bot.service` | Scheduling & deployment |
| Tests | `tests/**` (~40 files), plus many `test_*.py` at repo root | Verification |

---

## 2. Scope — audit dimensions

Audit **all** of the following, prioritizing the money-safety and correctness dimensions:

1. **Trading-decision correctness** — entry/exit logic, gates (`MIN_CONVICTION`, `MIN_GAP`, confluence, `D_GATE`, trend filters), direction handling, edge cases (missing prices/ATR, stale candles, market-closed).
2. **Money safety / risk control** — real-money vs demo isolation, lot sizing (`LIVE_LOT_SIZE`, `--lots`, min-lot), `DRY_RUN` behavior, SL/TP construction, order payload correctness, idempotency of open/close, partial-fill handling, account-resolution correctness.
3. **Config & parameter governance** — the stated priority chain; whether every advertised `run.env` key is actually read; silent-ignore config keys; **drift between docs, `.env`, and code**; duplicate/overlapping config files.
4. **ML pipeline integrity** — train/inference **feature parity**, label leakage, look-ahead bias, feature-contract enforcement, model/threshold versioning (`trade_model_xgb.*`).
5. **Architecture & maintainability** — entry-point sprawl, duplicated logic (`*_v1`/`*_v2`/`*_bak_*`/root-level legacy scripts), dead code, coupling, single-source-of-truth violations.
6. **Testing & verification** — do tests cover the critical open/close/sizing/safety paths? Are the ~40 `tests/` + root-level `test_*.py` meaningful or stale?
7. **Operations & observability** — cron correctness, jitter, log integrity, failure modes (network/API errors, rate limits), recovery after crash, monitoring/alerts.
8. **Security / secrets** — API keys/tokens in code or `run.env`, credential handling, repo hygiene.

---

## 3. Explicit hypothesis to test (do not take on faith)

We already found one instance of a config-governance bug class. **Verify whether it recurs elsewhere:**

- A parameter (`MAX_OPEN`) was documented as configurable via `run.env`, but the code originally read it **directly from the profile dict** (`P["MAX_OPEN"]`) with **no `os.getenv`**, so setting it in `run.env` was **silently ignored**. It was recently patched to read `os.getenv("MAX_OPEN")`.
- **Task:** enumerate **every** `run.env` key the project claims/suggests is configurable, and prove for each whether the runtime actually reads it (and from which layer). Output a table: *key → documented layer → actually read? → source file:line → verdict*.

---

## 4. Required checks (give an explicit verdict for each)

1. **Account resolution:** For each profile with/without `--live` and with any account override, which account is used? Any path where `--live` silently trades the wrong account?
2. **Config drift:** List every key where `run.env` / docs / code disagree. Include "documented but ignored" and "used but undocumented".
3. **Real-money guardrails:** Is there any guard preventing accidental live trading (dry-run default, explicit confirmation, env check)? What happens on a typo in `--live`/profile flags?
4. **Idempotency & safety:** On a crash/restart mid-cycle, can the bot double-open or double-close? Are orders tagged/deduplicated?
5. **Sizing correctness:** Trace lot size from `--lots` / `LIVE_LOT_SIZE` / profile → final order units. Any double-application or unit mismatch (units vs lots, JPY pairs)?
6. **SL/TP correctness:** Are stop distances honored (pip floors, JPY variants, ATR multiples)? Any possibility of an SL/TP that is empty, inverted, or too tight to fill?
7. **ML parity:** Does inference use exactly the training feature set/order? Any leakage or look-ahead in labels?
8. **Legacy/dead code:** Identify files safe to delete/archive vs still referenced; note risk if removed.
9. **Tests:** Which critical behaviors are **untested**? Which tests are stale or assert nothing meaningful?
10. **Ops:** Is the crontab consistent with the code (flags, logs, profiles)? Any job that could race another on the same account?

---

## 5. Output format (required)

- Group findings by severity: **P0** (money safety or correctness broken / silently wrong), **P1** (governance, maintainability, parity), **P2** (hygiene/ops).
- Each finding in four parts: **Symptom → Evidence (file:line or snippet) → Impact → Recommended fix**.
- Every claim must be **evidence-based**. If you cannot verify, write **"need X to decide"** — never guess behavior or numbers.
- Include the **§3 config key table** in full.
- End with: **overall confidence (High/Med/Low)** + **Top 10 risks ranked** + a **suggested audit order** (which files/modules to review first and why).

---

## 6. Constraints

- **Read-only review.** Do not produce directly executable order-placing or position-mutating code.
- Do not fabricate file paths, line numbers, numbers, or behavior. Mark uncertainty explicitly.
- If you have repo access, cite real **file:line**; if not, state "reviewed from provided excerpts" and list the files you still need.
- Prefer a small number of **high-signal, verified** findings over a long list of speculation.
- Language: **English**.
