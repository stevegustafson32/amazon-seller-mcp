# Publish & hand off (maintainer — Steve)

Build spec §10. Goal: the recipient clicks **one button**, never sees GitHub,
never downloads anything. This runbook is the one-time work to make that true.

## 10.1 — GitHub  ✅ done

This repo is public at
`https://github.com/stevegustafson32/amazon-seller-mcp`. Public is safe: no secret
ever lives in the code — every credential is an env var the recipient supplies at
deploy time — and public is what lets the one-click template work without granting
repo permissions. The repo root has everything the recipient path needs:
`README.md` (deploy button), `DEPLOY_GUIDE.md`, `railway.json`, `.env.example`.

> If the code must ever go private, the fallback is a private repo with the
> recipient added as a Railway-connected collaborator — but that drags a
> non-technical person into GitHub auth. Avoid unless there's real IP to protect.

## 10.2 — Railway template + deploy button  ✅ published

Live on the Railway Marketplace: **https://railway.com/deploy/amazon-seller-mcp**
(category Analytics). The README deploy button points at it. The template
provisions Postgres + worker + mcp, auto-generates `MCP_BEARER_TOKEN`, wires
`DATABASE_URL` and `APP_URL`, and prompts the deployer for every Amazon
credential once (the worker inherits them from the mcp service). To re-edit or
re-publish, use Railway → Templates → Amazon Seller MCP → Update.

The steps below are how it was built, for reference / rebuilding:

Railway templates are published from the dashboard (the CLI can't do it), so this
is a manual, ~10-minute step on your Railway account.

1. **Railway → New → Template → from GitHub repo →** `stevegustafson32/amazon-seller-mcp`.
2. Define **three components**:
   - **Postgres** — add the PostgreSQL database. It injects `DATABASE_URL`.
   - **worker** — service from this repo. Start command:
     `python -m amazon_seller_mcp.ingestion.scheduler`
   - **mcp** — service from this repo. Start command:
     `python -m amazon_seller_mcp.mcp.server`. Enable a **generated public domain**.
3. **Declare every env var from `.env.example` / spec §3 as a required template
   input, EXCEPT `DATABASE_URL`** (Railway injects that). Add the help text from
   `.env.example` so Railway prompts the recipient with guidance pointing at the
   matching `DEPLOY_GUIDE.md` step. Set these on **both** worker and mcp so they
   share the same values:
   `SPAPI_LWA_CLIENT_ID, SPAPI_LWA_CLIENT_SECRET, SPAPI_REFRESH_TOKEN,`
   `SPAPI_MARKETPLACE_ID, SPAPI_REGION, ADS_LWA_CLIENT_ID, ADS_LWA_CLIENT_SECRET,`
   `ADS_REFRESH_TOKEN, ADS_PROFILE_ID, ADS_REGION, MCP_BEARER_TOKEN, BACKFILL_DAYS,`
   `LOG_LEVEL`. On the **mcp** service also add `APP_URL` (its own public URL) so
   the hosted `/setup/ads-auth` helper works.
4. **Publish** the template. Railway returns a template id / deploy URL.
5. **Put the button in `README.md`** — replace `REPLACE_WITH_TEMPLATE_ID`:
   ```
   [![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/new/template?template=<your-template-id>)
   ```
   Commit and push.

> Template deploys are a **point-in-time copy**. For push-to-update, tell the
> recipient to "Deploy from your own GitHub fork" so their worker/mcp redeploy when
> `main` changes; otherwise send a fresh button link on meaningful updates.

## 10.3 — OAuth, already built into the code

- **SP-API** — the recipient self-authorizes their own private app in Seller
  Central; no maintainer OAuth app exists. `shared/lwa.py` exchanges
  refresh→access at `https://api.amazon.com/auth/o2/token`, caches ~55 min, and
  **retries once on 401/403** (`force_refresh`).
- **Ads API** — the mcp service exposes the guarded browser flow at
  **`GET /setup/ads-auth`** (bearer to start; Amazon callback authorized by a
  single-use `state`). It redirects to consent, exchanges the code, calls
  `GET /v2/profiles`, and renders `ADS_REFRESH_TOKEN` + `ADS_PROFILE_ID` for the
  recipient to paste into Railway. `scripts/get_ads_token.py` is the local
  fallback. No token is ever logged. (`amazon_seller_mcp/mcp/ads_auth.py`.)

## 10.4 — What you hand the recipient

Exactly two things:

1. the **deploy button link** (the published template URL), and
2. **`DEPLOY_GUIDE.md`**, ideally exported to **PDF** for a non-technical reader:
   ```bash
   # if you have pandoc + a PDF engine:
   pandoc DEPLOY_GUIDE.md -o DEPLOY_GUIDE.pdf
   ```

Their total footprint: a Railway account, a payment card, ~90 minutes, copy-paste.
Two Amazon approvals (SP-API roles, Ads API access) may add 1–3 days of waiting,
done in parallel with the Railway deploy.
