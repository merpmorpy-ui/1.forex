import { useEffect, useState, type FormEvent } from 'react';

const apiBase = 'http://127.0.0.1:8000';
const canEditRoles = ['admin', 'researcher'];

type Props = { session: { access_token: string; role: string }; refreshKey: number };
type Position = {
  position_id: number; symbol: string; side: 'long' | 'short'; quantity: number; entry_price: number; mark_price: number;
  unrealized_pnl: number; realized_pnl: number | null; opened_at: string; closed_at: string | null;
  opened_by: string | null; timeframe: string | null; stop_price: number | null; target_price: number | null; exit_reason: string | null;
};
type Account = { starting_balance: number; balance: number; equity: number; realized_pnl: number; unrealized_pnl: number };
type Decision = {
  event_id: number; symbol: string; timeframe: string; candle_time: string; action: string; strategy_version: string;
  score: number | null; decision: string | null; components: Record<string, number>; blocked: string | null;
  regime: string | null; exit_reason: string | null; r_multiple: number | null; pnl: number | null;
  news_bias: number | null; news_event: string | null;
};
type PerfRow = { label: string; trades: number; win_rate: number; avg_r: number; net_pnl: number };
type Performance = { by_timeframe: PerfRow[]; by_signal: PerfRow[]; by_exit: PerfRow[] };
type AiState = { enabled: boolean; timeframes: string[]; available_timeframes: string[]; shared_learning: { observations: number; win_rate: number; net_pnl: number; strategy_version: string } };
type Backtest = { backtest_id: number; symbol: string; timeframe: string; parameters: { oversold: number; overbought: number; candles: number }; results: { trade_count: number; win_rate: number; net_pnl: number; max_drawdown: number }; created_at: string };

const emptyAi: AiState = { enabled: false, timeframes: [], available_timeframes: [], shared_learning: { observations: 0, win_rate: 0, net_pnl: 0, strategy_version: '—' } };
const emptyPerformance: Performance = { by_timeframe: [], by_signal: [], by_exit: [] };

