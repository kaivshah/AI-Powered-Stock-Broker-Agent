"""
app/services/parser/holdings_parser.py

Multi-format holdings document parser.
Supports: PDF, CSV, XLSX
Flow: extract raw text → Claude API → structured ParsedHoldings

Claude is used because broker statements vary wildly in format:
- Zerodha, Groww, Upstox, ICICI, HDFC all have different layouts
- A rule-based parser would need one regex per broker
- Claude reads any format reliably and flags ambiguities as warnings
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import BinaryIO

import pdfplumber
import pandas as pd
from anthropic import AsyncAnthropic

from app.core.config import settings
from app.core.exceptions import (
    EmptyHoldingsError,
    HoldingsParseError,
    UnsupportedFileTypeError,
)
from app.core.logging import get_logger
from app.schemas.schemas import HoldingLine, ParsedHoldings

log = get_logger(__name__)

SUPPORTED_TYPES = {"pdf", "csv", "xlsx", "xls"}

# ── System prompt for Claude ──────────────────────────────────────────────────

PARSE_SYSTEM_PROMPT = """You are a financial document parser specialised in stock holding statements.
Your job is to extract structured holding data from broker statements, portfolio exports, or any document that lists stock positions.

You will receive raw text extracted from the document. Extract every stock position and return ONLY valid JSON — no markdown, no preamble.

Output schema (JSON object):
{
  "holdings": [
    {
      "ticker": "INFY",           // stock symbol as shown, uppercase
      "company_name": "Infosys Ltd",
      "quantity": 50.0,           // number of shares held (float)
      "avg_cost_price": 1420.50,  // average buy price per share in document currency
      "sector": "Information Technology",
      "exchange": "NSE"           // NSE | BSE | NYSE | NASDAQ | UNKNOWN
    }
  ],
  "currency": "INR",             // ISO currency of prices in the doc
  "parse_confidence": 0.92,      // your confidence 0.0-1.0 that extraction is complete
  "warnings": [],                // list of strings for ambiguous/missing fields
  "raw_text_excerpt": ""         // first 200 chars of the document for audit
}

Rules:
- ticker must be the trading symbol (e.g. RELIANCE not "Reliance Industries")
- If quantity or avg_cost_price is missing or zero, OMIT that holding entirely and add a warning
- If a field cannot be determined, use null (not empty string)
- For Indian stocks without exchange info, default to "NSE"
- Do not hallucinate data — only include what you can read in the text
- parse_confidence: 0.9+ if all fields present for all rows, lower if ambiguous"""


PARSE_USER_TEMPLATE = """Parse the following holding document text and return JSON:

--- DOCUMENT TEXT START ---
{text}
--- DOCUMENT TEXT END ---

Return only the JSON object, nothing else."""


# ── Text extractors ───────────────────────────────────────────────────────────

def _extract_text_from_pdf(file_bytes: bytes) -> str:
    """Extract text from PDF using pdfplumber (handles tables well)."""
    text_parts = []
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            # Extract tables as structured text first (better for holding statements)
            tables = page.extract_tables()
            if tables:
                for table in tables:
                    for row in table:
                        cleaned = [str(cell).strip() if cell else "" for cell in row]
                        text_parts.append(" | ".join(cleaned))
            else:
                raw = page.extract_text()
                if raw:
                    text_parts.append(raw)
    return "\n".join(text_parts)


def _extract_text_from_csv(file_bytes: bytes) -> str:
    """Read CSV and convert to a readable text representation."""
    try:
        df = pd.read_csv(io.BytesIO(file_bytes))
    except Exception:
        # Try common encodings
        df = pd.read_csv(io.BytesIO(file_bytes), encoding="latin-1")

    # Limit to 500 rows to keep context size reasonable
    if len(df) > 500:
        log.warning("csv_truncated", rows=len(df))
        df = df.head(500)

    return df.to_string(index=False)


def _extract_text_from_xlsx(file_bytes: bytes) -> str:
    """Read XLSX and combine all sheets into text."""
    xl = pd.ExcelFile(io.BytesIO(file_bytes))
    parts = []
    for sheet in xl.sheet_names:
        df = xl.parse(sheet, nrows=500)
        if not df.empty:
            parts.append(f"=== Sheet: {sheet} ===\n{df.to_string(index=False)}")
    return "\n\n".join(parts)


def _detect_file_type(filename: str, file_bytes: bytes) -> str:
    """Detect file type from extension, fallback to magic bytes."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext in SUPPORTED_TYPES:
        return ext
    # Magic bytes fallback
    if file_bytes[:4] == b"%PDF":
        return "pdf"
    if file_bytes[:2] in (b"PK",):
        return "xlsx"  # XLSX is a zip
    raise UnsupportedFileTypeError(
        f"Cannot determine file type for '{filename}'. "
        "Please upload a PDF, CSV, or XLSX file."
    )


