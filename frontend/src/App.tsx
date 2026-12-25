import { FormEvent, useEffect, useRef, useState } from "react";
import { Bot, LayoutDashboard, LogOut, Send } from "lucide-react";
import {
  api,
  Conversation,
  Dashboard,
  Execution,
  ExecutionEvent,
  Message,
  streamExecution,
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
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [execution, setExecution] = useState<Execution | null>(null);
  const [plan, setPlan] = useState<Array<{ description: string }>>([]);
  const [toolActivity, setToolActivity] = useState<
    Array<{ id: string; name: string; status: string; detail?: string }>
  >([]);
  const [approvals, setApprovals] = useState<
    Array<{ id: string; name: string; arguments: Record<string, unknown> }>
  >([]);
  const [streamedResponse, setStreamedResponse] = useState("");
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const streamRef = useRef<(() => void) | null>(null);
  const running = execution !== null &&
    !["completed", "failed", "cancelled"].includes(execution.status);

  function refreshExecution(id: string) {
    api.execution(id).then((result) => {
      setExecution(result);
      setExecutions((current) => [
        result,
        ...current.filter((item) => item.id !== result.id),
      ]);
    }).catch(() => undefined);
  }

  function watchExecution(id: string, conversationId = conversation?.id) {
    streamRef.current?.();
    setStreamedResponse("");
    setToolActivity([]);
    setApprovals([]);
    streamRef.current = streamExecution(
      id,
      (event: ExecutionEvent) => {
        const data = event.data;
        if (event.type === "status" && typeof data.status === "string") {
          setExecution((current) =>
            current ? { ...current, status: data.status as Execution["status"] } : current,
          );
          setExecutions((current) =>
            current.map((item) =>
              item.id === id ? { ...item, status: data.status as Execution["status"] } : item,
            ),
          );
          if (data.status === "cancelled") refreshExecution(id);
        } else if (event.type === "plan") {
          setPlan((data.steps as Array<{ description: string }>) || []);
        } else if (event.type === "token") {
          setStreamedResponse((current) => current + String(data.text || ""));
        } else if (event.type === "tool_start") {
          setToolActivity((current) => [
            ...current,
            {
              id: String(data.tool_call_id || event.id),
              name: String(data.tool_name),
              status: "Running",
              detail: JSON.stringify(data.arguments),
            },
          ]);
        } else if (event.type === "tool_result") {
          setToolActivity((current) =>
            current.map((item) =>
              item.id === String(data.tool_call_id)
                ? {
                    ...item,
                    status: "Finished",
                    detail: JSON.stringify(data.result),
                  }
                : item,
            ),
          );
        } else if (event.type === "approval_required") {
          setApprovals((current) => [
            ...current,
            {
              id: String(data.approval_id),
              name: String(data.tool_name),
              arguments: (data.arguments as Record<string, unknown>) || {},
            },
          ]);
        } else if (event.type === "approval_decided") {
          setApprovals((current) => current.filter((item) => item.id !== data.approval_id));
        } else if (event.type === "execution_error") {
          setError(String(data.message || "The assistant could not complete this execution"));
          refreshExecution(id);
          if (conversationId) api.messages(conversationId).then(setMessages).catch(() => undefined);
        } else if (event.type === "complete") {
          refreshExecution(id);
          if (conversationId) {
            api.messages(conversationId).then(setMessages).catch(() => undefined);
            api.conversations().then(setConversations);
          }
          setStreamedResponse("");
        }
      },
      () => setError("Live progress disconnected. Reconnecting…"),
    );
  }

  async function selectConversation(item: Conversation) {
    streamRef.current?.();
    setConversation(item);
    setExecution(null);
    setPlan([]);
    setToolActivity([]);
    setApprovals([]);
    setStreamedResponse("");
    setError("");
    try {
      const [history, runs] = await Promise.all([
        api.messages(item.id),
        api.executions(item.id),
      ]);
      setMessages(history);
      setExecutions(runs);
      const latest = runs[0] || null;
      setExecution(latest);
      if (latest) {
        setPlan(latest.plan || []);
        watchExecution(latest.id, item.id);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to load this conversation");
    }
  }

  useEffect(() => {
    let mounted = true;
    api.conversations().then(async (items) => {
      if (!mounted) return;
      setConversations(items);
      if (items.length > 0) {
        await selectConversation(items[0]);
      }
    }).catch((caught) => {
      if (mounted) setError(caught.message);
    });
    return () => {
      mounted = false;
      streamRef.current?.();
    };
  }, []);

  async function newConversation() {
    try {
      streamRef.current?.();
      const created = await api.createConversation("New conversation");
      setConversations((current) => [created, ...current]);
      setConversation(created);
      setMessages([]);
      setExecutions([]);
      setExecution(null);
      setPlan([]);
      setToolActivity([]);
      setApprovals([]);
      setStreamedResponse("");
      setError("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to create a conversation");
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const prompt = content.trim();
    if (!prompt || sending || running) return;
    setSending(true);
    setError("");
    try {
      let target = conversation;
      if (!target) {
        target = await api.createConversation("New conversation");
        setConversation(target);
        setConversations((current) => [target!, ...current]);
      }
      const created = await api.startExecution(target.id, prompt);
      setExecution(created);
      setExecutions((current) => [created, ...current]);
      setContent("");
      setMessages(await api.messages(target.id));
      watchExecution(created.id, target.id);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to start execution");
    } finally {
      setSending(false);
    }
  }

  async function cancelExecution() {
    if (!execution) return;
    try {
      const cancelled = await api.cancelExecution(execution.id);
      setExecution(cancelled);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to cancel execution");
    }
  }

  async function decideApproval(approvalId: string, decision: "approved" | "denied") {
    if (!execution) return;
    try {
      await api.decideApproval(execution.id, approvalId, decision);
      setApprovals((current) => current.filter((item) => item.id !== approvalId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to submit approval");
    }
  }

  return (
    <div className="assistant-page">
      <aside className="conversation-list">
        <div className="conversation-heading">
          <h2>Conversations</h2>
          <button type="button" onClick={newConversation}>New</button>
        </div>
        {conversations.map((item) => (
          <button
            type="button"
            className={conversation?.id === item.id ? "conversation active" : "conversation"}
            key={item.id}
            onClick={() => selectConversation(item)}
          >
            {item.title}
          </button>
        ))}
        {executions.length > 0 && (
          <section className="run-history" aria-label="Recent executions">
            <h3>Recent runs</h3>
            {executions.slice(0, 6).map((item) => (
              <button
                type="button"
                className="run-history-item"
                key={item.id}
                onClick={() => {
                  setExecution(item);
                  setPlan(item.plan || []);
                  watchExecution(item.id, item.conversation_id);
                }}
              >
                <span>{item.prompt}</span>
                <small>{item.status.replaceAll("_", " ")}</small>
              </button>
            ))}
          </section>
        )}
      </aside>
      <section className="assistant-workspace">
        <header className="assistant-heading">
          <div>
            <p className="eyebrow">AI COMMAND CENTRE</p>
            <h1>{conversation?.title || "Assistant"}</h1>
          </div>
          {running && (
            <button className="cancel-execution" type="button" onClick={cancelExecution}>
              Cancel run
            </button>
          )}
        </header>
        <div className="messages" aria-live="polite">
          {messages.length === 0 && !streamedResponse && (
            <div className="empty-conversation">
              <Bot size={24} />
              <p>Ask Codex to plan and carry out a task.</p>
              <small>Tools run only through registered, validated backend actions.</small>
            </div>
          )}
          {messages.map((message) => (
            <article className={`message ${message.role}`} key={message.id}>
              {message.content}
            </article>
          ))}
          {execution && (
            <section className="execution-panel" aria-live="polite">
              <div className="execution-title">
                <strong>Execution</strong>
                <span className={`status-pill ${execution.status}`}>
                  {execution.status.replaceAll("_", " ")}
                </span>
              </div>
              {plan.length > 0 && (
                <div>
                  <h3>Plan</h3>
                  <ol className="execution-plan">
                    {plan.map((step, index) => <li key={`${index}-${step.description}`}>{step.description}</li>)}
                  </ol>
                </div>
              )}
              {toolActivity.length > 0 && (
                <div>
                  <h3>Tool activity</h3>
                  <ul className="tool-activity">
                    {toolActivity.map((tool) => (
                      <li key={tool.id}>
                        <span><code>{tool.name}</code><small>{tool.status}</small></span>
                        {tool.detail && <details><summary>Details</summary><pre>{tool.detail}</pre></details>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {approvals.map((approval) => (
                <div className="approval-card" key={approval.id}>
                  <strong>Approval required: {approval.name}</strong>
                  <pre>{JSON.stringify(approval.arguments, null, 2)}</pre>
                  <button type="button" onClick={() => decideApproval(approval.id, "approved")}>Approve</button>
                  <button type="button" onClick={() => decideApproval(approval.id, "denied")}>Deny</button>
                </div>
              ))}
              {streamedResponse && (
                <article className="streamed-answer">
                  <strong>Codex is responding…</strong>
                  <p>{streamedResponse}</p>
                </article>
              )}
              {(execution.prompt_tokens > 0 || execution.completion_tokens > 0) && (
                <small className="token-usage">
                  Tokens: {execution.prompt_tokens} input · {execution.completion_tokens} output
                </small>
              )}
              {execution.error && <p className="error">{execution.error}</p>}
            </section>
          )}
        </div>
        {error && <p className="error assistant-error" role="alert">{error}</p>}
        <form className="command-input" onSubmit={send}>
          <textarea
            value={content}
            onChange={(event) => setContent(event.target.value)}
            placeholder="Tell Codex what needs to get done…"
            disabled={sending || running}
            rows={2}
          />
          <button type="submit" aria-label="Send message" disabled={sending || running || !content.trim()}>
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
