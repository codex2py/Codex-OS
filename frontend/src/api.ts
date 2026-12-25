export const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000/api";

function csrfToken(): string | undefined {
  return document.cookie
    .split("; ")
    .find((cookie) => cookie.startsWith("codex_csrf="))
    ?.split("=")
    .slice(1)
    .join("=");
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = options.method?.toUpperCase() || "GET";
  const token = csrfToken();
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
      ...(token && !["GET", "HEAD", "OPTIONS"].includes(method)
        ? { "X-CSRF-Token": token }
        : {}),
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(body.detail || "Request failed");
  }
  return response.json();
}

export const api = {
  me: () => request<User>("/auth/me"),
  login: (email: string, password: string) =>
    request<User>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  register: (email: string, password: string, displayName: string) =>
    request<User>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name: displayName || null }),
    }),
  logout: () => request<{ success: boolean }>("/auth/logout", { method: "POST" }),
  dashboard: () => request<Dashboard>("/dashboard"),
  conversations: () => request<Conversation[]>("/conversations"),
  createConversation: (title: string) =>
    request<Conversation>("/conversations", { method: "POST", body: JSON.stringify({ title }) }),
  messages: (id: string) => request<Message[]>(`/conversations/${id}/messages`),
  startExecution: (conversationId: string, prompt: string) =>
    request<Execution>(
      `/conversations/${encodeURIComponent(conversationId)}/executions`,
      {
      method: "POST",
        body: JSON.stringify({ prompt }),
      },
    ),
  executions: (conversationId: string) =>
    request<Execution[]>(
      `/conversations/${encodeURIComponent(conversationId)}/executions`,
    ),
  execution: (id: string) =>
    request<Execution>(`/executions/${encodeURIComponent(id)}`),
  cancelExecution: (id: string) =>
    request<Execution>(`/executions/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
    }),
  decideApproval: (executionId: string, approvalId: string, decision: "approved" | "denied") =>
    request<{ id: string; status: string }>(
      `/executions/${encodeURIComponent(executionId)}/approvals/${encodeURIComponent(approvalId)}`,
      { method: "POST", body: JSON.stringify({ decision }) },
    ),
};

export interface Execution {
  id: string;
  conversation_id: string;
  status: "queued" | "planning" | "executing" | "completed" | "failed" | "cancelled" | "awaiting_approval";
  prompt: string;
  plan: Array<{ description: string }> | null;
  error: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ExecutionEvent {
  id?: string;
  type: string;
  data: Record<string, unknown>;
}

export function streamExecution(
  executionId: string,
  onEvent: (event: ExecutionEvent) => void,
  onDisconnect: () => void,
): () => void {
  const source = new EventSource(
    `${API_BASE}/executions/${encodeURIComponent(executionId)}/events`,
    { withCredentials: true },
  );
  const eventTypes = [
    "status",
    "plan",
    "token",
    "tool_start",
    "tool_result",
    "approval_required",
    "approval_decided",
    "complete",
    "execution_error",
  ];
  for (const type of eventTypes) {
    source.addEventListener(type, (event) => {
      const message = event as MessageEvent<string>;
      const parsed = JSON.parse(message.data) as Record<string, unknown>;
      onEvent({ id: message.lastEventId, type, data: parsed });
      if (type === "complete" || type === "execution_error" || parsed.status === "cancelled") {
        source.close();
      }
    });
  }
  source.onerror = onDisconnect;
  return () => source.close();
}

export interface User {
  id: string;
  email: string;
  display_name: string | null;
  is_active: boolean;
  created_at: string;
}

export interface Dashboard {
  display_name: string;
  active_tasks: number;
  conversation_count: number;
  recent_activity: ActivityItem[];
  upcoming_tasks: TaskItem[];
}

export interface ActivityItem {
  id: string;
  kind: string;
  summary: string;
  created_at: string;
}

export interface TaskItem {
  id: string;
  title: string;
  status: string;
  created_at: string;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}
