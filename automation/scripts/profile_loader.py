"""Zero-dependency category profile loader, matcher, and budget extractor."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

AUTOMATION_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = AUTOMATION_DIR.parent

_TURKISH_CHAR_MAP = str.maketrans({
    "ç": "c",
    "Ç": "c",
    "ğ": "g",
    "Ğ": "g",
    "ı": "i",
    "I": "i",
    "İ": "i",
    "ö": "o",
    "Ö": "o",
    "ş": "s",
    "Ş": "s",
    "ü": "u",
    "Ü": "u",
})

# Category keyword rules (ordered by specificity; scored during matching)
_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "ekran-kartı": (
        "ekran karti",
        "ekran-karti",
        "rtx",
        "gtx",
        "radeon",
        "geforce",
        "nvidia",
        "gpu",
        "vram",
        "rx 6",
        "rx 7",
        "rx 9",
        "rx6",
        "rx7",
        "rx9",
        "arc b",
        "arc a",
    ),
    "güç-kaynağı": (
        "guc kaynagi",
        "guc-kaynagi",
        "power supply",
        "psu",
        "watt",
        "80+",
        "80 plus",
        "atx 3.0",
        "atx 3.1",
        "12vhpwr",
        "12v-2x6",
        "cybenetics",
    ),
    "monitör": (
        "monitor",
        "qd-oled",
        "oled",
        "mini-led",
        "ips",
        "va panel",
        "freesync",
        "g-sync",
        "gsync",
        "hz",
        "inc",
    ),
    "ssd": (
        "ssd",
        "nvme",
        "m.2",
        "m2",
        "pcie 4.0",
        "pcie 5.0",
        "gen4",
        "gen5",
        "tbw",
    ),
    "ütü-masası": (
        "utu masasi",
        "utu-masasi",
        "utu",
        "utuleme",
        "buhar kazanli",
        "kece",
    ),
}

_STRICT_BUDGET_PATTERNS = (
    r"\bkesin\b",
    r"\balti(?:nda)?\b",
    r"\ben\s+fazla\b",
    r"\ben\s+cok\b",
    r"\bmaksimum\b",
    r"\bmaks\b",
    r"\bmax\b",
    r"\bust\s+sinir\b",
    r"\bgecmesin\b",
    r"\basmasin\b",
    r"\blimiti?\b",
)


def _normalize_text(text: str) -> str:
    """Lowercase and fold Turkish characters to ASCII for resilient matching."""
    folded = text.translate(_TURKISH_CHAR_MAP).lower()
    # Remove combining dot above if Python lowercased 'İ' before translation
    folded = folded.replace("\u0307", "")
    return re.sub(r"\s+", " ", folded).strip()


def _strip_inline_comment(line: str) -> str:
    """Remove unquoted '#' inline comments from a YAML line."""
    in_single = False
    in_double = False
    escaped = False

    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    """Convert a YAML scalar token to int, float, bool, None, or str."""
    val = raw.strip()
    if not val:
        return ""

    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        inner = val[1:-1]
        if val.startswith('"'):
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner

    lower = val.lower()
    if lower in {"true", "yes"}:
        return True
    if lower in {"false", "no"}:
        return False
    if lower in {"null", "~"}:
        return None

    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if re.fullmatch(r"-?\d+\.\d+", val):
        return float(val)

    return val


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse the project's indentation-based YAML profile format without PyYAML.

    Supports:
    - Top-level scalars (int, float, bool, str, null)
    - Dictionaries (e.g., weights, price_history)
    - Lists (e.g., intake_questions, required_specs, red_flags)
    - 2-level nested lists (e.g., complaint_taxonomy -> urun/kargo/satici/servis)
    """
    lines = text.splitlines()
    tokens: list[tuple[int, str]] = []
    for raw_line in lines:
        cleaned = _strip_inline_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))

    root: dict[str, Any] = {}
    i = 0
    n = len(tokens)

    while i < n:
        indent, content = tokens[i]
        if indent != 0 or ":" not in content or content.startswith("- "):
            i += 1
            continue

        key, rest = content.split(":", 1)
        key = key.strip()
        rest = rest.strip()

        if rest:
            root[key] = _parse_scalar(rest)
            i += 1
            continue

        # Block value starting on subsequent indented lines
        i += 1
        if i >= n or tokens[i][0] <= indent:
            root[key] = {}
            continue

        block_indent = tokens[i][0]
        if tokens[i][1].startswith("- "):
            items: list[Any] = []
            while i < n and tokens[i][0] >= block_indent:
                cur_indent, cur_content = tokens[i]
                if cur_indent == block_indent and cur_content.startswith("- "):
                    items.append(_parse_scalar(cur_content[2:]))
                    i += 1
                else:
                    break
            root[key] = items
        else:
            subdict: dict[str, Any] = {}
            while i < n and tokens[i][0] >= block_indent:
                sub_indent, sub_content = tokens[i]
                if sub_indent != block_indent or ":" not in sub_content:
                    i += 1
                    continue

                subkey, subrest = sub_content.split(":", 1)
                subkey = subkey.strip()
                subrest = subrest.strip()

                if subrest:
                    subdict[subkey] = _parse_scalar(subrest)
                    i += 1
                else:
                    i += 1
                    sublist: list[Any] = []
                    while i < n and tokens[i][0] > sub_indent:
                        item_content = tokens[i][1]
                        if item_content.startswith("- "):
                            sublist.append(_parse_scalar(item_content[2:]))
                        i += 1
                    subdict[subkey] = sublist
            root[key] = subdict

    return root