# ── Main parser class ─────────────────────────────────────────────────────────

class HoldingsParserService:
    """
    Parses uploaded holding documents into structured ParsedHoldings.

    Usage:
        parser = HoldingsParserService()
        result = await parser.parse(filename="holdings.pdf", file_bytes=b"...")
    """

    def __init__(self):
        self._client = AsyncAnthropic(api_key=settings.anthropic_api_key)

    async def parse(
        self,
        filename: str,
        file_bytes: bytes,
    ) -> ParsedHoldings:
        """
        End-to-end parse: detect type → extract text → call Claude → validate.
        Raises HoldingsParseError on any unrecoverable failure.
        """
        file_type = _detect_file_type(filename, file_bytes)
        log.info("holdings_parse_start", filename=filename, file_type=file_type, size_bytes=len(file_bytes))

        # Step 1: Extract raw text based on file type
        try:
            if file_type == "pdf":
                raw_text = _extract_text_from_pdf(file_bytes)
            elif file_type == "csv":
                raw_text = _extract_text_from_csv(file_bytes)
            elif file_type in ("xlsx", "xls"):
                raw_text = _extract_text_from_xlsx(file_bytes)
            else:
                raise UnsupportedFileTypeError()
        except UnsupportedFileTypeError:
            raise
        except Exception as e:
            log.error("text_extraction_failed", filename=filename, error=str(e))
            raise HoldingsParseError(f"Could not read file '{filename}': {e}")

        if not raw_text.strip():
            raise HoldingsParseError("Document appears to be empty or image-only. Try a text-based PDF or CSV.")

        # Truncate to ~15k chars to stay within context limits
        raw_text = raw_text[:15_000]

        # Step 2: Call Claude to extract structured data
        parsed = await self._call_claude(raw_text)

        # Step 3: Validate result
        if not parsed.holdings:
            raise EmptyHoldingsError()

        log.info(
            "holdings_parse_complete",
            filename=filename,
            holding_count=len(parsed.holdings),
            confidence=parsed.parse_confidence,
            warnings=len(parsed.warnings),
        )
        return parsed

    async def _call_claude(self, raw_text: str) -> ParsedHoldings:
        """Send text to Claude and parse the JSON response."""
        try:
            response = await self._client.messages.create(
                model=settings.anthropic_parse_model,
                max_tokens=4096,
                system=PARSE_SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": PARSE_USER_TEMPLATE.format(text=raw_text),
                    }
                ],
            )
        except Exception as e:
            log.error("claude_api_error", error=str(e))
            raise HoldingsParseError(f"AI parsing service unavailable: {e}")

        response_text = response.content[0].text.strip()

        # Strip markdown fences if Claude added them despite instructions
        if response_text.startswith("```"):
            lines = response_text.split("\n")
            response_text = "\n".join(lines[1:-1])

        try:
            data = json.loads(response_text)
        except json.JSONDecodeError as e:
            log.error("claude_json_parse_failed", raw=response_text[:500], error=str(e))
            raise HoldingsParseError("AI returned malformed JSON. Please try again.")

        try:
            return ParsedHoldings(**data)
        except Exception as e:
            log.error("schema_validation_failed", error=str(e), data=data)
            raise HoldingsParseError(f"Parsed data failed validation: {e}")
