from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import analysis, auth, document, questions, search
from app.core.config import get_settings
from app.core.logging import RequestLogMiddleware, configure_logging
from app.services.health import check_dependencies

settings = get_settings()
configure_logging(settings.log_level)

_is_production = settings.environment == "production"

app = FastAPI(
    title=settings.app_name,
    description="AI-Powered Civic Policy Analyzer API",
    version="1.0.0",
    # The schema publishes every route; keep it out of production.
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
)

# Exact origins only (Settings rejects "*"). Credentials are needed for the
# session cookie; methods and headers are limited to what the frontend sends.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

app.add_middleware(RequestLogMiddleware)


@app.get("/")
async def root():
    return {"message": "CivicLens API is running", "status": "healthy"}

@app.exception_handler(404)
async def not_found_exception_handler(request, exc):
    return JSONResponse(
        status_code=404,
        content={"message": "Endpoint not found"},
    )

# Include routers
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(document.router, prefix="/api/documents", tags=["documents"])
app.include_router(analysis.router, prefix="/api/documents", tags=["analysis"])
app.include_router(search.router, prefix="/api/search", tags=["search"])
app.include_router(questions.router, prefix="/api/questions", tags=["questions"])

@app.get("/health")
async def health_check() -> JSONResponse:
    """The process is up. Restart it only when this fails."""
    return JSONResponse(
        content={"status": "healthy"},
        status_code=200
    )

@app.get("/health/ready")
def readiness_check() -> JSONResponse:
    """The database and document storage can be used."""
    checks = check_dependencies()
    ok = all(checks.values())
    return JSONResponse(
        content={"status": "ready" if ok else "unavailable", "checks": checks},
        status_code=200 if ok else 503,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=True,
    )