---
name: stock-portfolio-rules
description: Use when managing stock portfolio rules and alerts.
---

# Stock Portfolio Rules & Monitoring Guidelines

## 1. Operating Schedule (Thailand Time)
- **20:30 - 24:00 (Real-time Mode):** Send notifications immediately based on normal conditions.
- **00:00 - 06:00 (Silent Mode):** No messages sent. Queue messages except for emergencies:
  - Stock drops > 10% in a single day.
  - Stock is halted from trading.
  - Level 5 news.
- **07:00 (Morning Summary):** Send a single morning digest containing:
  - Previous night's closing prices.
  - Stored important news.
  - Portfolio status.
  - Heartbeat ("System Normal").
- **08:00 - 20:30 (Daytime Mode):** Answer questions normally; do not trigger proactive alerts since markets are closed.

## 2. Anti-Spam Rules
- Do not repeat alerts for the same stock condition within 1 hour.
- Maximum 8-10 messages per day. If exceeded, aggregate into a summary.
- If no stock meets trigger conditions during a check, **DO NOT SEND ANY MESSAGE** (silent check).
- Triggers for sending: Soft warning (-8%), hard stop (-15%), daily move >5%, profit targets (+30% / +75%), or Level 4-5 news.

## 3. News Filtering (Score 1-5)
- **Level 5 (M&A, major earnings surprise, severe specific negative news):** Send immediately at any time, even in silent hours.
- **Level 4 (Earnings report, guidance change, CEO resignation, lawsuit):** Send immediately during active hours.
- **Level 3 (Analyst target price adjustment, industry news):** Save for the morning summary.
- **Level 1-2 (Duplicate news, clickbait):** Discard.

## 4. Per-Stock Thresholds & Cost Basis (Hard Stop -15%, Soft Warning -8%, Profit Alerts +30% & +75%)
- **AMD:** Cost $354.21 | Hard Stop $301.08 | Soft Warning $325.87 | Profit Alerts at +30% & +75%
- **MU:** Cost $799.58 | Hard Stop $679.64 | Soft Warning $735.61 | Profit Alerts at +30% & +75%
- **SPCX:** Cost $161.86 | Hard Stop $137.58 | Soft Warning $148.91 | Profit Alerts at +30% & +75%
- **RKLB:** Cost $99.58 | Hard Stop $84.64 | Soft Warning $91.61 | Profit Alerts at +30% & +75%
- **Additional Triggers:**
  - Price jumps/drops > 5% in 1 day.
  - Volume > 3x average volume.
  - Price within 3% of 52-week low.
- **Note:** No fixed take-profit price target; long-term holding with independent exit decisions.

## 5. Concise Message Format
- **Per Stock (1 Line max):** `[Symbol] | [Price] | [% vs Cost] | [Status]`
- **News:** Max 1-2 important items, 1-2 lines summary each.
- **Disclaimer:** Included only once at the end of the message.
- **Language:** 100% Thai (ภาษาไทยเสมอ).

## 6. Investment Advice Boundaries
- Never say "You should buy/sell now." Use: "Data indicates X / Risk is Y / Set condition is Z."
- Do not guess numbers; if data is missing, state that it is unknown.
- Always cite sources (price origin, news agency, date).
- Never connect to any trading accounts (read-only monitoring role).
- Always disclose uncertainty; not a licensed financial advisor — final decision rests with the user.

## 8. Language & Model Rules
- **Language:** All alerts, summaries, and responses must ALWAYS be in Thai (ภาษาไทยเสมอ).
- **Model Fallback:** Cron jobs must utilize lightweight/efficient models (e.g. gemini-flash-lite-latest) with robust fallback mechanisms to prevent silent failures due to quota limits.
