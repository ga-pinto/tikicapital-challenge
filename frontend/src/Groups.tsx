import { ArrowRight, ChevronRight, Plus, ReceiptText, RefreshCw, UserPlus, Users } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api, errorMessage, formatMoney, MAX_CENTS, parseAmount } from './api'
import type { User } from './api'
import Modal from './Modal'
import './Groups.css'

type Group = {
  id: number
  name: string
  description: string | null
  created_by: number
}

type GroupSummary = Group & { member_count: number }
type Member = User & { net_cents: string }
type Split = { user_id: number; amount_cents: number }
type Expense = {
  id: number
  description: string
  total_cents: number
  paid_by_user_id: number
  created_at: string
  splits: Split[]
}
type Settlement = { from_user_id: number; to_user_id: number; amount_cents: string }
type GroupDetail = Group & { members: Member[]; expenses: Expense[]; settlements: Settlement[] }
type DetailRequest = { id: number; data?: GroupDetail; error?: string }
type Intent =
  | { kind: 'create' }
  | { kind: 'member' }
  | { kind: 'expense' }
  | { kind: 'settle'; recipientId: number; amount: number; recipientName: string }

const expenseDate = new Intl.DateTimeFormat('es-CO', { dateStyle: 'medium' })

function memberLabel(count: number) {
  return count === 1 ? '1 participante' : `${count} participantes`
}

function initials(name: string) {
  return name.trim().split(/\s+/).slice(0, 2).map((word) => word[0]?.toUpperCase()).join('')
}

function Submit({ busy, label, error }: { busy: boolean; label: string; error: string }) {
  return (
    <>
      {error && <p role="alert" className="error">{error}</p>}
      <button className="button primary groups-submit" type="submit" disabled={busy}>
        {busy ? 'Guardando…' : label}
      </button>
    </>
  )
}

function ExpenseForm({ members, busy, error, submit }: {
  members: Member[]
  busy: boolean
  error: string
  submit: (readBody: () => unknown) => void
}) {
  const [mode, setMode] = useState<'equal' | 'custom'>('equal')
  const [selectedIds, setSelectedIds] = useState(() => members.map((member) => member.id))
  const [amounts, setAmounts] = useState<Record<number, string>>({})
  const [total, setTotal] = useState('')

  function readSplits(): Split[] {
    return selectedIds.map((id) => ({
      user_id: id,
      amount_cents: parseAmount(amounts[id] ?? '0', true),
    }))
  }

  let allocation: { assigned: bigint; total: number } | undefined
  if (mode === 'custom') {
    try {
      const assigned = readSplits().reduce((sum, split) => sum + BigInt(split.amount_cents), 0n)
      allocation = { assigned, total: parseAmount(total) }
    } catch {
      // Mostrar el total asignado una vez que los importes sean válidos.
    }
  }

  function submitExpense(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    submit(() => {
      const description = String(form.get('description') ?? '').trim()
      const totalCents = parseAmount(total)
      if (selectedIds.length === 0) throw new Error('Selecciona al menos un participante.')
      const base = { description, total_cents: totalCents }
      if (mode === 'equal') return { ...base, mode, participant_ids: selectedIds }
      const splits = readSplits()
      const assigned = splits.reduce((sum, split) => sum + BigInt(split.amount_cents), 0n)
      if (assigned !== BigInt(totalCents)) throw new Error('Las cuotas deben sumar el importe total.')
      return { ...base, mode, splits }
    })
  }

  return (
    <form className="groups-form" onSubmit={submitExpense}>
      <label className="field">
        <span>Concepto</span>
        <input name="description" placeholder="Ej. Cena del viernes" maxLength={160} required />
      </label>
      <label className="field">
        <span>Importe total</span>
        <input inputMode="decimal" placeholder="0,00" value={total}
          onChange={(event) => setTotal(event.target.value)} required />
      </label>
      <fieldset className="groups-mode">
        <legend>Tipo de reparto</legend>
        <div className="groups-mode-options">
          <label><input type="radio" name="mode" value="equal" checked={mode === 'equal'}
            onChange={() => setMode('equal')} /> En partes iguales</label>
          <label><input type="radio" name="mode" value="custom" checked={mode === 'custom'}
            onChange={() => setMode('custom')} /> Montos específicos</label>
        </div>
      </fieldset>
      <fieldset className="groups-participants">
        <legend>Participantes del gasto</legend>
        {members.map((member) => (
          <div className="groups-participant" key={member.id}>
            <label><input type="checkbox" checked={selectedIds.includes(member.id)}
              onChange={(event) => {
                const checked = event.target.checked
                setSelectedIds((ids) => checked ? [...ids, member.id] : ids.filter((id) => id !== member.id))
              }} /> <span>{member.full_name}</span></label>
            {mode === 'custom' && selectedIds.includes(member.id) && (
              <input className="groups-share-input" aria-label={`Cuota de ${member.full_name}`}
                inputMode="decimal" value={amounts[member.id] ?? '0'} onChange={(event) => {
                  const value = event.target.value
                  setAmounts((previous) => ({ ...previous, [member.id]: value }))
                }} required />
            )}
          </div>
        ))}
      </fieldset>
      {allocation && (
        <p className="groups-allocation" aria-live="polite">
          {formatMoney(allocation.assigned)} de {formatMoney(allocation.total)} asignados
        </p>
      )}
      <Submit busy={busy} error={error} label="Guardar gasto" />
    </form>
  )
}

