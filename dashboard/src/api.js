const JSON_HEADERS = { "Content-Type": "application/json" };

async function request(path, options = {}) {
  const res = await fetch(path, { credentials: "same-origin", ...options });
  if (res.status === 401) {
    const err = new Error("unauthorized");
    err.code = 401;
    throw err;
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || body.message || detail;
    } catch {
      /* corpo não-JSON */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json();
}

export const api = {
  login: (password) =>
    request("/api/login", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ password }) }),
  logout: () => request("/api/logout", { method: "POST" }),
  changePassword: (current_password, new_password) =>
    request("/api/password/change", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ current_password, new_password }),
    }),
  summary: () => request("/api/summary"),
  strategies: () => request("/api/strategies"),
  switchStrategy: (strategy) =>
    request("/api/strategy/switch", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ strategy }),
    }),
  candles: (pair, limit = 180) =>
    request(`/api/candles?pair=${encodeURIComponent(pair)}&limit=${limit}`),
  switchTimeframe: (timeframe) =>
    request("/api/timeframe/switch", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ timeframe }),
    }),
  action: (name, payload = {}) =>
    request(`/api/action/${name}`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),
};
