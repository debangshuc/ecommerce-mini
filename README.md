# CampusCart

A demo-grade campus commerce marketplace: students buy stationery and study
essentials with verified-student pricing, sell their own items, and review
what they've bought. Built as a vertical-slice portfolio project — FastAPI +
Supabase on the backend, Next.js (App Router) on the frontend.

**Live:** frontend <https://campus-cart-stationery.vercel.app> · API
<https://campuscart-api-to7b.onrender.com> (health: `/api/health`)

## Demo accounts

Password for all seeded accounts: `Password1` (create more via signup).

| Email | Role in the demo |
|---|---|
| `aarav.sharma@iitp.ac.in` | Student-verified buyer **with a Delivered order** — can leave reviews |
| `priya.patel@gmail.com` | Confirmed but not student-verified — sees no discount, gets 403 on reviews |
| `rohan.verma@university.edu.in` | Allowlisted but **unconfirmed** — demonstrates the "confirm your email" login block |
| `demo.student@technoindiaeducation.com` | Student-verified, fresh session |

## Stack

- **Backend** `backend/` — FastAPI, supabase-py (service-role + stateless anon
  clients), pydantic camelCase schemas, JWT phone-OTP verify tokens. All
  routes under `/api`.
- **Database/Auth/Storage** — Supabase (Postgres with RLS and no public
  policies; the service-role key is the entire access model), GoTrue auth,
  Storage `product-images` bucket.
- **Frontend** `frontend/` — Next.js App Router, Tailwind 4 design system,
  react-hook-form + zod, client-side fetching wherever auth matters.

## Local setup

### 1. Supabase

1. Create a project, then run `backend/schema.sql` in the SQL editor
   (idempotent: tables, RLS, `place_order` / `recompute_product_rating` /
   `record_product_view` RPCs with service-role-only EXECUTE).
2. Storage → create a **public** bucket named `product-images`.
3. Auth → URL configuration: set **Site URL** to your frontend origin and add
   `<frontend-origin>/auth/confirmed` as a redirect URL. Configure SMTP (or
   use the built-in rate-limited sender for light demos).
4. Project Settings → API: copy the URL, anon key and service-role key.

### 2. Backend

```bash
cd backend
python -m venv .venv && .venv\Scripts\activate   # Python 3.12
pip install -r requirements.txt
copy .env.example .env                            # fill in the values
python seed.py                                    # idempotent demo data
uvicorn app.main:app --reload                     # http://localhost:8000/docs
```

`python seed.py` is safe to re-run any time — it upserts the demo catalog by
deterministic ids and restores baseline stock/prices/popularity (and un-marks
seeded "sold" items). Use it to reset the demo data after heavy testing.

### 3. Frontend

```bash
cd frontend
npm install
echo NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 > .env.local
npm run dev                                       # http://localhost:3000
```

## Environment variables

Backend (`backend/.env`, see `.env.example`):

| Variable | Purpose |
|---|---|
| `SUPABASE_URL` / `SUPABASE_ANON_KEY` / `SUPABASE_SERVICE_ROLE_KEY` | Supabase project credentials |
| `FRONTEND_URL` | Frontend origin — confirmation-email links target `<FRONTEND_URL>/auth/confirmed` |
| `APP_SECRET` | HS256 secret for phone-OTP verify tokens (any long random string) |
| `DEMO_AUTO_CONFIRM` | `true` skips the confirmation email (demo escape hatch) |
| `MOCK_OTP` | `true` returns the OTP as `devOtp` in the API response |
| `SMS_PROVIDER` | `console` logs the OTP instead of sending SMS |
| `STUDENT_DISCOUNT_PERCENT` | Student discount (default `10`) |
| `STUDENT_EMAIL_DOMAINS` | Comma-separated allowlist (`.edu.in,.ac.in,.edu,...`) |
| `DELIVERY_CHARGE` / `FREE_DELIVERY_THRESHOLD` | ₹49 / free at ≥ ₹499 **post-discount** |
| `CORS_ORIGINS` | Allowed frontend origins |

Frontend (`.env.local`): `NEXT_PUBLIC_API_BASE_URL` — the API base URL, set
**before** building.

## Deployment

- **Backend → Render**: Web Service, root directory `backend/`,
  `PYTHON_VERSION=3.12`, start command
  `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, all env vars set with
  the **live** origins (`FRONTEND_URL`, `CORS_ORIGINS`).
- **Frontend → Vercel**: set `NEXT_PUBLIC_API_BASE_URL` to the Render URL
  before the first build.
- Supabase **Site URL** must point at the live frontend origin so
  confirmation emails land on the deployed site.

### Cold starts (free tier)

Render's free tier spins the API down after inactivity. The **first request
after a pause takes ~30–60s** while the service wakes up — the UI's empty
states say "the store is waking up or unreachable" for exactly this reason.
Give it a moment and retry; every request after that is fast.

## Demo walkthrough

1. Sign up → phone OTP (with `MOCK_OTP=true` the code appears in the API
   response) → pick interest categories → confirm email (or enable
   `DEMO_AUTO_CONFIRM`).
2. Log in — allowlisted college emails see **−10% student pricing**.
3. Shop: search/filter/sort, personalized home feed driven by your picks and
   views.
4. Sell: list an item (photo upload or URL) → it's live in Buy & Sell
   immediately; edit / mark-sold / delete from **My listings**.
5. Cart → checkout (COD/UPI on delivery; ₹49 delivery waived at ≥ ₹499
   post-discount) → order appears in **My Orders**. Flip the order to
   `Delivered` in the Supabase Table Editor to unlock reviewing it.
6. Profile: addresses, read-only phone, interest re-pick (feeds update).

## Tests

`backend/` carries a pytest suite (`python -m pytest`) covering auth, catalog,
feed, orders, selling, profile and reviews against the configured Supabase
project — it mutates demo data and self-cleans; re-run `seed.py` afterwards to
restore the pristine catalog.
