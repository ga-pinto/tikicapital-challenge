import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  ArrowRight, ArrowUpRight, Eye, EyeOff, History, Plus, RefreshCw, Users, Wallet as WalletIcon,
} from "lucide-react";

import { api, errorMessage, formatMoney, parseAmount, type User } from "./api";
import Modal from "./Modal";
import WalletHistory, { MovementList, type HistoryPage, type Movement } from "./WalletHistory";

type Account = { id: number; balance_cents: number; updated_at: string };
type Action = "deposit" | "transfer";
const WALLET_REFRESH_INTERVAL = 5_000;

function MovementForm({ action, token, onClose, onDone }: {
  action: Action;
  token: string;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const isDeposit = action === "deposit";
  const title = isDeposit ? "Recargar saldo" : "Enviar dinero";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const amount_cents = parseAmount(String(data.get("amount")));
      const note = String(data.get("note") ?? "").trim() || null;
      const body = { amount_cents, context_note: note };
      await api(isDeposit ? "/accounts/deposits" : "/transfers", {
        token,
        idempotent: true,
        body: isDeposit ? body : { ...body, recipient_email: String(data.get("recipient")).trim() },
      });
      onDone(isDeposit ? "Recarga completada." : "Transferencia completada.");
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={title} onClose={() => { if (!busy) onClose(); }}>
      {isDeposit && <p className="muted">Agrega saldo simulado a tu billetera.</p>}
      <form className="stack" onSubmit={submit}>
        {!isDeposit && (
          <label className="field">
            Correo del destinatario
            <input name="recipient" type="email" placeholder="persona@correo.com" required />
          </label>
        )}
        <label className="field">
          Monto en pesos
          <input name="amount" inputMode="decimal" placeholder="0,00" maxLength={16} required />
        </label>
        <label className="field">
          Nota <span className="field-option">opcional</span>
          <input name="note" maxLength={240} placeholder={isDeposit ? "Ej. Para el fin de semana" : "Ej. Almuerzo"} />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="button primary" type="submit" disabled={busy}>
          {busy ? "Procesando…" : title}
        </button>
      </form>
    </Modal>
  );
}

