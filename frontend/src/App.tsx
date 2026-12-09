import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowRight, ArrowUpRight, ChartNoAxesCombined, Layers3, LogOut, Users, Wallet as WalletIcon } from "lucide-react";

import {
  api, errorMessage, SESSION_EXPIRED, type Session, type User,
} from "./api";
import { GoogleButton, LinkGoogle } from "./GoogleSignIn";
import Groups from "./Groups";
import Insights from "./Insights";
import Wallet from "./Wallet";

const TOKEN_STORAGE = "tikicapital.session";
const VIEW_HASH = { wallet: "#billetera", groups: "#grupos", insights: "#insights" } as const;
type View = keyof typeof VIEW_HASH;
type LoginMethod = "password" | "google";
type GoogleLinkStatus = { linked: boolean; can_link: boolean };

function Brand() {
  return <span className="brand"><span className="brand-mark"><Layers3 size={22} /></span>TikiCapital</span>;
}

function AuthScreen({ onSession, notice, googleClientId }: {
  onSession: (session: Session) => void;
  notice: string;
  googleClientId: string | null;
}) {
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState<LoginMethod | null>(null);
  const [error, setError] = useState("");
  const request = useRef(false);

  async function authenticate(path: string, body: unknown, method: LoginMethod) {
    if (request.current) return false;
    request.current = true;
    setBusy(method);
    setError("");
    try {
      onSession(await api<Session>(path, { body }));
      return true;
    } finally {
      request.current = false;
      setBusy(null);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const credentials = {
      email: String(form.get("email")).trim(),
      password: String(form.get("password")),
    };
    try {
      await authenticate(register ? "/auth/register" : "/auth/login",
        register ? { ...credentials, full_name: String(form.get("name")).trim() } : credentials, "password");
    } catch (failure) {
      setError(errorMessage(failure));
    }
  }

  return (
    <main className="auth-screen">
      <aside className="auth-side">
        <Brand />
        <div className="auth-intro">
          <div className="auth-art" aria-hidden="true">
            <div className="auth-card auth-card-back"><Users size={20} /></div>
            <div className="auth-card auth-card-front">
              <Layers3 size={28} />
              <div><span>Billetera personal</span><ArrowUpRight size={27} /></div>
            </div>
          </div>
          <h1>Mueve tu dinero. Comparte tus gastos.</h1>
          <p>Transfiere saldo y divide lo que pagas con otras personas, desde tu billetera.</p>
        </div>
      </aside>
      <section className="auth-main" aria-labelledby="auth-title">
        <div className="auth-content">
          <h2 id="auth-title">{register ? "Crea tu cuenta" : "Inicia sesión"}</h2>
          <p className="muted auth-description">{register
            ? "Abre una billetera para enviar dinero y compartir gastos."
            : "Ingresa con tus datos para abrir tu billetera."}</p>
          {notice && !error && <p className="notice" role="status">{notice}</p>}
          <form className="stack" onSubmit={submit}>
            {register && (
              <label className="field">
                Nombre completo
                <input name="name" autoComplete="name" placeholder="Tu nombre" required maxLength={120} />
              </label>
            )}
            <label className="field">
              Correo electrónico
              <input name="email" type="email" autoComplete="email" placeholder="tu@correo.com" required maxLength={320} />
            </label>
            <label className="field">
              Contraseña
              <input
                key={String(register)}
                name="password"
                type="password"
                autoComplete={register ? "new-password" : "current-password"}
                placeholder={register ? "Mínimo 8 caracteres" : "Ingresa tu contraseña"}
                minLength={register ? 8 : 1}
                maxLength={128}
                required
              />
            </label>
            {error && <p className="error" role="alert">{error}</p>}
            <button className="button primary" type="submit" disabled={busy !== null}>
              {busy === "password" ? "Cargando…" : register ? "Crear cuenta" : "Iniciar sesión"} <ArrowRight size={17} />
            </button>
          </form>
          {!register && googleClientId && (
            <div className="auth-google">
              <GoogleButton clientId={googleClientId} disabled={busy !== null}
                onCredential={(credential, nonce) => authenticate("/auth/google/login", { credential, nonce }, "google")} />
              {busy === "google" && <p className="muted google-sign-in-progress" role="status">Verificando acceso con Google…</p>}
            </div>
          )}
          <div className="auth-switch">
            {register ? "¿Ya tienes una cuenta?" : "¿Todavía no tienes cuenta?"}
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => { if (!request.current) { setRegister(!register); setError(""); } }}
            >{register ? "Inicia sesión" : "Crear cuenta"}</button>
          </div>
        </div>
      </section>
    </main>
  );
}

function activeView(): View {
  if (location.hash === VIEW_HASH.groups) return "groups";
  if (location.hash === VIEW_HASH.insights) return "insights";
  return "wallet";
}

