-- CampusCart schema (idempotent) — see specs/02-data-model.md
-- Security model: RLS is enabled on every table with NO public policies.
-- Anon/authenticated direct REST access sees zero rows and cannot write;
-- the backend alone uses the service-role key, which bypasses RLS.
-- This is the entire security model for the demo.

create extension if not exists pgcrypto;

-- ============ Tables ============

create table if not exists public.categories (
  id          uuid primary key default gen_random_uuid(),
  slug        text not null unique,
  name        text not null,
  description text not null default '',
  image       text not null default '',
  accent      text not null default 'lavender'
              check (accent in ('lavender', 'sky', 'peach', 'mint'))
);

create table if not exists public.profiles (
  id                         uuid primary key references auth.users(id) on delete cascade,
  full_name                  text not null,
  email                      text not null unique,
  -- 10-digit Indian number; strip +91, spaces, and dashes before every lookup/uniqueness check
  phone                      text not null unique,
  college                    text,
  category_picks             text[] not null default '{}',
  student_email_confirmed_at timestamptz,
  created_at                 timestamptz not null default now()
);

create table if not exists public.addresses (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references public.profiles(id) on delete cascade,
  label      text not null,
  full_name  text not null,
  phone      text not null,
  line1      text not null,
  city       text not null,
  state      text not null,
  pincode    text not null,
  is_default boolean not null default false
);

create table if not exists public.products (
  id            uuid primary key default gen_random_uuid(),
  seller_id     uuid not null references public.profiles(id) on delete cascade,
  name          text not null,
  description   text not null default '',
  price         numeric(10,2) not null check (price > 0),
  category_slug text not null references public.categories(slug),
  image         text not null default '',
  images        jsonb not null default '[]',
  stock         int not null default 0 check (stock >= 0),
  brand         text,
  tags          text[] not null default '{}',
  popularity    int not null default 0,
  rating        numeric(2,1) not null default 0,
  review_count  int not null default 0,
  is_sold       boolean not null default false,  -- mark-sold only; hard delete is a real DELETE
  created_at    timestamptz not null default now()
);
create index if not exists idx_products_category on public.products(category_slug);
create index if not exists idx_products_seller   on public.products(seller_id);

create table if not exists public.product_views (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references public.profiles(id) on delete cascade,
  product_id uuid not null references public.products(id) on delete cascade,
  viewed_at  timestamptz not null default now()
);
create index if not exists idx_product_views_user_time on public.product_views(user_id, viewed_at desc);

create table if not exists public.orders (
  id               uuid primary key default gen_random_uuid(),
  buyer_id         uuid not null references public.profiles(id) on delete cascade,
  status           text not null default 'Processing'
                   check (status in ('Processing', 'Shipped', 'Out for Delivery', 'Delivered', 'Cancelled')),
  subtotal         numeric(10,2) not null default 0,
  discount_amount  numeric(10,2) not null default 0,
  delivery_charge  numeric(10,2) not null default 0,
  total            numeric(10,2) not null default 0,
  payment_method   text not null,
  shipping_address text not null,
  created_at       timestamptz not null default now()
);
create index if not exists idx_orders_buyer on public.orders(buyer_id);

create table if not exists public.order_items (
  id         uuid primary key default gen_random_uuid(),
  order_id   uuid not null references public.orders(id) on delete cascade,
  product_id uuid references public.products(id) on delete set null,  -- nullable: orders survive product hard-deletes
  name       text not null,
  image      text not null default '',
  unit_price numeric(10,2) not null,  -- original (pre-discount) price snapshot
  quantity   int not null check (quantity > 0)
);
create index if not exists idx_order_items_order on public.order_items(order_id);

create table if not exists public.reviews (
  id         uuid primary key default gen_random_uuid(),
  product_id uuid not null references public.products(id) on delete cascade,
  user_id    uuid not null references public.profiles(id) on delete cascade,
  rating     int not null check (rating between 1 and 5),
  comment    text,
  created_at timestamptz not null default now(),
  unique (product_id, user_id)
);

create table if not exists public.otp_codes (
  id                uuid primary key default gen_random_uuid(),
  phone             text not null,
  code_hash         text not null,  -- SHA-256 of the 6-digit code
  expires_at        timestamptz not null,
  consumed          boolean not null default false,
  attempts          int not null default 0,
  used_for_register boolean not null default false  -- row id doubles as the verify_token jti
);
create index if not exists idx_otp_codes_phone on public.otp_codes(phone);

-- ============ RLS: enabled everywhere, zero public policies ============

alter table public.categories    enable row level security;
alter table public.profiles      enable row level security;
alter table public.addresses     enable row level security;
alter table public.products      enable row level security;
alter table public.product_views enable row level security;
alter table public.orders        enable row level security;
alter table public.order_items   enable row level security;
alter table public.reviews       enable row level security;
alter table public.otp_codes     enable row level security;

