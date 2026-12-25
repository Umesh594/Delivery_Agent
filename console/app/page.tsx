"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchMetrics, Metrics } from "@/lib/api";
import { Card } from "@/components/ui";

export default function LandingPage() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);

  useEffect(() => {
    fetchMetrics()
      .then(setMetrics)
      .catch(() => setMetrics(null));
  }, []);

  return (
    <main className="min-h-screen bg-gradient-to-b from-brand-50/60 via-white to-white">
      <div className="mx-auto flex min-h-screen max-w-5xl flex-col px-6 py-16">
        <header className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-600 text-white shadow-card">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 8l9-5 9 5-9 5-9-5z" />
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 8v8l9 5 9-5V8" />
            </svg>
          </div>
          <span className="text-lg font-semibold tracking-tight">Dellivery</span>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-500">NDR Rescue</span>
        </header>

        <section className="mt-20 animate-fade-in">
          <h1 className="max-w-2xl text-5xl font-semibold leading-[1.08] tracking-tight text-slate-900">
            Turn a failed delivery into a{" "}
            <span className="bg-gradient-to-r from-brand-600 to-teal-500 bg-clip-text text-transparent">rescued order.</span>
          </h1>
          <p className="mt-5 max-w-xl text-lg leading-relaxed text-slate-500">
            An AI agent reaches every customer whose COD delivery failed, resolves the issue in their own language, and
            writes the outcome straight back to the TMS — with a human always one click away.
          </p>
        </section>

        <section className="mt-12 grid gap-5 sm:grid-cols-2">
          <Link href="/chat/" className="group block">
            <Card className="h-full p-7 transition-all duration-200 group-hover:-translate-y-0.5 group-hover:shadow-card-lg">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-teal-50 text-teal-600">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z" />
                </svg>
              </div>
              <h2 className="mt-4 text-xl font-semibold text-slate-900">Customer chat demo</h2>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
                Pick a random failed delivery from the live TMS sandbox and talk to the agent exactly as a customer would.
              </p>
              <span className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-teal-600">
                Open chat
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="transition-transform group-hover:translate-x-0.5">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14M13 6l6 6-6 6" />
                </svg>
              </span>
            </Card>
          </Link>

          <Link href="/ops/" className="group block">
            <Card className="h-full p-7 transition-all duration-200 group-hover:-translate-y-0.5 group-hover:shadow-card-lg">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M3 3v18h18M7 14l4-4 4 4 5-6" />
                </svg>
              </div>
              <h2 className="mt-4 text-xl font-semibold text-slate-900">Ops console</h2>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
                Watch every conversation live, filter by status or reason, take over from the agent, and track rescue metrics.
              </p>
              <span className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-brand-600">
                Open console
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="transition-transform group-hover:translate-x-0.5">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14M13 6l6 6-6 6" />
                </svg>
              </span>
            </Card>
          </Link>
        </section>

        {metrics && metrics.total > 0 && (
          <section className="mt-12 flex flex-wrap gap-x-10 gap-y-3 rounded-2xl border border-slate-200/70 bg-white/60 px-6 py-4 text-sm animate-slide-up">
            <Stat label="Conversations" value={metrics.total} />
            <Stat label="Resolved" value={`${metrics.resolved_pct}%`} />
            <Stat label="Rescued" value={`${metrics.rescued_pct}%`} />
          </section>
        )}

        <footer className="mt-auto pt-16 text-xs text-slate-400">Dellivery NDR Rescue — AI Open, Round 2</footer>
      </div>
    </main>
  );
}

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="flex items-baseline gap-1.5">
      <span className="font-semibold text-slate-900">{value}</span>
      <span className="text-slate-500">{label}</span>
    </div>
  );
}