function price(value: number | null) {
  if (value === null || Number.isNaN(value)) return '—';
  return value >= 20 ? value.toFixed(3) : value.toFixed(5);
}
function money(value: number) { return `${value >= 0 ? '+' : '-'}$${Math.abs(value).toFixed(2)}`; }
function signed(value: number, digits = 2) { return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`; }
function when(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}
const badge = (color: string) => ({
  display: 'inline-block', padding: '1px 8px', borderRadius: 999, fontSize: 11, lineHeight: '18px',
  border: `1px solid ${color}`, color, whiteSpace: 'nowrap',
} as const);
const actionLook: Record<string, { text: string; color: string }> = {
  open_long: { text: 'Opened long', color: '#39c996' }, open_short: { text: 'Opened short', color: '#e77979' },
  close_long: { text: 'Closed long', color: '#f5bd62' }, close_short: { text: 'Closed short', color: '#f5bd62' },
  hold: { text: 'Hold', color: '#91a0b4' },
};
const exitName: Record<string, string> = { stop: 'Stop hit', target: 'Target hit', time: 'Time stop', reversal: 'Opposite signal' };
const signalName = (key: string) => key.replaceAll('_', ' ');

export default function SimulatorPage({ session, refreshKey }: Props) {
  const [status, setStatus] = useState('');
  const [account, setAccount] = useState<Account | null>(null);
  const [positions, setPositions] = useState<Position[]>([]);
  const [ai, setAi] = useState<AiState>(emptyAi);
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [hideHolds, setHideHolds] = useState(true);
  const [performance, setPerformance] = useState<Performance>(emptyPerformance);
  const [backtests, setBacktests] = useState<Backtest[]>([]);
  const [backtestForm, setBacktestForm] = useState({ symbol: 'EUR/USD', timeframe: 'H1', oversold: '30', overbought: '70', quantity: '1000', spread_pips: '1', slippage_pips: '0.2', limit: '5000' });
  const canEdit = canEditRoles.includes(session.role);

  async function request(path: string, method = 'GET', body?: object) {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      headers: { Authorization: `Bearer ${session.access_token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Simulator request failed.');
    return data;
  }

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const [accountData, backtestData, aiData, performanceData] = await Promise.all([
          request('/api/simulation/account'), request('/api/simulation/backtests'),
          request('/api/simulation/ai'), request('/api/simulation/ai/performance'),
        ]);
        const decisionData = await request(`/api/simulation/ai/decisions?limit=100&include_hold=${hideHolds ? 'false' : 'true'}`);
        if (!active) return;
        const raw = accountData.account as Record<keyof Account, unknown>;
        setAccount({ starting_balance: Number(raw.starting_balance), balance: Number(raw.balance), equity: Number(raw.equity), realized_pnl: Number(raw.realized_pnl), unrealized_pnl: Number(raw.unrealized_pnl) });
        setPositions((accountData.positions as Record<string, unknown>[]).map((row) => ({
          ...(row as unknown as Position),
          quantity: Number(row.quantity), entry_price: Number(row.entry_price), mark_price: Number(row.mark_price),
          unrealized_pnl: Number(row.unrealized_pnl), realized_pnl: row.realized_pnl == null ? null : Number(row.realized_pnl),
          stop_price: row.stop_price == null ? null : Number(row.stop_price), target_price: row.target_price == null ? null : Number(row.target_price),
        })));
        setBacktests(backtestData.backtests as Backtest[]);
        setAi(aiData as AiState);
        setDecisions(decisionData.decisions as Decision[]);
        setPerformance(performanceData as Performance);
        setStatus('');
      } catch (error) { if (active) setStatus(error instanceof Error ? error.message : 'Simulator data could not be loaded.'); }
    };
    void load();
    return () => { active = false; };
  }, [session.access_token, refreshKey, hideHolds]);

  async function updateAi(change: { enabled?: boolean; timeframes?: string[] }) {
    try {
      const result = await request('/api/simulation/ai', 'PUT', change) as { enabled: boolean; timeframes: string[] };
      setAi((current) => ({ ...current, enabled: result.enabled, timeframes: result.timeframes }));
      setStatus(change.timeframes ? 'Timeframes saved. They apply from the next completed candle.' : result.enabled ? 'Automated paper trading enabled.' : 'Automated paper trading paused.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Could not update the AI setting.'); }
  }
  function toggleTimeframe(timeframe: string) {
    const next = ai.timeframes.includes(timeframe) ? ai.timeframes.filter((item) => item !== timeframe) : [...ai.timeframes, timeframe];
    if (!next.length) { setStatus('Keep at least one timeframe selected.'); return; }
    void updateAi({ timeframes: next });
  }

  async function submitBacktest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setStatus('Running historical backtest…');
    try {
      const result = await request('/api/simulation/backtests', 'POST', { ...backtestForm, oversold: Number(backtestForm.oversold), overbought: Number(backtestForm.overbought), quantity: Number(backtestForm.quantity), spread_pips: Number(backtestForm.spread_pips), slippage_pips: Number(backtestForm.slippage_pips), limit: Number(backtestForm.limit) }) as Backtest;
      setBacktests((current) => [result, ...current.filter((item) => item.backtest_id !== result.backtest_id)]);
      setStatus('Backtest complete. Results were saved to your history.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Backtest failed.'); }
  }

  const openPositions = positions.filter((position) => !position.closed_at);
  const closedPositions = positions.filter((position) => position.closed_at).slice(0, 20);

  const perfTable = (title: string, rows: PerfRow[], name: (label: string) => string) => (
    <div className="sim-position-list" style={{ marginBottom: 16 }}>
      <strong style={{ fontSize: 13 }}>{title}</strong>
      {rows.length ? rows.map((row) => <article className="instruction-card" key={row.label}><div className="instruction-card-copy"><strong>{name(row.label)}</strong><span>{row.trades} closed trades · {row.win_rate}% wins · average {signed(row.avg_r)} R</span></div><div className="instruction-state"><span>{money(row.net_pnl)}</span></div></article>) : <div className="instruction-empty">No closed trades yet.</div>}
    </div>
  );

  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> PAPER TRADING & RESEARCH</div><h1>Trading simulator<span className="title-dot">.</span></h1><p className="subtitle">An automated trader using simulated money. It decides, sizes its risk and exits on its own.</p></div></section>
    {status && <p className="import-status" role="status">{status}</p>}
    <div className="sim-stat-grid">{[['Starting balance', account ? `$${account.starting_balance.toFixed(2)}` : '—'], ['Cash balance', account ? `$${account.balance.toFixed(2)}` : '—'], ['Paper equity', account ? `$${account.equity.toFixed(2)}` : '—'], ['Open P&L', account ? money(account.unrealized_pnl) : '—']].map(([label, value]) => <article className="panel sim-stat" key={label}><span>{label}</span><strong>{value}</strong></article>)}</div>

    <section className="panel instruction-panel">
      <div className="panel-heading"><div><h2>Automated paper trader</h2><p>Strategy {ai.shared_learning.strategy_version} · virtual fills only · stop, target and spread modelled on every trade</p></div>{canEdit && <button className="outline-action" onClick={() => void updateAi({ enabled: !ai.enabled })}>{ai.enabled ? 'Pause AI' : 'Enable AI'}</button>}</div>
      <div className="sim-learning-copy">
        <strong>Timeframes it trades</strong>
        <span>{ai.available_timeframes.length ? ai.available_timeframes.map((timeframe) => <label key={timeframe} style={{ marginRight: 16 }}><input type="checkbox" checked={ai.timeframes.includes(timeframe)} disabled={!canEdit} onChange={() => toggleTimeframe(timeframe)}/> {timeframe}</label>) : 'No timeframes are configured on the server.'}</span>
        <small>Only timeframes the server analyses can be chosen (PAPER_AI_TIMEFRAMES).</small>
      </div>
      <div className="sim-learning-copy"><strong>Shared learning pool</strong><span>{ai.shared_learning.observations} closed trade outcomes · {ai.shared_learning.win_rate}% winning · net P&amp;L ${ai.shared_learning.net_pnl.toFixed(2)} across participating accounts</span><small>Signal weights adapt from closed trades. Weights learned from replayed history are only used if they pass a walk-forward check on data they never saw. Results are recorded for analysis and are not a prediction of future performance.</small></div>
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Open positions</h2><p>Read-only. The AI opens and closes every position. P&L is in US dollars and excludes nothing but slippage.</p></div></div>
      <div className="sim-position-list">{openPositions.length ? openPositions.map((position) => <article className="instruction-card" key={position.position_id}><div className="instruction-card-copy"><strong>{position.symbol} · {position.side.toUpperCase()} · {position.timeframe ?? 'H1'} · {position.quantity.toLocaleString()} units</strong><span>Entry {price(position.entry_price)} · Mark {price(position.mark_price)} · Stop {price(position.stop_price)} · Target {price(position.target_price)}</span><small>Opened {when(position.opened_at)} · Unrealized P&L {money(position.unrealized_pnl)}</small></div></article>) : <div className="instruction-empty">No open positions.</div>}</div>
      {closedPositions.length > 0 && <div className="sim-position-list" style={{ marginTop: 12 }}><strong style={{ fontSize: 13 }}>Recently closed</strong>{closedPositions.map((position) => <article className="instruction-card" key={position.position_id}><div className="instruction-card-copy"><strong>{position.symbol} · {position.side.toUpperCase()} · {position.timeframe ?? 'H1'}</strong><span>Entry {price(position.entry_price)} · Exit {price(position.mark_price)}{position.exit_reason ? ` · ${exitName[position.exit_reason] ?? position.exit_reason}` : ''}</span><small>Closed {position.closed_at ? when(position.closed_at) : '—'} · Realized P&L {money(position.realized_pnl ?? 0)}{position.opened_by === 'ai' ? '' : ' · opened manually (legacy)'}</small></div></article>)}</div>}
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>AI decisions</h2><p>Why the AI acted, or did not. Score is the sum of its signals; it needs a magnitude of at least the minimum to trade.</p></div><label style={{ fontSize: 13 }}><input type="checkbox" checked={hideHolds} onChange={() => setHideHolds(!hideHolds)}/> Hide holds</label></div>
      <div className="sim-position-list">{decisions.length ? decisions.map((decision) => {
        const look = actionLook[decision.action] ?? { text: decision.action, color: '#91a0b4' };
        const parts = Object.entries(decision.components).map(([name, value]) => `${signalName(name)} ${signed(value)}`).join(' · ');
        return <article className="instruction-card" key={decision.event_id}><div className="instruction-card-copy">
          <strong>{decision.symbol} · {decision.timeframe} · {when(decision.candle_time)} <span style={badge(look.color)}>{look.text}</span>{decision.blocked && <> <span style={badge('#f5bd62')}>Blocked: {decision.blocked.replaceAll('_', ' ')}</span></>}</strong>
          <span>{decision.exit_reason ? `${exitName[decision.exit_reason] ?? decision.exit_reason} · ${decision.r_multiple == null ? '' : `${signed(decision.r_multiple)} R · `}${decision.pnl == null ? '' : money(decision.pnl)}` : `Score ${decision.score == null ? '—' : signed(decision.score)}${parts ? ` = ${parts}` : ''}`}</span>
          <small>{decision.regime ? `Regime ${decision.regime}` : ''}{decision.news_event ? ` · News event: ${decision.news_event}` : ''}{decision.news_bias != null ? ` · News bias ${signed(decision.news_bias)}` : ''}</small>
        </div></article>;
      }) : <div className="instruction-empty">No decisions yet. Enable the AI and wait for a completed candle.</div>}</div>
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Performance</h2><p>Closed trades only, each decision counted once even if several accounts took it. Average R is profit divided by the initial risk after costs.</p></div></div>
      {perfTable('By timeframe', performance.by_timeframe, (label) => label)}
      {perfTable('By signal (signals that pointed the same way as the trade)', performance.by_signal, signalName)}
      {perfTable('By exit', performance.by_exit, (label) => exitName[label] ?? label)}
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Historical RSI backtest</h2><p>Long at RSI ≤ oversold, short at RSI ≥ overbought; exit at the opposite threshold. Uses next available close and modeled transaction costs.</p></div></div>
      {canEdit && <form className="instruction-form" onSubmit={submitBacktest}><label>Pair<select value={backtestForm.symbol} onChange={(event) => setBacktestForm({ ...backtestForm, symbol: event.target.value })}>{['EUR/USD', 'GBP/USD', 'USD/JPY', 'AUD/USD'].map((pair) => <option key={pair}>{pair}</option>)}</select></label><label>Timeframe<select value={backtestForm.timeframe} onChange={(event) => setBacktestForm({ ...backtestForm, timeframe: event.target.value })}>{['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1', 'W1', 'MN1'].map((item) => <option key={item}>{item}</option>)}</select></label><label>Oversold RSI<input type="number" min="1" max="49" value={backtestForm.oversold} onChange={(event) => setBacktestForm({ ...backtestForm, oversold: event.target.value })}/></label><label>Overbought RSI<input type="number" min="51" max="99" value={backtestForm.overbought} onChange={(event) => setBacktestForm({ ...backtestForm, overbought: event.target.value })}/></label><label>Units<input type="number" min="0.01" max="1000000" step="any" value={backtestForm.quantity} onChange={(event) => setBacktestForm({ ...backtestForm, quantity: event.target.value })}/></label><label>Spread (pips)<input type="number" min="0" max="100" step="any" value={backtestForm.spread_pips} onChange={(event) => setBacktestForm({ ...backtestForm, spread_pips: event.target.value })}/></label><label>Slippage (pips)<input type="number" min="0" max="100" step="any" value={backtestForm.slippage_pips} onChange={(event) => setBacktestForm({ ...backtestForm, slippage_pips: event.target.value })}/></label><label>Max candles<input type="number" min="100" max="20000" step="100" value={backtestForm.limit} onChange={(event) => setBacktestForm({ ...backtestForm, limit: event.target.value })}/></label><button className="login-submit" type="submit">Run backtest →</button></form>}
      <div className="sim-position-list">{backtests.length ? backtests.map((item) => <article className="instruction-card" key={item.backtest_id}><div className="instruction-card-copy"><strong>{item.symbol} · {item.timeframe} · RSI {item.parameters.oversold}/{item.parameters.overbought}</strong><span>{item.parameters.candles} candles · {item.results.trade_count} closed trades · {item.results.win_rate}% wins · Max drawdown ${item.results.max_drawdown.toFixed(2)}</span><small>Net P&L {money(item.results.net_pnl)} · {when(item.created_at)}</small></div></article>) : <div className="instruction-empty">No backtests saved yet. Import historical completed candles, then run a test.</div>}</div>
    </section>
  </section>;
}
