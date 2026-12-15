import { useEffect, useState } from 'react';
import { CollapsibleList } from './ui';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');

type Props = { session: { access_token: string; role: string }; refreshKey: number };
type Assessment = {
  symbol: string; timeframe: string; candle_time: string; close: number; score: number; decision: 'long' | 'short' | null; min_score: number;
  components: Record<string, number>; multipliers: Record<string, number>; regime: string | null; regime_shift: string | null;
  higher_regime: string | null; higher_timeframe: string | null; patterns: { pattern_type: string; confidence: number; trend_context: string }[];
  rsi14: number | null; vp: { poc: number; val: number; vah: number; weighted_by: string } | null; vp_position: string | null;
  news_bias: number | null; news_items: number; news_blackout: boolean; news_event: string | null;
};
type Learned = { key: string; multiplier: number; samples: number; avg_r: number };
type Tracking = { key: string; samples: number };
type Gate = { folds_won?: number; folds_needed?: number; pooled_gain_r?: number | null; confidence?: number | null; reason?: string; passed?: boolean };
type Run = { run_id: number; created_at: string; accepted: boolean; saved: boolean; gate: Gate | null; has_test: boolean };
type Payload = { assessments: Assessment[]; strategy_version: string; min_samples: number; closed_trades_learned: number; learned: Learned[]; tracking: Tracking[]; replay_runs: Run[] };

