import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  LogOut,
  Pause,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  Square,
  Target,
  TriangleAlert,
  Wallet,
  X,
  Zap,
} from "lucide-react";
import { api } from "./api";
import CandlesChart from "./CandlesChart";
import { ago, dateTime, num, pct, sign, usd } from "./format";

const REFRESH_MS = 5000;

function pairName(p) {
  return String(p || "").replace("/USDT:USDT", "").replace("/USDT", "");
}

/* ------------------------------------------------------------------ hooks */
function useSummary(enabled) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    try {
      const next = await api.summary();
      setData(next);
      setError(null);
      setLoading(false);
    } catch (err) {
      setError(
        err.code === 401
          ? { code: 401, message: "sessão expirada" }
          : { code: err.status || 0, message: err.message }
      );
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return undefined;
    let source = null;
    let closed = false;

    const connect = () => {
      if (closed) return;
      source = new EventSource("/api/stream");
      source.addEventListener("summary", (event) => {
        try {
          const next = JSON.parse(event.data);
          setData(next);
          setError(null);
          setLoading(false);
        } catch {
          /* evento inválido */
        }
      });
      source.addEventListener("bot_error", (event) => {
        try {
          const detail = JSON.parse(event.data);
          setError({ code: 502, message: detail.detail || "bot indisponível" });
          setLoading(false);
        } catch {
          /* evento inválido */
        }
      });
      source.onerror = async () => {
        // EventSource reconecta sozinho; só confirma se a sessão expirou
        try {
          const res = await fetch("/api/summary", { credentials: "same-origin" });
          if (res.status === 401) {
            setError({ code: 401, message: "sessão expirada" });
            source?.close();
          } else if (!res.ok) {
            setError((cur) => cur || { code: res.status, message: "reconectando…" });
          }
        } catch {
          setError((cur) => cur || { code: 0, message: "reconectando…" });
        }
      };
    };

    connect();
    return () => {
      closed = true;
      source?.close();
    };
  }, [enabled]);

  return { data, error, loading, reload };
}

function useToasts() {
  const [items, setItems] = useState([]);
  const push = useCallback((kind, text) => {
    const id = Math.random().toString(36).slice(2);
    setItems((cur) => [...cur, { id, kind, text }]);
    setTimeout(() => setItems((cur) => cur.filter((t) => t.id !== id)), 5200);
  }, []);
  const dismiss = useCallback((id) => setItems((cur) => cur.filter((t) => t.id !== id)), []);
  return { items, push, dismiss };
}

/* ------------------------------------------------------------------ login */
function Login({ onDone }) {
  const [mode, setMode] = useState("login"); // login | forgot | setup | signup
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [binanceKey, setBinanceKey] = useState("");
  const [binanceSecret, setBinanceSecret] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [emailConfigured, setEmailConfigured] = useState(true);
  const [resetMinutes, setResetMinutes] = useState(30);
  const [signupOpen, setSignupOpen] = useState(false);

  useEffect(() => {
    api
      .authStatus()
      .then((status) => {
        if (status.needs_setup) setMode("setup");
        setEmailConfigured(Boolean(status.email_configured));
        setSignupOpen(Boolean(status.signup_open));
        if (status.reset_ttl_min) setResetMinutes(status.reset_ttl_min);
      })
      .catch(() => {});
  }, []);

  function switchMode(next) {
    setMode(next);
    setError("");
    setInfo("");
    setPassword("");
    setConfirmPw("");
  }

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setInfo("");
    try {
      if (mode === "forgot") {
        const res = await api.forgotPassword(email);
        setInfo(
          `${res.message}${
            res.email_configured ? "" : " (o servidor ainda não tem provedor de e-mail configurado)"
          }`
        );
      } else if (mode === "setup") {
        if (password !== confirmPw) throw new Error("as senhas não conferem");
        await api.setupAdmin(email, password);
        onDone();
      } else if (mode === "signup") {
        if (password !== confirmPw) throw new Error("as senhas não conferem");
        await api.signup({
          email,
          password,
          binance_key: binanceKey,
          binance_secret: binanceSecret,
          dry_run: dryRun,
        });
        onDone();
      } else {
        await api.login(email, password);
        onDone();
      }
    } catch (err) {
      setError(err.message || "não foi possível concluir");
    } finally {
      setBusy(false);
    }
  }

  const title =
    mode === "forgot"
      ? "Esqueci a senha"
      : mode === "setup"
        ? "Criar administrador"
        : mode === "signup"
          ? "Criar conta"
          : "Entrar no painel";

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <div className="brand brand-lg">
          <span className="brand-mark">
            <Activity size={18} />
          </span>
          <div>
            <strong>trade ops</strong>
            <span>freqtrade · binance</span>
          </div>
        </div>
        <h3 className="login-title">{title}</h3>
        <label htmlFor="email">E-mail</label>
        <input
          id="email"
          type="email"
          autoFocus
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="voce@email.com"
        />
        {mode !== "forgot" && (
          <>
            <label htmlFor="pw">{mode === "setup" ? "Senha" : "Senha"}</label>
            <input
              id="pw"
              type="password"
              autoComplete={mode === "setup" ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
            />
          </>
        )}
        {mode === "setup" && (
          <>
            <label htmlFor="pw2">Confirmar senha</label>
            <input
              id="pw2"
              type="password"
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              placeholder="••••••••"
            />
          </>
        )}
        {mode === "signup" && (
          <>
            <label htmlFor="pw2">Confirmar senha</label>
            <input
              id="pw2"
              type="password"
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              placeholder="••••••••"
            />
            <label htmlFor="bkey">API Key da Binance (opcional)</label>
            <input
              id="bkey"
              type="text"
              value={binanceKey}
              onChange={(e) => setBinanceKey(e.target.value)}
              placeholder="deixe em branco para preencher depois"
              autoComplete="off"
            />
            <label htmlFor="bsecret">API Secret da Binance (opcional)</label>
            <input
              id="bsecret"
              type="password"
              value={binanceSecret}
              onChange={(e) => setBinanceSecret(e.target.value)}
              placeholder="secret da API"
              autoComplete="off"
            />
            <label className="check-row" htmlFor="dryrun">
              <input
                id="dryrun"
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
              />
              <span>Modo dry-run (simulado, sem ordens reais)</span>
            </label>
            <p className="login-hint">
              Segurança: use uma API key somente Spot, sem permissão de saque, com IP whitelist.
              As credenciais ficam criptografadas no servidor e cada usuário tem seu próprio bot.
            </p>
          </>
        )}
        {mode === "setup" && (
          <p className="login-hint">
            Primeiro acesso: este e-mail será o administrador (mínimo 6 caracteres na senha).
          </p>
        )}
        {mode === "forgot" && (
          <p className="login-hint">
            Enviaremos um link para redefinir a senha (válido por {resetMinutes} min) para o e-mail
            cadastrado.
          </p>
        )}
        {error && (
          <p className="login-error">
            <TriangleAlert size={14} /> {error}
          </p>
        )}
        {info && <p className="login-info">{info}</p>}
        <button
          className="btn btn-primary"
          disabled={busy || !email || (mode !== "forgot" && !password)}
          type="submit"
        >
          {busy
            ? "enviando…"
            : mode === "forgot"
              ? "enviar link de redefinição"
              : mode === "setup"
                ? "criar administrador"
                : mode === "signup"
                  ? "criar conta"
                  : "entrar"}
        </button>
        <div className="login-links">
          {mode === "login" && (
            <>
              <button type="button" className="link-btn" onClick={() => switchMode("forgot")}>
                esqueci minha senha
              </button>
              {signupOpen && (
                <button type="button" className="link-btn" onClick={() => switchMode("signup")}>
                  criar conta
                </button>
              )}
            </>
          )}
          {mode === "forgot" && (
            <button type="button" className="link-btn" onClick={() => switchMode("login")}>
              voltar ao login
            </button>
          )}
          {mode === "signup" && (
            <button type="button" className="link-btn" onClick={() => switchMode("login")}>
              já tenho conta — entrar
            </button>
          )}
        </div>
        <p className="login-foot">
          O painel conversa com o freqtrade por dentro do container. Suas chaves da Binance não
          passam pelo navegador.
        </p>
      </form>
    </div>
  );
}

