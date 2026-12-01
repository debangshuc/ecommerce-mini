"""CampusCart seed script — idempotent (specs/02-data-model.md).

Loads SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY from backend/.env or the
environment, then upserts demo data by natural/deterministic keys:
safe to run twice with identical row counts (no delete-then-insert).

Usage:  python backend/seed.py
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from supabase import create_client

BACKEND_DIR = Path(__file__).resolve().parent
SEED_NS = uuid.uuid5(uuid.NAMESPACE_URL, "campuscart-seed")

TABLES = [
    "categories",
    "profiles",
    "addresses",
    "products",
    "product_views",
    "orders",
    "order_items",
    "reviews",
    "otp_codes",
]


def sid(kind: str, *parts: str) -> str:
    """Deterministic UUID for idempotent upserts."""
    return str(uuid.uuid5(SEED_NS, kind + ":" + "|".join(parts)))


def unsplash(photo_id: str) -> str:
    return f"https://images.unsplash.com/{photo_id}?auto=format&fit=crop&w=600&q=80"


def load_env(path: Path) -> None:
    """Tiny .env loader (KEY=VALUE); never prints values."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


# --- Seed data -------------------------------------------------------------

CATEGORIES = [
    ("notebooks", "Notebooks & Registers", "Ruled, dotted and spiral notebooks for every subject.", "photo-1544816155-12df9643f363", "lavender"),
    ("pens-pencils", "Pens & Pencils", "Ball pens, gel pens and pencils for smooth writing.", "photo-1455390582262-044cdead277a", "sky"),
    ("markers-highlighters", "Highlighters & Markers", "Colourful highlighters and fineliners for neat notes.", "photo-1587145820266-a5951ee6f620", "peach"),
    ("sticky-notes", "Sticky Notes", "Reminders and quick notes that stay put.", "photo-1568667256549-094345857637", "mint"),
    ("files-folders", "Files & Folders", "Keep assignments and certificates organised.", "photo-1507925921958-8a62f3d1a50d", "sky"),
    ("art-craft", "Art & Craft", "Pastels, paints and sketch pads for project work.", "photo-1513364776144-60967b0f800f", "peach"),
    ("geometry-boxes", "Geometry Boxes", "Compasses, protractors and rulers for maths class.", "photo-1509228468518-180dd4864904", "mint"),
    ("calculators", "Calculators", "Scientific and basic calculators for exams and daily use.", "photo-1564939558297-fc396f18e5c7", "lavender"),
    ("desk-organisers", "Desk Organisers", "Tidy desk, tidy mind.", "photo-1513475382585-d06e58bcb0e0", "sky"),
    ("exam-essentials", "Exam Essentials", "Everything you need to carry into the exam hall.", "photo-1434030216411-0b793f4b4173", "peach"),
    ("student-kits", "Student Kits", "Ready-made bundles for freshers and hostel life.", "photo-1512820790803-83ca734da794", "lavender"),
    ("study-accessories", "Study Accessories", "Planners, book stands and reading lights.", "photo-1506784983877-45594efa4cbe", "mint"),
]

CATEGORY_DESCRIPTION = {slug: desc for slug, _, desc, _, _ in CATEGORIES}

