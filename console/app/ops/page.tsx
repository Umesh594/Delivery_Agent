"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  conversationDetail,
  listConversations,
  fetchMetrics,
  releaseConversation,
  sendOpsMessage,
  takeoverConversation,
  Metrics,
  OpsConversationDetail,
  OpsConversationRow,
} from "@/lib/api";
import { ActorBadge, Button, Card, EmptyState, Spinner, StatTile, StatusBadge } from "@/components/ui";

const REASON_CODES = [
  "CUSTOMER_NOT_REACHABLE",
  "FUTURE_DELIVERY_REQUESTED",
  "ADDRESS_ISSUE",
  "COD_NOT_READY",
  "CUSTOMER_REFUSED",
];
const LANGUAGES = [
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi" },
  { value: "hinglish", label: "Hinglish" },
  { value: "ta", label: "Tamil" },
];
const STATUSES = ["open", "resolved", "rto_confirmed", "awaiting_human", "refused"];
const AGE_BUCKETS = [
  { value: "", label: "Any age" },
  { value: "900", label: "Older than 15m" },
  { value: "3600", label: "Older than 1h" },
  { value: "14400", label: "Older than 4h" },
  { value: "86400", label: "Older than 24h" },
];

function formatDuration(seconds: number | null) {
  if (seconds == null) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  return `${(seconds / 3600).toFixed(1)}h`;
}

