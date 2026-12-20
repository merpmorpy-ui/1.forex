import { useEffect, useState } from 'react';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');

type Props = { session: { access_token: string }; refreshKey: number };
type State = { min_score: number; default_min_score: number; pairs: string[]; pairs_custom: boolean; max_pairs: number; watched_pairs: string[] };
const presets = [{ name: 'Strict', value: 1.5, note: 'few trades, strongest signals' }, { name: 'Balanced', value: 1.25, note: 'a clear candle pattern can trade alone' }, { name: 'Active', value: 1.0, note: 'more trades, weaker signals' }];

export default function PaperAiSettingsPanel({ session, refreshKey }: Props) {
  const [state, setState] = useState<State | null>(null);
  const [score, setScore] = useState(1.5);
  const [pairs, setPairs] = useState<string[]>([]);
  const [status, setStatus] = useState('');

  async function request(method: string, body?: object) {
    const response = await fetch(`${apiBase}/api/simulation/ai`, {
      method, headers: { Authorization: `Bearer ${session.access_token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The setting could not be saved.');
    return data;
  }

  useEffect(() => {
    let active = true;
    request('GET').then((data) => { if (active) { setState(data as State); setScore(data.min_score); setPairs(data.pairs); } })
      .catch((error) => { if (active) setStatus(error instanceof Error ? error.message : 'Settings could not be loaded.'); });
    return () => { active = false; };
  }, [session.access_token, refreshKey]);

  async function save(change: { min_score?: number; pairs?: string[] }, done: string) {
    try { await request('PUT', change); setStatus(done + ' It applies from the next completed candle.'); }
    catch (error) { setStatus(error instanceof Error ? error.message : 'The setting could not be saved.'); }
  }
  function togglePair(symbol: string) {
    if (!state) return;
    setPairs((current) => (current.includes(symbol) ? current.filter((item) => item !== symbol) : current.length < state.max_pairs ? [...current, symbol] : current));
  }

  if (!state) return <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Paper AI strategy</h2><p>{status || 'Loading…'}</p></div></div></section>;
  const pairsChanged = [...pairs].sort().join() !== [...state.pairs].sort().join();
  return <section className="panel instruction-panel">
    <div className="panel-heading"><div><h2>Paper AI strategy</h2><p>Your own settings for the automated paper trader. Other users cannot see or change them.</p></div></div>
    {status && <p className="import-status" role="status">{status}</p>}
    <div className="sim-learning-copy"><strong>Trade threshold: ±{score.toFixed(2)}</strong>
      <span>The AI adds up its signals into a score. It only trades when the score reaches this number in either direction. Lower means more trades from weaker evidence. The server default is {state.default_min_score}.</span>
      <span>{presets.map((preset) => <button key={preset.name} className="outline-action" style={{ marginRight: 8, opacity: Math.abs(score - preset.value) < 0.001 ? 1 : 0.65 }} onClick={() => setScore(preset.value)} title={preset.note}>{preset.name} {preset.value}</button>)}</span>
      <input type="range" min="0.5" max="3" step="0.05" value={score} onChange={(event) => setScore(Number(event.target.value))} style={{ width: '100%', maxWidth: 420 }} aria-label="Trade threshold" />
      <small>Below 1.0 the AI acts on a single weak signal. Check results in Trading simulator, Performance tab before lowering it.</small>
      <span><button className="login-submit" disabled={Math.abs(score - state.min_score) < 0.001} onClick={() => void save({ min_score: score }, `Threshold saved at ±${score.toFixed(2)}.`)}>Save threshold →</button></span></div>
    <div className="sim-learning-copy"><strong>Pairs the AI trades ({pairs.length} of {state.max_pairs} allowed)</strong>
      <span>The AI is limited to a few pairs so it does not spread thin. Only pairs an administrator watches can be chosen.</span>
      <span>{state.watched_pairs.map((symbol) => <label key={symbol} style={{ marginRight: 14, display: 'inline-block' }}><input type="checkbox" checked={pairs.includes(symbol)} disabled={!pairs.includes(symbol) && pairs.length >= state.max_pairs} onChange={() => togglePair(symbol)} /> {symbol}</label>)}</span>
      <small>{state.pairs_custom ? 'You chose these pairs.' : 'Showing the default selection until you save your own.'}</small>
      <span><button className="login-submit" disabled={!pairsChanged || pairs.length === 0} onClick={() => void save({ pairs }, `The AI will trade ${pairs.join(', ')}.`)}>Save pairs →</button></span></div>
  </section>;
}