export default function Wallet({ token, user, openGroups, openGoogleLink }: {
  token: string;
  user: User;
  openGroups: () => void;
  openGoogleLink?: () => void;
}) {
  const [account, setAccount] = useState<Account | null>(null);
  const [items, setItems] = useState<Movement[]>([]);
  const [hidden, setHidden] = useState(false);
  const [action, setAction] = useState<Action | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const activeRefresh = useRef({ version: 0, pending: false });

  const refreshWallet = useCallback(async (showProgress: boolean) => {
    const refresh = activeRefresh.current;
    if (!showProgress && refresh.pending) return;
    // Una lectura iniciada después de confirmar un pago tiene prioridad.
    const version = ++refresh.version;
    refresh.pending = true;
    if (showProgress) {
      setLoading(true);
      setError("");
    }
    try {
      const [balance, history] = await Promise.all([
        api<Account>("/accounts/me", { token }),
        api<HistoryPage>("/accounts/me/transactions?limit=5", { token }),
      ]);
      if (version === refresh.version) {
        setAccount(balance);
        setItems(history.items);
        setError("");
      }
    } catch (failure) {
      if (showProgress && version === refresh.version) setError(errorMessage(failure));
    } finally {
      if (version === refresh.version) {
        refresh.pending = false;
        if (showProgress) setLoading(false);
      }
    }
  }, [token]);

  useEffect(() => {
    void refreshWallet(true);
    function refreshWhenVisible() {
      if (document.visibilityState === "visible") void refreshWallet(false);
    }
    const timer = window.setInterval(refreshWhenVisible, WALLET_REFRESH_INTERVAL);
    window.addEventListener("focus", refreshWhenVisible);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      activeRefresh.current.version += 1;
      activeRefresh.current.pending = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", refreshWhenVisible);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [refreshWallet]);

  function complete(message: string) {
    setAction(null);
    setStatus(message);
    void refreshWallet(true);
  }

  const firstName = user.full_name.split(/\s+/)[0];
  return (
    <div className="wallet-page">
      <header className={openGoogleLink ? "page-title google-wallet-heading" : "page-title"}>
        <div>
          <h1>Hola, {firstName}</h1>
          <p>Consulta tu saldo y mueve tu dinero desde un solo lugar.</p>
        </div>
        {openGoogleLink && <button className="button secondary" type="button" onClick={openGoogleLink}>Vincular Google</button>}
      </header>

      <div className="wallet-grid">
        <section className="balance-card" aria-label="Resumen de saldo">
          <div className="balance-top">
            <span className="balance-icon"><WalletIcon size={19} /></span>
            <span>Billetera personal</span>
          </div>
          <div className="balance-value">
            <div className="balance-label">
              Saldo disponible
              <button
                className="balance-visibility" type="button"
                aria-label={hidden ? "Mostrar saldo" : "Ocultar saldo"}
                onClick={() => setHidden(!hidden)}
              >
                {hidden ? <EyeOff size={17} /> : <Eye size={17} />}
              </button>
            </div>
            <strong aria-live="polite">{hidden ? "••••••" : account ? formatMoney(account.balance_cents) : "—"}</strong>
          </div>
          <span className="balance-currency">COP</span>
        </section>

        <section className="panel quick-actions" aria-labelledby="quick-title">
          <h2 id="quick-title">Acciones rápidas</h2>
          <button type="button" className="quick-action" onClick={() => setAction("deposit")}>
            <span className="action-icon mint"><Plus size={20} /></span>
            <span><strong>Recargar saldo</strong><small>Agrega saldo simulado</small></span>
            <ArrowRight size={16} className="quick-arrow" />
          </button>
          <button type="button" className="quick-action" onClick={() => setAction("transfer")}>
            <span className="action-icon blue"><ArrowUpRight size={20} /></span>
            <span><strong>Enviar dinero</strong><small>Transfiere a otra billetera</small></span>
            <ArrowRight size={16} className="quick-arrow" />
          </button>
          <button type="button" className="quick-action" onClick={openGroups}>
            <span className="action-icon violet"><Users size={19} /></span>
            <span><strong>Dividir gastos</strong><small>Organiza cuentas en grupo</small></span>
            <ArrowRight size={16} className="quick-arrow" />
          </button>
        </section>
      </div>

      {status && <p className="notice" role="status">{status}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <section className="panel history" aria-labelledby="history-title" aria-busy={loading}>
        <header className="history-head">
          <div>
            <h2 id="history-title">Movimientos</h2>
            <p>Últimos movimientos de tu billetera.</p>
          </div>
          <button
            className="button secondary history-refresh" type="button"
            aria-label="Actualizar saldo y movimientos" disabled={loading}
            onClick={() => { void refreshWallet(true); }}
          >
            <RefreshCw size={17} aria-hidden="true" />
            {loading ? "Actualizando…" : "Actualizar"}
          </button>
        </header>
        {items.length > 0 ? (
          <MovementList items={items} />
        ) : (
          <div className="empty-history">
            <span><History size={23} /></span>
            <strong>{loading ? "Cargando movimientos…" : error ? "Historial no disponible" : "Aún no tienes movimientos"}</strong>
            {!loading && !error && <p>Tu primera recarga o transferencia aparecerá aquí.</p>}
          </div>
        )}
        <div className="history-footer">
          <button className="button secondary" type="button" onClick={() => setHistoryOpen(true)}>
            Ver todos los movimientos <ArrowRight size={16} aria-hidden="true" />
          </button>
        </div>
      </section>

      {action && <MovementForm action={action} token={token} onClose={() => setAction(null)} onDone={complete} />}
      {historyOpen && <WalletHistory token={token} onClose={() => setHistoryOpen(false)} />}
    </div>
  );
}
