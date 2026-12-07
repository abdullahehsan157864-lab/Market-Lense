"""
Market Lens — Main FastAPI Application Entrypoint
Serves both the commercial REST API and the responsive SaaS frontend.
"""
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import APP_ENV, APP_NAME, APP_VERSION, BASE_DIR, CORS_ORIGINS
from backend.database import init_db, utc_now_iso
from backend.routers import account, auth, competitor, ebay_notifications, profit, research, suppliers, title_builder, winning_products

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Commercial eBay USA Home & Kitchen Product Research & Analytics SaaS Platform",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS if APP_ENV == "production" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


# Register API routers
app.include_router(auth.router)
app.include_router(research.router)
app.include_router(title_builder.router)
app.include_router(profit.router)
app.include_router(winning_products.router)
app.include_router(competitor.router)
app.include_router(account.router)
app.include_router(suppliers.router)
app.include_router(ebay_notifications.router)


@app.get("/api/health", tags=["System"])
def health_check() -> Dict[str, Any]:
    return {
        "status": "healthy",
        "service": APP_NAME,
        "version": APP_VERSION,
        "marketplace": "EBAY_US",
        "category_scope": "Home & Kitchen",
        "timestamp_utc": utc_now_iso(),
    }


# Serve Frontend SPA
FRONTEND_DIR = BASE_DIR / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(FRONTEND_DIR / "index.html"))