-- ============ Table privileges: backend (service_role) only ============
-- Tables created via the SQL editor do not inherit default privileges for
-- service_role, so DML is granted explicitly. anon/authenticated get no
-- grants at all: no grants + RLS (no policies) = direct REST fully blocked.

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO service_role;

-- ============ RPCs ============
-- The supabase-py client cannot run multi-statement transactions (specs/02),
-- so all transactional writes live here and are called via .rpc().

CREATE OR REPLACE FUNCTION public.place_order(
  p_buyer_id         uuid,
  p_items            jsonb,   -- [{product_id, quantity, expected_unit_price}]
  p_subtotal         numeric,
  p_discount_amount  numeric,
  p_delivery_charge  numeric,
  p_total            numeric,
  p_payment_method   text,
  p_shipping_address text
) RETURNS jsonb
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
  v_item     jsonb;
  v_product  products%ROWTYPE;
  v_qty      int;
  v_expected numeric;
  v_order_id uuid;
BEGIN
  -- Pass 1: lock and validate every item (price first, then stock).
  FOR v_item IN SELECT value FROM jsonb_array_elements(p_items) LOOP
    v_qty      := (v_item->>'quantity')::int;
    v_expected := (v_item->>'expected_unit_price')::numeric;

    SELECT * INTO v_product FROM products
    WHERE id = (v_item->>'product_id')::uuid
    FOR UPDATE;

    IF NOT FOUND THEN
      -- A missing product is unsellable; same contract code (API pre-checks 404s).
      RAISE EXCEPTION 'OUT_OF_STOCK:%', v_item->>'product_id';
    END IF;

    IF v_product.price IS DISTINCT FROM v_expected THEN
      RAISE EXCEPTION 'PRICE_CHANGED:%', v_product.id::text;
    END IF;

    IF v_product.is_sold OR v_product.stock < v_qty THEN
      RAISE EXCEPTION 'OUT_OF_STOCK:%', v_product.id::text;
    END IF;
  END LOOP;

  -- Pass 2: decrement stock + popularity bump (+5 per unit, FR-26).
  FOR v_item IN SELECT value FROM jsonb_array_elements(p_items) LOOP
    UPDATE products
    SET stock = stock - (v_item->>'quantity')::int,
        popularity = popularity + 5 * (v_item->>'quantity')::int
    WHERE id = (v_item->>'product_id')::uuid;
  END LOOP;

  -- Pass 3: insert the order + item snapshots (amounts computed by the backend, FR-9).
  INSERT INTO orders (buyer_id, status, subtotal, discount_amount, delivery_charge, total, payment_method, shipping_address)
  VALUES (p_buyer_id, 'Processing', p_subtotal, p_discount_amount, p_delivery_charge, p_total, p_payment_method, p_shipping_address)
  RETURNING id INTO v_order_id;

  FOR v_item IN SELECT value FROM jsonb_array_elements(p_items) LOOP
    SELECT * INTO v_product FROM products WHERE id = (v_item->>'product_id')::uuid;
    INSERT INTO order_items (order_id, product_id, name, image, unit_price, quantity)
    VALUES (v_order_id, v_product.id, v_product.name, v_product.image, v_product.price, (v_item->>'quantity')::int);
  END LOOP;

  RETURN jsonb_build_object('order_id', v_order_id);
END;
$$;

CREATE OR REPLACE FUNCTION public.recompute_product_rating(p_product_id uuid)
RETURNS void
LANGUAGE sql
SET search_path = public
AS $$
  UPDATE products p
  SET rating = COALESCE(s.avg_rating, 0),
      review_count = COALESCE(s.cnt, 0)
  FROM (
    SELECT ROUND(AVG(rating)::numeric, 1) AS avg_rating,
           COUNT(*)::int AS cnt
    FROM reviews
    WHERE product_id = p_product_id
  ) s
  WHERE p.id = p_product_id;
$$;

-- ============ RPC privileges: service_role only (specs/02) ============

REVOKE EXECUTE ON FUNCTION public.place_order(uuid, jsonb, numeric, numeric, numeric, numeric, text, text)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.place_order(uuid, jsonb, numeric, numeric, numeric, numeric, text, text)
  TO service_role;

REVOKE EXECUTE ON FUNCTION public.recompute_product_rating(uuid)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.recompute_product_rating(uuid)
  TO service_role;

-- ============ Added in T3a: atomic view recording (FR-11 + FR-26) ============
-- One call inserts the product_views row and bumps popularity (+1) inside a
-- single transaction — supabase-py cannot express "popularity = popularity + 1".

CREATE OR REPLACE FUNCTION public.record_product_view(p_product_id uuid, p_user_id uuid)
RETURNS void
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
  INSERT INTO product_views (user_id, product_id) VALUES (p_user_id, p_product_id);
  UPDATE products SET popularity = popularity + 1 WHERE id = p_product_id;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.record_product_view(uuid, uuid)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_product_view(uuid, uuid)
  TO service_role;