export default function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_STORAGE) ?? "");
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState<View>(activeView);
  const [notice, setNotice] = useState("");
  const [sessionError, setSessionError] = useState("");
  const [sessionCheck, setSessionCheck] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);
  const [googleClientId, setGoogleClientId] = useState<string | null>(null);
  const [googleLink, setGoogleLink] = useState<{ token: string; status: GoogleLinkStatus } | null>(null);
  const [linkOpen, setLinkOpen] = useState(false);
  const [googleLinked, setGoogleLinked] = useState(false);
  const role = user?.role;

  function navigate(next: View) {
    location.hash = VIEW_HASH[next];
    setView(next);
  }

  useEffect(() => {
    function expired() {
      sessionStorage.removeItem(TOKEN_STORAGE);
      setToken("");
      setUser(null);
      setLinkOpen(false);
      setGoogleLinked(false);
      setNotice("Tu sesión ya no está activa. Ingresa de nuevo.");
    }
    function hashChanged() {
      setView(activeView());
    }
    window.addEventListener(SESSION_EXPIRED, expired);
    window.addEventListener("hashchange", hashChanged);
    return () => {
      window.removeEventListener(SESSION_EXPIRED, expired);
      window.removeEventListener("hashchange", hashChanged);
    };
  }, []);

  useEffect(() => {
    let active = true;
    api<{ client_id: string | null }>("/auth/google/config").then(({ client_id }) => {
      if (active) setGoogleClientId(client_id);
    }).catch(() => {
      // El login local permanece disponible si falla esta configuración opcional.
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!googleClientId || !token || role !== "USER") return;
    let active = true;
    api<GoogleLinkStatus>("/auth/google/link", { token }).then((status) => {
      if (active) setGoogleLink({ token, status });
    }).catch(() => {
      // No ofrecer vincular si no se pudo comprobar el permiso.
    });
    return () => { active = false; };
  }, [googleClientId, token, role]);

  useEffect(() => {
    if (!token || user) return;
    let active = true;
    api<User>("/auth/me", { token }).then((profile) => {
      if (active) setUser(profile);
    }).catch((failure) => {
      if (active) setSessionError(errorMessage(failure));
    });
    return () => { active = false; };
  }, [token, user, sessionCheck]);

  useEffect(() => {
    if (user && user.role !== "ADMIN" && view === "insights") {
      history.replaceState(history.state, "", VIEW_HASH.wallet);
      setView("wallet");
    }
  }, [user, view]);

  function startSession(session: Session) {
    sessionStorage.setItem(TOKEN_STORAGE, session.access_token);
    setToken(session.access_token);
    setUser(session.user);
    setNotice("");
    setSessionError("");
    setGoogleLinked(false);
    navigate(session.user.role === "ADMIN" && activeView() === "insights" ? "insights" : "wallet");
  }

  function closeInsights() {
    setUser((profile) => profile && { ...profile, role: "USER" });
    setNotice("Tu cuenta ya no tiene acceso a Insights.");
  }

  async function logout() {
    if (loggingOut) return;
    setLoggingOut(true);
    setNotice("");
    try {
      await api("/auth/logout", { token, method: "POST" });
      sessionStorage.removeItem(TOKEN_STORAGE);
      setToken("");
      setUser(null);
      setLinkOpen(false);
      setGoogleLinked(false);
    } catch (failure) {
      setNotice(errorMessage(failure));
    } finally {
      setLoggingOut(false);
    }
  }

  if (token && !user) {
    return (
      <main className="session-loading">
        <Brand />
        {sessionError ? (
          <>
            <p role="alert">{sessionError}</p>
            <button className="button primary" type="button" onClick={() => {
              setSessionError("");
              setSessionCheck((value) => value + 1);
            }}>Reintentar</button>
          </>
        ) : <p role="status">Abriendo tu billetera…</p>}
      </main>
    );
  }
  if (!user) return <AuthScreen notice={notice} onSession={startSession} googleClientId={googleClientId} />;

  const isAdmin = user.role === "ADMIN";
  const selectedView = view === "insights" && !isAdmin ? "wallet" : view;
  const canLinkGoogle = googleClientId && !isAdmin && googleLink?.token === token &&
    googleLink.status.can_link && !googleLink.status.linked;
  const initials = user.full_name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
  return (
    <div className="layout">
      <aside className="sidebar">
        <Brand />
        <nav aria-label="Navegación principal" className={isAdmin ? "main-nav main-nav-admin" : "main-nav"}>
          <button
            type="button" aria-current={selectedView === "wallet" ? "page" : undefined}
            onClick={() => navigate("wallet")}
          ><WalletIcon size={20} /> Billetera</button>
          <button
            type="button" aria-current={selectedView === "groups" ? "page" : undefined}
            onClick={() => navigate("groups")}
          ><Users size={20} /> Grupos</button>
          {isAdmin && (
            <button
              type="button" aria-current={selectedView === "insights" ? "page" : undefined}
              onClick={() => navigate("insights")}
            ><ChartNoAxesCombined size={20} /> Insights</button>
          )}
        </nav>
        <div className="sidebar-account">
          <div className="sidebar-profile">
            <span aria-hidden="true" className="profile-avatar">{initials}</span>
            <div><strong>{user.full_name}</strong><small>{user.email}</small></div>
          </div>
          <button type="button" className="logout" onClick={logout} disabled={loggingOut} title="Cerrar sesión">
            <LogOut size={19} /> <span>Cerrar sesión</span>
          </button>
        </div>
      </aside>
      <main className="main">
        <div className="main-inner">
          {notice && <p role="alert" className="error">{notice}</p>}
          {googleLinked && <p role="status" className="notice google-link-notice">Cuenta de Google vinculada.</p>}
          {selectedView === "wallet" && (
            <Wallet token={token} user={user} openGroups={() => navigate("groups")}
              openGoogleLink={canLinkGoogle ? () => setLinkOpen(true) : undefined} />
          )}
          {selectedView === "groups" && <Groups token={token} user={user} />}
          {selectedView === "insights" && <Insights token={token} onForbidden={closeInsights} />}
        </div>
      </main>
      {linkOpen && canLinkGoogle && googleClientId && (
        <LinkGoogle clientId={googleClientId} token={token} email={user.email}
          onClose={() => setLinkOpen(false)} onLinked={() => {
            setGoogleLink({ token, status: { linked: true, can_link: false } });
            setGoogleLinked(true);
            setLinkOpen(false);
          }} />
      )}
    </div>
  );
}
