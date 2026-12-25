"use client";

import { ReactNode } from "react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`rounded-2xl border border-slate-200/70 bg-white shadow-card ${className}`}>
      {children}
    </div>
  );
}

const STATUS_STYLES: Record<string, string> = {
  open: "bg-blue-50 text-blue-700 ring-blue-600/20",
  resolved: "bg-teal-50 text-teal-700 ring-teal-600/20",
  rto_confirmed: "bg-violet-50 text-violet-700 ring-violet-600/20",
  awaiting_human: "bg-amber-50 text-amber-800 ring-amber-600/20",
  refused: "bg-orange-50 text-orange-700 ring-orange-600/20",
};

export function StatusBadge({ status }: { status: string }) {
  const style = STATUS_STYLES[status] ?? "bg-slate-100 text-slate-700 ring-slate-500/20";
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${style}`}>
      {status.replace(/_/g, " ")}
    </span>
  );
}

export function ActorBadge({ actorMode }: { actorMode: string }) {
  const isHuman = actorMode === "human";
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
        isHuman ? "bg-amber-50 text-amber-800 ring-amber-600/20" : "bg-brand-50 text-brand-700 ring-brand-600/20"
      }`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${isHuman ? "bg-amber-500" : "bg-brand-500"}`} />
      {isHuman ? "Human" : "Agent"}
    </span>
  );
}

export function Button({
  children,
  onClick,
  variant = "primary",
  disabled,
  className = "",
  type = "button",
}: {
  children: ReactNode;
  onClick?: () => void;
  variant?: "primary" | "secondary" | "danger" | "ghost";
  disabled?: boolean;
  className?: string;
  type?: "button" | "submit";
}) {
  const base =
    "inline-flex items-center justify-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium transition-all duration-150 disabled:opacity-50 disabled:cursor-not-allowed active:scale-[0.98]";
  const variants: Record<string, string> = {
    primary: "bg-brand-600 text-white shadow-sm hover:bg-brand-700",
    secondary: "bg-slate-100 text-slate-700 hover:bg-slate-200",
    danger: "bg-rose-600 text-white hover:bg-rose-700",
    ghost: "text-slate-600 hover:bg-slate-100",
  };
  return (
    <button type={type} onClick={onClick} disabled={disabled} className={`${base} ${variants[variant]} ${className}`}>
      {children}
    </button>
  );
}

export function StatTile({
  label,
  value,
  suffix = "",
  accent = "brand",
}: {
  label: string;
  value: string | number;
  suffix?: string;
  accent?: "brand" | "teal" | "slate";
}) {
  const ring = { brand: "from-brand-500 to-brand-600", teal: "from-teal-400 to-teal-600", slate: "from-slate-400 to-slate-600" }[accent];
  return (
    <Card className="relative overflow-hidden p-5">
      <div className={`absolute inset-x-0 top-0 h-1 bg-gradient-to-r ${ring}`} />
      <p className="text-sm font-medium text-slate-500">{label}</p>
      <p className="mt-1.5 text-3xl font-semibold tracking-tight text-slate-900">
        {value}
        {suffix && <span className="ml-1 text-lg font-medium text-slate-400">{suffix}</span>}
      </p>
    </Card>
  );
}

export function TypingDots() {
  return (
    <div className="flex items-center gap-1 rounded-2xl bg-slate-100 px-3.5 py-2.5">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          className="h-1.5 w-1.5 rounded-full bg-slate-400 animate-pulse-dot"
          style={{ animationDelay: `${i * 0.18}s` }}
        />
      ))}
    </div>
  );
}

export function Spinner({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" fill="none">
      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
    </svg>
  );
}

export function EmptyState({ title, description }: { title: string; description?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1.5 py-16 text-center">
      <p className="text-sm font-medium text-slate-600">{title}</p>
      {description && <p className="max-w-sm text-sm text-slate-400">{description}</p>}
    </div>
  );
}
