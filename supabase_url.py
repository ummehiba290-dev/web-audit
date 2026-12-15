"""Canonical Supabase project URL normalizer shared by Python services."""

def normalize_supabase_base(value: str) -> str:
    base = str(value or "").strip().rstrip("/")
    suffix = "/rest/v1"
    while base.lower().endswith(suffix):
        base = base[:-len(suffix)].rstrip("/")
    return base
