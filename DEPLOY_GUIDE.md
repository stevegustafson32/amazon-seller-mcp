# Deploy Guide — Amazon Seller MCP

This is the non-technical runbook. Follow it top to bottom and you'll go from
nothing to a live analytics assistant connected to your Claude, reading your own
Amazon data. No coding. Budget about **60–90 minutes**, most of it waiting on
Amazon approvals.

You will create **your own** Amazon apps and authorize them against **your own**
account. Nobody else ever sees your data or your passwords.

---

## What you'll end up with

- A small always-on service on [Railway](https://railway.com) that pulls your
  Amazon numbers every day into a private database.
- A web address (a Railway URL) plus a secret token that you paste into Claude.
- The ability to ask Claude questions like *"which search terms wasted money last
  week?"* and get answers from your real data.

You need: an Amazon **Professional** seller account, an Amazon Advertising
account, a credit card for Railway (there's a small free tier), and a web browser.

---

## Step 1 — Get your SP-API credentials (Amazon Selling Partner API)

1. Go to **Seller Central → Settings (gear) → User Permissions**, scroll to
   **Amazon Selling Partner API**, and open **Developer Central**. Register as a
   developer if prompted (you're building a **private** app for your own use, so
   you can skip the public Appstore review).
2. **Add new app client.** Give it a name like `my-seller-mcp`. For roles, pick
   the read-only data roles you need (Orders, Inventory, Pricing, Brand
   Analytics, Selling Partner Insights). Save.
3. On the app, open **LWA credentials**. Copy:
   - **Client ID** → this is `SPAPI_LWA_CLIENT_ID`
   - **Client Secret** → this is `SPAPI_LWA_CLIENT_SECRET`
4. Back on the app row, choose **Authorize → Authorize app**. Amazon shows you a
   **refresh token** (starts with `Atzr|`). Copy it → this is
   `SPAPI_REFRESH_TOKEN`. (This is "self-authorization": you're authorizing your
   own app against your own account.)

Your marketplace id (`SPAPI_MARKETPLACE_ID`) and region (`SPAPI_REGION`):

| Marketplace | Marketplace ID | Region (`SPAPI_REGION` / `ADS_REGION`) |
|---|---|---|
| US | `ATVPDKIKX0DER` | `na` |
| Canada | `A2EUQ1WTGCTBG2` | `na` |
| Mexico | `A1AM78C64UM0Y8` | `na` |
| UK | `A1F83G8C2ARO7P` | `eu` |
| Germany | `A1PA6795UKMFR9` | `eu` |
| France | `A13V1IB3VIYZZH` | `eu` |
| Italy | `APJ6JRA9NG5V4` | `eu` |
| Spain | `A1RKKUPIHCS9HS` | `eu` |
| Japan | `A1VC38T7YXB528` | `fe` |

---

## Step 2 — Get your Ads API client id/secret (Login with Amazon)

1. Go to **[developer.amazon.com](https://developer.amazon.com) → Login with
   Amazon → Create a New Security Profile**. Name it `my-ads-mcp`. Save.
2. Open the profile's **Web Settings**. Copy:
   - **Client ID** → `ADS_LWA_CLIENT_ID`
   - **Client Secret** → `ADS_LWA_CLIENT_SECRET`
3. In **Allowed Return URLs**, click **Add** and paste the one(s) that match how
   you'll get your Ads token in Step 3:
   ```
   http://127.0.0.1:8765/callback              # if you use the local script
   https://YOUR-RAILWAY-URL/setup/ads-auth      # if you use the hosted helper (add after Step 5)
   ```
   Adding both is fine. Save. (Amazon rejects the login if the return URL isn't
   listed here.)
4. If your Amazon Advertising account isn't linked to Ads API yet, request access
   at **[advertising.amazon.com/API](https://advertising.amazon.com/API)** and
   wait for approval before continuing.

---

## Step 3 — Turn the Ads client id/secret into a refresh token + profile id

The refresh token needs a one-time browser login. **You have two ways to do this
— pick one:**

- **No terminal? Use the hosted helper instead.** Skip this step for now. After
  Step 5 (once you have your Railway URL), just visit
  `https://YOUR-RAILWAY-URL/setup/ads-auth?token=YOUR_MCP_BEARER_TOKEN` in your
  browser — it runs the whole login and shows you the two values to paste. If you
  go this route, add `https://YOUR-RAILWAY-URL/setup/ads-auth` to your Allowed
  Return URLs (Step 2.3) once you know the URL, and jump to Step 5 now.
- **Comfortable with a terminal? Use the local script below** to get the values
  before you deploy.

A helper script does the whole dance for you — you never build a URL by hand.

On any computer with Python 3.11+:

```bash
git clone https://github.com/stevegustafson32/amazon-seller-mcp
cd amazon-seller-mcp
pip install .

export ADS_LWA_CLIENT_ID=...        # from Step 2
export ADS_LWA_CLIENT_SECRET=...    # from Step 2
export ADS_REGION=na                # your region

python scripts/get_ads_token.py
```

Your browser opens Amazon's consent page. Approve it. The script then prints:

- `ADS_REFRESH_TOKEN=...`
- one or more `ADS_PROFILE_ID=...` lines (pick the one matching your marketplace)

Copy both. If the browser says the redirect URL isn't allowed, re-check Step 2.4.

*(Not comfortable with a terminal? Ask whoever gave you this repo to run this one
command with your client id/secret — it only reads, it can't change anything.)*

---

## Step 4 — Invent your MCP token

Make up one long random string (like a strong password, 30+ characters). This is
`MCP_BEARER_TOKEN`. It's the key Claude uses to talk to your service. Keep it
private. A quick way to generate one:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## Step 5 — Deploy on Railway

1. Create a [Railway](https://railway.com) account and a **New Project**.
2. **Deploy from GitHub repo** → pick your copy of `amazon-seller-mcp`. Railway
   reads `railway.json` and builds the Docker image. This first service is your
   **MCP web service** (it already starts with `python -m amazon_seller_mcp.mcp.server`).
3. **Add Postgres:** in the project, click **New → Database → Add PostgreSQL**.
   Railway automatically injects `DATABASE_URL` into your services.
4. **Add the worker service:** click **New → GitHub Repo → the same repo**. Open
   the new service's **Settings → Deploy → Custom Start Command** and set:
   ```
   python -m amazon_seller_mcp.ingestion.scheduler
   ```
   Rename it `worker` so you can tell them apart.
5. **Set variables on BOTH services** (Variables tab). Paste everything you
   collected. `DATABASE_URL` is already there from Postgres; leave it.
   ```
   SPAPI_LWA_CLIENT_ID=...
   SPAPI_LWA_CLIENT_SECRET=...
   SPAPI_REFRESH_TOKEN=...
   SPAPI_MARKETPLACE_ID=ATVPDKIKX0DER
   SPAPI_REGION=na
   ADS_LWA_CLIENT_ID=...
   ADS_LWA_CLIENT_SECRET=...
   ADS_REFRESH_TOKEN=...
   ADS_PROFILE_ID=...
   ADS_REGION=na
   MCP_BEARER_TOKEN=...(from Step 4)
   BACKFILL_DAYS=30
   LOG_LEVEL=info
   ```
   Leave `ADS_REFRESH_TOKEN` / `ADS_PROFILE_ID` blank for now if you're using the
   hosted helper — you'll fill them in at Step 6.
6. On the **MCP web service**, open **Settings → Networking → Generate Domain**.
   Copy the public URL (e.g. `https://my-seller-mcp.up.railway.app`). Your MCP
   endpoint is that URL **+ `/mcp`**. Now set one more variable on the **MCP web
   service** so the hosted Ads helper knows its own address:
   ```
   APP_URL=https://my-seller-mcp.up.railway.app
   ```

### Step 6a — (hosted route) get your Ads token now

If you skipped the local script in Step 3, do this once:

1. Make sure `https://my-seller-mcp.up.railway.app/setup/ads-auth` is in your LwA
   **Allowed Return URLs** (Step 2.3).
2. Visit `https://my-seller-mcp.up.railway.app/setup/ads-auth?token=YOUR_MCP_BEARER_TOKEN`
   in your browser. Approve the Amazon consent screen.
3. The page shows `ADS_REFRESH_TOKEN=...` and one or more `ADS_PROFILE_ID=...`
   lines. Paste the two matching your marketplace into the **worker** and **MCP**
   service variables, then let Railway restart.

Railway redeploys. The worker runs database migrations on boot, then backfills
the last 30 days (this can take a while the first time — that's normal).

---

## Step 6 — Confirm everything is wired up

In the **worker** service, open the **Shell** (or Deployments → the running
deployment → Shell) and run:

```bash
python scripts/check_setup.py
```

You want an all-green report: every credential PASS, both token exchanges PASS,
Postgres connected. Any red line comes with a one-line fix. Fix it, redeploy,
re-run.

---

## Step 7 — Connect Claude

Add your service as a **custom connector** in Claude (Cowork → Connectors → Add
custom connector, or Claude's MCP settings):

- **URL:** `https://YOUR-RAILWAY-URL/mcp`
- **Authentication:** Bearer token → paste your `MCP_BEARER_TOKEN`

Then ask Claude something like:

> *Using the Amazon Seller MCP, show me my P&L snapshot and any search terms that
> wasted spend in the last week.*

Claude will call the tools and answer from your data.

---

## Step 8 — Bookmark your dashboard (optional)

Your service serves an always-on dashboard at your Railway URL + `/dashboard`.
Because a browser can't send a password header, add your token to the link:

```
https://my-seller-mcp.up.railway.app/dashboard?token=YOUR_MCP_BEARER_TOKEN
```

Bookmark that one link. It refills from your account every time you open it — KPI
row, benchmark scorecard, 8-week trends, top books, your negative/harvest lists,
Buy Box status, and inventory health. What it shows and how it grades each number
comes from `config/profile.yaml` (the "Dashboard Discovery Interview" fills that in
for you). Add `?range=30` to widen the KPI window to 30 days.

## Everyday use & good habits

- **Fill in `sku_margins`.** The P&L and break-even tools need your true costs.
  In Railway's Postgres, update the `sku_margins` table with each SKU's
  `unit_cogs`, `fees`, `sell_price`, and `margin_pct` (as a fraction, e.g. `0.32`
  for 32%). Until you do, break-even verdicts are best-effort.
- **Bid changes are safe by default.** When Claude proposes a bid change it only
  *proposes* — you get a diff and a token. Nothing hits your ad account until you
  tell Claude to confirm that exact token.
- **Not Brand Registered?** The SQP and cannibalization tools will say so clearly
  instead of failing. Everything else still works.
- **Costs.** Railway bills for the running worker + web service + Postgres. On a
  small account this is a few dollars a month. See
  [railway.com/pricing](https://docs.railway.com/pricing/plans).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `check_setup.py` shows a red credential | Re-copy that value from the console named in the fix line. Watch for trailing spaces. |
| Ads token step: "redirect URL not allowed" | Add `http://127.0.0.1:8765/callback` to your LWA profile's Allowed Return URLs (Step 2.4). |
| Claude says "unauthorized" | The connector's bearer token doesn't match `MCP_BEARER_TOKEN`. Re-paste it. |
| Tools return empty | The first backfill may still be running. Check the worker logs; give it time. |
| SQP / cannibalization say "not Brand Registered" | Expected unless your account is enrolled in Amazon Brand Registry. |

Your data stays in your Railway project. To shut everything down, delete the
Railway project — that's it.
