import { ArrowDownLeft, ArrowUpRight, History, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, formatMoney } from "./api";
import Modal from "./Modal";
import "./WalletHistory.css";

export type Movement = {
  id: number;
  reference_code: string;
  type: "DEPOSIT" | "TRANSFER" | "GROUP_SETTLEMENT";
  amount_cents: number;
  direction: "IN" | "OUT";
  counterparty_email: string | null;
  context_note: string | null;
  group_id: number | null;
  created_at: string;
};

export type HistoryPage = { items: Movement[]; next_before_id: number | null };
type HistoryError = { message: string; beforeId: number | null };

const dateFormat = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "short", year: "numeric" });

function movementTitle(movement: Movement): string {
  if (movement.type === "DEPOSIT") return "Recarga de saldo";
  if (movement.type === "GROUP_SETTLEMENT") return "Liquidación de grupo";
  return movement.direction === "OUT" ? "Transferencia enviada" : "Transferencia recibida";
}

export function MovementList({ items }: { items: Movement[] }) {
  return (
    <ul className="movement-list">
      {items.map((movement) => {
        const incoming = movement.direction === "IN";
        const details = [movement.context_note, movement.counterparty_email].filter(Boolean).join(" · ");
        return (
          <li key={movement.id} className="movement">
            <span className={`movement-icon ${incoming ? "incoming" : "outgoing"}`} aria-hidden="true">
              {incoming ? <ArrowDownLeft size={19} /> : <ArrowUpRight size={19} />}
            </span>
            <div className="movement-description">
              <strong>{movementTitle(movement)}</strong>
              {details && <span>{details}</span>}
            </div>
            <div className={incoming ? "movement-value positive" : "movement-value"}>
              <strong>{incoming ? "+" : "−"}{formatMoney(movement.amount_cents)}</strong>
              <time dateTime={movement.created_at}>{dateFormat.format(new Date(movement.created_at))}</time>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export default function WalletHistory({ token, onClose }: { token: string; onClose: () => void }) {
  const [history, setHistory] = useState<HistoryPage | null>(null);
  const [pending, setPending] = useState<"latest" | "older" | null>("latest");
  const [error, setError] = useState<HistoryError | null>(null);
  const request = useRef<symbol | null>(null);
  const scroll = useRef<HTMLDivElement>(null);

  const load = useCallback(async (beforeId: number | null) => {
    if (request.current !== null) return;
    const id = Symbol();
    request.current = id;
    setPending(beforeId === null ? "latest" : "older");
    setError(null);
    const cursor = beforeId === null ? "" : `&before_id=${beforeId}`;

    try {
      const page = await api<HistoryPage>(`/accounts/me/transactions?limit=30${cursor}`, { token });
      if (request.current !== id) return;
      if (beforeId === null) {
        setHistory(page);
        if (scroll.current) scroll.current.scrollTop = 0;
      } else {
        setHistory((current) => {
          if (!current || current.next_before_id !== beforeId) return current;
          const items = new Map(current.items.map((item) => [item.id, item]));
          for (const item of page.items) items.set(item.id, item);
          return { items: [...items.values()], next_before_id: page.next_before_id };
        });
      }
    } catch (failure) {
      if (request.current === id) setError({ message: errorMessage(failure), beforeId });
    } finally {
      if (request.current === id) {
        request.current = null;
        setPending(null);
      }
    }
  }, [token]);

  useEffect(() => {
    void load(null);
    return () => { request.current = null; };
  }, [load]);

  const items = history?.items ?? [];
  const cursor = history?.next_before_id ?? null;
  const ready = pending === null;

  return (
    <Modal title="Todos los movimientos" onClose={onClose} className="wallet-history-dialog">
      <div className="wallet-history-toolbar">
        <p className="muted" role="status">
          {pending === "latest" ? "Cargando movimientos…" :
            pending === "older" ? "Cargando movimientos anteriores…" :
            items.length === 1 ? "1 movimiento cargado" :
            items.length > 1 ? `${items.length} movimientos cargados` : ""}
        </p>
        <button className="button secondary" type="button" onClick={() => void load(null)} disabled={!ready}>
          <RefreshCw size={16} aria-hidden="true" /> Actualizar movimientos
        </button>
      </div>
      {error && (
        <div className="wallet-history-error">
          <p className="error" role="alert">{error.message}</p>
          <button className="button secondary" type="button" onClick={() => void load(error.beforeId)}>
            Reintentar
          </button>
        </div>
      )}
      <div className="wallet-history-scroll" tabIndex={0} role="region" aria-label="Historial de la billetera" ref={scroll}>
        {items.length > 0 ? <MovementList items={items} /> : history && ready && !error && (
          <div className="empty-history">
            <span aria-hidden="true"><History size={23} /></span>
            <strong>Aún no tienes movimientos</strong>
            <p>Tu primera recarga o transferencia aparecerá aquí.</p>
          </div>
        )}
        {cursor !== null && (error === null || error.beforeId === null) && (
          <div className="history-footer">
            <button className="button secondary" type="button" onClick={() => void load(cursor)} disabled={!ready}>
              Cargar movimientos anteriores
            </button>
          </div>
        )}
      </div>
    </Modal>
  );
}
