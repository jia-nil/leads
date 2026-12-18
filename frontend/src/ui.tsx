import { ReactNode, useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, qs } from "./api";

export const Card = ({ title, children, className = "" }: { title?: string; children: ReactNode; className?: string }) => (
  <section className={`bg-surface border border-line rounded-lg p-4 ${className}`}>{title && <h2 className="text-sm font-medium mb-3">{title}</h2>}{children}</section>);
export const Stat = ({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) => (
  <div className="bg-surface border border-line rounded-lg p-4"><div className="text-xs text-mute">{label}</div><div className="font-serif text-3xl mt-1">{value}</div>{hint && <div className="text-xs text-mute mt-1">{hint}</div>}</div>);
export const Badge = ({ children, tone = "line" }: { children: ReactNode; tone?: "fern" | "saffron" | "line" }) => (
  <span className={`px-2 py-0.5 rounded text-xs ${tone === "fern" ? "bg-fern text-white" : tone === "saffron" ? "bg-saffron text-black" : "bg-line text-ink"}`}>{children}</span>);
export const catTone = (c: string) => (c.startsWith("High") ? "fern" : c.startsWith("Medium") ? "saffron" : "line") as "fern" | "saffron" | "line";

export type Point = { name: string; value: number };
const axis = { fontSize: 11, fill: "var(--mute)" };
const tip = { contentStyle: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 6, color: "var(--ink)" } };
const summary = (label: string, data: Point[]) => `${label}: ${data.map(d => `${d.name} ${d.value}`).join(", ")}`;
export const Bars = ({ data, label = "Bar chart", horizontal = false, color = "#2F7D5B" }: { data: Point[]; label?: string; horizontal?: boolean; color?: string }) =>
  !data.some(d => d.value) ? <p className="text-sm text-mute py-8 text-center">No data in this range.</p> : (
    <div role="img" aria-label={summary(label, data)}><ResponsiveContainer width="100%" height={horizontal ? Math.max(180, data.length * 28) : 220}>
      <BarChart data={data} layout={horizontal ? "vertical" : "horizontal"} margin={{ left: horizontal ? 24 : 0 }}>
        <CartesianGrid stroke="var(--line)" strokeDasharray="3 3" vertical={!horizontal} horizontal={horizontal ? false : true} />
        {horizontal ? <><XAxis type="number" tick={axis} allowDecimals={false} /><YAxis type="category" dataKey="name" tick={axis} width={150} /></>
          : <><XAxis dataKey="name" tick={axis} interval={0} /><YAxis tick={axis} allowDecimals={false} width={30} /></>}
        <Tooltip {...tip} /><Bar dataKey="value" fill={color} radius={2} />
      </BarChart></ResponsiveContainer></div>);
export const Trend = ({ data, label = "Trend" }: { data: Point[]; label?: string }) =>
  data.length < 1 ? <p className="text-sm text-mute py-8 text-center">No data in this range.</p> : (
    <div role="img" aria-label={summary(label, data)}><ResponsiveContainer width="100%" height={220}><LineChart data={data}><CartesianGrid stroke="var(--line)" strokeDasharray="3 3" />
      <XAxis dataKey="name" tick={axis} /><YAxis tick={axis} allowDecimals={false} width={30} /><Tooltip {...tip} />
      <Line dataKey="value" stroke="var(--accent)" strokeWidth={2} dot={{ r: 3 }} /></LineChart></ResponsiveContainer></div>);

export type Range = { date_from: string; date_to: string };
export function useAnalytics() {
  const [range, setRange] = useState<Range>({ date_from: "", date_to: "" });
  const [data, setData] = useState<any>(null); const [error, setError] = useState("");
  useEffect(() => { setError(""); api(`/api/analytics/overview?${qs(range)}`).then(setData).catch(e => setError(e.message)); }, [range]);
  return { data, range, setRange, error };
}
export const RangePicker = ({ range, setRange }: { range: Range; setRange: (r: Range) => void }) => (
  <div className="flex flex-wrap items-center gap-2 text-sm">
    <label className="text-mute" htmlFor="from">From</label><input id="from" type="date" value={range.date_from} onChange={e => setRange({ ...range, date_from: e.target.value })} />
    <label className="text-mute" htmlFor="to">To</label><input id="to" type="date" value={range.date_to} onChange={e => setRange({ ...range, date_to: e.target.value })} />
    {(range.date_from || range.date_to) && <button className="underline" onClick={() => setRange({ date_from: "", date_to: "" })}>All time</button>}
  </div>);
export const pct = (x: number | null) => (x == null ? "No crawls yet" : `${Math.round(x * 100)}%`);