USERS = [
    {
        "key": "aarav",
        "email": "aarav.sharma@iitp.ac.in",  # allowlisted + confirmed -> student-verified
        "password": "Password1",
        "email_confirm": True,
        "full_name": "Aarav Sharma",
        "phone": "9876543210",
        "college": "IIT Patna",
        "category_picks": ["notebooks", "pens-pencils", "exam-essentials"],
        "student_email_confirmed_at": True,
        "addresses": [
            {"label": "Hostel", "full_name": "Aarav Sharma", "phone": "9876543210",
             "line1": "Room 214, Sunrise Boys Hostel, MG Road", "city": "Pune",
             "state": "Maharashtra", "pincode": "411001", "is_default": True},
            {"label": "Home", "full_name": "Aarav Sharma", "phone": "9876543210",
             "line1": "12, Lake View Apartments, Koramangala", "city": "Bengaluru",
             "state": "Karnataka", "pincode": "560034", "is_default": False},
        ],
    },
    {
        "key": "priya",
        "email": "priya.patel@gmail.com",  # confirmed but non-allowlisted -> no discount
        "password": "Password1",
        "email_confirm": True,
        "full_name": "Priya Patel",
        "phone": "9812345678",
        "college": "Symbiosis Pune",
        "category_picks": ["markers-highlighters", "art-craft"],
        "student_email_confirmed_at": False,
        "addresses": [
            {"label": "Home", "full_name": "Priya Patel", "phone": "9812345678",
             "line1": "B-402, Silver Heights, FC Road", "city": "Pune",
             "state": "Maharashtra", "pincode": "411005", "is_default": True},
        ],
    },
    {
        "key": "rohan",
        "email": "rohan.verma@university.edu.in",  # allowlisted but UNCONFIRMED -> demos FR-4 block
        "password": "Password1",
        "email_confirm": False,
        "full_name": "Rohan Verma",
        "phone": "9898989898",
        "college": "DTU Delhi",
        "category_picks": ["calculators"],
        "student_email_confirmed_at": False,
        "addresses": [
            {"label": "Hostel", "full_name": "Rohan Verma", "phone": "9898989898",
             "line1": "Block C, Room 108, University Hostel", "city": "Delhi",
             "state": "Delhi", "pincode": "110001", "is_default": True},
        ],
    },
    {
        "key": "techno-demo",
        "email": "demo.student@technoindiaeducation.com",  # allowlisted + confirmed -> student-verified demo
        "password": "Password1",
        "email_confirm": True,
        "full_name": "Techno India Student",
        "phone": "9765000011",
        "college": "Techno India",
        "category_picks": ["notebooks", "student-kits", "exam-essentials"],
        "student_email_confirmed_at": True,
        "addresses": [
            {"label": "Hostel", "full_name": "Techno India Student", "phone": "9765000011",
             "line1": "Room 12, Techno India Boys Hostel", "city": "Kolkata",
             "state": "West Bengal", "pincode": "700156", "is_default": True},
        ],
    },
]

# (name, category_slug, price, stock, popularity) — 28 items across all 12 categories
PRODUCTS = [
    ("Classmate Ruled Notebook 200 Pages", "notebooks", 60, 40, 95),
    ("Hard Bound Register 300 Pages", "notebooks", 140, 25, 40),
    ("Spiral Notebook A5 - Pack of 3", "notebooks", 180, 30, 70),
    ("Pilot V5 Hi-Tecpoint Pen", "pens-pencils", 80, 50, 110),
    ("Classmate Octane Gel Pens - Pack of 10", "pens-pencils", 120, 45, 88),
    ("Apsara Platinum Pencils - Pack of 10", "pens-pencils", 40, 60, 99),
    ("Faber-Castell Textliner Set of 4", "markers-highlighters", 99, 35, 66),
    ("Cello Butterflow Highlighters - Pack of 5", "markers-highlighters", 85, 40, 58),
    ("3M Post-it Notes 3x3 Yellow", "sticky-notes", 55, 38, 47),
    ("Colour Sticky Notes Pack (400 Sheets)", "sticky-notes", 75, 28, 33),
    ("Ekonomy Display Book 20 Pockets", "files-folders", 95, 22, 29),
    ("PP Box File A4", "files-folders", 130, 18, 35),
    ("Camlin Kokuyo Sketch Pens 12 Shades", "art-craft", 105, 32, 61),
    ("Fevicol SH Adhesive 105g", "art-craft", 45, 44, 52),
    ("Doms Zoom Max Pencils - Pack of 10", "art-craft", 70, 36, 44),
    ("Camlin Scholar Geometry Box", "geometry-boxes", 110, 26, 57),
    ("Classmate Mathematical Instrument Box", "geometry-boxes", 125, 20, 38),
    ("Casio FX-991EX Classwiz Calculator", "calculators", 780, 12, 120),
    ("Casio FX-82MS Scientific Calculator", "calculators", 520, 15, 90),
    ("Mesh Desk Organiser", "desk-organisers", 299, 14, 26),
    ("Wooden Pen Stand", "desk-organisers", 149, 20, 31),
    ("Exam Writing Board Pad", "exam-essentials", 90, 30, 42),
    ("Admit Card Holder + ID Tag", "exam-essentials", 35, 48, 25),
    ("Geometry Pouch with Scale Set", "exam-essentials", 65, 34, 37),
    ("Fresher Engineering Stationery Kit", "student-kits", 649, 10, 105),
    ("Hostel Starter Stationery Kit", "student-kits", 449, 12, 78),
    ("LED Clip-On Study Lamp", "study-accessories", 399, 16, 68),
    ("Adjustable Book Stand", "study-accessories", 249, 18, 39),
]