function ResetPassword() {
  const token = new URLSearchParams(window.location.search).get("token") || "";
  const [password, setPassword] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setInfo("");
    try {
      if (password.length < 6) throw new Error("a nova senha precisa ter pelo menos 6 caracteres");
      if (password !== confirmPw) throw new Error("as senhas não conferem");
      const res = await api.resetPassword(token, password);
      setInfo(res.message || "senha redefinida com sucesso");
    } catch (err) {
      setError(err.message || "não foi possível redefinir a senha");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <div className="brand brand-lg">
          <span className="brand-mark">
            <Activity size={18} />
          </span>
          <div>
            <strong>trade ops</strong>
            <span>freqtrade · binance</span>
          </div>
        </div>
        <h3 className="login-title">Redefinir senha</h3>
        {!token ? (
          <p className="login-error">
            <TriangleAlert size={14} /> Link inválido: token ausente.
          </p>
        ) : (
          <>
            <label htmlFor="new-pw">Nova senha</label>
            <input
              id="new-pw"
              type="password"
              autoFocus
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <label htmlFor="new-pw2">Confirmar nova senha</label>
            <input
              id="new-pw2"
              type="password"
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
            />
            {error && (
              <p className="login-error">
                <TriangleAlert size={14} /> {error}
              </p>
            )}
            {info && <p className="login-info">{info}</p>}
            {!info && (
              <button className="btn btn-primary" disabled={busy || !password} type="submit">
                {busy ? "salvando…" : "redefinir senha"}
              </button>
            )}
          </>
        )}
        <div className="login-links">
          <a className="link-btn" href="/">
            ir para o login
          </a>
        </div>
      </form>
    </div>
  );
}

/* --------------------------------------------------------------------- ui */
function Pill({ tone = "neutral", title, children }) {
  return (
    <span className={`pill pill-${tone}`} title={title}>
      {children}
    </span>
  );
}

function Kpi({ icon: Icon, label, value, hint, tone }) {
  return (
    <div className="kpi">
      <div className="kpi-head">
        <span className="kpi-icon">
          <Icon size={15} />
        </span>
        <span className="kpi-label">{label}</span>
      </div>
      <strong className={`kpi-value ${tone || ""}`}>{value}</strong>
      {hint && <span className="kpi-hint">{hint}</span>}
    </div>
  );
}

function EquityChart({ points }) {
  const [hover, setHover] = useState(null);
  const w = 720;
  const h = 190;
  const pad = { l: 8, r: 8, t: 12, b: 20 };

  const flat = !points || points.every((p) => p.cum === 0);
  if (!points || points.length < 2 || flat) {
    return (
      <div className="chart-empty">
        <Activity size={18} />
        <span>Sem histórico suficiente ainda — o gráfico aparece após o primeiro dia fechado.</span>
      </div>
    );
  }

  const values = points.map((p) => p.cum);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, 0);
  const span = max - min || 1;
  const x = (i) => pad.l + (i * (w - pad.l - pad.r)) / (points.length - 1);
  const y = (v) => pad.t + (1 - (v - min) / span) * (h - pad.t - pad.b);
  const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.cum).toFixed(1)}`).join(" ");
  const zeroY = y(0).toFixed(1);
  const area = `${line} L${x(points.length - 1).toFixed(1)},${zeroY} L${pad.l},${zeroY} Z`;
  const last = points[points.length - 1];
  const positive = last.cum >= 0;

  return (
    <div className="chart">
      <svg
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label="curva de resultado acumulado"
        onMouseLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="eqFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={positive ? "#22c55e" : "#ef4444"} stopOpacity="0.35" />
            <stop offset="100%" stopColor={positive ? "#22c55e" : "#ef4444"} stopOpacity="0" />
          </linearGradient>
        </defs>
        <line x1={pad.l} x2={w - pad.r} y1={y(0)} y2={y(0)} className="chart-zero" />
        <text x={pad.l + 2} y={y(max) + 10} className="chart-label">{usd(max)}</text>
        <text x={pad.l + 2} y={y(min) - 3} className="chart-label">{usd(min)}</text>
        <path d={area} fill="url(#eqFill)" />
        <path d={line} className={positive ? "chart-line pos" : "chart-line neg"} />
        {points.map((p, i) => (
          <rect
            key={`${p.date}-${i}`}
            x={x(i) - 6}
            y={0}
            width={12}
            height={h}
            fill="transparent"
            onMouseEnter={() => setHover({ ...p, i })}
          />
        ))}
        {hover && (
          <g>
            <line x1={x(hover.i)} x2={x(hover.i)} y1={pad.t} y2={h - pad.b} className="chart-cursor" />
            <circle cx={x(hover.i)} cy={y(hover.cum)} r={3.5} className="chart-dot" />
          </g>
        )}
      </svg>
      <div className="chart-foot">
        <span>{hover ? `${hover.date} · dia ${usd(hover.day)}` : "resultado acumulado"}</span>
        <strong className={sign(last.cum)}>{usd(last.cum)}</strong>
      </div>
    </div>
  );
}

function Sparkline({ points }) {
  if (!points || points.length < 2) return <div className="spark-empty" />;
  if (points.every((p) => p.cum === 0)) return <div className="spark-empty">sem histórico ainda</div>;
  const w = 200;
  const h = 44;
  const vals = points.map((p) => p.cum);
  const min = Math.min(...vals, 0);
  const max = Math.max(...vals, 0);
  const span = max - min || 1;
  const x = (i) => (i * w) / (points.length - 1);
  const y = (v) => h - ((v - min) / span) * (h - 4) - 2;
  const d = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.cum).toFixed(1)}`).join(" ");
  const up = vals[vals.length - 1] >= 0;
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" x2={w} y1={y(0)} y2={y(0)} className="spark-zero" />
      <path d={d} className={up ? "spark-line pos" : "spark-line neg"} />
    </svg>
  );
}

function ProfitCard({ profit, equity, points }) {
  const total = (profit.realized || 0) + (profit.unrealized || 0);
  const pct = equity > 0 ? (100 * total) / equity : 0;
  const signCls = total > 0 ? "pos" : total < 0 ? "neg" : "flat";
  const scale = Math.min(Math.abs(pct) / 10, 1) * 50; // 10% de equity = barra cheia
  return (
    <section className="panel profit-panel">
      <div className="panel-head">
        <div>
          <h2>Lucro</h2>
          <p className="muted small">realizado + posições abertas</p>
        </div>
        <span className={`pill ${total >= 0 ? "pill-ok" : "pill-danger"}`}>
          {pct >= 0 ? "+" : ""}
          {pct.toFixed(2)}%
        </span>
      </div>
      <div className="profit-body">
        <strong className={`profit-hero ${signCls}`}>
          {total >= 0 ? "+" : "−"}
          {usd(Math.abs(total))}
        </strong>
        <div className="profit-bar" title={`${pct.toFixed(2)}% do equity`}>
          <span className="profit-zero" />
          <span
            className={`profit-fill ${total >= 0 ? "pos" : "neg"}`}
            style={
              total >= 0
                ? { left: "50%", width: `${scale}%` }
                : { right: "50%", width: `${scale}%` }
            }
          />
        </div>
        <Sparkline points={points} />
        <dl className="profit-rows">
          <div>
            <dt>realizado</dt>
            <dd className={sign(profit.realized)}>{usd(profit.realized || 0)}</dd>
          </div>
          <div>
            <dt>em aberto</dt>
            <dd className={sign(profit.unrealized)}>{usd(profit.unrealized || 0)}</dd>
          </div>
          <div>
            <dt>taxas</dt>
            <dd className="muted">−{usd(profit.fees || 0)}</dd>
          </div>
        </dl>
      </div>
    </section>
  );
}