def resolve_profiles_dir(profiles_dir: Path | None = None) -> Path:
    """Resolve the category profiles directory.

    Priority:
    1. Explicit ``profiles_dir`` argument if provided.
    2. ``REPO_ROOT / ".agents" / "profiles"`` (full v2 repository profiles).
    3. ``AUTOMATION_DIR / "profiles"`` (standalone VDS / automation bundle fallback).
    """
    if profiles_dir is not None:
        return Path(profiles_dir)

    repo_profiles = REPO_ROOT / ".agents" / "profiles"
    if repo_profiles.is_dir():
        return repo_profiles

    automation_profiles = AUTOMATION_DIR / "profiles"
    if automation_profiles.is_dir():
        return automation_profiles

    return repo_profiles


def load_all_profiles(profiles_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load all ``*.yaml`` profiles from the resolved directory keyed by category."""
    target_dir = resolve_profiles_dir(profiles_dir)
    profiles: dict[str, dict[str, Any]] = {}

    if not target_dir.is_dir():
        return profiles

    for yaml_path in sorted(target_dir.glob("*.yaml")):
        text = yaml_path.read_text(encoding="utf-8")
        data = parse_simple_yaml(text)
        category = str(data.get("category") or yaml_path.stem).strip()
        data["category"] = category
        data["_source_path"] = str(yaml_path)
        profiles[category] = data

    return profiles


def _build_clean_profile(profile: dict[str, Any], matched_by: str) -> dict[str, Any]:
    """Return a normalized profile dictionary with all required keys guaranteed."""
    result = dict(profile)
    result.setdefault("category", "_generic")
    result.setdefault("weights", {})
    result.setdefault("intake_questions", [])
    result.setdefault("required_specs", [])
    result.setdefault("complaint_taxonomy", {})
    result.setdefault("red_flags", [])
    result.setdefault("stretch_budget_pct", 20)
    result["matched_by"] = matched_by
    return result


def select_profile_for_query(
    query: str,
    profiles_dir: Path | None = None,
) -> dict[str, Any]:
    """Select the best matching category profile for a user query.

    Falls back to ``_generic`` when no category keyword or slug matches.
    """
    profiles = load_all_profiles(profiles_dir)
    if not profiles:
        return _build_clean_profile({}, matched_by="fallback:empty")

    norm_query = _normalize_text(query)
    best_category: str | None = None
    best_score = 0
    best_reason = ""

    for category, profile in profiles.items():
        if category == "_generic":
            continue

        score = 0
        reasons: list[str] = []

        norm_slug = _normalize_text(category)
        norm_space_slug = norm_slug.replace("-", " ")
        if norm_space_slug and norm_space_slug in norm_query:
            score += 10
            reasons.append(f"slug:{category}")
        elif norm_slug and norm_slug in norm_query:
            score += 10
            reasons.append(f"slug:{category}")

        for kw in _CATEGORY_KEYWORDS.get(category, ()):
            pattern = rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])"
            if re.search(pattern, norm_query):
                # Multi-word / specific keywords carry more weight than short units
                kw_weight = 5 if (" " in kw or len(kw) >= 4) else 3
                score += kw_weight
                reasons.append(f"keyword:{kw}")

        if score > best_score:
            best_score = score
            best_category = category
            best_reason = reasons[0] if reasons else f"slug:{category}"

    if best_category and best_category in profiles:
        return _build_clean_profile(profiles[best_category], matched_by=best_reason)

    generic = profiles.get("_generic", {})
    return _build_clean_profile(generic, matched_by="fallback:_generic")


def _parse_tr_number(num_str: str) -> float:
    """Parse a Turkish-formatted number string like '15.000' or '12,5' to float."""
    s = num_str.strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", s):
        s = s.replace(".", "").replace(",", ".")
    elif "," in s and "." not in s:
        s = s.replace(",", ".")
    return float(s)


def extract_budget_from_query(query: str) -> dict[str, Any]:
    """Extract ``budget_try`` (float | None) and ``strict_budget`` (bool) from query."""
    norm = _normalize_text(query)
    strict_budget = any(re.search(pat, norm) for pat in _STRICT_BUDGET_PATTERNS)

    num_pat = r"(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)"
    budget_try: float | None = None

    # 1. Explicit 'bin' or 'k' with currency/budget context (avoid 2k/4k monitor resolution)
    bin_match = re.search(rf"{num_pat}\s*bin(?:\s*(?:tl|lira|₺))?\b", norm)
    if bin_match:
        budget_try = _parse_tr_number(bin_match.group(1)) * 1000.0
    else:
        for k_match in re.finditer(
            rf"(?:(?:butce\w*|kesin|en\s+fazla|en\s+cok|maksimum|maks|max)\s+)?{num_pat}\s*k\b(?:\s*(?:tl|lira|₺|alti\w*))?",
            norm,
        ):
            full_span = k_match.group(0)
            val = _parse_tr_number(k_match.group(1))
            has_context = any(
                tok in full_span
                for tok in ("butce", "kesin", "fazla", "cok", "max", "maks", "tl", "lira", "₺", "alti")
            )
            # Exclude 2k/4k/8k unless budget/currency context is explicitly present
            if has_context or val >= 5:
                budget_try = val * 1000.0
                break

    # 2. Explicit currency suffix: '15000 TL', '15.000 lira', '20000 ₺'
    if budget_try is None:
        curr_match = re.search(rf"{num_pat}\s*(?:tl|lira|₺)\b", norm)
        if curr_match:
            budget_try = _parse_tr_number(curr_match.group(1))

    # 3. Budget keyword followed by number without unit: 'butce 12000', 'kesin 12000', 'en fazla 15.000'
    if budget_try is None:
        kw_match = re.search(
            rf"(?:butce\w*|kesin|en\s+fazla|en\s+cok|maksimum|maks|max|ust\s+sinir)\s*[:=]?\s*{num_pat}\b",
            norm,
        )
        if kw_match:
            budget_try = _parse_tr_number(kw_match.group(1))

    # 4. Number followed by strict limit word without currency: '15000 altı', '15.000 altında'
    if budget_try is None:
        limit_match = re.search(rf"{num_pat}\s*(?:alti(?:nda)?|civari(?:nda)?|kadar)\b", norm)
        if limit_match:
            budget_try = _parse_tr_number(limit_match.group(1))

    return {
        "budget_try": budget_try,
        "strict_budget": strict_budget,
    }


__all__ = [
    "AUTOMATION_DIR",
    "REPO_ROOT",
    "parse_simple_yaml",
    "resolve_profiles_dir",
    "load_all_profiles",
    "select_profile_for_query",
    "extract_budget_from_query",
]
