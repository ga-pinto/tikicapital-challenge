export type User = { id: number; email: string; full_name: string; role: "USER" | "ADMIN" };
export type Session = { access_token: string; user: User };

export const MAX_CENTS = 9_000_000_000_000;
export const SESSION_EXPIRED = "tikicapital-session-expired";
const currency = new Intl.NumberFormat("es-CO", { useGrouping: true });
const inFlightKeys = new Map<string, string>();

type RequestOptions = { token?: string; body?: unknown; method?: string; idempotent?: boolean };

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message :
    error instanceof Error ? error.message : "Ocurrió un error. Intenta de nuevo.";
}

export function formatMoney(cents: bigint | number | string): string {
  const value = BigInt(cents);
  const absolute = value < 0n ? -value : value;
  const whole = currency.format(absolute / 100n);
  const fraction = (absolute % 100n).toString().padStart(2, "0");
  return `${value < 0n ? "−" : ""}$ ${whole},${fraction}`;
}

export function parseAmount(value: string, allowZero = false): number {
  const match = /^(\d{1,13})(?:[.,](\d{1,2}))?$/.exec(value.trim());
  if (!match) throw new Error("Escribe un monto con hasta dos decimales, sin separadores de miles.");
  const cents = BigInt(match[1]) * 100n + BigInt((match[2] ?? "").padEnd(2, "0"));
  if (cents > BigInt(MAX_CENTS)) throw new Error("El monto supera el límite por operación.");
  if (cents === 0n && !allowZero) throw new Error("El monto debe ser mayor a cero.");
  return Number(cents);
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  const body = options.body === undefined ? undefined : JSON.stringify(options.body);
  const method = options.method ?? (body === undefined ? "GET" : "POST");
  if (options.token) headers.set("Authorization", `Bearer ${options.token}`);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const signature = JSON.stringify([options.token, path, method, body]);
  if (options.idempotent) {
    let key = inFlightKeys.get(signature);
    if (!key) {
      key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
        byte.toString(16).padStart(2, "0")).join("");
      inFlightKeys.set(signature, key);
    }
    headers.set("Idempotency-Key", key);
  }

  let response: Response;
  try {
    response = await fetch(`/api${path}`, { method, headers, body, cache: "no-store" });
  } catch {
    throw new Error("No se pudo conectar con TikiCapital. Revisa la conexión e intenta de nuevo.");
  }
  if (response.status === 401 && options.token) {
    window.dispatchEvent(new Event(SESSION_EXPIRED));
  }
  if (!response.ok) {
    if (response.status < 500) inFlightKeys.delete(signature);
    const payload = await response.json().catch(() => null);
    const detail = payload?.detail;
    const validation = Array.isArray(detail) && detail.find(
      (item) => typeof item.msg === "string" && item.msg.includes("Escribe un correo"),
    );
    const message = typeof detail === "string" ? detail :
      validation ? "Escribe un correo electrónico válido." :
      response.status === 422 ? "Revisa que los campos estén completos y tengan el formato indicado." :
      "La operación no se pudo completar. Intenta de nuevo.";
    throw new ApiError(message, response.status);
  }
  const result = response.status === 204 ? undefined : await response.json();
  inFlightKeys.delete(signature);
  return result as T;
}
