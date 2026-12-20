import { useEffect, useState } from 'react';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');
const canEditRoles = ['admin', 'researcher'];

type Props = { session: { access_token: string; role: string; username?: string }; refreshKey: number; onImportCsv: () => void };
type Source = { source_name: string; source_type: string; enabled: boolean; candles: number; newest: string | null; timeframes: string[] };
type KeyInfo = { name: string; configured: boolean; enables: string; variables: string };
type Sources = {
  sources: Source[]; keys: KeyInfo[];
  paper_ai: { timeframes: string[]; min_score: number; stop_atr: number; target_atr: number; max_open: number; max_bars: number; spread_pips: number; quantity: number; min_balance: number };
  news: { scorer: string; poll_seconds: number; half_life_hours: number; blackout_importance: string; blackout_before_minutes: number; blackout_after_minutes: number };
};
type CatalogPair = { symbol: string; note: string; added: boolean; enabled: boolean };
type Scheduler = { status: 'not_started' | 'running' | 'stale'; last_run_at?: string | null; evaluated?: number; matched?: number; skipped?: number; timeframes?: string[] };

const empty: Sources = {
  sources: [], keys: [],
  paper_ai: { timeframes: [], min_score: 0, stop_atr: 0, target_atr: 0, max_open: 0, max_bars: 0, spread_pips: 0, quantity: 0, min_balance: 0 },
  news: { scorer: '—', poll_seconds: 0, half_life_hours: 0, blackout_importance: '—', blackout_before_minutes: 0, blackout_after_minutes: 0 },
};
const badge = (color: string) => ({
  display: 'inline-block', padding: '1px 8px', borderRadius: 999, fontSize: 11, lineHeight: '18px',
  border: `1px solid ${color}`, color, whiteSpace: 'nowrap', marginRight: 6,
} as const);
const when = (value: string | null | undefined) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};
const sourceKind: Record<string, string> = { manual: 'Manual import', forex_api: 'Live market API', news_api: 'News API', macro_api: 'Macro data API', csv: 'CSV import' };

