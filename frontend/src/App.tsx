import { FormEvent, useEffect, useState } from "react";
import { Bot, LayoutDashboard, LogOut, Send } from "lucide-react";
import {
  api,
  Conversation,
  Dashboard,
  Message,
  User,
} from "./api";

type Section = "overview" | "assistant";

function AuthScreen({ onAuthenticated }: { onAuthenticated: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const user =
        mode === "login"
          ? await api.login(email, password)
          : await api.register(email, password, displayName);
      onAuthenticated(user);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-shell">
      <section className="auth-panel">
        <div className="brand-mark">CO</div>
        <p className="eyebrow">CODEX OS</p>
        <h1>{mode === "login" ? "Welcome back" : "Create your workspace"}</h1>
        <p className="auth-copy">
          One secure account for conversations, tasks and future operations.
        </p>
        <form onSubmit={submit}>
          {mode === "register" && (
            <label>
              Display name
              <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
            </label>
          )}
          <label>
            Email
            <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} required />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              minLength={mode === "register" ? 10 : 1}
              required
            />
          </label>
          {error && <p className="error">{error}</p>}
          <button className="primary" type="submit" disabled={busy}>
            {busy ? "Please wait" : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>
        <button
          className="text-button"
          type="button"
          onClick={() => setMode(mode === "login" ? "register" : "login")}
        >
          {mode === "login" ? "Create an account" : "Use an existing account"}
        </button>
      </section>
    </main>
  );
}

function Overview({ user }: { user: User }) {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.dashboard().then(setDashboard).catch((caught) => setError(caught.message));
  }, []);

  if (error) return <p className="error page-message">{error}</p>;
  if (!dashboard) return <p className="page-message">Loading workspace...</p>;

  return (
    <div className="page">
      <header className="page-heading">
        <div>
          <p className="eyebrow">OVERVIEW</p>
          <h1>Good to see you, {dashboard.display_name}</h1>
        </div>
      </header>
      <section className="metrics" aria-label="Workspace summary">
        <article>
          <span>Active tasks</span>
          <strong>{dashboard.active_tasks}</strong>
        </article>
        <article>
          <span>Conversations</span>
          <strong>{dashboard.conversation_count}</strong>
        </article>
        <article>
          <span>Account</span>
          <strong>{user.is_active ? "Active" : "Inactive"}</strong>
        </article>
      </section>
      <section className="overview-grid">
        <article className="surface">
          <h2>Active tasks</h2>
          {dashboard.upcoming_tasks.length === 0 ? (
            <p className="empty-state">No active tasks.</p>
          ) : (
            <ul className="data-list">
              {dashboard.upcoming_tasks.map((task) => (
                <li key={task.id}>
                  <span>{task.title}</span>
                  <small>{task.status}</small>
                </li>
              ))}
            </ul>
          )}
        </article>
        <article className="surface">
          <h2>Recent activity</h2>
          {dashboard.recent_activity.length === 0 ? (
            <p className="empty-state">No recent activity.</p>
          ) : (
            <ul className="data-list">
              {dashboard.recent_activity.map((activity) => (
                <li key={activity.id}>
                  <span>{activity.summary}</span>
                  <small>{activity.kind}</small>
                </li>
              ))}
            </ul>
          )}
        </article>
      </section>
    </div>
  );
}

function Assistant() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function ensureConversation() {
    if (conversation) return conversation;
    const created = await api.createConversation("New conversation");
    setConversation(created);
    setConversations((current) => [created, ...current]);
    return created;
  }

  useEffect(() => {
    api
      .conversations()
      .then(async (items) => {
        setConversations(items);
        if (items.length > 0) {
          setConversation(items[0]);
          setMessages(await api.messages(items[0].id));
        }
      })
      .catch((caught) => setError(caught.message));
  }, []);

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!content.trim()) return;
    setBusy(true);
    setError("");
    try {
      const target = await ensureConversation();
      const updated = await api.sendMessage(target.id, content.trim());
      setMessages(updated);
      setContent("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to send message");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="assistant-page">
      <aside className="conversation-list">
        <div className="conversation-heading">
          <h2>Conversations</h2>
          <button
            type="button"
            onClick={() => {
              setConversation(null);
              setMessages([]);
            }}
          >
            New
          </button>
        </div>
        {conversations.map((item) => (
          <button
            type="button"
            className={conversation?.id === item.id ? "conversation active" : "conversation"}
            key={item.id}
            onClick={async () => {
              setConversation(item);
              setMessages(await api.messages(item.id));
            }}
          >
            {item.title}
          </button>
        ))}
      </aside>
      <section className="assistant-workspace">
        <header className="assistant-heading">
          <p className="eyebrow">AI COMMAND CENTRE</p>
          <h1>Assistant</h1>
        </header>
        <div className="messages" aria-live="polite">
          {messages.length === 0 && (
            <div className="empty-conversation">
              <Bot size={24} />
              <p>Start a conversation. Messages are saved to this account.</p>
              <small>AI execution is not configured yet.</small>
            </div>
          )}
          {messages.map((message) => (
            <article className={`message ${message.role}`} key={message.id}>
              {message.content}
            </article>
          ))}
        </div>
        {error && <p className="error">{error}</p>}
        <form className="command-input" onSubmit={send}>
          <input
            value={content}
            onChange={(event) => setContent(event.target.value)}
            placeholder="Tell Codex what needs to get done..."
            disabled={busy}
          />
          <button type="submit" aria-label="Send message" disabled={busy}>
            <Send size={18} />
          </button>
        </form>
      </section>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [section, setSection] = useState<Section>("overview");
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    api
      .me()
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setChecking(false));
  }, []);

  if (checking) return <main className="auth-shell"><p className="page-message">Loading Codex OS...</p></main>;
  if (!user) return <AuthScreen onAuthenticated={setUser} />;

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">CO</div>
          <span>Codex OS</span>
        </div>
        <nav aria-label="Primary">
          <button className={section === "overview" ? "active" : ""} onClick={() => setSection("overview")}>
            <LayoutDashboard size={18} /> Overview
          </button>
          <button className={section === "assistant" ? "active" : ""} onClick={() => setSection("assistant")}>
            <Bot size={18} /> AI Assistant
          </button>
        </nav>
        <button
          className="logout"
          type="button"
          onClick={async () => {
            await api.logout();
            setUser(null);
          }}
        >
          <LogOut size={18} /> Sign out
        </button>
      </aside>
      <div className="content">
        {section === "overview" ? <Overview user={user} /> : <Assistant />}
      </div>
    </main>
  );
}
