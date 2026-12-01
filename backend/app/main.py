"""CampusCart FastAPI entrypoint — every route lives under /api (specs/03)."""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.catalog import router as catalog_router
from app.api.feed import router as feed_router
from app.api.orders import router as orders_router
from app.api.profile import router as profile_router
from app.api.reviews import router as reviews_router
from app.api.sell import router as sell_router
from app.core.config import get_settings

logging.basicConfig(level=logging.INFO)

settings = get_settings()

_DEV_SECRET_PLACEHOLDERS = {"dev-secret-change-me", "change-me-to-a-long-random-string"}
if settings.app_secret in _DEV_SECRET_PLACEHOLDERS:
    logging.getLogger("campuscart").warning(
        "APP_SECRET is unset or left at a documented placeholder — "
        "set it before deploying (TD1) or verify tokens are forgeable."
    )

app = FastAPI(title="CampusCart API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix="/api")
app.include_router(catalog_router, prefix="/api")
app.include_router(feed_router, prefix="/api")
app.include_router(orders_router, prefix="/api")
app.include_router(profile_router, prefix="/api")
app.include_router(reviews_router, prefix="/api")
app.include_router(sell_router, prefix="/api")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