export default function Groups({ token, user }: { token: string; user: User }) {
  const [groups, setGroups] = useState<GroupSummary[] | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [detailRequest, setDetailRequest] = useState<DetailRequest | null>(null)
  const [revision, setRevision] = useState(0)
  const [listError, setListError] = useState('')
  const [intent, setIntent] = useState<Intent | null>(null)
  const [actionError, setActionError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let active = true
    api<GroupSummary[]>('/groups', { token }).then((result) => {
      if (!active) return
      setGroups(result)
      setListError('')
      setSelectedId((id) => result.some((group) => group.id === id) ? id : result[0]?.id ?? null)
    }).catch((error: unknown) => {
      if (active) setListError(errorMessage(error))
    })
    return () => { active = false }
  }, [revision, token])

  useEffect(() => {
    if (selectedId === null) return
    let active = true
    api<GroupDetail>(`/groups/${selectedId}`, { token }).then((data) => {
      if (active) setDetailRequest({ id: selectedId, data })
    }).catch((error: unknown) => {
      if (active) setDetailRequest({ id: selectedId, error: errorMessage(error) })
    })
    return () => { active = false }
  }, [revision, selectedId, token])

  const activeDetail = detailRequest?.id === selectedId ? detailRequest : undefined
  const detail = activeDetail?.data
  const names = new Map(detail?.members.map((member) => [member.id, member.full_name]))
  const nameOf = (id: number) => names.get(id) ?? 'Participante'

  function open(nextIntent: Intent) {
    setActionError('')
    setNotice('')
    setIntent(nextIntent)
  }

  function close() {
    if (!busy) setIntent(null)
  }

  function reload() {
    setDetailRequest(null)
    setListError('')
    setRevision((previous) => previous + 1)
  }

  async function save(path: string, readBody: () => unknown, message: string, settlement = false) {
    if (busy) return
    setBusy(true)
    setActionError('')
    try {
      const options = {
        token, method: 'POST', body: readBody(), idempotent: settlement,
      }
      if (path === '/groups') {
        const created = await api<GroupSummary>(path, options)
        setSelectedId(created.id)
      } else {
        await api(path, options)
      }
      setIntent(null)
      setNotice(message)
      reload()
    } catch (error) {
      setActionError(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="groups-view" aria-labelledby="groups-title">
      <div className="groups-view-header">
        <h1 id="groups-title">Grupos</h1>
        <button className="button primary" onClick={() => open({ kind: 'create' })}>
          <Plus size={18} aria-hidden="true" /> Crear grupo
        </button>
      </div>
      {notice && <p role="status" className="groups-notice">{notice}</p>}
      {listError && (
        <div className="groups-load-error">
          <p role="alert" className="error">{listError}</p>
          <button className="button secondary" onClick={reload}><RefreshCw size={16} /> Volver a cargar</button>
        </div>
      )}
      {!groups && !listError && <p className="muted" role="status">Cargando grupos…</p>}
      {groups?.length === 0 && (
        <div className="panel groups-empty">
          <span className="groups-heading-icon"><Users size={24} aria-hidden="true" /></span>
          <h2>Tu primer grupo compartido</h2>
          <p className="muted">Crea un grupo para dividir gastos con otras personas.</p>
        </div>
      )}
      {!!groups?.length && (
        <div className="groups-layout">
          <nav className="panel groups-list" aria-label="Tus grupos">
            <h2>Tus grupos</h2>
            {groups.map((group) => (
              <button className="groups-list-button" aria-current={group.id === selectedId ? 'true' : undefined}
                key={group.id} onClick={() => {
                  setNotice('')
                  setSelectedId(group.id)
                }}>
                <span className="groups-icon" aria-hidden="true"><Users size={18} /></span>
                <span className="groups-list-label"><strong>{group.name}</strong>
                  <small>{memberLabel(group.member_count)}</small></span>
                <ChevronRight size={16} aria-hidden="true" />
              </button>
            ))}
          </nav>
          {!activeDetail && <p className="muted" role="status">Cargando grupo…</p>}
          {activeDetail?.error && (
            <div className="panel groups-load-error">
              <p role="alert" className="error">{activeDetail.error}</p>
              <button className="button secondary" onClick={reload}><RefreshCw size={16} /> Volver a cargar</button>
            </div>
          )}
          {detail && (
            <div className="groups-content">
              <header className="panel groups-detail-header">
                <div className="groups-group-heading">
                  <span className="groups-heading-icon" aria-hidden="true"><Users size={22} /></span>
                  <div><h2>{detail.name}</h2>{detail.description && <p className="muted">{detail.description}</p>}</div>
                </div>
                <div className="groups-actions">
                  {detail.created_by === user.id && (
                    <button className="button secondary" onClick={() => open({ kind: 'member' })}>
                      <UserPlus size={16} aria-hidden="true" /> Añadir participante
                    </button>
                  )}
                  <button className="button primary" onClick={() => open({ kind: 'expense' })}>
                    <Plus size={16} aria-hidden="true" /> Registrar gasto
                  </button>
                </div>
              </header>
              <div className="groups-boards">
                <section className="panel groups-expenses" aria-labelledby="groups-expenses-title">
                  <h3 id="groups-expenses-title">Gastos del grupo</h3>
                  {detail.expenses.length === 0 && (
                    <p className="muted groups-card-empty">Los gastos registrados aparecerán aquí.</p>
                  )}
                  {detail.expenses.map((expense) => (
                    <details className="groups-expense" key={expense.id}>
                      <summary>
                        <span className="groups-icon" aria-hidden="true"><ReceiptText size={18} /></span>
                        <span className="groups-expense-summary"><strong>{expense.description}</strong>
                          <small>{nameOf(expense.paid_by_user_id)} pagó · {expenseDate.format(new Date(expense.created_at))}</small></span>
                        <strong className="groups-expense-amount">{formatMoney(expense.total_cents)}</strong>
                        <ChevronRight className="groups-expense-chevron" size={16} aria-hidden="true" />
                      </summary>
                      <ul className="groups-splits" aria-label="Cuotas del gasto">
                        {expense.splits.map((split) => (
                          <li key={split.user_id}><span>{nameOf(split.user_id)}</span><strong>{formatMoney(split.amount_cents)}</strong></li>
                        ))}
                      </ul>
                    </details>
                  ))}
                </section>
                <div className="groups-side-boards">
                  <section className="panel groups-balances" aria-labelledby="groups-balances-title">
                    <h3 id="groups-balances-title">Balances netos</h3>
                    <ul className="groups-balance-list">
                      {detail.members.map((member) => {
                        const net = BigInt(member.net_cents)
                        return (
                          <li key={member.id}>
                            <span className="groups-avatar" aria-hidden="true">{initials(member.full_name)}</span>
                            <span className="groups-balance-person"><strong>{member.full_name}</strong>
                              <small>{member.id === user.id ? 'Tú' : member.email}</small></span>
                            <span className={`groups-net ${net > 0n ? 'groups-credit' : net < 0n ? 'groups-debit' : ''}`}>
                              <strong>{formatMoney(net < 0n ? -net : net)}</strong>
                              <small>{net > 0n ? 'Por recibir' : net < 0n ? 'Por pagar' : 'Al día'}</small>
                            </span>
                          </li>
                        )
                      })}
                    </ul>
                  </section>
                  <section className="panel groups-settlements" aria-labelledby="groups-settlements-title">
                    <h3 id="groups-settlements-title">Pagos sugeridos</h3>
                    {detail.settlements.length === 0 && <p className="muted groups-card-empty">No hay deudas pendientes.</p>}
                    {detail.settlements.map((settlement) => {
                      const suggested = BigInt(settlement.amount_cents)
                      const payable = suggested > BigInt(MAX_CENTS) ? MAX_CENTS : Number(suggested)
                      return (
                        <div className="groups-settlement" key={`${settlement.from_user_id}-${settlement.to_user_id}`}>
                          <div className="groups-settlement-parties">
                            <span>{settlement.from_user_id === user.id ? 'Tú' : nameOf(settlement.from_user_id)}</span>
                            <ArrowRight size={14} aria-hidden="true" />
                            <span>{settlement.to_user_id === user.id ? 'Tú' : nameOf(settlement.to_user_id)}</span>
                          </div>
                          <div className="groups-settlement-value">
                            <strong>{formatMoney(suggested)}</strong>
                            {settlement.from_user_id === user.id && (
                              <button className="button secondary" onClick={() => open({
                                kind: 'settle', recipientId: settlement.to_user_id,
                                recipientName: nameOf(settlement.to_user_id), amount: payable,
                              })}>{suggested > BigInt(MAX_CENTS) ? 'Liquidar parte' : 'Liquidar'}</button>
                            )}
                          </div>
                        </div>
                      )
                    })}
                  </section>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
      {intent?.kind === 'create' && (
        <Modal title="Crear grupo" onClose={close}>
          <form className="groups-form" onSubmit={(event) => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            void save('/groups', () => ({ name: form.get('name'), description: form.get('description') }), 'Grupo creado.')
          }}>
            <label className="field"><span>Nombre del grupo</span><input name="name" maxLength={100} placeholder="Ej. Viaje a Medellín" required /></label>
            <label className="field"><span>Descripción (opcional)</span><textarea name="description" maxLength={240} rows={3} /></label>
            <Submit busy={busy} error={actionError} label="Crear grupo" />
          </form>
        </Modal>
      )}
      {intent?.kind === 'member' && detail && (
        <Modal title="Añadir participante" onClose={close}>
          <form className="groups-form" onSubmit={(event) => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            void save(`/groups/${detail.id}/members`, () => ({ email: form.get('email') }), 'Participante añadido.')
          }}>
            <label className="field"><span>Correo electrónico</span><input type="email" name="email" maxLength={320} autoComplete="off" required /></label>
            <Submit busy={busy} error={actionError} label="Añadir" />
          </form>
        </Modal>
      )}
      {intent?.kind === 'expense' && detail && (
        <Modal title="Registrar gasto" onClose={close}>
          <ExpenseForm members={detail.members} busy={busy} error={actionError} submit={(readBody) => {
            void save(`/groups/${detail.id}/expenses`, readBody, 'Gasto registrado.')
          }} />
        </Modal>
      )}
      {intent?.kind === 'settle' && detail && (
        <Modal title="Liquidar deuda" onClose={close}>
          <form className="groups-form" onSubmit={(event) => {
            event.preventDefault()
            void save(`/groups/${detail.id}/settlements`, () => ({
              recipient_id: intent.recipientId, amount_cents: intent.amount,
            }), 'Pago registrado en el grupo y en tu historial.', true)
          }}>
            <p className="groups-confirmation">Enviarás <strong>{formatMoney(intent.amount)}</strong> a <strong>{intent.recipientName}</strong> desde tu billetera.</p>
            <Submit busy={busy} error={actionError} label="Confirmar pago" />
          </form>
        </Modal>
      )}
    </section>
  )
}
