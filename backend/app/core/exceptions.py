"""
app/core/exceptions.py
Domain exceptions — caught by FastAPI exception handlers in main.py.
"""
from __future__ import annotations


class AppError(Exception):
    """Base for all application errors."""
    status_code: int = 500
    detail: str = "An unexpected error occurred."

    def __init__(self, detail: str | None = None):
        self.detail = detail or self.__class__.detail
        super().__init__(self.detail)


# ── Auth ──────────────────────────────────────────────────────────────────────

class AuthError(AppError):
    status_code = 401
    detail = "Authentication required."


class ForbiddenError(AppError):
    status_code = 403
    detail = "You do not have permission to access this resource."


# ── Holdings / Parser ─────────────────────────────────────────────────────────

class HoldingsParseError(AppError):
    status_code = 422
    detail = "Unable to extract holdings from the uploaded document."


class UnsupportedFileTypeError(AppError):
    status_code = 415
    detail = "File type not supported. Please upload a PDF, CSV, or XLSX file."


class EmptyHoldingsError(AppError):
    status_code = 422
    detail = "No holdings could be extracted from the uploaded document."


# ── Market Data ───────────────────────────────────────────────────────────────

class MarketDataError(AppError):
    status_code = 503
    detail = "Market data temporarily unavailable. Please try again."


class InvalidTickerError(AppError):
    status_code = 404
    detail = "One or more tickers could not be found."


# ── Signals ───────────────────────────────────────────────────────────────────

class SignalGenerationError(AppError):
    status_code = 500
    detail = "Signal generation failed. Please try again later."


# ── Resource ──────────────────────────────────────────────────────────────────

class NotFoundError(AppError):
    status_code = 404
    detail = "Resource not found."
