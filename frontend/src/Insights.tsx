import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Activity, ArrowDown, ChevronLeft, ChevronRight, Filter, ShieldCheck } from "lucide-react";

import { api, ApiError, errorMessage, formatMoney, parseAmount } from "./api";
import "./Insights.css";

const KINDS = {
  DEPOSIT: "Recarga",
  TRANSFER: "Transferencia",
  GROUP_SETTLEMENT: "Liquidación",
} as const;
type MovementType = keyof typeof KINDS;
const movementTypes = Object.keys(KINDS) as MovementType[];
const PAGE_SIZE = 20;

type Statistics = {
  count: number;
  total_amount_cents: string;
  average_ticket_cents: string | null;
};
type Breakdown = Record<MovementType, Statistics>;
type Reconciliation = {
  scope: "all_ledger";
  is_consistent: boolean;
  accounts_checked: number;
  mismatch_count: number;
  mismatches: {
    account_id: number;
    actual_balance_cents: string | null;
    expected_balance_cents: string;
  }[];
  total_account_balance_cents: string;
  total_ledger_balance_cents: string;
};
type Summary = Statistics & { by_type: Breakdown; reconciliation: Reconciliation };
type Bucket = Statistics & { bucket: string; by_type: Breakdown };
type Granularity = "day" | "hour";
type Series = { granularity: Granularity; buckets: Bucket[] };
type Movement = {
  id: number;
  reference_code: string;
  from_account_id: number | null;
  to_account_id: number;
  amount_cents: number;
  type: MovementType;
  context_note: string | null;
  group_id: number | null;
  created_at: string;
};
type Page = { items: Movement[]; next_offset: number | null };

type ReportState<T> =
  | { status: "loading" }
  | { status: "failed"; message: string; code?: number }
  | { status: "ready"; value: T };

const numberFormat = new Intl.NumberFormat("es-CO");
const dateFormat = new Intl.DateTimeFormat("es-CO", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
  hourCycle: "h23",
});
const dayFormat = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeZone: "UTC" });

function useReport<T>(path: string, token: string, refresh: number) {
  const [state, setState] = useState<{
    path: string; token: string; refresh: number; report: ReportState<T>;
  } | null>(null);

  useEffect(() => {
    let active = true;
    api<T>(path, { token }).then((value) => {
      if (active) setState({ path, token, refresh, report: { status: "ready", value } });
    }).catch((failure) => {
      if (active) {
        setState({ path, token, refresh, report: {
          status: "failed",
          message: errorMessage(failure),
          code: failure instanceof ApiError ? failure.status : undefined,
        } });
      }
    });
    return () => { active = false; };
  }, [path, token, refresh]);

  return state?.path === path && state.token === token && state.refresh === refresh
    ? state.report
    : { status: "loading" } satisfies ReportState<T>;
}

function buildFilters(form: HTMLFormElement) {
  const data = new FormData(form);
  const params = new URLSearchParams();
  const read = (name: string) => String(data.get(name) ?? "").trim();

  for (const name of ["date_from", "date_to", "type"]) {
    const value = read(name);
    if (value) params.set(name, value);
  }
  const dateFrom = read("date_from");
  const dateTo = read("date_to");
  if (dateFrom && dateTo && dateFrom > dateTo) {
    throw new Error("La fecha inicial debe ser anterior o igual a la fecha final.");
  }
  for (const name of ["hour_from", "hour_to"]) {
    const value = read(name);
    if (!value) continue;
    const hour = Number(value);
    if (!Number.isInteger(hour) || hour < 0 || hour > 23) {
      throw new Error("Elige horas enteras entre 0 y 23.");
    }
    params.set(name, String(hour));
  }
  for (const name of ["account_id", "group_id"]) {
    const value = read(name);
    if (!value) continue;
    if (!/^\d{1,19}$/.test(value) || BigInt(value) < 1n || BigInt(value) > 9223372036854775807n) {
      throw new Error("Los identificadores de cuenta y grupo deben ser enteros positivos válidos.");
    }
    params.set(name, BigInt(value).toString());
  }
  const minimum = read("amount_from");
  const maximum = read("amount_to");
  const minimumCents = minimum ? parseAmount(minimum, true) : null;
  const maximumCents = maximum ? parseAmount(maximum, true) : null;
  if (minimumCents !== null) params.set("min_amount_cents", String(minimumCents));
  if (maximumCents !== null) params.set("max_amount_cents", String(maximumCents));
  if (minimumCents !== null && maximumCents !== null && minimumCents > maximumCents) {
    throw new Error("El monto mínimo debe ser menor o igual al máximo.");
  }
  return params.toString();
}

