import { useEffect, useState, type FormEvent } from "react";
import {
  ArrowDownLeft, ArrowRight, ArrowUpRight, Eye, EyeOff, History, Plus, Users, Wallet as WalletIcon,
} from "lucide-react";

import { api, errorMessage, formatMoney, parseAmount, type User } from "./api";
import Modal from "./Modal";

type Account = { id: number; balance_cents: number; updated_at: string };
type Movement = {
  id: number;
  type: "DEPOSIT" | "TRANSFER" | "GROUP_SETTLEMENT";
  amount_cents: number;
  direction: "IN" | "OUT";
  counterparty_email: string | null;
  context_note: string | null;
  created_at: string;
};
type Page = { items: Movement[]; next_before_id: number | null };
type Action = "deposit" | "transfer";
const dateFormat = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "short", year: "numeric" });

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

function movementTitle(movement: Movement): string {
  if (movement.type === "DEPOSIT") return "Recarga de saldo";
  if (movement.type === "GROUP_SETTLEMENT") return "Liquidación de grupo";
  return movement.direction === "OUT" ? "Transferencia enviada" : "Transferencia recibida";
}

export default function Wallet({ token, user, openGroups }: {
  token: string;
  user: User;
  openGroups: () => void;
}) {
  const [account, setAccount] = useState<Account | null>(null);
  const [items, setItems] = useState<Movement[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [action, setAction] = useState<Action | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    Promise.all([
      api<Account>("/accounts/me", { token }),
      api<Page>("/accounts/me/transactions", { token }),
    ]).then(([balance, history]) => {
      if (!active) return;
      setAccount(balance);
      setItems(history.items);
      setNextBefore(history.next_before_id);
      setError("");
    }).catch((failure) => {
      if (active) setError(errorMessage(failure));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [token, refresh]);

  async function loadMore() {
    if (nextBefore === null || loadingMore) return;
    setLoadingMore(true);
    setError("");
    try {
      const page = await api<Page>(`/accounts/me/transactions?before_id=${nextBefore}`, { token });
      setItems((current) => [...current, ...page.items]);
      setNextBefore(page.next_before_id);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setLoadingMore(false);
    }
  }

  function complete(message: string) {
    setAction(null);
    setStatus(message);
    setLoading(true);
    setRefresh((value) => value + 1);
  }

  const firstName = user.full_name.split(/\s+/)[0];
  return (
    <div className="wallet-page">
      <header className="page-title">
        <h1>Hola, {firstName}</h1>
        <p>Consulta tu saldo y mueve tu dinero desde un solo lugar.</p>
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
            <p>Recargas, transferencias y liquidaciones de tu billetera.</p>
          </div>
          <span className="history-icon"><History size={19} /></span>
        </header>
        {items.length > 0 ? (
          <ul className="movement-list">
            {items.map((movement) => (
              <li key={movement.id} className="movement">
                <span className={`movement-icon ${movement.direction === "IN" ? "incoming" : "outgoing"}`}>
                  {movement.direction === "IN" ? <ArrowDownLeft size={19} /> : <ArrowUpRight size={19} />}
                </span>
                <div className="movement-description">
                  <strong>{movementTitle(movement)}</strong>
                  {(movement.context_note || movement.counterparty_email) &&
                    <span>{[movement.context_note, movement.counterparty_email].filter(Boolean).join(" · ")}</span>}
                </div>
                <div className={`movement-value ${movement.direction === "IN" ? "positive" : ""}`}>
                  <strong>{movement.direction === "IN" ? "+" : "−"}{formatMoney(movement.amount_cents)}</strong>
                  <time dateTime={movement.created_at}>{dateFormat.format(new Date(movement.created_at))}</time>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <div className="empty-history">
            <span><History size={23} /></span>
            <strong>{loading ? "Cargando movimientos…" : error ? "Historial no disponible" : "Aún no tienes movimientos"}</strong>
            {!loading && !error && <p>Tu primera recarga o transferencia aparecerá aquí.</p>}
          </div>
        )}
        {nextBefore !== null && (
          <div className="history-footer">
            <button className="button secondary" type="button" onClick={loadMore} disabled={loadingMore || loading}>
              {loadingMore ? "Cargando…" : "Ver más movimientos"}
            </button>
          </div>
        )}
      </section>

      {action && <MovementForm action={action} token={token} onClose={() => setAction(null)} onDone={complete} />}
    </div>
  );
}
