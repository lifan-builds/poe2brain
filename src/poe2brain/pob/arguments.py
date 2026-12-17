# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal


def decode_pob2_code_to_xml(code_or_xml: str) -> str:
    """Decode a URL-safe PoB2 share code or pass through raw build XML."""
    import base64
    import zlib

    trimmed = code_or_xml.strip()
    if not trimmed:
        raise ValueError("Empty PoB2 build input")
    if trimmed.startswith("<") or "<PathOfBuilding" in trimmed[:500]:
        return trimmed
    compact = "".join(trimmed.split())
    padded = compact + "=" * ((4 - len(compact) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode(padded)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid base64 PoB2 share code: {exc}") from exc
    try:
        xml_bytes = zlib.decompress(compressed, zlib.MAX_WBITS | 32)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(compressed, -zlib.MAX_WBITS)
        except zlib.error as exc:
            raise ValueError(f"Invalid zlib/gzip stream in PoB2 share code: {exc}") from exc
    return xml_bytes.decode("utf-8")


def normalize_build_text(text: str) -> str:
    """Keep GGG character JSON intact and normalize PoB2 XML or a share code."""
    from poe2brain.pob.poe2db_export import normalize_export_item_modifiers

    text = text.strip()
    if text.startswith("{"):
        return text
    return normalize_export_item_modifiers(decode_pob2_code_to_xml(text))


def resolve_build_input(source: str | Path) -> tuple[str, str | None]:
    """Resolve local inputs to XML or JSON. Leave remote URLs to the service HTTP client."""
    from poe2brain.pob.local_sync import build_input_file, looks_like_build_file_path

    if isinstance(source, Path):
        if not source.is_file():
            raise FileNotFoundError(f"Build file does not exist: {source}")
        path = source
    else:
        raw = source.strip()
        if not raw:
            raise ValueError("Build source cannot be empty")
        if raw.lower().startswith(("https://", "http://")):
            return raw, None
        path = build_input_file(raw)
        if path is None:
            if looks_like_build_file_path(raw):
                raise FileNotFoundError(f"Build file not found: {raw}")
            return normalize_build_text(raw), None
    return normalize_build_text(path.read_text(encoding="utf-8")), path.stem


def normalize_pob_objective(objective: str) -> Literal["FullDPS", "TotalEHP", "balanced"]:
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "FullDPS"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "TotalEHP"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


def parse_config_kv_pairs(
    pairs: Mapping[str, Any] | Sequence[str] | str | None,
) -> dict[str, Any]:
    if pairs is None:
        return {}
    if isinstance(pairs, Mapping):
        return {str(k): v for k, v in pairs.items()}
    items = [pairs] if isinstance(pairs, str) else pairs
    out: dict[str, Any] = {}
    for pair in items:
        if "=" not in pair:
            raise ValueError(f"Expected key=value config override, got {pair!r}")
        key, value = pair.split("=", 1)
        key = key.strip()
        value = value.strip()
        low_v = value.lower()
        if low_v == "true":
            out[key] = True
        elif low_v == "false":
            out[key] = False
        else:
            try:
                out[key] = int(value) if "." not in value else float(value)
            except ValueError:
                out[key] = value
    return out


def coerce_str_list(
    val: Sequence[str] | str | None, *, split_delimiters: bool = False
) -> list[str]:
    """Strip empty entries and preserve order, deduplicating comma-separated lists."""
    if val is None:
        return []
    items = [val] if isinstance(val, str) else val
    if split_delimiters:
        parts = (part.strip() for item in items for part in str(item).split(","))
        return list(dict.fromkeys(part for part in parts if part))
    return [text for item in items if (text := str(item).strip())]