function reportPath(endpoint: string, filters: string, options: Record<string, string> = {}) {
  const query = new URLSearchParams(filters);
  for (const [name, value] of Object.entries(options)) query.set(name, value);
  return `${endpoint}${query.size > 0 ? "?" + query : ""}`;
}

function ReportMessage({ report, label, retry }: {
  report: ReportState<unknown>; label: string; retry: () => void;
}) {
  if (report.status === "ready") return null;
  if (report.status === "loading") return <p className="insights-empty muted" role="status">Cargando {label}…</p>;
  return (
    <div className="insights-load-error">
      <p className="error" role="alert">{report.message}</p>
      <button type="button" className="button secondary" onClick={retry}>Reintentar</button>
    </div>
  );
}

function formatTicket(cents: string | null) {
  return cents === null ? "—" : formatMoney(cents);
}

function ReportCell({ label, children, heading = false, className }: {
  label: string; children: ReactNode; heading?: boolean; className?: string;
}) {
  const Cell = heading ? "th" : "td";
  return (
    <Cell role={heading ? "rowheader" : "cell"} scope={heading ? "row" : undefined} className={className}>
      <span className="insights-cell-label" aria-hidden="true">{label}</span>
      {children}
    </Cell>
  );
}

function SummaryView({ summary }: { summary: Summary }) {
  const { reconciliation } = summary;
  return (
    <>
      <section aria-label="Resumen del período" className="insights-metrics">
        <div className="panel insights-metric">
          <span>Movimientos</span>
          <strong>{numberFormat.format(summary.count)}</strong>
        </div>
        <div className="panel insights-metric">
          <span>Monto total</span>
          <strong>{formatMoney(summary.total_amount_cents)}</strong>
        </div>
        <div className="panel insights-metric">
          <span>Monto promedio</span>
          <strong>{formatTicket(summary.average_ticket_cents)}</strong>
        </div>
      </section>

      <div className="insights-overview">
        <section className="panel insights-panel" aria-labelledby="insights-types">
          <h2 id="insights-types">Resumen por tipo</h2>
          <div className="insights-table-scroll" tabIndex={0} role="region" aria-label="Estadísticas por tipo">
            <table role="table" className="insights-table insights-compact-table">
              <thead role="rowgroup">
                <tr role="row"><th role="columnheader" scope="col">Tipo</th><th role="columnheader" scope="col">Movimientos</th><th role="columnheader" scope="col">Total</th><th role="columnheader" scope="col">Promedio</th></tr>
              </thead>
              <tbody role="rowgroup">
                {movementTypes.map((kind) => {
                  const stats = summary.by_type[kind];
                  return (
                    <tr role="row" key={kind}>
                      <ReportCell label="Tipo" heading>{KINDS[kind]}</ReportCell>
                      <ReportCell label="Movimientos">{numberFormat.format(stats.count)}</ReportCell>
                      <ReportCell label="Total">{formatMoney(stats.total_amount_cents)}</ReportCell>
                      <ReportCell label="Promedio">{formatTicket(stats.average_ticket_cents)}</ReportCell>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel insights-panel insights-reconciliation" aria-labelledby="insights-reconciliation">
          <div className="insights-panel-title">
            <ShieldCheck size={19} aria-hidden="true" />
            <h2 id="insights-reconciliation">Conciliación</h2>
          </div>
          <p className="muted">Historial completo de la plataforma, sin aplicar los filtros.</p>
          <div className={reconciliation.is_consistent ? "notice" : "error"} role="status">
            {reconciliation.is_consistent
              ? "Los saldos coinciden con los movimientos."
              : `Cuentas con diferencias: ${numberFormat.format(reconciliation.mismatch_count)}`}
          </div>
          <dl className="insights-totals">
            <div><dt>Cuentas revisadas</dt><dd>{numberFormat.format(reconciliation.accounts_checked)}</dd></div>
            <div><dt>Saldo total en cuentas</dt><dd>{formatMoney(reconciliation.total_account_balance_cents)}</dd></div>
            <div><dt>Saldo total según historial</dt><dd>{formatMoney(reconciliation.total_ledger_balance_cents)}</dd></div>
          </dl>
          {reconciliation.mismatches.length > 0 && (
            <details className="insights-details">
              <summary>Ver diferencias por cuenta</summary>
              <div className="insights-table-scroll" tabIndex={0} role="region" aria-label="Diferencias de saldos">
                <table role="table" className="insights-table insights-compact-table">
                  <thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">Cuenta</th><th role="columnheader" scope="col">Actual</th><th role="columnheader" scope="col">Esperado</th></tr></thead>
                  <tbody role="rowgroup">
                    {reconciliation.mismatches.map((mismatch) => (
                      <tr role="row" key={mismatch.account_id}>
                        <ReportCell label="Cuenta" heading>#{mismatch.account_id}</ReportCell>
                        <ReportCell label="Actual">{mismatch.actual_balance_cents === null ? "Sin cuenta" : formatMoney(mismatch.actual_balance_cents)}</ReportCell>
                        <ReportCell label="Esperado">{formatMoney(mismatch.expected_balance_cents)}</ReportCell>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </section>
      </div>
    </>
  );
}

function SeriesView({ series }: { series: Series }) {
  if (!series.buckets.length) {
    return <p className="insights-empty muted">No hay movimientos en el período seleccionado.</p>;
  }
  const peak = series.buckets.reduce((max, bucket) => {
    const total = BigInt(bucket.total_amount_cents);
    return total > max ? total : max;
  }, 1n);

  return (
    <div className="insights-table-scroll insights-series-scroll" tabIndex={0} role="region" aria-label="Montos por período">
      <table role="table" className="insights-table insights-series-table">
        <thead role="rowgroup">
          <tr role="row"><th role="columnheader" scope="col">Período (UTC)</th><th role="columnheader" scope="col">Monto total</th><th role="columnheader" scope="col">Movimientos</th><th role="columnheader" scope="col">Promedio</th></tr>
        </thead>
        <tbody role="rowgroup">
          {series.buckets.map((bucket) => {
            const total = BigInt(bucket.total_amount_cents);
            const width = Number((total * 1000n) / peak) / 10;
            const formatter = series.granularity === "day" ? dayFormat : dateFormat;
            return (
              <tr role="row" key={bucket.bucket}>
                <ReportCell label="Período (UTC)" heading>
                  <time dateTime={bucket.bucket}>{formatter.format(new Date(bucket.bucket))}</time>
                </ReportCell>
                <ReportCell label="Monto total" className="insights-series-value">
                  <strong>{formatMoney(total)}</strong>
                  <span className="insights-series-track" aria-hidden="true">
                    <span style={{ width: `${width}%` }} />
                  </span>
                </ReportCell>
                <ReportCell label="Movimientos">{numberFormat.format(bucket.count)}</ReportCell>
                <ReportCell label="Promedio">{formatTicket(bucket.average_ticket_cents)}</ReportCell>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function LedgerTable({ page, offset, summaryCount, onPage }: {
  page: Page; offset: number; summaryCount: number | null; onPage: (offset: number) => void;
}) {
  if (!page.items.length && offset === 0) {
    return <p className="insights-empty muted">No hay movimientos que coincidan con los filtros.</p>;
  }

  return (
    <>
      <div className="insights-table-scroll" tabIndex={0} role="region" aria-label="Historial de la plataforma">
        <table role="table" className="insights-table insights-ledger-table">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col">Fecha y hora (UTC)</th><th role="columnheader" scope="col">Tipo</th>
              <th role="columnheader" scope="col">Origen</th><th role="columnheader" scope="col">Destino</th><th role="columnheader" scope="col">Monto</th>
              <th role="columnheader" scope="col">Grupo</th><th role="columnheader" scope="col">Referencia y contexto</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {page.items.map((movement) => (
              <tr role="row" key={movement.id}>
                <ReportCell label="Fecha y hora (UTC)">
                  <time dateTime={movement.created_at}>{dateFormat.format(new Date(movement.created_at))}</time>
                </ReportCell>
                <ReportCell label="Tipo"><span className="insights-type">{KINDS[movement.type]}</span></ReportCell>
                <ReportCell label="Origen">{movement.from_account_id === null ? "Recarga simulada" : `#${movement.from_account_id}`}</ReportCell>
                <ReportCell label="Destino">#{movement.to_account_id}</ReportCell>
                <ReportCell label="Monto" className="insights-amount">{formatMoney(movement.amount_cents)}</ReportCell>
                <ReportCell label="Grupo">{movement.group_id === null ? "—" : `#${movement.group_id}`}</ReportCell>
                <ReportCell label="Referencia y contexto">
                  <code>{movement.reference_code}</code>
                  {movement.context_note && <span className="insights-transaction-note">{movement.context_note}</span>}
                </ReportCell>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <nav className="insights-pagination" aria-label="Páginas del historial">
        <p className="muted" role="status">
          {page.items.length > 0
            ? `${numberFormat.format(offset + 1)}–${numberFormat.format(offset + page.items.length)}${summaryCount === null ? "" : ` de ${numberFormat.format(summaryCount)}`}`
            : "Esta página está vacía."}
        </p>
        <div>
          <button className="button secondary" type="button" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - PAGE_SIZE))}>
            <ChevronLeft size={16} aria-hidden="true" /> Anterior
          </button>
          <button className="button secondary" type="button" disabled={page.next_offset === null} onClick={() => {
            if (page.next_offset !== null) onPage(page.next_offset);
          }}>
            Siguiente <ChevronRight size={16} aria-hidden="true" />
          </button>
        </div>
      </nav>
    </>
  );
}

export default function Insights({ token, onForbidden }: { token: string; onForbidden: () => void }) {
  const [filters, setFilters] = useState("");
  const [filterError, setFilterError] = useState("");
  const [granularity, setGranularity] = useState<Granularity>("day");
  const [order, setOrder] = useState("desc");
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const summary = useReport<Summary>(reportPath("/admin/insights/summary", filters), token, refresh);
  const series = useReport<Series>(reportPath("/admin/insights/timeseries", filters, { granularity }), token, refresh);
  const transactions = useReport<Page>(reportPath("/admin/transactions", filters, {
    order, limit: String(PAGE_SIZE), offset: String(offset),
  }), token, refresh);

  const denied = [summary, series, transactions].some((report) =>
    report.status === "failed" && report.code === 403,
  );
  useEffect(() => {
    if (denied) onForbidden();
  }, [denied, onForbidden]);

  function retry() {
    setRefresh((value) => value + 1);
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      setFilters(buildFilters(event.currentTarget));
      setFilterError("");
      setOffset(0);
      retry();
    } catch (failure) {
      setFilterError(errorMessage(failure));
    }
  }

  if (denied) return <p className="error" role="alert">Se requiere acceso de administrador.</p>;

  return (
    <div className="insights-page">
      <header className="page-title">
        <h1>Insights</h1>
        <p>Actividad y saldos de las billeteras de la plataforma.</p>
      </header>

      <section className="panel insights-panel" aria-labelledby="insights-filters">
        <div className="insights-panel-title">
          <Filter size={18} aria-hidden="true" />
          <h2 id="insights-filters">Filtros</h2>
        </div>
        <form className="insights-filters" onSubmit={applyFilters} onReset={() => {
          setFilters("");
          setFilterError("");
          setOffset(0);
          retry();
        }}>
          <div className="insights-filter-grid">
            <label className="field">Desde (fecha UTC)<input name="date_from" type="date" max="9999-12-31" /></label>
            <label className="field">Hasta (fecha UTC)<input name="date_to" type="date" max="9999-12-31" /></label>
            <label className="field">
              <span id="insights-type-label">Tipo</span>
              <select name="type" defaultValue="" aria-labelledby="insights-type-label">
                <option value="">Todos</option>
                {movementTypes.map((kind) => <option key={kind} value={kind}>{KINDS[kind]}</option>)}
              </select>
            </label>
            <label className="field">Hora inicial (UTC)
              <input name="hour_from" type="number" min="0" max="23" step="1" placeholder="0" aria-describedby="insights-hours" />
            </label>
            <label className="field">Hora final (UTC)
              <input name="hour_to" type="number" min="0" max="23" step="1" placeholder="23" aria-describedby="insights-hours" />
            </label>
            <p id="insights-hours" className="insights-hint muted">Horas inclusivas de 0 a 23. Un intervalo de 22 a 2 cruza medianoche.</p>
          </div>
          <details className="insights-details">
            <summary>Filtros por cuenta, grupo y monto</summary>
            <div className="insights-filter-grid insights-extra-filters">
              <label className="field">ID de cuenta<input inputMode="numeric" maxLength={19} name="account_id" /></label>
              <label className="field">ID de grupo<input inputMode="numeric" maxLength={19} name="group_id" /></label>
              <label className="field">Monto mínimo (COP)<input inputMode="decimal" name="amount_from" placeholder="0,00" /></label>
              <label className="field">Monto máximo (COP)<input inputMode="decimal" name="amount_to" placeholder="0,00" /></label>
            </div>
          </details>
          {filterError && <p className="error" role="alert">{filterError}</p>}
          <div className="insights-actions">
            <button className="button primary" type="submit">Aplicar filtros</button>
            <button className="button secondary" type="reset">Limpiar</button>
          </div>
        </form>
      </section>

      {summary.status === "ready"
        ? <SummaryView summary={summary.value} />
        : <section className="panel insights-panel"><ReportMessage report={summary} label="el resumen" retry={retry} /></section>}

      <section className="panel insights-panel" aria-labelledby="insights-series" aria-busy={series.status === "loading"}>
        <header className="insights-section-head">
          <div className="insights-panel-title">
            <Activity size={19} aria-hidden="true" />
            <h2 id="insights-series">Actividad en el tiempo</h2>
          </div>
          <label className="field insights-select">
            <span id="insights-granularity-label">Agrupar por</span>
            <select aria-labelledby="insights-granularity-label" value={granularity} onChange={(event) => setGranularity(event.target.value as Granularity)}>
              <option value="day">Día</option>
              <option value="hour">Hora</option>
            </select>
          </label>
        </header>
        {series.status === "ready"
          ? <SeriesView series={series.value} />
          : <ReportMessage report={series} label="la actividad" retry={retry} />}
      </section>

      <section className="panel insights-panel" aria-labelledby="insights-ledger" aria-busy={transactions.status === "loading"}>
        <header className="insights-section-head">
          <div className="insights-panel-title">
            <ArrowDown size={18} aria-hidden="true" />
            <h2 id="insights-ledger">Movimientos de la plataforma</h2>
          </div>
          <label className="field insights-select">
            <span id="insights-order-label">Orden</span>
            <select aria-labelledby="insights-order-label" value={order} onChange={(event) => { setOrder(event.target.value); setOffset(0); }}>
              <option value="desc">Más recientes</option>
              <option value="asc">Más antiguos</option>
            </select>
          </label>
        </header>
        {transactions.status === "ready"
          ? <LedgerTable page={transactions.value} offset={offset} onPage={setOffset} summaryCount={summary.status === "ready" ? summary.value.count : null} />
          : <ReportMessage report={transactions} label="los movimientos" retry={retry} />}
      </section>
    </div>
  );
}