export default function SettingsPage({ session, refreshKey, onImportCsv }: Props) {
  const [data, setData] = useState<Sources>(empty);
  const [scheduler, setScheduler] = useState<Scheduler>({ status: 'not_started' });
  const [catalog, setCatalog] = useState<CatalogPair[]>([]);
  const [busyPair, setBusyPair] = useState('');
  const [passwords, setPasswords] = useState({ current: '', next: '', confirm: '' });
  const [deleteForm, setDeleteForm] = useState({ confirmName: '', password: '' });
  const [status, setStatus] = useState('Loading settings…');
  const canEdit = canEditRoles.includes(session.role);
  const isAdmin = session.role === 'admin';

  useEffect(() => {
    let active = true;
    const headers = { Authorization: `Bearer ${session.access_token}` };
    if (isAdmin) fetch(`${apiBase}/api/system/sources`, { headers })
      .then(async (response) => {
        const payload = await response.json();
        if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Settings could not be loaded.');
        return payload as Sources;
      })
      .then((payload) => { if (active) { setData(payload); setStatus(''); } })
      .catch((error) => { if (active) setStatus(error instanceof Error ? error.message : 'Settings could not be loaded.'); });
    else setStatus('');
    fetch(`${apiBase}/api/market/catalog`, { headers })
      .then((response) => response.json())
      .then((payload) => { if (active) setCatalog((payload.pairs ?? []) as CatalogPair[]); })
      .catch(() => undefined);
    fetch(`${apiBase}/api/analysis/status`, { headers })
      .then((response) => response.json())
      .then((payload) => { if (active) setScheduler(payload as Scheduler); })
      .catch(() => { if (active) setScheduler({ status: 'not_started' }); });
    return () => { active = false; };
  }, [session.access_token, refreshKey]);

  async function togglePair(pair: CatalogPair) {
    setBusyPair(pair.symbol);
    setStatus(pair.enabled ? `Stopping ${pair.symbol}…` : `Checking that the data provider has ${pair.symbol}…`);
    try {
      const response = await fetch(`${apiBase}/api/market/catalog/${encodeURIComponent(pair.symbol.replace('/', '_'))}`, {
        method: 'PUT', headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !pair.enabled }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'The pair could not be changed.');
      setCatalog((current) => current.map((item) => (item.symbol === pair.symbol ? { ...item, added: true, enabled: !pair.enabled } : item)));
      setStatus(pair.enabled ? `${pair.symbol} is no longer watched. Its stored candles are kept.` : `${pair.symbol} is now watched. The scheduler loads its history within a few minutes, so keep it running.`);
    } catch (error) { setStatus(error instanceof Error ? error.message : 'The pair could not be changed.'); }
    setBusyPair('');
  }

  async function accountRequest(path: string, method: string, body: object) {
    const response = await fetch(`${apiBase}${path}`, { method, headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'The request failed.');
    return payload;
  }
  async function changePassword() {
    if (passwords.next !== passwords.confirm) { setStatus('The new passwords are not the same.'); return; }
    try {
      await accountRequest('/api/auth/change-password', 'POST', { current_password: passwords.current, new_password: passwords.next });
      sessionStorage.clear();  // other sessions end when the password changes, so sign in again with the new one
      window.location.reload();
    } catch (error) { setStatus(error instanceof Error ? error.message : 'The password could not be changed.'); }
  }
  async function deleteAccount() {
    try {
      await accountRequest('/api/auth/me', 'DELETE', { password: deleteForm.password });
      sessionStorage.clear();
      window.location.reload();
    } catch (error) { setStatus(error instanceof Error ? error.message : 'The account could not be deleted.'); }
  }

  const schedulerLook = scheduler.status === 'running' ? { text: 'Running', color: '#39c996' } : scheduler.status === 'stale' ? { text: 'Stale', color: '#f5bd62' } : { text: 'Not running', color: '#e77979' };

  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> WORKSPACE</div><h1>Settings<span className="title-dot">.</span></h1><p className="subtitle">Where your data comes from, which services are connected, and how the AI is configured.</p></div></section>
    {status && <p className="import-status" role="status">{status}</p>}

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Your account</h2><p>Signed in as {session.username ?? 'you'}. We keep only your username and a hashed password. Your paper account, decisions, deposits and backtests belong to you alone.</p></div></div>
      <form className="instruction-form" onSubmit={(event) => { event.preventDefault(); void changePassword(); }}><label>Current password<input type="password" required autoComplete="current-password" value={passwords.current} onChange={(event) => setPasswords({ ...passwords, current: event.target.value })}/></label><label>New password (12 or more characters)<input type="password" required minLength={12} maxLength={128} autoComplete="new-password" value={passwords.next} onChange={(event) => setPasswords({ ...passwords, next: event.target.value })}/></label><label>Repeat new password<input type="password" required autoComplete="new-password" value={passwords.confirm} onChange={(event) => setPasswords({ ...passwords, confirm: event.target.value })}/></label><button className="login-submit" type="submit">Change password →</button></form>
      <form className="instruction-form" onSubmit={(event) => { event.preventDefault(); void deleteAccount(); }}><label>To delete your account, type your username<input required autoComplete="off" value={deleteForm.confirmName} onChange={(event) => setDeleteForm({ ...deleteForm, confirmName: event.target.value })}/></label><label>Your password<input type="password" required autoComplete="current-password" value={deleteForm.password} onChange={(event) => setDeleteForm({ ...deleteForm, password: event.target.value })}/></label><button className="outline-action" type="submit" disabled={deleteForm.confirmName.trim().toLowerCase() !== (session.username ?? '').toLowerCase() || !deleteForm.password}>Delete my account and all its data</button></form>
      <p className="sim-learning-copy"><small>Deleting is permanent. Anonymous totals already pooled for the AI's learning (counts and averages with no names) cannot be taken back out.</small></p>
    </section>

    {isAdmin ? null : <p className="sim-learning-copy"><small>Server settings and key status are visible to administrators only.</small></p>}
    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Background scheduler</h2><p>The separate process that collects candles, runs the analysis and lets the AI decide.</p></div><span style={badge(schedulerLook.color)}>{schedulerLook.text}</span></div>
      <div className="sim-learning-copy"><strong>Last check {when(scheduler.last_run_at)}</strong><span>{scheduler.status === 'not_started' ? 'Start it from backend/ with: python -m app.scheduler' : `${scheduler.evaluated ?? 0} rule checks · ${scheduler.matched ?? 0} matched · ${scheduler.skipped ?? 0} waiting${scheduler.timeframes?.length ? ` · timeframes ${scheduler.timeframes.join(', ')}` : ''}`}</span></div>
    </section>

    {isAdmin && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Market data sources</h2><p>Completed candles stored in your database, by source.</p></div>{canEdit && <button className="outline-action" onClick={onImportCsv}>Import a CSV →</button>}</div>
      <div className="sim-position-list">{data.sources.length ? data.sources.map((source) => <article className="instruction-card" key={source.source_name}><div className="instruction-card-copy"><strong>{source.source_name} <span style={badge(source.enabled ? '#39c996' : '#91a0b4')}>{source.enabled ? 'Enabled' : 'Disabled'}</span></strong><span>{sourceKind[source.source_type] ?? source.source_type} · {source.candles.toLocaleString()} candles{source.timeframes.length ? ` · ${source.timeframes.join(', ')}` : ''}</span><small>{source.candles ? `Newest candle ${when(source.newest)}` : 'No candles from this source yet'}</small></div></article>) : <div className="instruction-empty">No data sources are registered. Re-apply the database schema.</div>}</div>
    </section>}

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Watched pairs</h2><p>The most traded pairs. Each one the scheduler watches is collected, analysed and available to the paper AI. Every pair here includes USD, so profit converts to dollars exactly.</p></div><span className="instruction-count">{catalog.filter((pair) => pair.enabled).length} watched</span></div>
      <div className="sim-position-list">{catalog.length ? catalog.map((pair) => <article className="instruction-card" key={pair.symbol}><div className="instruction-card-copy"><strong>{pair.symbol} <span style={badge(pair.enabled ? '#39c996' : '#91a0b4')}>{pair.enabled ? 'Watched' : 'Not watched'}</span></strong><span>{pair.note}</span></div>{isAdmin && <div className="instruction-state"><button className="outline-action" disabled={busyPair !== ''} onClick={() => void togglePair(pair)}>{pair.enabled ? 'Stop watching' : 'Watch'}</button></div>}</article>) : <div className="instruction-empty">The pair list could not be loaded.</div>}</div>
      <p className="sim-learning-copy"><small>Share of turnover: BIS Triennial Survey, April 2025 (published every three years). Only administrators can change this list. A pair is added only if the data provider can supply it, and cannot be stopped while it has open paper positions. Cross pairs such as EUR/GBP are not offered yet because their profit needs a live conversion rate.</small></p>
    </section>

    {isAdmin && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Connected services</h2><p>Keys are read from backend/.env and are never shown or sent to this page, only whether they are set. To change one, edit the file and restart the API and the scheduler.</p></div></div>
      <div className="sim-position-list">{data.keys.map((item) => <article className="instruction-card" key={item.name}><div className="instruction-card-copy"><strong>{item.name} <span style={badge(item.configured ? '#39c996' : '#f5bd62')}>{item.configured ? 'Key found' : 'Not set'}</span></strong><span>{item.enables}</span><small>Set in backend/.env: {item.variables}</small></div></article>)}</div>
    </section>}

    {isAdmin && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Paper trading AI</h2><p>Server settings, read-only. Each user chooses their own timeframes on the Trading simulator page.</p></div></div>
      <div className="sim-learning-copy"><span>Timeframes analysed: {data.paper_ai.timeframes.join(', ') || '—'} · minimum score ±{data.paper_ai.min_score} · stop {data.paper_ai.stop_atr}× ATR · target {data.paper_ai.target_atr}× ATR</span><span>Up to {data.paper_ai.max_open} open positions · the AI needs at least ${data.paper_ai.min_balance} cash to open a trade · time stop after {data.paper_ai.max_bars} candles · spread {data.paper_ai.spread_pips} pips · {data.paper_ai.quantity.toLocaleString()} units per trade</span><small>Environment variables beginning PAPER_AI_ in backend/.env.</small></div>
    </section>}

    {isAdmin && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>News</h2><p>How headlines are fetched and used.</p></div></div>
      <div className="sim-learning-copy"><span>Checked every {data.news.poll_seconds} seconds · scorer {data.news.scorer} · headline influence halves every {data.news.half_life_hours} hours</span><span>Entries pause {data.news.blackout_before_minutes} minutes before and {data.news.blackout_after_minutes} after {data.news.blackout_importance}-importance events</span><small>Environment variables beginning NEWS_ in backend/.env.</small></div>
    </section>}
  </section>;
}
