"""Bounded same-run recovery. Compliance and delivery gates are never relaxed."""
from typing import Callable

def discover_with_fallback(primary: Callable[[], list], fallback: Callable[[], list], events: list, label: str) -> list:
    primary_error=None
    try: results=primary() or []
    except Exception as exc: results=[]; primary_error=type(exc).__name__
    if results: return results
    try: fallback_results=fallback() or []
    except Exception as exc:
        events.append(f"{label}: primary returned 0/failed ({primary_error or 'empty'}); fallback failed ({type(exc).__name__}).")
        return []
    events.append(f"{label}: fallback activated after primary returned 0"+(f" / {primary_error}" if primary_error else "")+f"; fallback results={len(fallback_results)}.")
    return fallback_results

def recover_until_compliant(queries, discover, is_compliant, target=2, max_queries=5, events=None, label="Discovery"):
    """Rotate a finite query set until target distinct compliance-gated candidates exist."""
    events=events if events is not None else []; collected=[]; seen=set(); count=0; attempted=0
    candidates=list(queries or [])[:max(1,int(max_queries))]
    for query in candidates:
        attempted+=1
        try: batch=discover(query) or []
        except Exception as exc:
            events.append(f"{label}: query {attempted} provider error ({type(exc).__name__}); rotated."); continue
        added=0
        for lead in batch:
            if not isinstance(lead,dict): continue
            key=(str(lead.get("email","")).strip().lower(),str(lead.get("domain","")).strip().lower())
            if not key[0] or not key[1] or key in seen: continue
            seen.add(key); collected.append(lead); added+=1
            try:
                if is_compliant(lead): count+=1
            except Exception: pass
        events.append(f"{label}: query {attempted}/{len(candidates)} returned {added} new record(s); compliance-gated candidates {count}/{target}.")
        if count>=target:
            events.append(f"{label}: target {target} reached; downstream audit, personalization, send-cap and SMTP checks still apply."); break
        events.append(f"{label}: rotating query/provider in the same run.")
    if count<target: events.append(f"{label}: bounded recovery exhausted after {attempted} query attempt(s); candidates {count}/{target}; no gate bypassed.")
    return collected

def summarize_repairs(events: list, archived_count: int=0, ready_count: int=0) -> str:
    items=list(events or [])
    if archived_count: items.append(f"Archived stale/non-target records: {int(archived_count)}.")
    items.append(f"Compliant dispatch-ready leads after all gates: {int(ready_count)}.")
    return " | ".join(items) if items else "No automatic repairs required; pipeline checks completed."
