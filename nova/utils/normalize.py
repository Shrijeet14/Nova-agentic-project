"""
Field value normalization applied before storage.
Ensures consistent strings across documents so DISTINCT queries work correctly.
"""
import re


# Country/region suffixes that get appended to port names across different docs
_PORT_NOISE = re.compile(
    r",?\s*(china|india|netherlands|germany|singapore|usa|uk|japan|"
    r"south korea|malaysia|indonesia|vietnam|taiwan|hong kong sar|"
    r"united states|united kingdom|france|italy|spain|australia)$",
    re.IGNORECASE,
)

# Common port code suffixes in brackets/parens: "Port of Mumbai (INNSA)" → keep
# "Port of Rotterdam, Netherlands" → strip country
_PORT_CODE = re.compile(r"\s*\([A-Z]{3,6}\)$")


def normalize_port(value: str | None) -> str | None:
    """
    Strip country suffixes so 'Port of Rotterdam' and
    'Port of Rotterdam, Netherlands' resolve to the same string.
    Preserves IATA/UN/LOCODE codes in parentheses.
    """
    if not value:
        return value
    v = value.strip()
    # Remove trailing country name (keep port codes in parens)
    v = _PORT_NOISE.sub("", v).strip().rstrip(",").strip()
    return v or value.strip()


def normalize_incoterms(value: str | None) -> str | None:
    """Uppercase and strip — 'cif' → 'CIF', ' FOB ' → 'FOB'."""
    if not value:
        return value
    return value.strip().upper()


def normalize_hs_code(value: str | None) -> str | None:
    """Remove spaces around dots — '7208 .10' → '7208.10'."""
    if not value:
        return value
    return re.sub(r"\s*\.\s*", ".", value.strip())


def normalize_extraction(extraction) -> None:
    """Apply all normalizations in-place before storage."""
    if extraction is None:
        return
    for field_name, ef in extraction.all_fields().items():
        if ef.value is None:
            continue
        if field_name in ("port_of_loading", "port_of_discharge"):
            ef.value = normalize_port(ef.value)
        elif field_name == "incoterms":
            ef.value = normalize_incoterms(ef.value)
        elif field_name == "hs_code":
            ef.value = normalize_hs_code(ef.value)
