// Thin fetch wrappers around the FastAPI backend. The console is exported
// statically and served by the same FastAPI app (see app/main.py's
// StaticFiles mount), so every call below is same-origin - no base URL,
// no CORS configuration needed.

export type ChatMessage = {
  direction?: "in" | "out";
  text: string;
  created_at?: string;
};

export type StartConversationResponse = {
  conversation_id: string;
  messages: ChatMessage[];
};

export type TurnResponse = {
  messages: ChatMessage[];
  status?: string;
  actor_mode?: string;
};

export type OpsConversationRow = {
  conversation_id: string;
  awb: string;
  status: string;
  actor_mode: string;
  reason_code: string;
  language: string;
  created_at: string;
  age_seconds: number;
};

export type OpsConversationDetail = {
  conversation: {
    id: string;
    status: string;
    actor_mode: string;
    created_at: string;
    resolved_at: string | null;
  };
  shipment: { awb: string; reason_code: string; language: string; status: string };
  messages: { direction: string; text: string; created_at: string }[];
  timeline: { event_type: string; actor: string; payload: Record<string, unknown>; created_at: string }[];
};

export type Metrics = {
  contacted_pct: number;
  resolved_pct: number;
  rescued_pct: number;
  median_time_to_resolve_seconds: number | null;
  cost_per_rescued_usd: number | null;
  total: number;
};

async function asJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {
      // ignore - not a JSON error body
    }
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

// --- Demo helpers (sandbox key / random NDR) ---

export async function mintSandboxKey(name = "dellivery-console-demo") {
  const res = await fetch("/api/ops/demo/sandbox-key", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  return asJson<{ tenant_id: string; api_key: string; ndr_events: number }>(res);
}

export async function randomNdr(tmsApiKey: string) {
  const res = await fetch(`/api/ops/demo/random-ndr?tms_api_key=${encodeURIComponent(tmsApiKey)}`);
  return asJson<Record<string, any>>(res);
}

// --- Customer chat channel ---

export async function startChat(awb: string, tmsApiKey: string) {
  const res = await fetch("/api/chat/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ awb, tms_api_key: tmsApiKey }),
  });
  return asJson<StartConversationResponse>(res);
}

export async function sendChatMessage(conversationId: string, text: string) {
  const res = await fetch(`/api/chat/${conversationId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  return asJson<TurnResponse>(res);
}

export async function pollChat(conversationId: string) {
  const res = await fetch(`/api/chat/${conversationId}/messages`);
  return asJson<{ status: string; actor_mode: string; messages: ChatMessage[] }>(res);
}

// --- Ops console API ---

export async function listConversations(filters: {
  status?: string;
  reason?: string;
  language?: string;
  q?: string;
  min_age_seconds?: string;
}) {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([k, v]) => {
    if (v) params.set(k, v);
  });
  const qs = params.toString();
  const res = await fetch(`/api/ops/conversations${qs ? `?${qs}` : ""}`);
  return asJson<{ conversations: OpsConversationRow[] }>(res);
}

export async function conversationDetail(conversationId: string) {
  const res = await fetch(`/api/ops/conversations/${conversationId}`);
  return asJson<OpsConversationDetail>(res);
}

export async function takeoverConversation(conversationId: string) {
  const res = await fetch(`/api/ops/conversations/${conversationId}/takeover`, { method: "POST" });
  return asJson<{ status: string; actor_mode: string }>(res);
}

export async function releaseConversation(conversationId: string) {
  const res = await fetch(`/api/ops/conversations/${conversationId}/release`, { method: "POST" });
  return asJson<{ status: string; actor_mode: string }>(res);
}

export async function sendOpsMessage(conversationId: string, text: string) {
  const res = await fetch(`/api/ops/conversations/${conversationId}/ops-message`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  return asJson<{ ok: boolean }>(res);
}

export async function fetchMetrics() {
  const res = await fetch("/api/ops/metrics");
  return asJson<Metrics>(res);
}