export default function OpsConsolePage() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [rows, setRows] = useState<OpsConversationRow[]>([]);
  const [loadingRows, setLoadingRows] = useState(true);
  const [filters, setFilters] = useState({ status: "", reason: "", language: "", q: "", min_age_seconds: "" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<OpsConversationDetail | null>(null);
  const [activeTab, setActiveTab] = useState<"messages" | "timeline">("messages");
  const [opsText, setOpsText] = useState("");
  const [busy, setBusy] = useState(false);

  const refreshList = useCallback(async () => {
    const data = await listConversations(filters);
    setRows(data.conversations);
    setLoadingRows(false);
  }, [filters]);

  const refreshMetrics = useCallback(async () => {
    const data = await fetchMetrics();
    setMetrics(data);
  }, []);

  useEffect(() => {
    setLoadingRows(true);
    refreshList();
    refreshMetrics();
    const interval = setInterval(() => {
      refreshList();
      refreshMetrics();
    }, 8000);
    return () => clearInterval(interval);
  }, [refreshList, refreshMetrics]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    conversationDetail(selectedId).then((d) => {
      if (!cancelled) setDetail(d);
    });
    const interval = setInterval(() => {
      conversationDetail(selectedId).then((d) => {
        if (!cancelled) setDetail(d);
      });
    }, 4000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [selectedId]);

  async function handleTakeover() {
    if (!selectedId) return;
    setBusy(true);
    await takeoverConversation(selectedId);
    const d = await conversationDetail(selectedId);
    setDetail(d);
    await refreshList();
    setBusy(false);
  }

  async function handleRelease() {
    if (!selectedId) return;
    setBusy(true);
    await releaseConversation(selectedId);
    const d = await conversationDetail(selectedId);
    setDetail(d);
    await refreshList();
    setBusy(false);
  }

  async function handleSendOpsMessage() {
    if (!selectedId || !opsText.trim()) return;
    setBusy(true);
    await sendOpsMessage(selectedId, opsText.trim());
    setOpsText("");
    const d = await conversationDetail(selectedId);
    setDetail(d);
    setBusy(false);
  }

  return (
    <main className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white px-6 py-4">
        <div className="mx-auto flex max-w-7xl items-center justify-between">
          <div className="flex items-center gap-3">
            <Link href="/" className="text-sm font-medium text-slate-400 hover:text-slate-600">
              &larr;
            </Link>
            <h1 className="text-lg font-semibold text-slate-900">Ops Console</h1>
          </div>
          <span className="flex items-center gap-1.5 text-xs font-medium text-slate-400">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-teal-500" />
            live
          </span>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-6">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-6">
          <StatTile label="Conversations" value={metrics?.total ?? "—"} />
          <StatTile label="Contacted" value={metrics ? `${metrics.contacted_pct}` : "—"} suffix="%" accent="teal" />
          <StatTile label="Resolved" value={metrics ? `${metrics.resolved_pct}` : "—"} suffix="%" accent="teal" />
          <StatTile label="Rescued" value={metrics ? `${metrics.rescued_pct}` : "—"} suffix="%" accent="brand" />
          <StatTile label="Median time to resolve" value={formatDuration(metrics?.median_time_to_resolve_seconds ?? null)} accent="slate" />
          <StatTile
            label="Cost / rescued shipment"
            value={metrics?.cost_per_rescued_usd != null ? `$${metrics.cost_per_rescued_usd}` : "—"}
            accent="slate"
          />
        </div>

        <div className="mt-6 grid grid-cols-1 gap-5 lg:grid-cols-5">
          <Card className="lg:col-span-2 flex flex-col overflow-hidden">
            <div className="space-y-2.5 border-b border-slate-100 p-4">
              <input
                value={filters.q}
                onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
                placeholder="Search AWB..."
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-sm outline-none focus:border-brand-400 focus:ring-2 focus:ring-brand-100"
              />
              <div className="flex flex-wrap gap-1.5">
                <Select
                  value={filters.status}
                  onChange={(v) => setFilters((f) => ({ ...f, status: v }))}
                  options={[{ value: "", label: "All statuses" }, ...STATUSES.map((s) => ({ value: s, label: s.replace(/_/g, " ") }))]}
                />
                <Select
                  value={filters.reason}
                  onChange={(v) => setFilters((f) => ({ ...f, reason: v }))}
                  options={[{ value: "", label: "All reasons" }, ...REASON_CODES.map((r) => ({ value: r, label: r.replace(/_/g, " ") }))]}
                />
                <Select
                  value={filters.language}
                  onChange={(v) => setFilters((f) => ({ ...f, language: v }))}
                  options={[{ value: "", label: "All languages" }, ...LANGUAGES]}
                />
                <Select
                  value={filters.min_age_seconds}
                  onChange={(v) => setFilters((f) => ({ ...f, min_age_seconds: v }))}
                  options={AGE_BUCKETS}
                />
              </div>
            </div>

            <div className="max-h-[640px] overflow-y-auto">
              {loadingRows ? (
                <div className="flex justify-center py-12">
                  <Spinner className="h-5 w-5 text-slate-400" />
                </div>
              ) : rows.length === 0 ? (
                <EmptyState title="No conversations match these filters" />
              ) : (
                rows.map((row) => (
                  <button
                    key={row.conversation_id}
                    onClick={() => setSelectedId(row.conversation_id)}
                    className={`block w-full border-b border-slate-100 px-4 py-3 text-left transition-colors hover:bg-slate-50 ${
                      selectedId === row.conversation_id ? "bg-brand-50/60" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium text-slate-900">{row.awb}</span>
                      <StatusBadge status={row.status} />
                    </div>
                    <div className="mt-1.5 flex items-center justify-between gap-2 text-xs text-slate-400">
                      <span className="truncate">{row.reason_code.replace(/_/g, " ")} · {row.language}</span>
                      <ActorBadge actorMode={row.actor_mode} />
                    </div>
                  </button>
                ))
              )}
            </div>
          </Card>

          <Card className="lg:col-span-3">
            {!detail ? (
              <EmptyState title="Select a conversation" description="Pick one from the list to see its messages and timeline." />
            ) : (
              <div className="flex h-full flex-col">
                <div className="flex items-start justify-between gap-3 border-b border-slate-100 p-5">
                  <div>
                    <div className="flex items-center gap-2">
                      <p className="text-base font-semibold text-slate-900">{detail.shipment.awb}</p>
                      <StatusBadge status={detail.conversation.status} />
                      <ActorBadge actorMode={detail.conversation.actor_mode} />
                    </div>
                    <p className="mt-1 text-xs text-slate-400">
                      {detail.shipment.reason_code.replace(/_/g, " ")} · {detail.shipment.language}
                    </p>
                  </div>
                  {detail.conversation.actor_mode === "human" ? (
                    <Button variant="secondary" onClick={handleRelease} disabled={busy}>
                      Release to agent
                    </Button>
                  ) : (
                    <Button variant="danger" onClick={handleTakeover} disabled={busy}>
                      Take over
                    </Button>
                  )}
                </div>

                <div className="flex gap-1 border-b border-slate-100 px-5 pt-3">
                  {(["messages", "timeline"] as const).map((tab) => (
                    <button
                      key={tab}
                      onClick={() => setActiveTab(tab)}
                      className={`rounded-t-lg px-3 py-1.5 text-sm font-medium capitalize transition-colors ${
                        activeTab === tab ? "border-b-2 border-brand-600 text-brand-700" : "text-slate-400 hover:text-slate-600"
                      }`}
                    >
                      {tab}
                    </button>
                  ))}
                </div>

                <div className="max-h-[420px] flex-1 overflow-y-auto p-5">
                  {activeTab === "messages" ? (
                    <div className="space-y-2.5">
                      {detail.messages.map((m, i) => (
                        <div key={i} className={`flex ${m.direction === "out" ? "justify-start" : "justify-end"}`}>
                          <div
                            className={`max-w-[75%] rounded-xl px-3.5 py-2 text-sm ${
                              m.direction === "out" ? "bg-slate-100 text-slate-800" : "bg-brand-600 text-white"
                            }`}
                          >
                            {m.text}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <ol className="space-y-3 border-l border-slate-200 pl-4">
                      {detail.timeline.map((t, i) => (
                        <li key={i} className="relative text-sm">
                          <span className="absolute -left-[21px] top-1 h-2 w-2 rounded-full bg-brand-400" />
                          <p className="font-medium text-slate-800">{t.event_type.replace(/_/g, " ")}</p>
                          <p className="text-xs text-slate-400">
                            {t.actor} · {new Date(t.created_at).toLocaleTimeString()}
                          </p>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>

                {detail.conversation.actor_mode === "human" && (
                  <div className="flex items-center gap-2 border-t border-slate-100 p-4">
                    <input
                      value={opsText}
                      onChange={(e) => setOpsText(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && handleSendOpsMessage()}
                      placeholder="Reply as a human agent..."
                      className="flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm outline-none focus:border-brand-400 focus:ring-2 focus:ring-brand-100"
                    />
                    <Button onClick={handleSendOpsMessage} disabled={busy || !opsText.trim()}>
                      Send
                    </Button>
                  </div>
                )}
              </div>
            )}
          </Card>
        </div>
      </div>
    </main>
  );
}

function Select({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 outline-none focus:border-brand-400"
    >
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}