const empty: Payload = { assessments: [], strategy_version: '—', min_samples: 30, closed_trades_learned: 0, learned: [], tracking: [], replay_runs: [] };
const regimeName: Record<string, string> = { uptrend: 'Uptrend', downtrend: 'Downtrend', ranging: 'Ranging', insufficient_data: 'Not enough data' };
const vpName: Record<string, string> = { below_value: 'Below value area', above_value: 'Above value area', inside: 'Inside value area' };
const badge = (color: string) => ({
  display: 'inline-block', padding: '1px 8px', borderRadius: 999, fontSize: 11, lineHeight: '18px',
  border: `1px solid ${color}`, color, whiteSpace: 'nowrap', marginRight: 6,
} as const);
const signed = (value: number, digits = 2) => `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
const when = (value: string) => { const date = new Date(value); return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }); };
const label = (name: string) => name.replaceAll('_', ' ');
const keyName = (key: string) => key.split('|').map(label).join(' · ');
const price = (value: number) => (value >= 20 ? value.toFixed(3) : value.toFixed(5));

export default function AiAnalysisPage({ session, refreshKey }: Props) {
  const [data, setData] = useState<Payload>(empty);
  const [status, setStatus] = useState('Loading the AI’s current view…');

  useEffect(() => {
    let active = true;
    fetch(`${apiBase}/api/analysis/assessments`, { headers: { Authorization: `Bearer ${session.access_token}` } })
      .then(async (response) => {
        const payload = await response.json();
        if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Assessments could not be loaded.');
        return payload as Payload;
      })
      .then((payload) => { if (active) { setData(payload); setStatus(payload.assessments.length ? '' : 'Not enough stored candles yet. Import history or let the collector run.'); } })
      .catch((error) => { if (active) setStatus(error instanceof Error ? error.message : 'Assessments could not be loaded.'); });
    return () => { active = false; };
  }, [session.access_token, refreshKey]);

  const symbols = [...new Set(data.assessments.map((item) => item.symbol))];

  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> HYBRID INTELLIGENCE</div><h1>AI analysis<span className="title-dot">.</span></h1><p className="subtitle">The AI’s current lean on every pair and timeframe, and exactly which signals produced it. Nothing here places a trade.</p></div></section>
    {status && <p className="import-status" role="status">{status}</p>}

    {symbols.map((symbol) => <section className="panel instruction-panel" key={symbol}><div className="panel-heading"><div><h2>{symbol}</h2><p>Strategy {data.strategy_version} · a lean needs a score of at least ±{data.assessments[0]?.min_score ?? 1.5}</p></div></div>
      <div className="sim-position-list">{data.assessments.filter((item) => item.symbol === symbol).map((item) => {
        const look = item.decision === 'long' ? { text: 'Leans long', color: '#39c996' } : item.decision === 'short' ? { text: 'Leans short', color: '#e77979' } : { text: 'No clear lean', color: '#91a0b4' };
        const parts = Object.entries(item.components).map(([name, value]) => `${label(name)} ${signed(value)}`).join(' · ');
        const scaled = Object.entries(item.multipliers).map(([name, value]) => `${label(name)} ×${value.toFixed(2)}`).join(', ');
        return <article className="instruction-card" key={item.timeframe}><div className="instruction-card-copy">
          <strong>{item.timeframe} · {price(item.close)} <span style={badge(look.color)}>{look.text}</span><span style={badge('#72a7ff')}>Score {signed(item.score)}</span>{item.news_blackout && <span style={badge('#f5bd62')}>Paused: {item.news_event}</span>}</strong>
          <span>{parts ? `Because: ${parts}` : 'No signals are active on the latest candle.'}</span>
          <small>{item.regime ? `Regime ${regimeName[item.regime] ?? item.regime}` : 'Regime not stored yet'}{item.regime_shift ? ` (shift ${item.regime_shift.replace('->', ' → ')})` : ''}{item.higher_regime ? ` · ${item.higher_timeframe} is ${regimeName[item.higher_regime] ?? item.higher_regime}` : ''}{item.rsi14 != null ? ` · RSI ${item.rsi14.toFixed(1)}` : ''}</small>
          <small>{item.patterns.length ? `Patterns: ${item.patterns.map((pattern) => label(pattern.pattern_type)).join(', ')}` : 'No candle pattern on this candle'}{item.vp_position ? ` · ${vpName[item.vp_position]}${item.vp ? ` (${price(item.vp.val)}–${price(item.vp.vah)}, ${item.vp.weighted_by === 'tick_volume' ? 'volume' : 'time at price'})` : ''}` : ''}{item.news_bias != null ? ` · News lean ${signed(item.news_bias)} from ${item.news_items}` : ''}{scaled ? ` · Learned scaling: ${scaled}` : ''} · Candle {when(item.candle_time)}</small>
        </div></article>;
      })}</div></section>)}

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>What the AI has learned</h2><p>Signal weights are scaled up or down by how closed trades turned out, per signal, timeframe and market regime. A weight only moves after {data.min_samples} closed trades for that exact combination.</p></div><span className="instruction-count">{data.closed_trades_learned} closed trades learned from</span></div>
      {data.learned.length ? <CollapsibleList className="sim-position-list" noun="weights" initial={8}>{data.learned.map((item) => <article className="instruction-card" key={item.key}><div className="instruction-card-copy"><strong>{keyName(item.key)}</strong><span>{item.samples} trades · average {signed(item.avg_r)} R</span></div><div className="instruction-state"><span>×{item.multiplier.toFixed(2)}</span></div></article>)}</CollapsibleList> : <div className="instruction-empty">No weight has changed yet. Every signal still uses its default weight.</div>}
      {data.tracking.length > 0 && <p className="sim-learning-copy"><small>Closest to counting: {data.tracking.map((item) => `${keyName(item.key)} (${item.samples}/${data.min_samples})`).join('; ')}</small></p>}
    </section>

    <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Validation history</h2><p>Replay studies on stored history. Learned weights are only saved when they beat the defaults across walk-forward windows the AI never trained on.</p></div></div>
      <div className="sim-position-list">{data.replay_runs.length ? data.replay_runs.map((run) => <article className="instruction-card" key={run.run_id}><div className="instruction-card-copy"><strong>{when(run.created_at)}</strong><span>{run.saved ? 'Passed and saved' : run.accepted ? 'Passed, not saved' : 'Not promoted'}{run.has_test ? ' · final test viewed' : ''}</span><small>{run.gate ? `${run.gate.folds_won ?? 0} of ${run.gate.folds_needed ?? 0}+ windows improved · gain ${run.gate.pooled_gain_r == null ? '—' : signed(run.gate.pooled_gain_r, 3)} R · confidence ${run.gate.confidence == null ? '—' : `${Math.round(run.gate.confidence * 100)}%`}${run.gate.reason ? ` · ${run.gate.reason}` : ''}` : ''}</small></div></article>) : <div className="instruction-empty">No replay study has been run. From backend/: python -m app.paper_ai_replay</div>}</div>
    </section>
    <p className="sim-learning-copy"><small>For research and simulation only. A lean is the sum of rule-based signals, not a prediction of price.</small></p>
  </section>;
}