function MaxOpenTradesModal({ open, onClose, current, onSaved, push }) {
  const [value, setValue] = useState("3");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setValue(String(current || 3));
    setError("");
    setBusy(false);
  }, [open, current]);

  if (!open) return null;

  async function submit(event) {
    event.preventDefault();
    const n = Number(value);
    if (!Number.isInteger(n) || n < 1 || n > 20) {
      setError("informe um número inteiro entre 1 e 20");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const res = await api.setMaxOpenTrades(n);
      onSaved?.(res.user);
      push?.("ok", res.message || `limite ajustado para ${n} posições`);
      onClose();
    } catch (err) {
      setError(err.message || "não consegui salvar o limite");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <form
        className="modal password-modal"
        onClick={(e) => e.stopPropagation()}
        onSubmit={submit}
        role="dialog"
        aria-modal="true"
      >
        <h3>Máximo de posições abertas</h3>
        <p>
          Quantas posições o bot pode manter abertas ao mesmo tempo (1 a 20), cada uma em um par
          diferente. Ao salvar, o bot é reiniciado para aplicar.
        </p>
        <div className="password-form">
          <label htmlFor="max-open-trades">Posições simultâneas</label>
          <input
            id="max-open-trades"
            type="number"
            min="1"
            max="20"
            step="1"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            autoFocus
          />
          <p className="login-hint">
            Com o valor por operação automático, o saldo livre é dividido entre as vagas: mais
            posições = entradas menores (ex.: 3 posições dividem ~99% do saldo em 3 partes).
          </p>
          {error && (
            <p className="login-error">
              <TriangleAlert size={14} /> {error}
            </p>
          )}
        </div>
        <div className="modal-actions">
          <button className="btn" onClick={onClose} disabled={busy} type="button">
            cancelar
          </button>
          <button className="btn btn-primary" disabled={busy} type="submit">
            {busy ? "salvando…" : "salvar limite"}
          </button>
        </div>
      </form>
    </div>
  );
}

function PasswordModal({ open, onClose, onChanged }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setCurrent("");
      setNext("");
      setConfirmPw("");
      setError("");
      setBusy(false);
    }
  }, [open]);

  if (!open) return null;

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (next.length < 6) {
      setError("a nova senha precisa ter pelo menos 6 caracteres");
      return;
    }
    if (next !== confirmPw) {
      setError("a confirmação não confere com a nova senha");
      return;
    }
    setBusy(true);
    try {
      await api.changePassword(current, next);
      onChanged();
      onClose();
    } catch (err) {
      setError(err.message || "não consegui alterar a senha");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <form
        className="modal password-modal"
        onClick={(e) => e.stopPropagation()}
        onSubmit={submit}
        role="dialog"
        aria-modal="true"
      >
        <h3>Alterar senha do painel</h3>
        <p>Informe a senha atual e escolha uma nova senha (mínimo 6 caracteres).</p>
        <div className="password-form">
          <label htmlFor="pw-current">Senha atual</label>
          <input
            id="pw-current"
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            autoFocus
          />
          <label htmlFor="pw-new">Nova senha</label>
          <input
            id="pw-new"
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
          />
          <label htmlFor="pw-confirm">Confirmar nova senha</label>
          <input
            id="pw-confirm"
            type="password"
            autoComplete="new-password"
            value={confirmPw}
            onChange={(e) => setConfirmPw(e.target.value)}
          />
          {error && (
            <p className="login-error">
              <TriangleAlert size={14} /> {error}
            </p>
          )}
        </div>
        <div className="modal-actions">
          <button className="btn" onClick={onClose} disabled={busy} type="button">
            cancelar
          </button>
          <button className="btn btn-primary" disabled={busy || !current || !next || !confirmPw} type="submit">
            {busy ? "salvando…" : "alterar senha"}
          </button>
        </div>
      </form>
    </div>
  );
}

function AccountModal({ open, onClose, onUpdated, push }) {
  const [account, setAccount] = useState(null);
  const [key, setKey] = useState("");
  const [secret, setSecret] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [stake, setStake] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setKey("");
    setSecret("");
    setStake("");
    setError("");
    setBusy(false);
    api
      .account()
      .then((res) => {
        setAccount(res);
        setDryRun(Boolean(res.user?.dry_run));
        setStake(res.user?.stake_amount ? String(res.user.stake_amount) : "");
      })
      .catch((err) => setError(err.message || "não consegui carregar a conta"));
  }, [open]);

  if (!open) return null;

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const stakeNum = stake.trim() === "" ? 0 : Number(stake.replace(",", "."));
      if (!Number.isFinite(stakeNum) || stakeNum < 0 || (stakeNum > 0 && stakeNum < 1)) {
        setError("valor por operação inválido (deixe vazio para automático ou informe a partir de 1 USDT)");
        setBusy(false);
        return;
      }
      const payload = { dry_run: dryRun, stake_amount: stakeNum };
      if (key.trim()) payload.binance_key = key.trim();
      if (secret.trim()) payload.binance_secret = secret.trim();
      const res = await api.saveCredentials(payload);
      setAccount((prev) => ({
        ...(prev || {}),
        user: res.user,
        binance_key_masked: res.binance_key_masked || prev?.binance_key_masked,
      }));
      setKey("");
      setSecret("");
      onUpdated?.(res.user);
      push?.("ok", res.message || "credenciais salvas");
    } catch (err) {
      setError(err.message || "não consegui salvar as credenciais");
    } finally {
      setBusy(false);
    }
  }

  const user = account?.user;

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <form
        className="modal password-modal"
        onClick={(e) => e.stopPropagation()}
        onSubmit={submit}
        role="dialog"
        aria-modal="true"
      >
        <h3>Conta Binance e operação</h3>
        <p>
          Cada usuário opera com a própria conta. A chave fica criptografada no servidor e o bot
          usa somente Spot, sem alavancagem.
        </p>
        {account && (
          <p className="login-hint">
            chave cadastrada: {account.binance_key_masked || "nenhuma"} · modo:{" "}
            {user?.dry_run ? "dry-run (simulado)" : "real"} · bot:{" "}
            {account.bot_running ? "rodando" : "parado"}
          </p>
        )}
        <div className="password-form">
          <label htmlFor="api-key">API Key (deixe em branco para manter)</label>
          <input
            id="api-key"
            type="text"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            autoComplete="off"
            placeholder={account?.binance_key_masked || "cole a API key da Binance"}
          />
          <label htmlFor="api-secret">API Secret (deixe em branco para manter)</label>
          <input
            id="api-secret"
            type="password"
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
            autoComplete="off"
            placeholder="cole o secret da API"
          />
          <label htmlFor="stake-amount">Valor por operação (USDT / dólar)</label>
          <input
            id="stake-amount"
            type="number"
            min="0"
            step="1"
            inputMode="decimal"
            value={stake}
            onChange={(e) => setStake(e.target.value)}
            placeholder="vazio = automático (divide o saldo)"
          />
          <p className="login-hint">
            Valor em USDT que o bot usa em cada entrada. Deixe vazio ou 0 para dividir o saldo
            disponível automaticamente. Ao salvar, o bot é reiniciado para aplicar.
          </p>
          <label className="check-row" htmlFor="api-dry">
            <input
              id="api-dry"
              type="checkbox"
              checked={dryRun}
              onChange={(e) => setDryRun(e.target.checked)}
            />
            <span>Modo dry-run (simulado, sem ordens reais)</span>
          </label>
          <p className="login-hint">
            Use API key somente Spot, sem permissão de saque, com IP whitelist. Para operar no
            mercado TradFi (futures), a mesma API key precisa ter o mercado Futures habilitado na
            Binance. Ao salvar, o seu bot é reiniciado para aplicar as credenciais.
          </p>
          {error && (
            <p className="login-error">
              <TriangleAlert size={14} /> {error}
            </p>
          )}
        </div>
        <div className="modal-actions">
          <button className="btn" onClick={onClose} disabled={busy} type="button">
            fechar
          </button>
          <button className="btn btn-primary" disabled={busy} type="submit">
            {busy ? "salvando…" : "salvar credenciais"}
          </button>
        </div>
      </form>
    </div>
  );
}

