import { Bars, Card, RangePicker, Trend, pct, useAnalytics } from "../ui";

export default function Analytics() {
  const { data, range, setRange, error } = useAnalytics();
  if (error) return <p role="alert" className="text-red-600">{error}</p>;
  if (!data) return <p className="text-mute">Loading…</p>;
  const d = data.distributions, a = data.api;
  return (<div className="space-y-6">
    <div className="flex flex-wrap justify-between items-end gap-3"><h1 className="font-serif text-3xl">Analytics</h1><RangePicker range={range} setRange={setRange} /></div>
    <div className="grid lg:grid-cols-2 gap-4">
      <Card title="Countries"><Bars label="Countries" data={d.countries} horizontal /></Card><Card title="Universities"><Bars label="Universities" data={d.universities} horizontal /></Card>
      <Card title="Degrees"><Bars label="Degrees" data={d.degrees} /></Card><Card title="Graduation years"><Bars label="Graduation years" data={d.graduation_years} /></Card>
      <Card title="Monthly discovery"><Trend label="Monthly discovery" data={d.monthly} /></Card><Card title="Qualification scores"><Bars label="Qualification scores" data={d.score} color="var(--accent)" /></Card>
      <Card title="Pipeline"><Bars label="Pipeline" data={d.pipeline} /></Card>
      <Card title="Search API usage">
        <dl className="grid grid-cols-2 gap-y-1 text-sm mb-3"><dt className="text-mute">Paid calls</dt><dd>{a.calls}</dd><dt className="text-mute">Cache hits</dt><dd>{a.cache_hits}</dd>
          <dt className="text-mute">Errors</dt><dd>{a.errors}</dd><dt className="text-mute">Spend</dt><dd>${a.cost.toFixed(2)}</dd>
          <dt className="text-mute">Query success rate</dt><dd>{pct(data.totals.discovery_success_rate)}</dd></dl>
        {a.by_provider.length ? <table className="w-full text-sm"><tbody>{a.by_provider.map((p: any) => <tr key={p.provider} className="border-t border-line"><td className="py-1">{p.provider}</td><td>{p.calls} calls</td><td className="text-right">${p.cost.toFixed(2)}</td></tr>)}</tbody></table> : <p className="text-sm text-mute">No provider calls in this range.</p>}
      </Card>
    </div></div>);
}