CATEGORY_IMAGE = {slug: unsplash(pid) for slug, _, _, pid, _ in CATEGORIES}


# --- Helpers ---------------------------------------------------------------

def _attr(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def list_all_users(sb) -> dict:
    """email -> auth user id, across all pages."""
    users_by_email, page = {}, 1
    while True:
        resp = sb.auth.admin.list_users(page=page, per_page=200)
        batch = getattr(resp, "users", resp)
        batch = list(batch)
        for user in batch:
            email = _attr(user, "email")
            if email:
                users_by_email[email.lower()] = _attr(user, "id")
        if len(batch) < 200:
            return users_by_email
        page += 1


def ensure_auth_user(sb, user: dict, known: dict) -> str:
    """Idempotent by email: reuse the existing auth user or create it."""
    email = user["email"].lower()
    if email in known:
        return known[email]
    resp = sb.auth.admin.create_user({
        "email": user["email"],
        "password": user["password"],
        "email_confirm": user["email_confirm"],
        "user_metadata": {"full_name": user["full_name"]},
    })
    auth_id = _attr(_attr(resp, "user"), "id") or _attr(resp, "id")
    if not auth_id:
        raise RuntimeError(f"create_user returned no id for {email}")
    return auth_id


def upsert(sb, table: str, rows: list, on_conflict: str) -> None:
    if rows:
        sb.table(table).upsert(rows, on_conflict=on_conflict).execute()


def table_counts(sb) -> dict:
    counts = {}
    for table in TABLES:
        res = sb.table(table).select("*", count="exact").limit(0).execute()
        counts[table] = res.count or 0
    return counts


def print_counts(counts: dict) -> None:
    width = max(len(t) for t in counts)
    for table, count in counts.items():
        print(f"  {table:<{width}}  {count}")


# --- Seed steps ------------------------------------------------------------

def seed(sb) -> None:
    now = datetime.now(timezone.utc)

    # 1. Categories (natural key: slug)
    upsert(sb, "categories", [
        {
            "id": sid("category", slug),
            "slug": slug,
            "name": name,
            "description": description,
            "image": unsplash(photo),
            "accent": accent,
        }
        for slug, name, description, photo, accent in CATEGORIES
    ], on_conflict="slug")

    # 2. Demo users: reuse existing auth users (idempotent by email)
    known_users = list_all_users(sb)
    auth_ids = {u["key"]: ensure_auth_user(sb, u, known_users) for u in USERS}

    # 3. Profiles (PK = auth user id)
    upsert(sb, "profiles", [
        {
            "id": auth_ids[u["key"]],
            "full_name": u["full_name"],
            "email": u["email"],
            "phone": u["phone"],
            "college": u["college"],
            "category_picks": u["category_picks"],
            "student_email_confirmed_at": now.isoformat() if u["student_email_confirmed_at"] else None,
        }
        for u in USERS
    ], on_conflict="id")

    # 4. Addresses (deterministic id per user+label)
    addresses = [
        {
            "id": sid("address", u["email"], a["label"]),
            "user_id": auth_ids[u["key"]],
            **a,
        }
        for u in USERS
        for a in u["addresses"]
    ]
    upsert(sb, "addresses", addresses, on_conflict="id")

    # 5. Products (deterministic id per seller+name; all owned by demo users)
    # Pinned to the original three demo sellers: product ids embed the seller,
    # so users added to USERS later must not reshuffle the seeded products.
    seller_keys = [u["key"] for u in USERS[:3]]
    product_rows, product_ids, product_prices = [], {}, {}
    for index, (name, slug, price, stock, popularity) in enumerate(PRODUCTS):
        seller = seller_keys[index % len(seller_keys)]
        pid = sid("product", seller, name)
        product_ids[name] = pid
        product_prices[name] = price
        product_rows.append({
            "id": pid,
            "seller_id": auth_ids[seller],
            "name": name,
            "description": CATEGORY_DESCRIPTION[slug],
            "price": price,
            "category_slug": slug,
            "image": CATEGORY_IMAGE[slug],
            "images": [CATEGORY_IMAGE[slug]],
            "stock": stock,
            "popularity": popularity,
            # Reset mark-sold too — a re-seed must restore the full demo
            # baseline even after a seller marked a seeded item sold.
            "is_sold": False,
        })
    upsert(sb, "products", product_rows, on_conflict="id")

    # 6. Historical orders for the verified demo user (deterministic ids)
    hostel = next(a for a in addresses if a["user_id"] == auth_ids["aarav"] and a["is_default"])
    shipping = (f"{hostel['full_name']}, {hostel['phone']}, {hostel['line1']}, "
                f"{hostel['city']}, {hostel['state']} - {hostel['pincode']}")

    def order_row(key: str, status: str, days_ago: int, items: list) -> dict:
        subtotal = sum(product_prices[name] * qty for name, qty in items)
        delivery = 0 if subtotal >= 499 else 49
        return {
            "id": sid("order", key),
            "buyer_id": auth_ids["aarav"],
            "status": status,
            "subtotal": subtotal,
            "discount_amount": 0,
            "delivery_charge": delivery,
            "total": subtotal - 0 + delivery,
            "payment_method": "Cash on Delivery",
            "shipping_address": shipping,
            "created_at": (now - timedelta(days=days_ago)).isoformat(),
        }

    delivered_items = [("Casio FX-82MS Scientific Calculator", 1), ("Apsara Platinum Pencils - Pack of 10", 2)]
    processing_items = [("Fresher Engineering Stationery Kit", 1)]
    orders = [
        order_row("aarav-delivered", "Delivered", 7, delivered_items),
        order_row("aarav-processing", "Processing", 1, processing_items),
    ]
    upsert(sb, "orders", orders, on_conflict="id")

    item_rows = []
    for order in orders:
        order_key = "aarav-delivered" if order["status"] == "Delivered" else "aarav-processing"
        items = delivered_items if order["status"] == "Delivered" else processing_items
        for name, qty in items:
            item_rows.append({
                "id": sid("order-item", order_key, name),
                "order_id": order["id"],
                "product_id": product_ids[name],
                "name": name,
                "image": next(CATEGORY_IMAGE[slug] for pname, slug, *_ in PRODUCTS if pname == name),
                "unit_price": product_prices[name],
                "quantity": qty,
            })
    upsert(sb, "order_items", item_rows, on_conflict="id")


def main() -> None:
    load_env(BACKEND_DIR / ".env")
    url = os.environ.get("SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not service_key:
        raise SystemExit("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY missing from env or backend/.env")

    sb = create_client(url, service_key)
    print(f"Seeding {url.split('//')[-1].split('.')[0]} ...")
    seed(sb)
    print("Seed complete. Row counts:")
    print_counts(table_counts(sb))
    print("Idempotency: run me again — counts must stay identical.")


if __name__ == "__main__":
    main()
