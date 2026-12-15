/** Canonical Supabase project URL normalizer. */
export function normalizeSupabaseBase(value) {
  let base = String(value || '').trim().replace(/\/+$/, '');
  while (base.toLowerCase().endsWith('/rest/v1')) base = base.slice(0, -8).replace(/\/+$/, '');
  return base;
}
