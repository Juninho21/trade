export const usd = (v, digits = 2) =>
  new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number.isFinite(v) ? v : 0);

export const pct = (v, digits = 2) =>
  `${Number.isFinite(v) && v > 0 ? "+" : ""}${(Number.isFinite(v) ? v : 0).toFixed(digits)}%`;

export const num = (v, digits = 4) =>
  Number.isFinite(v) ? v.toLocaleString("pt-BR", { maximumFractionDigits: digits }) : "—";

export function ago(iso) {
  if (!iso) return "—";
  const t = new Date(iso.includes("T") ? iso : iso.replace(" ", "T") + "Z").getTime();
  if (!Number.isFinite(t)) return "—";
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}min`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

export function dateTime(iso) {
  if (!iso) return "—";
  const t = new Date(iso.includes("T") ? iso : iso.replace(" ", "T") + "Z");
  if (Number.isNaN(t.getTime())) return String(iso);
  return t.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export const sign = (v) => (v > 0 ? "pos" : v < 0 ? "neg" : "flat");
