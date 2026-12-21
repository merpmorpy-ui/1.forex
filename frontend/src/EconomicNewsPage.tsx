import { useEffect, useState, type FormEvent } from 'react';
import { CollapsibleList } from './ui';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');
const canEditRoles = ['admin', 'researcher'];
const currencies = ['USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF', 'NZD'];

type Props = { session: { access_token: string; role: string }; refreshKey: number };
type PairNews = { symbol: string; news_bias: number | null; news_items: number; news_blackout: boolean; news_event: string | null };
type Headline = { news_id: number; headline: string; url: string; category: string; published_at: string; scores: { currency: string; sentiment: number }[] };
type EventRow = { event_id: number; currency: string; event_type: string; scheduled_at: string; importance: 'low' | 'medium' | 'high'; source: 'fred' | 'manual' };
type Blocked = { symbol: string; timeframe: string; candle_time: string; news_event: string | null; decision: string | null };
type Overview = { pairs: PairNews[]; status: { articles_24h: number; newest: string | null; unscored: number }; headlines: Headline[]; events: EventRow[]; blocked: Blocked[] };

const empty: Overview = { pairs: [], status: { articles_24h: 0, newest: null, unscored: 0 }, headlines: [], events: [], blocked: [] };
const importanceColor = { low: '#91a0b4', medium: '#f5bd62', high: '#e77979' } as const;
const badge = (color: string) => ({
  display: 'inline-block', padding: '1px 8px', borderRadius: 999, fontSize: 11, lineHeight: '18px',
  border: `1px solid ${color}`, color, whiteSpace: 'nowrap', marginRight: 6,
} as const);
const sentimentColor = (value: number) => (value > 0.15 ? '#39c996' : value < -0.15 ? '#e77979' : '#91a0b4');
const when = (value: string | null) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};
const signed = (value: number, digits = 2) => `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
const safeLink = (url: string) => (/^https?:\/\//i.test(url) ? url : null);

export default function EconomicNewsPage({ session, refreshKey }: Props) {
  const [data, setData] = useState<Overview>(empty);
  const [status, setStatus] = useState('Loading news…');
  const [form, setForm] = useState({ currency: 'USD', name: '', scheduled_at: '', importance: 'high' as 'low' | 'medium' | 'high' });
  const canEdit = canEditRoles.includes(session.role);

  async function request(path: string, method = 'GET', body?: object) {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      headers: { Authorization: `Bearer ${session.access_token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Request failed.');
    return payload;
  }

  useEffect(() => {
    let active = true;
    request('/api/news/overview')
      .then((payload) => { if (active) { setData(payload as Overview); setStatus(''); } })
      .catch((error) => { if (active) setStatus(error instanceof Error ? error.message : 'News could not be loaded.'); });
    return () => { active = false; };
  }, [session.access_token, refreshKey]);

  async function addEvent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const when = new Date(form.scheduled_at);
    if (Number.isNaN(when.getTime())) { setStatus('Choose a date and time for the event.'); return; }
    try {
      const created = await request('/api/news/events', 'POST', { currency: form.currency, name: form.name, importance: form.importance, scheduled_at: when.toISOString() }) as EventRow;
      setData((current) => ({ ...current, events: [...current.events.filter((item) => item.event_id !== created.event_id), created].sort((a, b) => a.scheduled_at.localeCompare(b.scheduled_at)) }));
      setForm({ ...form, name: '', scheduled_at: '' });
      setStatus('Event saved. The AI will pause new entries around it if its importance is high.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Event could not be saved.'); }
  }

  async function removeEvent(id: number) {
    try {
      await request(`/api/news/events/${id}`, 'DELETE');
      setData((current) => ({ ...current, events: current.events.filter((item) => item.event_id !== id) }));
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Event could not be deleted.'); }
  }

  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> MARKET INTELLIGENCE</div><h1>Economic news<span className="title-dot">.</span></h1><p className="subtitle">What recent headlines say about each currency, and the scheduled releases the AI steps aside for.</p></div></section>
    {status && <p className="import-status" role="status">{status}</p>}

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>News lean by pair</h2><p>Recency-weighted headline scores for the last 24 hours. Positive leans toward the base currency. This is a rough signal, not a forecast.</p></div><span className="instruction-count">{data.status.articles_24h} headlines in 24h · newest {when(data.status.newest)}{data.status.unscored ? ` · ${data.status.unscored} waiting to be scored` : ''}</span></div>
      <div className="sim-position-list">{data.pairs.length ? data.pairs.map((pair) => <article className="instruction-card" key={pair.symbol}><div className="instruction-card-copy"><strong>{pair.symbol}</strong><span>{pair.news_bias === null ? 'No scored headlines for this pair yet' : `Lean ${signed(pair.news_bias)} from ${pair.news_items} scored headline${pair.news_items === 1 ? '' : 's'}`}</span>{pair.news_blackout && <small style={{ color: '#f5bd62' }}>New entries paused: {pair.news_event}</small>}</div>
        <div className="instruction-state" style={{ minWidth: 110 }}><div style={{ position: 'relative', height: 8, width: 100, borderRadius: 4, background: '#202a36' }} title="-1 to +1"><div style={{ position: 'absolute', left: '50%', top: 0, height: 8, width: 1, background: '#5f6d80' }}/><div style={{ position: 'absolute', top: 0, height: 8, borderRadius: 4, background: sentimentColor(pair.news_bias ?? 0), left: `${50 + Math.min(0, (pair.news_bias ?? 0)) * 50}%`, width: `${Math.abs(pair.news_bias ?? 0) * 50}%` }}/></div></div></article>) : <div className="instruction-empty">No pairs are enabled.</div>}</div>
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Upcoming events</h2><p>While a high-importance event is within 30 minutes, the paper AI does not open new positions in pairs with that currency. FRED fills in US releases; add other central banks and FOMC yourself.</p></div></div>
      {data.events.length ? <CollapsibleList className="sim-position-list" noun="events" initial={6}>{data.events.map((item) => <article className="instruction-card" key={item.event_id}><div className="instruction-card-copy"><strong>{item.currency} · {item.event_type}</strong><span>{when(item.scheduled_at)}</span><small><span style={badge(importanceColor[item.importance])}>{item.importance}</span>{item.source === 'fred' ? 'from FRED (date only; time is the usual release time)' : 'added by hand'}</small></div>{canEdit && item.source === 'manual' && <div className="instruction-state"><button className="outline-action" onClick={() => void removeEvent(item.event_id)}>Delete</button></div>}</article>)}</CollapsibleList> : <div className="instruction-empty">No upcoming events. Add a FRED key to load US releases, or add events by hand.</div>}
      {canEdit && <form className="instruction-form" onSubmit={addEvent}><label>Currency<select value={form.currency} onChange={(event) => setForm({ ...form, currency: event.target.value })}>{currencies.map((code) => <option key={code}>{code}</option>)}</select></label><label>Event<input required minLength={3} maxLength={120} placeholder="FOMC rate decision" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })}/></label><label>When (your local time)<input type="datetime-local" required value={form.scheduled_at} onChange={(event) => setForm({ ...form, scheduled_at: event.target.value })}/></label><label>Importance<select value={form.importance} onChange={(event) => setForm({ ...form, importance: event.target.value as 'low' | 'medium' | 'high' })}><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select></label><button className="login-submit" type="submit">Add event →</button></form>}
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Entries paused by news</h2><p>Times the AI wanted to trade but a high-importance event was close.</p></div></div>
      <div className="sim-position-list">{data.blocked.length ? data.blocked.map((item, index) => <article className="instruction-card" key={`${item.symbol}-${item.timeframe}-${item.candle_time}-${index}`}><div className="instruction-card-copy"><strong>{item.symbol} · {item.timeframe} · {when(item.candle_time)}</strong><span>Wanted to go {item.decision ?? '—'} · paused for {item.news_event ?? 'an event'}</span></div></article>) : <div className="instruction-empty">Nothing has been paused yet.</div>}</div>
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Recent headlines</h2><p>All market headlines, including ones that move every pair. A headline is scored for a currency only if it names exactly one tracked currency.</p></div></div>
      {data.headlines.length ? <CollapsibleList className="sim-position-list" noun="headlines" initial={8}>{data.headlines.map((item) => { const link = safeLink(item.url); return <article className="instruction-card" key={item.news_id}><div className="instruction-card-copy"><strong>{link ? <a href={link} target="_blank" rel="noreferrer noopener">{item.headline}</a> : item.headline}</strong><span>{when(item.published_at)}{item.category ? ` · ${item.category}` : ''}</span><small>{item.scores.length ? item.scores.map((score) => <span key={score.currency} style={badge(sentimentColor(Number(score.sentiment)))}>{score.currency} {signed(Number(score.sentiment))}</span>) : 'Market-wide: no single currency named'}</small></div></article>; })}</CollapsibleList> : <div className="instruction-empty">No headlines stored yet. Add FINNHUB_API_KEY to backend/.env and let the scheduler run, or run python -m app.news_runner run.</div>}
    </section>
  </section>;
}
