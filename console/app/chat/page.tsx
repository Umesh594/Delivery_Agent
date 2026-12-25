"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ChatMessage, mintSandboxKey, randomNdr, sendChatMessage, startChat } from "@/lib/api";
import { Button, Card, Spinner, StatusBadge, TypingDots } from "@/components/ui";

type Stage = "setup" | "loading-ndr" | "ready" | "chatting";

export default function ChatDemoPage() {
  const [stage, setStage] = useState<Stage>("setup");
  const [error, setError] = useState<string | null>(null);
  const [tmsApiKey, setTmsApiKey] = useState("");
  const [awb, setAwb] = useState("");
  const [ndrPreview, setNdrPreview] = useState<Record<string, any> | null>(null);

  const [conversationId, setConversationId] = useState<string | null>(null);
  const [status, setStatus] = useState("open");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function handleRandomNdr() {
    setError(null);
    setStage("loading-ndr");
    try {
      const { api_key } = await mintSandboxKey();
      const ndr = await randomNdr(api_key);
      setTmsApiKey(api_key);
      setAwb(ndr.awb);
      setNdrPreview(ndr);
      setStage("ready");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not fetch a sample NDR");
      setStage("setup");
    }
  }

  async function handleStart() {
    setError(null);
    try {
      const result = await startChat(awb, tmsApiKey);
      setConversationId(result.conversation_id);
      setMessages(result.messages.map((m) => ({ ...m, direction: "out" })));
      setStage("chatting");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the conversation");
    }
  }

  async function handleSend() {
    if (!input.trim() || !conversationId) return;
    const text = input.trim();
    setMessages((prev) => [...prev, { direction: "in", text }]);
    setInput("");
    setSending(true);
    try {
      const result = await sendChatMessage(conversationId, text);
      setMessages((prev) => [...prev, ...result.messages.map((m) => ({ ...m, direction: "out" as const }))]);
      if (result.status) setStatus(result.status);
    } catch (e) {
      setMessages((prev) => [...prev, { direction: "out", text: "(Something went wrong reaching the agent.)" }]);
    } finally {
      setSending(false);
    }
  }

  return (
    <main className="flex min-h-screen flex-col items-center bg-slate-100 px-4 py-10">
      <div className="mb-6 flex w-full max-w-md items-center justify-between">
        <Link href="/" className="text-sm font-medium text-slate-500 hover:text-slate-700">
          &larr; Back
        </Link>
        {stage === "chatting" && <StatusBadge status={status} />}
      </div>

      {stage !== "chatting" ? (
        <Card className="w-full max-w-md p-7 animate-fade-in">
          <h1 className="text-xl font-semibold text-slate-900">Start a customer chat</h1>
          <p className="mt-1.5 text-sm text-slate-500">
            Pull a real failed-delivery record from the TMS sandbox and talk to the agent as that customer.
          </p>

          {error && <p className="mt-4 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</p>}

          {ndrPreview ? (
            <div className="mt-5 space-y-3">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm">
                <p className="font-medium text-slate-900">{ndrPreview.brand ?? "Dellivery"}</p>
                <p className="mt-1 text-slate-500">AWB {ndrPreview.awb}</p>
                <p className="mt-1 text-slate-500">
                  Reason: <span className="font-medium text-slate-700">{String(ndrPreview.reason_code).replaceAll("_", " ")}</span>
                </p>
              </div>
              <Button onClick={handleStart} className="w-full">
                Start conversation
              </Button>
              <Button variant="ghost" onClick={handleRandomNdr} className="w-full">
                Pick a different order
              </Button>
            </div>
          ) : (
            <div className="mt-6">
              <Button onClick={handleRandomNdr} disabled={stage === "loading-ndr"} className="w-full">
                {stage === "loading-ndr" ? <Spinner className="h-4 w-4 text-white" /> : null}
                Get a random failed delivery
              </Button>
            </div>
          )}
        </Card>
      ) : (
        <Card className="flex h-[640px] w-full max-w-md flex-col overflow-hidden animate-fade-in">
          <div className="flex items-center gap-3 border-b border-slate-100 bg-white px-5 py-4">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-teal-500 text-sm font-semibold text-white">
              D
            </div>
            <div>
              <p className="text-sm font-semibold text-slate-900">Dellivery Support</p>
              <p className="text-xs text-slate-400">AWB {awb}</p>
            </div>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto bg-[#eef1f6] px-4 py-5">
            {messages.map((m, i) => (
              <MessageBubble key={i} message={m} />
            ))}
            {sending && (
              <div className="flex justify-start">
                <TypingDots />
              </div>
            )}
            <div ref={bottomRef} />
          </div>

          <div className="flex items-center gap-2 border-t border-slate-100 bg-white p-3">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
              placeholder="Type a message..."
              disabled={sending}
              className="flex-1 rounded-full border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm outline-none focus:border-brand-400 focus:ring-2 focus:ring-brand-100"
            />
            <button
              onClick={handleSend}
              disabled={sending || !input.trim()}
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-brand-600 text-white transition-colors hover:bg-brand-700 disabled:opacity-40"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                <path d="M3 20l17-8L3 4v6l11 2-11 2z" />
              </svg>
            </button>
          </div>
        </Card>
      )}
    </main>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  const isAgent = message.direction === "out";
  return (
    <div className={`flex ${isAgent ? "justify-start" : "justify-end"} animate-slide-up`}>
      <div
        className={`max-w-[80%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed shadow-sm ${
          isAgent ? "rounded-bl-sm bg-white text-slate-800" : "rounded-br-sm bg-brand-600 text-white"
        }`}
      >
        {message.text}
      </div>
    </div>
  );
}
