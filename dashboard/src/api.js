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
  authStatus: () => request("/api/auth/status"),
  login: (email, password) =>
    request("/api/login", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ email, password }),
    }),
  setupAdmin: (email, password) =>
    request("/api/auth/setup", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ email, password }),
    }),
  signup: (payload) =>
    request("/api/auth/signup", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),
  account: () => request("/api/account"),
  saveCredentials: (payload) =>
    request("/api/account/credentials", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),
  setMaxOpenTrades: (max_open_trades) =>
    request("/api/account/max-open-trades", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ max_open_trades }),
    }),
  forgotPassword: (email) =>
    request("/api/auth/forgot", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ email }),
    }),
  resetPassword: (token, new_password) =>
    request("/api/auth/reset", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ token, new_password }),
    }),
  me: () => request("/api/me"),
  users: () => request("/api/users"),
  createUser: (email, password, role) =>
    request("/api/users", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ email, password, role }),
    }),
  updateUser: (id, payload) =>
    request(`/api/users/${id}`, {
      method: "PATCH",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),
  deleteUser: (id) => request(`/api/users/${id}`, { method: "DELETE" }),
  logout: () => request("/api/logout", { method: "POST" }),
  changePassword: (current_password, new_password) =>
    request("/api/password/change", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ current_password, new_password }),
    }),
  summary: () => request("/api/summary"),
  strategies: () => request("/api/strategies"),
  regime: (tf = "1h", market = "spot") =>
    request(`/api/regime?tf=${encodeURIComponent(tf)}&market=${encodeURIComponent(market)}`),
  switchMarket: (market) =>
    request("/api/market/switch", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ market }),
    }),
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
