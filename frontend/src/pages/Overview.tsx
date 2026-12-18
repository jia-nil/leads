import { Bars, Card, RangePicker, Stat, Trend, pct, useAnalytics } from "../ui";

export default function Overview() {
  const { data, range, setRange, error } = useAnalytics();
  if (error) return <p role="alert" className="text-red-600">{error}</p>;
  if (!data) return <p className="text-mute">Loading…</p>;
  const t = data.totals, d = data.distributions;
  return (<div className="space-y-6">
    <div className="flex flex-wrap justify-between items-end gap-3"><h1 className="font-serif text-3xl">Overview</h1><RangePicker range={range} setRange={setRange} /></div>
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <Stat label="Unique profiles" value={t.unique_profiles} hint={`${t.discovered_hits} search hits processed`} />
      <Stat label="Verified" value={t.verified} /><Stat label="High relevance" value={t.high_relevance} />
      <Stat label="Shortlisted / placed" value={`${t.shortlisted} / ${t.placed}`} />
      <Stat label="Discovery success" value={pct(t.discovery_success_rate)} hint={`${t.queries_ok} ok, ${t.queries_failed} failed queries`} />
      <Stat label="Paid search calls" value={data.api.calls} hint={`${data.api.cache_hits} served from cache`} />
      <Stat label="API spend" value={`$${data.api.cost.toFixed(2)}`} /><Stat label="Countries" value={d.countries.length} hint="top 10 shown below" />
    </div>
    <div className="grid lg:grid-cols-2 gap-4">
      <Card title="Candidate pipeline"><Bars label="Candidate pipeline" data={d.pipeline} /></Card>
      <Card title="Profiles discovered per month"><Trend label="Profiles discovered per month" data={d.monthly} /></Card>
      <Card title="Top countries of study"><Bars label="Top countries of study" data={d.countries} horizontal /></Card>
      <Card title="Score distribution"><Bars label="Score distribution" data={d.score} color="var(--accent)" /></Card>
    </div></div>);
}