function UsersModal({ open, onClose, me, push }) {
  const [users, setUsers] = useState([]);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("user");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.users();
      setUsers(res.users || []);
      setError("");
    } catch (err) {
      setError(err.message || "não consegui carregar usuários");
    }
  }, []);

  useEffect(() => {
    if (open) {
      setEmail("");
      setPassword("");
      setRole("user");
      setError("");
      setBusy(false);
      load();
    }
  }, [open, load]);

  if (!open) return null;

  async function create(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.createUser(email, password, role);
      setEmail("");
      setPassword("");
      setRole("user");
      push("ok", "usuário criado");
      await load();
    } catch (err) {
      setError(err.message || "não consegui criar o usuário");
    } finally {
      setBusy(false);
    }
  }

  async function editEmail(user) {
    const next = window.prompt("Novo e-mail:", user.email);
    if (!next || next.trim().toLowerCase() === user.email) return;
    try {
      await api.updateUser(user.id, { email: next.trim() });
      push("ok", "e-mail atualizado");
      await load();
    } catch (err) {
      setError(err.message || "não consegui alterar o e-mail");
    }
  }

  async function resetUserPassword(user) {
    const next = window.prompt(`Nova senha para ${user.email} (mínimo 6 caracteres):`, "");
    if (!next) return;
    try {
      await api.updateUser(user.id, { new_password: next });
      push("ok", `senha de ${user.email} atualizada`);
      setError("");
    } catch (err) {
      setError(err.message || "não consegui alterar a senha");
    }
  }

  async function removeUser(user) {
    if (!window.confirm(`Remover o usuário ${user.email}?`)) return;
    try {
      await api.deleteUser(user.id);
      push("ok", "usuário removido");
      await load();
    } catch (err) {
      setError(err.message || "não consegui remover");
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <div
        className="modal users-modal"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <h3>Usuários do painel</h3>
        <p>Cadastre pessoas com e-mail e senha. Administradores podem trocar estratégia, intervalo e usuários.</p>
        <form className="password-form" onSubmit={create}>
          <div className="user-create-grid">
            <div>
              <label htmlFor="new-user-email">E-mail</label>
              <input
                id="new-user-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="pessoa@email.com"
              />
            </div>
            <div>
              <label htmlFor="new-user-pw">Senha inicial</label>
              <input
                id="new-user-pw"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="mín. 6 caracteres"
              />
            </div>
            <div>
              <label htmlFor="new-user-role">Papel</label>
              <select id="new-user-role" value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="user">usuário</option>
                <option value="admin">administrador</option>
              </select>
            </div>
          </div>
          <div className="modal-actions users-create-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={busy || !email || password.length < 6}
            >
              {busy ? "adicionando…" : "adicionar usuário"}
            </button>
          </div>
        </form>
        {error && (
          <p className="login-error">
            <TriangleAlert size={14} /> {error}
          </p>
        )}
        <div className="users-list">
          {users.map((u) => (
            <div className="user-row" key={u.id}>
              <div className="user-id">
                <strong>{u.email}</strong>
                <span className="tag">{u.role}</span>
                {me?.id === u.id && <span className="tag ml">você</span>}
              </div>
              <div className="user-actions">
                <button className="btn btn-ghost btn-sm" type="button" onClick={() => editEmail(u)}>
                  email
                </button>
                {me?.id !== u.id && (
                  <button
                    className="btn btn-ghost btn-sm"
                    type="button"
                    onClick={() => resetUserPassword(u)}
                  >
                    senha
                  </button>
                )}
                {me?.id !== u.id && (
                  <button
                    className="btn btn-ghost btn-sm btn-danger"
                    type="button"
                    onClick={() => removeUser(u)}
                  >
                    remover
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
        <div className="modal-actions">
          <button className="btn" onClick={onClose} type="button">
            fechar
          </button>
        </div>
      </div>
    </div>
  );
}

function Confirm({ open, title, body, confirmLabel, onCancel, onConfirm, busy }) {
  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onCancel} role="presentation">
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <h3>{title}</h3>
        <p>{body}</p>
        <div className="modal-actions">
          <button className="btn" onClick={onCancel} disabled={busy} type="button">
            cancelar
          </button>
          <button className="btn btn-danger" onClick={onConfirm} disabled={busy} type="button">
            {busy ? "executando…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

function OpenPositions({ trades, onExit, busyId, bot }) {
  if (!trades.length) {
    const c = bot?.candles || {};
    const tf = c.timeframe_min || 15;
    const last = c.last_close ? new Date(c.last_close) : null;
    const next = c.next_close ? new Date(c.next_close) : null;
    const hhmm = (d) =>
      d ? d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "—";
    return (
      <div className="empty">
        <Target size={18} />
        <span>
          Nenhuma posição aberta. O bot analisa {(bot?.pairs || []).length} pares em {tf}m: a vela
          atual fecha às <strong>{hhmm(next)}</strong> e é nesse fechamento que ele decide entrar.
          {last && <> Última vela fechada: {hhmm(last)}.</>}
        </span>
      </div>
    );
  }
  return (
    <div className="table-scroll">
      <table className="table">
        <thead>
          <tr>
            <th>par</th>
            <th className="right">entrada</th>
            <th className="right">atual</th>
            <th className="right">stake</th>
            <th className="right">resultado</th>
            <th className="right">tempo</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {trades.map((t) => (
            <tr key={t.id}>
              <td data-label="par">
                <div className="pair">
                  <span className={`side ${t.is_short ? "short" : "long"}`}>{t.is_short ? "short" : "long"}</span>
                  <strong>{t.pair}</strong>
                  {t.enter_tag && <span className="tag">{t.enter_tag}</span>}
                </div>
              </td>
              <td className="right mono" data-label="entrada">${num(t.open_rate, 4)}</td>
              <td className="right mono" data-label="atual">${num(t.current_rate, 4)}</td>
              <td className="right mono" data-label="stake">{usd(t.stake)}</td>
              <td className={`right mono ${sign(t.profit_abs)}`} data-label="resultado">
                {pct(t.profit_pct)} <span className="muted">({usd(t.profit_abs)})</span>
              </td>
              <td className="right muted" data-label="tempo">{ago(t.open_date)}</td>
              <td className="right" data-label="">
                <button
                  className="btn btn-ghost btn-sm"
                  onClick={() => onExit(t.id)}
                  disabled={busyId === t.id}
                  type="button"
                >
                  {busyId === t.id ? "saindo…" : "sair"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OpenOrders({ orders }) {
  if (!orders.length) {
    return (
      <div className="empty small">
        <CheckCircle2 size={16} />
        <span>Nenhuma ordem pendente — as ordens enviadas já foram executadas.</span>
      </div>
    );
  }
  return (
    <div className="table-scroll short">
      <table className="table">
        <thead>
          <tr>
            <th>par</th>
            <th>lado</th>
            <th>tipo</th>
            <th className="right">preço</th>
            <th className="right">quantidade</th>
            <th className="right">preenchido</th>
            <th className="right">idade</th>
            <th>status</th>
          </tr>
        </thead>
        <tbody>
          {orders.map((o) => (
            <tr key={o.id}>
              <td>
                <strong>{o.pair}</strong>
                <span className="tag ml">#{o.trade_id}</span>
              </td>
              <td data-label="lado">
                <span className={`side ${o.side === "sell" ? "short" : "long"}`}>{o.side}</span>
              </td>
              <td className="muted" data-label="tipo">{o.type}</td>
              <td className="right mono" data-label="preço">${num(o.price, 4)}</td>
              <td className="right mono" data-label="quantidade">{num(o.amount, 6)}</td>
              <td className="right mono" data-label="preenchido">
                {num(o.filled, 6)}
                <span className="muted"> / {num(o.amount, 6)}</span>
              </td>
              <td className="right muted" data-label="idade">{o.ts ? ago(new Date(o.ts).toISOString()) : "—"}</td>
              <td data-label="status">
                <span className="pill pill-warn">{o.status}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ClosedTrades({ trades }) {
  const [query, setQuery] = useState("");
  const [only, setOnly] = useState("all");
  const rows = useMemo(() => {
    const q = query.trim().toUpperCase();
    return trades
      .filter((t) => (q ? String(t.pair).includes(q) : true))
      .filter((t) => (only === "win" ? t.profit_abs > 0 : only === "loss" ? t.profit_abs < 0 : true));
  }, [trades, query, only]);

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2>Operações fechadas</h2>
          <p className="muted small">últimas {trades.length} · resultado realizado</p>
        </div>
        <div className="filters">
          <div className="search">
            <Search size={14} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="filtrar par"
              aria-label="filtrar por par"
            />
          </div>
          <div className="seg">
            {[
              ["all", "todas"],
              ["win", "ganhas"],
              ["loss", "perdas"],
            ].map(([key, label]) => (
              <button key={key} className={only === key ? "seg-on" : ""} onClick={() => setOnly(key)} type="button">
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>
      {rows.length === 0 ? (
        <div className="empty">
          <Activity size={18} />
          <span>Nada por aqui com esse filtro.</span>
        </div>
      ) : (
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>par</th>
                <th>aberta</th>
                <th>fechada</th>
                <th className="right">entrada</th>
                <th className="right">saída</th>
                <th className="right">resultado</th>
                <th>motivo</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t) => (
                <tr key={`${t.id}-${t.close_date}`}>
                  <td data-label="par">
                    <strong>{t.pair}</strong>
                  </td>
                  <td className="muted" data-label="aberta">{dateTime(t.open_date)}</td>
                  <td className="muted" data-label="fechada">{dateTime(t.close_date)}</td>
                  <td className="right mono" data-label="entrada">${num(t.open_rate, 4)}</td>
                  <td className="right mono" data-label="saída">${num(t.close_rate, 4)}</td>
                  <td className={`right mono ${sign(t.profit_abs)}`} data-label="resultado">
                    {usd(t.profit_abs)} <span className="muted">({pct(t.profit_pct)})</span>
                  </td>
                  <td data-label="motivo">
                    <span className="tag">{t.exit_reason || "—"}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/* -------------------------------------------------------------------- app */
function DashboardApp() {
  const [authed, setAuthed] = useState(true);
  const [currentUser, setCurrentUser] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [maxTradesOpen, setMaxTradesOpen] = useState(false);
  const [usersOpen, setUsersOpen] = useState(false);
  const [busy, setBusy] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [pair, setPair] = useState("");
  const [switching, setSwitching] = useState(null);
  const [switchingTf, setSwitchingTf] = useState(null);
  const [strategies, setStrategies] = useState({
    active: null,
    timeframe: null,
    market: "spot",
    timeframes: [],
    managed: false,
    profiles: [],
  });
  const [switchingMarket, setSwitchingMarket] = useState(null);
  const [regime, setRegime] = useState(null);
  const { items, push, dismiss } = useToasts();
  const { data, error, reload } = useSummary(authed);

  useEffect(() => {
    if (error?.code === 401) setAuthed(false);
  }, [error]);

  useEffect(() => {
    if (!authed) {
      setCurrentUser(null);
      return undefined;
    }
    let alive = true;
    api
      .me()
      .then((res) => {
        if (alive) setCurrentUser(res.user);
      })
      .catch((err) => {
        if (alive && err.code === 401) setAuthed(false);
      });
    return () => {
      alive = false;
    };
  }, [authed]);

  useEffect(() => {
    if (!authed) return undefined;
    let alive = true;
    const loadStrategies = async () => {
      try {
        const res = await api.strategies();
        if (alive) setStrategies(res);
      } catch {
        /* tenta de novo no próximo ciclo */
      }
    };
    loadStrategies();
    const id = setInterval(loadStrategies, 15000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [authed]);

  useEffect(() => {
    if (!authed || !strategies.active) {
      if (!authed) setRegime(null);
      return undefined;
    }
    let alive = true;
    const tf = strategies.regime_timeframe || "1h";
    const market = strategies.market || "spot";
    const load = async () => {
      try {
        const res = await api.regime(tf, market);
        if (alive) setRegime(res);
      } catch {
        /* mantém o último estado conhecido */
      }
    };
    load();
    const id = setInterval(load, 60000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [authed, strategies.active, strategies.regime_timeframe, strategies.market]);

  async function changeStrategy(profile) {
    setSwitching(profile.id);
    try {
      const res = await api.switchStrategy(profile.id);
      if (res.changed) {
        setStrategies((cur) => ({ ...cur, active: profile.id, timeframe: res.timeframe || profile.timeframe }));
        push("ok", `estratégia ${profile.label} (${res.timeframe || profile.timeframe}) ativa — bot reiniciado`);
        setTimeout(reload, 2000);
      } else {
        push("ok", "essa já é a estratégia e o intervalo ativos");
      }
    } catch (err) {
      push("err", `trocar estratégia: ${err.message}`);
    } finally {
      setSwitching(null);
    }
  }

  async function changeTimeframe(tf) {
    setSwitchingTf(tf);
    try {
      const res = await api.switchTimeframe(tf);
      if (res.changed) {
        setStrategies((cur) => ({ ...cur, timeframe: tf }));
        push("ok", `intervalo ${tf} ativo — bot reiniciado`);
        setTimeout(reload, 2000);
      } else {
        push("ok", `o intervalo ${tf} já está ativo`);
      }
    } catch (err) {
      push("err", `trocar intervalo: ${err.message}`);
    } finally {
      setSwitchingTf(null);
    }
  }

  async function changeMarket(nextMarket) {
    setSwitchingMarket(nextMarket);
    try {
      const res = await api.switchMarket(nextMarket);
      if (res.changed) {
        setRegime(null);
        try {
          const fresh = await api.strategies();
          setStrategies(fresh);
        } catch {
          /* o próximo ciclo de 15s recarrega */
        }
        setCurrentUser((prev) => (prev ? { ...prev, market: nextMarket } : prev));
        push("ok", res.message || `mercado ${nextMarket} ativo — bot reiniciado`);
        setTimeout(reload, 2000);
      } else {
        push("ok", res.message || "esse mercado já está ativo");
      }
    } catch (err) {
      push("err", `trocar mercado: ${err.message}`);
    } finally {
      setSwitchingMarket(null);
    }
  }

  // ---- gráfico de candles: pares com posição aberta vêm primeiro
  const [chartPair, setChartPair] = useState(null);
  const [candles, setCandles] = useState([]);
  const [candlesError, setCandlesError] = useState(null);

  const openTrades = data?.open_trades || [];
  const openOrders = data?.open_orders || [];
  const allTrades = useMemo(
    () => [...(data?.open_trades || []), ...(data?.closed_trades || [])],
    [data?.open_trades, data?.closed_trades]
  );
  const openByPair = useMemo(() => {
    const map = {};
    for (const t of openTrades) map[t.pair] = t;
    return map;
  }, [openTrades]);

  const chartPairs = useMemo(() => {
    const withPos = openTrades.map((t) => t.pair);
    const rest = (data?.bot?.pairs || []).filter((p) => !withPos.includes(p));
    return [...new Set([...withPos, ...rest])];
  }, [openTrades, data?.bot?.pairs]);

  useEffect(() => {
    if (chartPairs.length && (!chartPair || !chartPairs.includes(chartPair))) {
      setChartPair(chartPairs[0]);
    }
  }, [chartPairs, chartPair]);

  useEffect(() => {
    if (!chartPair) return undefined;
    let alive = true;
    const load = async () => {
      try {
        const res = await api.candles(chartPair, 180);
        if (alive) {
          setCandles(res.candles || []);
          setCandlesError(null);
        }
      } catch (err) {
        if (alive) setCandlesError(err.message);
      }
    };
    load();
    const id = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [chartPair]);

  async function run(name, payload, label) {
    setBusy(label);
    try {
      const res = await api.action(name, payload);
      const status = String(res?.result?.status || "").toLowerCase();
      if (status.includes("already running")) {
        push("ok", "o bot já estava rodando — nada a fazer");
      } else if (status.includes("already stopped")) {
        push("ok", "o bot já estava parado");
      } else {
        push("ok", `${label}: enviado`);
      }
      reload();
    } catch (err) {
      push("err", `${label}: ${err.message}`);
    } finally {
      setBusy(null);
    }
  }

  async function exitTrade(id) {
    setBusyId(id);
    try {
      await api.action("forceexit", { tradeid: String(id) });
      push("ok", `saída da trade ${id} enviada`);
      reload();
    } catch (err) {
      push("err", `saída: ${err.message}`);
    } finally {
      setBusyId(null);
    }
  }

  if (!authed) {
    return (
      <Login
        onDone={() => {
          setAuthed(true);
          reload();
        }}
      />
    );
  }

  const bot = data?.bot || {};
  const profit = data?.profit || {};
  const balance = data?.balance || {};
  const open = data?.open_trades || [];
  const closed = data?.closed_trades || [];
  const activeStrategy = bot.strategy || strategies.active || null;
  const activeTimeframe = bot.timeframe || strategies.timeframe || null;
  const timeframes = strategies.timeframes || ["1m", "5m", "15m", "30m", "1h", "4h", "1d"];
  const profiles = strategies.profiles || [];
  const activeProfile = profiles.find((p) => p.id === activeStrategy);
  const market = strategies.market || currentUser?.market || "spot";
  const isTradFi = market === "tradfi";
  const regimeAsset = strategies.regime_asset || (isTradFi ? "SPY" : "BTC");
  const regimeEnabled = strategies.regime_enabled ?? !isTradFi;
  const marketBusy = Boolean(busy) || Boolean(switching) || Boolean(switchingTf) || Boolean(switchingMarket);
  const state = bot.state_hint || (open.length ? "running" : "—");
  const live = bot.dry_run === false;
  const botState = String(state || "").toLowerCase();
  const running = botState === "running";
  const paused = botState === "paused";
  const stopped = botState === "stopped" || !botState;
  const nextClose = bot.candles?.next_close ? new Date(bot.candles.next_close) : null;
  const minutesToNext = bot.candles?.seconds_to_next
    ? Math.max(0, Math.round(bot.candles.seconds_to_next / 60))
    : null;
  const exposure = open.reduce((acc, t) => acc + (t.stake || 0), 0);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">
            <Activity size={18} />
          </span>
          <div>
            <strong>trade ops</strong>
            <span>
              {bot.exchange || "binance"} · {bot.strategy_label || bot.strategy || "—"}
            </span>
          </div>
        </div>

        <div className="chips">
          <Pill tone={live ? "danger" : "info"}>{live ? "conta real" : "dry-run"}</Pill>
          {isTradFi && <Pill tone="info">TradFi futures</Pill>}
          <Pill tone={state === "running" ? "ok" : "warn"}>{state}</Pill>
          <Pill tone="neutral">{bot.timeframe || "—"}</Pill>
          <Pill tone="neutral">{usd(bot.stake_amount ?? 0, 0)}/trade</Pill>
          {regime && (
            <Pill
              tone={regime.risk_on ? "ok" : "warn"}
              title={`Filtro de regime do BTC (${regime.timeframe}): ${
                regime.risk_on ? "ligado" : "desligado"
              } — BTC ${usd(regime.close, 2)} · EMA200 ${usd(regime.ema200, 2)} · RSI ${regime.rsi}`}
            >
              BTC {regime.timeframe}: {regime.risk_on ? "regime de alta" : "regime de baixa"}
            </Pill>
          )}
          {currentUser && (
            <Pill tone="neutral">
              {currentUser.email}
              {currentUser.role === "admin" ? " · admin" : ""}
            </Pill>
          )}
        </div>

        <div className="top-actions">
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => setAccountOpen(true)}
            title="credenciais da Binance e valor por operação"
            type="button"
          >
            Conta / API
          </button>
          {currentUser?.role === "admin" && (
            <button
              className="btn btn-ghost btn-sm"
              onClick={() => setUsersOpen(true)}
              title="gerenciar usuários"
              type="button"
            >
              usuários
            </button>
          )}
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => setPasswordOpen(true)}
            title="alterar senha do painel"
            type="button"
          >
            alterar senha
          </button>
          <button
            className="icon-btn"
            onClick={async () => {
              await api.logout();
              setAuthed(false);
            }}
            title="sair"
            aria-label="sair"
            type="button"
          >
            <LogOut size={15} />
          </button>
        </div>
      </header>

      {error && error.code !== 401 && (
        <div className={`banner ${data ? "banner-soft" : ""}`}>
          {data ? <RefreshCw size={15} className="spin" /> : <TriangleAlert size={15} />}
          <span>
            {data
              ? "reconectando com o bot (deploy/restart em andamento) — os números abaixo são da última leitura"
              : `não consegui falar com o freqtrade ainda: ${error.message}`}
          </span>
        </div>
      )}

      <main className="grid">
        <section className="kpis">
          <Kpi
            icon={Wallet}
            label="Equity"
            value={usd(balance.total)}
            hint={`${balance.currencies?.length || 0} ${(balance.currencies?.length || 0) === 1 ? "moeda" : "moedas"}`}
          />
          <Kpi
            icon={profit.all_abs >= 0 ? ArrowUpRight : ArrowDownRight}
            label="Resultado total"
            value={usd(profit.all_abs)}
            hint={pct(profit.all_pct)}
            tone={sign(profit.all_abs)}
          />
          <Kpi
            icon={Zap}
            label="Hoje"
            value={usd(profit.today_abs)}
            hint={pct(profit.today_pct)}
            tone={sign(profit.today_abs)}
          />
          <Kpi
            icon={Target}
            label="Taxa de acerto"
            value={`${profit.winrate ?? 0}%`}
            hint={`${profit.wins ?? 0}W · ${profit.losses ?? 0}L`}
          />
          <Kpi
            icon={Activity}
            label="Posições abertas"
            value={`${open.length}/${bot.max_open_trades ?? "—"}`}
            hint={`${usd(exposure)} expostos`}
          />
          <Kpi
            icon={ShieldAlert}
            label="Melhor / pior"
            value={usd(profit.best ?? 0)}
            hint={`pior ${usd(profit.worst ?? 0)}`}
          />
        </section>

        <section className="panel strategies-panel">
          <div className="panel-head">
            <div>
              <h2>Estratégias</h2>
              <p className="muted small">
                {isTradFi
                  ? "escolha o perfil do trader — o bot reinicia no mercado TradFi (perpétuos da Binance em USDT, somente compra, 1x, sem short)"
                  : "escolha o perfil do trader — o bot reinicia com a estratégia escolhida (spot, somente compra, sem alavancagem)"}
              </p>
            </div>
            <div className="head-right">
              {activeProfile && (
                <span className="pill pill-info">
                  ativo: {activeProfile.label} · {activeTimeframe || activeProfile.timeframe}
                </span>
              )}
              {switching && <span className="pill pill-warn">trocando estratégia…</span>}
            </div>
          </div>
          <div className="timeframe-bar">
            <span className="timeframe-label">Mercado</span>
            <div className="seg timeframe-seg" role="group" aria-label="mercado">
              <button
                type="button"
                className={!isTradFi ? "seg-on" : ""}
                disabled={marketBusy}
                onClick={() =>
                  isTradFi &&
                  setConfirm({
                    title: "Voltar para Cripto (spot)?",
                    body: "O bot será reiniciado no mercado spot da Binance com as estratégias de cripto (somente compra, sem alavancagem). O histórico TradFi fica guardado em banco separado e as posições abertas do mercado atual continuam na exchange.",
                    label: "ativar spot",
                    action: () => changeMarket("spot"),
                  })
                }
              >
                Cripto (spot)
              </button>
              <button
                type="button"
                className={isTradFi ? "seg-on" : ""}
                disabled={marketBusy}
                onClick={() =>
                  !isTradFi &&
                  setConfirm({
                    title: "Ativar TradFi (futures)?",
                    body: "O bot será reiniciado no mercado Futures da Binance operando os perpétuos TradFi em USDT (XAU ouro, XAG prata, TSLA, NVDA, AAPL, META, GOOGL, SPY, QQQ), somente compra, alavancagem 1x, sem short. A API key da Binance precisa estar com o mercado Futures habilitado. O histórico TradFi fica em banco separado do spot.",
                    label: "ativar TradFi",
                    action: () => changeMarket("tradfi"),
                  })
                }
              >
                TradFi (futures)
              </button>
            </div>
            {switchingMarket && <span className="pill pill-warn">trocando mercado…</span>}
          </div>
          <div className="timeframe-bar">
            <span className="timeframe-label">Intervalo das operações</span>
            <div className="seg timeframe-seg" role="group" aria-label="intervalo das operações">
              {timeframes.map((tf) => (
                <button
                  key={tf}
                  type="button"
                  className={activeTimeframe === tf ? "seg-on" : ""}
                  disabled={Boolean(busy) || Boolean(switching) || Boolean(switchingTf)}
                  onClick={() =>
                    tf !== activeTimeframe &&
                    setConfirm({
                      title: `Trocar intervalo para ${tf}?`,
                      body: `O bot será reiniciado com a estratégia ${
                        activeProfile?.label || activeStrategy || "atual"
                      } operando em ${tf}, ${
                        isTradFi
                          ? "perpétuos TradFi (USDT), somente compra, 1x, sem short"
                          : "somente spot e somente compra"
                      }. O comportamento muda conforme o intervalo; os backtests dos cartões são do intervalo padrão de cada perfil.`,
                      label: "trocar intervalo",
                      action: () => changeTimeframe(tf),
                    })
                  }
                >
                  {tf}
                </button>
              ))}
            </div>
            {switchingTf && <span className="pill pill-warn">reiniciando em {switchingTf}…</span>}
          </div>
          {regime && (
            <div className={`regime-note ${!regimeEnabled ? "context" : regime.risk_on ? "on" : "off"}`}>
              <strong>
                {!regimeEnabled
                  ? `Referência de mercado: ${regimeAsset} ${regime.risk_on ? "em alta" : "em baixa"}`
                  : regime.risk_on
                  ? `Filtro de regime do ${regimeAsset} ligado`
                  : `Filtro de regime do ${regimeAsset} desligado`}
              </strong>
              <span>
                {regimeAsset} {regime.timeframe} · {usd(regime.close, 2)} · EMA200 {usd(regime.ema200, 2)} ·
                RSI {regime.rsi}
              </span>
              <span>
                {!regimeEnabled
                  ? `A estratégia ativa não depende deste filtro; o ${regimeAsset} é só referência de contexto do mercado.`
                  : regime.risk_on
                  ? "O bot pode abrir entradas quando o sinal da estratégia aparecer."
                  : "Sem regime de alta do BTC, a estratégia fica em USDT e não abre ordens — é o filtro de proteção contra bear market."}
              </span>
            </div>
          )}
          {profiles.length === 0 ? (
            <div className="empty small">
              <Activity size={16} />
              <span>carregando estratégias…</span>
            </div>
          ) : (
            <div className="strategy-grid">
              {profiles.map((p) => {
                const isActive = activeStrategy === p.id;
                const bt = p.backtest || {};
                const hasBt = (bt.trades || 0) > 0;
                const positive = (bt.return_pct || 0) >= 0;
                return (
                  <button
                    key={p.id}
                    type="button"
                    className={`strategy-card ${isActive ? "on" : ""}`}
                    disabled={Boolean(busy) || Boolean(switching) || Boolean(switchingTf)}
                    onClick={() =>
                      !isActive &&
                      setConfirm({
                        title: `Trocar para ${p.label}?`,
                        body: `O bot será reiniciado com a estratégia ${p.label} (${p.timeframe}, ${
                          isTradFi ? "perpétuos TradFi, 1x, somente compra" : "spot, somente compra"
                        }). Posições abertas continuam abertas e passam a ser gerenciadas pelas regras da nova estratégia.`,
                        label: "trocar estratégia",
                        action: () => changeStrategy(p),
                      })
                    }
                  >
                    <div className="strategy-top">
                      <strong>{p.label}</strong>
                      <span className="tag">{p.timeframe}</span>
                      {isActive && <span className="pill pill-info">ativo</span>}
                    </div>
                    <span className="strategy-horizon">{p.horizon}</span>
                    <p className="strategy-desc">{p.description}</p>
                    <dl className="strategy-facts">
                      <div>
                        <dt>característica</dt>
                        <dd>{p.characteristics}</dd>
                      </div>
                      <div>
                        <dt>melhor para</dt>
                        <dd>{p.best_for}</dd>
                      </div>
                    </dl>
                    <div className="strategy-foot">
                      {hasBt ? (
                        <span className={`pill ${positive ? "pill-ok" : "pill-danger"}`}>
                          backtest {bt.period}: {positive ? "+" : ""}
                          {Number(bt.return_pct).toFixed(2)}% · DD {Number(bt.drawdown_pct).toFixed(1)}% ·{" "}
                          {bt.trades} trades
                        </span>
                      ) : (
                        <span className="pill pill-warn">backtest em atualização</span>
                      )}
                      <span className={`strategy-risk risk-${p.risk || "moderado"}`}>
                        risco {p.risk || "moderado"}
                      </span>
                    </div>
                    {switching === p.id && <span className="strategy-switching">reiniciando o bot…</span>}
                  </button>
                );
              })}
            </div>
          )}
          <p className="muted small strategies-note">
            Nenhuma estratégia garante lucro. Backtests com taxa de 0,1% por lado em dados
            históricos; resultados passados não garantem retorno futuro. Os números dos cartões
            vieram dos backtests nos 10 pares originais — a lista fixa atual do bot tem 30 pares
            (o Momentum RSI usa a lista dinâmica dos 40 maiores volumes). Todas operam somente
            compra; no modo TradFi usam perpétuos da Binance com alavancagem 1x (sem short).
          </p>
        </section>

        <section className="panel candles-panel">
          <div className="panel-head">
            <div>
              <h2>Gráfico de candles</h2>
              <p className="muted small">
                {chartPair || "—"} · {bot.timeframe || "—"} · EMA50 / EMA200 · sinais da estratégia
              </p>
            </div>
            <div className="pair-tabs">
              {chartPairs.map((p) => (
                <button
                  key={p}
                  type="button"
                  className={`pair-tab ${chartPair === p ? "on" : ""} ${openByPair[p] ? "has-pos" : ""}`}
                  onClick={() => setChartPair(p)}
                >
                  {openByPair[p] && <span className="dot" />}
                  {pairName(p)}
                </button>
              ))}
            </div>
          </div>
          {candlesError ? (
            <div className="empty">
              <TriangleAlert size={18} />
              <span>não consegui carregar os candles: {candlesError}</span>
            </div>
          ) : (
            <CandlesChart
              candles={candles}
              position={openByPair[chartPair]}
              trades={allTrades.filter((t) => t.pair === chartPair)}
            />
          )}
          <div className="candles-legend">
            <span><i className="sw fast" /> EMA50</span>
            <span><i className="sw slow" /> EMA200</span>
            <span><i className="sw up" /> candle de alta</span>
            <span><i className="sw down" /> candle de baixa</span>
            {openByPair[chartPair] && (
              <span className="pos-mark">
                posição aberta a ${num(openByPair[chartPair].open_rate, 4)} ·{" "}
                {pct(openByPair[chartPair].profit_pct)}
              </span>
            )}
          </div>
        </section>

        <div className="side-stack">
          <ProfitCard profit={profit} equity={balance.total || 0} points={data?.equity || []} />

        <section className="panel actions-panel">
          <div className="panel-head">
            <div>
              <h2>Controle</h2>
              <p className="muted small">
                {running ? "bot rodando" : paused ? "bot pausado" : "bot parado"}
                {nextClose && running && (
                  <> · próxima vela fecha {minutesToNext === 0 ? "agora" : `em ${minutesToNext} min`}</>
                )}
              </p>
            </div>
            <div className="head-right">
              <button
                className="btn btn-ghost btn-sm"
                onClick={() => setMaxTradesOpen(true)}
                title="ajustar o máximo de posições abertas ao mesmo tempo"
                type="button"
              >
                limite: {bot.max_open_trades ?? "—"} posições
              </button>
              <Pill tone={running ? "ok" : "warn"}>{state}</Pill>
            </div>
          </div>
          <div className="actions">
            <button
              className="btn"
              onClick={() => run("start", {}, "iniciar")}
              disabled={Boolean(busy) || running}
              title={running ? "o bot já está rodando" : "iniciar o bot"}
              type="button"
            >
              <Play size={14} /> iniciar
            </button>
            <button
              className="btn"
              onClick={() => run("pause", {}, "pausar")}
              disabled={Boolean(busy) || !running}
              title={running ? "pausar novas entradas" : "só é possível pausar rodando"}
              type="button"
            >
              <Pause size={14} /> pausar
            </button>
            <button
              className="btn"
              onClick={() => run("resume", {}, "retomar")}
              disabled={Boolean(busy) || !paused}
              title={paused ? "retomar" : "o bot não está pausado"}
              type="button"
            >
              <CheckCircle2 size={14} /> retomar
            </button>
            <button
              className="btn"
              onClick={() => run("stopentry", {}, "parar entradas")}
              disabled={Boolean(busy) || !running}
              type="button"
            >
              <ChevronDown size={14} /> parar entradas
            </button>
            <button
              className="btn btn-danger"
              onClick={() =>
                setConfirm({
                  title: "Encerrar o bot?",
                  body: "O processo para de operar. Posições abertas continuam abertas na exchange até você sair delas.",
                  label: "encerrar",
                  action: () => run("stop", {}, "encerrar"),
                })
              }
              disabled={Boolean(busy) || stopped}
              type="button"
            >
              <Square size={14} /> encerrar
            </button>
          </div>
          <div className="enter-row">
            <select value={pair} onChange={(e) => setPair(e.target.value)} aria-label="par para entrada manual">
              <option value="">entrada manual…</option>
              {(bot.pairs || []).map((p) => (
                <option key={p} value={p}>
                  {pairName(p)}
                </option>
              ))}
            </select>
            <button
              className="btn"
              disabled={!pair || Boolean(busy)}
              onClick={() => run("forceenter", { pair }, `entrar em ${pair}`)}
              type="button"
            >
              <Zap size={14} /> entrar
            </button>
          </div>
          <dl className="facts">
            <div>
              <dt>pares</dt>
              <dd>{(bot.pairs || []).map(pairName).join(" · ") || "—"}</dd>
            </div>
            <div>
              <dt>stoploss</dt>
              <dd>{pct((bot.stoploss || 0) * 100)}</dd>
            </div>
            <div>
              <dt>próxima vela</dt>
              <dd>
                {nextClose
                  ? `${nextClose.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}${minutesToNext !== null ? ` (${minutesToNext} min)` : ""}`
                  : "—"}
              </dd>
            </div>
          </dl>
          </section>
        </div>

        <section className="panel positions-panel">
          <div className="panel-head">
            <div>
              <h2>Posições abertas</h2>
              <p className="muted small">resultado não realizado, atualizado a cada {REFRESH_MS / 1000}s</p>
            </div>
            <div className="head-right">
              <span className={`pill ${openOrders.length ? "pill-warn" : "pill-neutral"}`}>
                {openOrders.length} ordem(ns) aberta(s)
              </span>
              {open.length > 0 && (
                <button
                  className="btn btn-ghost btn-sm"
                  onClick={() =>
                  setConfirm({
                    title: "Sair de todas as posições?",
                    body: `Serão enviadas ${open.length} ordem(ns) de saída a mercado.`,
                    label: "sair de todas",
                    action: () => run("forceexit", { tradeid: "all" }, "sair de todas"),
                  })
                }
                type="button"
              >
                  sair de todas
                </button>
              )}
            </div>
          </div>
          <OpenPositions trades={open} onExit={exitTrade} busyId={busyId} bot={bot} />
          <div className="subhead">
            <span>Ordens abertas</span>
            <span className="muted small">pendentes na exchange, aguardando execução</span>
          </div>
          <OpenOrders orders={openOrders} />
        </section>

        <section className="panel chart-panel">
          <div className="panel-head">
            <div>
              <h2>Curva de resultado</h2>
              <p className="muted small">acumulado por dia (últimos 30)</p>
            </div>
            <strong className={sign(profit.all_abs)}>{usd(profit.all_abs)}</strong>
          </div>
          <EquityChart points={data?.equity || []} />
        </section>

        <div className="span-12">
          <ClosedTrades trades={closed} />
        </div>
      </main>

      <footer className="foot">
        <span>
          freqtrade {bot.version || ""} · {live ? "conta real" : "dry-run"} · tempo real
        </span>
        <span>{data?.ts ? `dados de ${dateTime(data.ts)}` : ""}</span>
      </footer>

      <PasswordModal
        open={passwordOpen}
        onClose={() => setPasswordOpen(false)}
        onChanged={() => push("ok", "senha do painel alterada com sucesso")}
      />

      <AccountModal
        open={accountOpen}
        onClose={() => setAccountOpen(false)}
        onUpdated={(user) => setCurrentUser((prev) => ({ ...(prev || {}), ...user }))}
        push={push}
      />

      <MaxOpenTradesModal
        open={maxTradesOpen}
        onClose={() => setMaxTradesOpen(false)}
        current={bot.max_open_trades ?? currentUser?.max_open_trades ?? 3}
        onSaved={(user) => {
          setCurrentUser((prev) => ({ ...(prev || {}), ...user }));
          setTimeout(reload, 2500);
        }}
        push={push}
      />

      <UsersModal
        open={usersOpen}
        onClose={() => setUsersOpen(false)}
        me={currentUser}
        push={push}
      />

      <Confirm
        open={Boolean(confirm)}
        title={confirm?.title}
        body={confirm?.body}
        confirmLabel={confirm?.label}
        busy={Boolean(busy)}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          const action = confirm?.action;
          setConfirm(null);
          action?.();
        }}
      />

      <div className="toasts">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.kind === "err" ? "toast-err" : "toast-ok"}`}>
            {t.kind === "err" ? <TriangleAlert size={14} /> : <CheckCircle2 size={14} />}
            <span>{t.text}</span>
            <button onClick={() => dismiss(t.id)} aria-label="fechar" type="button">
              <X size={12} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function App() {
  const path = window.location.pathname.replace(/\/+$/, "");
  if (path === "/reset-password") return <ResetPassword />;
  return <DashboardApp />;
}
