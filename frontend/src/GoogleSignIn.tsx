import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, errorMessage } from "./api";
import Modal from "./Modal";
import "./GoogleSignIn.css";

type GoogleIdentity = {
  initialize: (options: {
    client_id: string;
    nonce: string;
    callback: (response: { credential?: string }) => void;
    ux_mode: "popup";
    auto_select: false;
  }) => void;
  renderButton: (element: HTMLElement, options: {
    type: "standard";
    theme: "outline";
    size: "large";
    text: "continue_with";
    shape: "rectangular";
    logo_alignment: "left";
    locale: "es";
    width: number;
  }) => void;
};

declare global {
  interface Window {
    google?: { accounts?: { id?: GoogleIdentity } };
  }
}

const SDK_URL = "https://accounts.google.com/gsi/client";
let sdkRequest: Promise<GoogleIdentity> | undefined;
let lastChallenge: Promise<unknown> = Promise.resolve();

function loadIdentity(): Promise<GoogleIdentity> {
  const loaded = window.google?.accounts?.id;
  if (loaded) return Promise.resolve(loaded);

  if (!sdkRequest) {
    sdkRequest = new Promise<GoogleIdentity>((resolve, reject) => {
      const script = document.createElement("script");
      const timer = window.setTimeout(unavailable, 12_000);
      function unavailable() {
        window.clearTimeout(timer);
        script.remove();
        reject(new Error("No se pudo cargar el acceso con Google."));
      }
      script.src = SDK_URL;
      script.async = true;
      script.onerror = unavailable;
      script.onload = () => {
        const identity = window.google?.accounts?.id;
        if (!identity) { unavailable(); return; }
        window.clearTimeout(timer);
        resolve(identity);
      };
      document.head.append(script);
    }).catch((failure: unknown) => {
      sdkRequest = undefined;
      throw failure;
    });
  }
  return sdkRequest;
}

function getChallenge(active: () => boolean, token?: string) {
  // El navegador guarda una cookie de desafío. Esperar la respuesta anterior
  // evita que un intento cerrado en esta pestaña reemplace una cookie nueva.
  const next = lastChallenge.then(() => active()
    ? api<{ nonce: string }>("/auth/google/challenge", { token, body: {} })
    : undefined);
  lastChallenge = next.catch(() => undefined);
  return next;
}

type GoogleButtonProps = {
  clientId: string;
  token?: string;
  disabled?: boolean;
  onCredential: (credential: string, nonce: string) => Promise<boolean>;
};

export function GoogleButton({ clientId, token, disabled = false, onCredential }: GoogleButtonProps) {
  const target = useRef<HTMLDivElement>(null);
  const latest = useRef({ disabled, onCredential });
  const [attempt, setAttempt] = useState(0);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");

  useLayoutEffect(() => {
    latest.current = { disabled, onCredential };
  }, [disabled, onCredential]);

  function retry() {
    setReady(false);
    setError("");
    setAttempt((value) => value + 1);
  }

  useEffect(() => {
    const element = target.current;
    if (!element) return;
    let active = true;
    let used = false;
    let observer: ResizeObserver | undefined;

    async function prepare(element: HTMLDivElement) {
      const sdk = await loadIdentity();
      const challenge = await getChallenge(() => active, token);
      if (!active || !challenge) return;

      sdk.initialize({
        client_id: clientId,
        nonce: challenge.nonce,
        ux_mode: "popup",
        auto_select: false,
        callback: (response) => {
          if (!active || used || !element.isConnected || latest.current.disabled) return;
          used = true;
          const { credential } = response;
          if (!credential) {
            setReady(false);
            setError("Google no devolvió una credencial. Intenta de nuevo.");
            return;
          }
          void latest.current.onCredential(credential, challenge.nonce).then((complete) => {
            if (active && !complete) retry();
          }).catch((failure: unknown) => {
            if (!active) return;
            setReady(false);
            setError(errorMessage(failure));
          });
        },
      });

      let lastWidth = 0;
      function draw() {
        const width = Math.min(400, element.clientWidth);
        if (!active || width === 0 || width === lastWidth) return;
        lastWidth = width;
        element.replaceChildren();
        sdk.renderButton(element, {
          type: "standard", theme: "outline", size: "large", text: "continue_with",
          shape: "rectangular", logo_alignment: "left", locale: "es", width,
        });
        setReady(true);
      }
      draw();
      observer = new ResizeObserver(() => {
        try { draw(); }
        catch (failure) {
          setReady(false);
          setError(errorMessage(failure));
          observer?.disconnect();
        }
      });
      observer.observe(element);
    }

    void prepare(element).catch((failure: unknown) => {
      if (!active) return;
      setReady(false);
      setError(errorMessage(failure));
    });
    return () => {
      active = false;
      observer?.disconnect();
      element.replaceChildren();
    };
  }, [attempt, clientId, token]);

  return (
    <div className="google-sign-in">
      <div ref={target} className="google-sign-in-button" inert={!ready || disabled} hidden={!!error} />
      {error ? (
        <div className="google-sign-in-feedback">
          <p className="error" role="alert">{error}</p>
          <button className="button secondary" type="button" onClick={retry} disabled={disabled}>
            Reintentar con Google
          </button>
        </div>
      ) : !ready && <p className="muted" role="status">Cargando acceso con Google…</p>}
    </div>
  );
}

export function LinkGoogle({ clientId, token, email, onClose, onLinked }: {
  clientId: string;
  token: string;
  email: string;
  onClose: () => void;
  onLinked: () => void;
}) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef(false);

  async function link(credential: string, nonce: string) {
    if (!password || request.current) return false;
    request.current = true;
    setBusy(true);
    try {
      await api<void>("/auth/google/link", { token, body: { credential, nonce, password } });
      onLinked();
      return true;
    } finally {
      request.current = false;
      setBusy(false);
    }
  }

  return (
    <Modal title="Vincular Google" onClose={() => { if (!request.current) onClose(); }}>
      <p className="muted google-link-help">Confirma la contraseña de {email} y elige la cuenta de Google que quieres vincular.</p>
      <form className="stack" onSubmit={(event) => event.preventDefault()}>
        <label className="field">
          Contraseña actual
          <input type="password" autoComplete="current-password" maxLength={128} required
            value={password} onChange={(event) => setPassword(event.target.value)} disabled={busy} />
        </label>
        <GoogleButton clientId={clientId} token={token} disabled={!password || busy} onCredential={link} />
        {busy && <p className="muted" role="status">Vinculando cuenta…</p>}
      </form>
    </Modal>
  );
}
