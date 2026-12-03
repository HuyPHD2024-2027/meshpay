"""DTN wire codec. Message bytes remain compatible with historical traces."""
from __future__ import annotations
import os
import json
import base64
import zlib

WIRE_ENCODING_ENV = "MESHPAY_WIRE_ENCODING"
DEFAULT_WIRE_ENCODING = "compact_json"

# Compress only when raw JSON exceeds this size (legacy encoding mode).
_COMPRESS_THRESHOLD_BYTES: int = 512

# Only use the compressed form when it is meaningfully smaller (legacy mode).
_COMPRESS_MIN_RATIO: float = 0.90

# Hard cap on the seen-nonces dict.


# ---------------------------------------------------------------------------
# Wire helpers (module-level — no self needed)
# ---------------------------------------------------------------------------

def active_wire_encoding(wire_encoding: str | None = None) -> str:
    """Return active DTN wire encoding ('compact_json' or 'legacy')."""
    mode = (wire_encoding or os.environ.get(WIRE_ENCODING_ENV) or DEFAULT_WIRE_ENCODING).strip().lower()
    if mode not in {"compact_json", "legacy"}:
        raise ValueError(f"unsupported wire encoding: {mode!r}")
    return mode

def _encode_message(msg: dict, wire_encoding: str | None = None) -> str:
    """Serialise *msg* to a single newline-terminated wire line.

    Under the default ``compact_json`` mode, all control vectors and bundle
    batches use deterministic compact JSON (``separators=(',', ':')``) so
    wire lengths follow exact analytical byte equations. Under ``legacy`` mode,
    messages exceeding 512 bytes use ``base64(zlib(raw))`` when smaller.
    """
    mode = active_wire_encoding(wire_encoding)
    if mode == "compact_json":
        return json.dumps(msg, separators=(",", ":")) + "\n"

    raw = json.dumps(msg).encode("utf-8")
    if len(raw) > _COMPRESS_THRESHOLD_BYTES:
        compressed = zlib.compress(raw, level=1)
        if len(compressed) < len(raw) * _COMPRESS_MIN_RATIO:
            return base64.b64encode(compressed).decode("ascii") + "\n"
    return raw.decode("utf-8") + "\n"

def _decode_message(line: str) -> dict:
    """Deserialise one wire line produced by :func:`_encode_message`."""
    line = line.strip()
    if not line:
        return {}
    if line.startswith("{"):
        try:
            return json.loads(line)
        except Exception:
            return {}
    try:
        return json.loads(zlib.decompress(base64.b64decode(line.encode("ascii"))).decode("utf-8"))
    except Exception:
        try:
            return json.loads(line)
        except Exception:
            return {}
