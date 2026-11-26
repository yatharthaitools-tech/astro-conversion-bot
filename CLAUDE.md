# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Flask app serving "Tara", AstroLokal's AI chat companion (a Gemini tool-calling agent) plus an admin dashboard for conversations, tickets, analytics and users. The goal of the chat is to understand a visitor's concern and connect them to an astrologer (the "recommend/connect card"); support issues (refunds, payments) are routed to tickets in Zoho Desk.

`package.json`/`src/`/`dist/`/`index.html`/`vite.config.ts` are a separate, unrelated React/Vite UI prototype ("astrohelp-dummy-prototype"). The real chat widget is `templates/index.html` + `static/script.js` + `static/styles.css`, served by Flask. The Python app is what matters.

## Commands

```bash
pip install -r requirements-dev.txt     # includes pytest
cp .env.example .env                    # every var is documented inline
python app.py                           # runs on $PORT (default 5000)
pytest                                  # all tests
pytest tests/test_refund_v1.py::test_name   # a single test
```

- **Tests need a real Postgres** at `DATABASE_URL` (default `postgresql://astrobot:astrobot@localhost:5432/astro_conversion_bot`). Many tests `TRUNCATE` the tables (conversations, messages, tickets, ...), so never point `DATABASE_URL` at a database with real data. There is no conftest.py; fixtures live per test file.
- No lint config exists. The Docker image just runs `python app.py`.

## Architecture

**Request flow (`app.py`, `POST /ask`)** is the heart of the app and is intentionally layered: deterministic code-level gates wrap the LLM rather than trusting prompt compliance.
1. `agent.context.resolve_session` builds a `SessionContext` (user id/name/LTV/language) from the request payload; identity can arrive as an encrypted `?token=` (`integrations/link_token.py`, Fernet, `LINK_TOKEN_KEY`) or legacy plaintext params.
2. Pre-LLM bypasses: prediction/fortune questions (`is_prediction_intent`) and curated fact-sensitive FAQs (`faq_client.critical_fact`) are answered in code and never reach the model.
3. Otherwise `agent.orchestrator.run_chat_turn` runs a manual Gemini function-calling loop (max 6 iterations). It returns `None` if Gemini is unconfigured or fails, in which case `rule_based_answer` is used and any partial tool side-effects on `ctx` are discarded.
4. Post-LLM "safety nets" in `ask()` fix known model failure modes: force the connect card when the reply offers it, raise a real ticket when the reply *claims* escalation or the message has severe/legal language, rewrite stray mixed-language openers. Most behavior tweaks in git history are adjustments to these nets, so check them before changing prompts.
5. **Two modes + one-card rule.** `agent/support_intent.py` classifies each message (and the visitor's previous one) as SUPPORT (payment/refund/account/delete/other problems) or GUIDANCE. The recommended-astrologer card is allowed only in guidance mode and only once per session (`dashboard_db.session_card_shown`). It is enforced in code: card tools are withheld from the model (`tool_schemas.tools_for_turn`), the prompt switches mode (`prompt.build_system_prompt`), every safety net checks `card_allowed`, and a final gate in `ask()` drops any card and strips connect-offer sentences. Don't add a new card path without going through `card_allowed`.
6. The turn is logged to S3 (`integrations/s3_client.py`, local `logs/events.jsonl` fallback) and Postgres (`dashboard_db.record_turn`).

**Agent layer (`agent/`)**: `prompt.py` is tone/personality only. Business rules live in the tool descriptions in `tool_schemas.py` (pure data, the only thing the orchestrator sees) and in `services/`. `executor.execute` is the **security boundary**: it strips/overwrites identity and amount fields (`user_id`, `amount`, `coins`, ...) from model-supplied tool input before dispatching through `tool_registry.REGISTRY` (name -> handler `(safe_input, ctx) -> dict`). Only `executor.py` imports `tool_registry`; handlers set `ctx.ui_action` for cards/bottom sheets rather than returning UI JSON. Adding a tool = schema in `tool_schemas.py` + handler in `tool_registry.py`. `tests/test_security_boundary.py` guards this boundary.

**services/**: `refund_service` (auto-approve on fact: <30s session, zero astrologer messages, coins deducted; separate from LTV-tiered `decide()`), `ticket_service` (wraps Zoho + persists to dashboard DB, attaches LTV tier, reopen window), `ltv_service`.

**integrations/**: external clients. Several are mock-by-default and only go live with env config: Zoho tickets (`ZOHO_MOCK_MODE=false`), coin credit (`COIN_CREDIT_API_AUTH` — **moves real money** against production, leave blank unless testing with a designated user), Redash astrologer availability (`REDASH_AVAILABILITY_API_KEY`; otherwise mocked data in `recommend_flow_client.py`; booking/payment lookups in `redash_client.py` are deterministic mocks). Photos go to S3 or local `static/uploads`. Zoho sync is two-way: tickets push out, and `POST /webhooks/zoho` (shared secret `ZOHO_WEBHOOK_SECRET`) pulls status/agent replies back.

**dashboard/**: Flask blueprint at `/admin` (`routes.py`, Jinja templates in `dashboard/templates/`), per-person email+password accounts with roles Admin/Support Agent/Analyst plus optional Google sign-in (`auth.py`; first admin seeded from `ADMIN_EMAIL`/`ADMIN_PASSWORD`). `db.py` is the single Postgres data layer (schema created/migrated by `init_db()` at import time in `app.py`); the session secret is generated once and stored in Postgres so multiple workers/pods agree. `health.py` drives the status banner shown on admin pages.

## Conventions worth knowing

- Without `GEMINI_API_KEY` (dev shortcut) or `GEMINI_VERTEX_CREDENTIALS_JSON`, the app silently degrades to rule-based replies. The dashboard banner says why.
- Language handling is code-level: keyword lists cover English plus Hindi/Tamil/Telugu/Malayalam scripts, matched by substring after `normalize_text`. Keyword/intent changes in `app.py` should come with a test (`tests/test_prediction_intent_word_boundary.py`, `test_escalation_claim_forward_looking.py` show the pattern).
- Storage is Postgres only. Pod filesystems are ephemeral, so don't add local-file persistence.
