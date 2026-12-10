from __future__ import annotations

"""FastAPI app bootstrap and middleware."""

from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.routes import router
from app.services.provider_errors import ProviderError

load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env", override=True)

app = FastAPI(title="Stock Market Visualizer API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)

app.include_router(router, prefix="/api/v1")


@app.exception_handler(ProviderError)
async def provider_error(request: Request, error: ProviderError) -> JSONResponse:
    headers = {"Retry-After": error.retry_after} if error.retry_after is not None else None
    return JSONResponse({"detail": str(error)}, status_code=error.status_code, headers=headers)
