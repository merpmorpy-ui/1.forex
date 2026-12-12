import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { Activity, ArrowDownRight, ArrowUpRight, Bell, BookOpen, ChartNoAxesCombined, ChevronDown, CircleHelp, Clock3, LayoutDashboard, LogOut, Newspaper, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, WalletCards } from 'lucide-react';
import { createChart, ColorType, CrosshairMode, CandlestickSeries, LineSeries, TickMarkType, type Time, type UTCTimestamp, type IChartApi, type ISeriesApi } from 'lightweight-charts';
type AuthSession = { access_token: string; token_type: string; username: string; role: 'admin' | 'researcher' | 'viewer' };
const apiBase = 'http://127.0.0.1:8000';
const sessionKey = 'forex-ai-session';

function readSession(): AuthSession | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(sessionKey) ?? 'null') as AuthSession | null;
    return saved?.access_token ? saved : null;
  } catch { return null; }
}

type MarketPair = {
  symbol: string;
  base_currency: string;
  quote_currency: string;
  timeframe: string;
  latest_close: number | null;
  previous_close: number | null;
  change_percent: number | null;
  last_updated: string | null;
  closes: number[];
};

type Candle = { time: number; open: number; high: number; low: number; close: number };
type IndicatorPoint = { time: number; value: number };
type IndicatorData = {
  latest: { sma20: number | null; sma50: number | null; ema12: number | null; ema26: number | null; rsi14: number | null; macd: number | null; macd_signal: number | null; macd_histogram: number | null; atr14: number | null };
  series: { sma20: IndicatorPoint[]; ema26: IndicatorPoint[] };
};
type Instruction = { instruction_id: number; name: string; description: string; configuration: { indicator: 'rsi14' | 'macd'; operator: 'below' | 'above'; threshold: number }; priority: number; enabled: boolean };
type AnalysisStatus = { status: 'not_started' | 'running' | 'stale'; last_run_at?: string | null; evaluated?: number; matched?: number; skipped?: number; timeframes?: string[] };
type ActivityEntry = { log_id: number; instruction_id: number | null; instruction_name: string; execution_status: 'succeeded' | 'skipped' | 'failed'; output: { symbol: string; timeframe: string; candle_time: string; indicator: string; value: number | null; operator: string; threshold: number; matched: boolean; message: string }; executed_at: string };
type MarketPattern = { pattern_id: number; symbol: string; timeframe: string; candle_time: string; pattern_type: string; direction: 'bullish' | 'bearish' | 'neutral'; confidence: number; details: Record<string, number | string> };
type MarketRegime = { regime_id: number; symbol: string; timeframe: string; candle_time: string; regime_type: 'uptrend' | 'downtrend' | 'ranging' | 'insufficient_data'; confidence: number; details: Record<string, number | string> };
type PaperPosition = { position_id: number; symbol: string; side: 'long' | 'short'; quantity: number; entry_price: number; mark_price: number; unrealized_pnl: number; realized_pnl: number | null; opened_at: string; closed_at: string | null };
type PaperAccount = { starting_balance: number; balance: number; equity: number; realized_pnl: number; unrealized_pnl: number };
type Backtest = { backtest_id: number; symbol: string; timeframe: string; parameters: { oversold: number; overbought: number; candles: number }; results: { trade_count: number; win_rate: number; net_pnl: number; max_drawdown: number; trades: { side: string; entry_time: string; exit_time: string; pnl: number; forced_close?: boolean }[] }; created_at: string };
type SharedLearning = { observations: number; win_rate: number; net_pnl: number; strategy_version: string };

function formatPrice(value: number | null) {
  if (value === null) return '—';
  return value >= 20 ? value.toFixed(3) : value.toFixed(5);
}

function formatChange(value: number | null) {
  if (value === null) return 'No change data';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

const regimeName: Record<string, string> = {
  uptrend: 'Uptrend', downtrend: 'Downtrend', ranging: 'Ranging', insufficient_data: 'Not enough data',
};

const badgeStyle = (color: string) => ({
  display: 'inline-block' as const, padding: '1px 8px', borderRadius: 999, fontSize: 11,
  lineHeight: '18px', border: `1px solid ${color}`, color, whiteSpace: 'nowrap' as const,
});

function RegimeShiftBadge({ regime }: { regime: MarketRegime }) {
  const shift = regime.details.shift;
  if (typeof shift !== 'string') return null;
  const [from, to] = shift.split('->');
  if (!from || !to) return null;
  const fromName = regimeName[from] ?? from;
  const toName = regimeName[to] ?? to;
  return (
    <span style={badgeStyle('#f5bd62')} title={`Regime changed from ${fromName} to ${toName} on this candle`}>
      Shift: {fromName} → {toName}
    </span>
  );
}

const contextLabel: Record<string, { text: string; color: string }> = {
  with_setup: { text: 'Reversal setup', color: '#39c996' },
  no_setup: { text: 'No setup', color: '#91a0b4' },
  neutral: { text: 'Trend-neutral', color: '#91a0b4' },
  unknown: { text: 'Context unknown', color: '#5f6d80' },
};

function TrendContextBadge({ pattern }: { pattern: MarketPattern }) {
  const context = pattern.details.trend_context;
  if (typeof context !== 'string' || !contextLabel[context]) return null;
  const prior = pattern.details.prior_regime;
  const { text, color } = contextLabel[context];
  return (
    <span style={badgeStyle(color)} title={typeof prior === 'string' ? `Trend before this candle: ${regimeName[prior] ?? prior}` : undefined}>
      {text}
    </span>
  );
}


function formatIndicator(value: number | null | undefined, digits = 5, ready = true) {
  return value == null ? ready ? '—' : 'Need more candles' : value.toFixed(digits);
}

const nav = [
  { label: 'Overview', icon: LayoutDashboard }, { label: 'Market analysis', icon: ChartNoAxesCombined },
  { label: 'AI analysis', icon: Sparkles }, { label: 'AI instructions', icon: SlidersHorizontal },
  { label: 'Trading simulator', icon: WalletCards }, { label: 'Economic news', icon: Newspaper },
];

function App() {
  const [apiStatus, setApiStatus] = useState('Checking API');
  const [active, setActive] = useState('Overview');
  const [session, setSession] = useState<AuthSession | null>(readSession);
  const [pairs, setPairs] = useState<MarketPair[]>([]);
  const [marketStatus, setMarketStatus] = useState('Sign in to load stored candles.');
  const [timeframe, setTimeframe] = useState('H1');
  const [marketRefresh, setMarketRefresh] = useState(0);
  const [importStatus, setImportStatus] = useState('');
  const [selectedPair, setSelectedPair] = useState('');
  const [candles, setCandles] = useState<Candle[]>([]);
  const [indicators, setIndicators] = useState<IndicatorData | null>(null);
  const [indicatorCandleCount, setIndicatorCandleCount] = useState<number | null>(null);
  const [instructions, setInstructions] = useState<Instruction[]>([]);
  const [analysisStatus, setAnalysisStatus] = useState<AnalysisStatus>({ status: 'not_started' });
  const [activityEntries, setActivityEntries] = useState<ActivityEntry[]>([]);
  const [activityStatus, setActivityStatus] = useState('Loading recent analysis…');
  const [marketPatterns, setMarketPatterns] = useState<MarketPattern[]>([]);
  const [marketRegimes, setMarketRegimes] = useState<MarketRegime[]>([]);
  const [structureStatus, setStructureStatus] = useState('Loading market structure…');
  const [instructionStatus, setInstructionStatus] = useState('');
  const [instructionForm, setInstructionForm] = useState({ name: '', description: '', indicator: 'rsi14' as 'rsi14' | 'macd', operator: 'below' as 'below' | 'above', threshold: '30', priority: '100' });
  const [chartStatus, setChartStatus] = useState('Choose a pair to view its candles.');
  const [paperAccount, setPaperAccount] = useState<PaperAccount | null>(null);
  const [paperPositions, setPaperPositions] = useState<PaperPosition[]>([]);
  const [simStatus, setSimStatus] = useState('');
  const [tradeForm, setTradeForm] = useState({ symbol: 'EUR/USD', side: 'long' as 'long' | 'short', quantity: '1000' });
  const [backtestForm, setBacktestForm] = useState({ symbol: 'EUR/USD', timeframe: 'H1', oversold: '30', overbought: '70', quantity: '1000', spread_pips: '1', slippage_pips: '0.2', limit: '5000' });
  const [backtests, setBacktests] = useState<Backtest[]>([]);
  const [paperAiEnabled, setPaperAiEnabled] = useState(false);
  const [sharedLearning, setSharedLearning] = useState<SharedLearning>({ observations: 0, win_rate: 0, net_pnl: 0, strategy_version: 'rsi14-fixed-v1' });

  useEffect(() => {
    fetch(`${apiBase}/api/health`)
      .then((res) => res.ok ? res.json() : Promise.reject())
      .then(() => setApiStatus('API connected'))
      .catch(() => setApiStatus('API offline'));
    if (!session?.access_token) return;
    fetch(`${apiBase}/api/auth/me`, { headers: { Authorization: `Bearer ${session.access_token}` } })
      .then((res) => res.ok ? res.json() : Promise.reject())
      .then((user) => {
        const refreshed = { ...session, username: user.username, role: user.role };
        sessionStorage.setItem(sessionKey, JSON.stringify(refreshed));
        setSession(refreshed);
      })
      .catch(() => { sessionStorage.removeItem(sessionKey); setSession(null); });
  }, [session?.access_token]);

  useEffect(() => {
    if (!session?.access_token) return;
    const timer = window.setInterval(() => setMarketRefresh((value) => value + 1), 60000);
    return () => window.clearInterval(timer);
  }, [session?.access_token]);

  useEffect(() => {
    if (!session?.access_token) return;
    const loadSimulator = async () => {
      try {
        const headers = { Authorization: `Bearer ${session.access_token}` };
        const [accountResponse, backtestResponse] = await Promise.all([
          fetch(`${apiBase}/api/simulation/account`, { headers }),
          fetch(`${apiBase}/api/simulation/backtests`, { headers }),
        ]);
        const [accountData, backtestData] = await Promise.all([accountResponse.json(), backtestResponse.json()]);
        if (!accountResponse.ok || !backtestResponse.ok) throw new Error('Simulator data could not be loaded. Apply the database schema update and try again.');
                const account = accountData.account as Record<keyof PaperAccount, unknown>;
        setPaperAccount({
          starting_balance: Number(account.starting_balance), balance: Number(account.balance),
          equity: Number(account.equity), realized_pnl: Number(account.realized_pnl),
          unrealized_pnl: Number(account.unrealized_pnl),
        });
        setPaperPositions((accountData.positions as Record<string, unknown>[]).map((position) => ({
          ...(position as unknown as PaperPosition),
          quantity: Number(position.quantity), entry_price: Number(position.entry_price),
          mark_price: Number(position.mark_price), unrealized_pnl: Number(position.unrealized_pnl),
          realized_pnl: position.realized_pnl == null ? null : Number(position.realized_pnl),
        })));
        setBacktests(backtestData.backtests as Backtest[]);
        const aiData = await simulatorRequest('/api/simulation/ai') as { enabled: boolean; shared_learning: SharedLearning };
        setPaperAiEnabled(aiData.enabled);
        setSharedLearning(aiData.shared_learning);
        setSimStatus('');
      } catch (error) { setSimStatus(error instanceof Error ? error.message : 'Simulator data could not be loaded.'); }
    };
    void loadSimulator();
  }, [session?.access_token, marketRefresh]);

  useEffect(() => {
    if (!session?.access_token) return;
    let active = true;
    const refreshStatus = () => fetch(`${apiBase}/api/analysis/status`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    }).then(async (response) => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Scheduler status is unavailable.');
      if (active) setAnalysisStatus(data as AnalysisStatus);
    }).catch(() => { if (active) setAnalysisStatus({ status: 'not_started' }); });
    const refreshActivity = () => fetch(`${apiBase}/api/analysis/activity?limit=50`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    }).then(async (response) => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Analysis history is unavailable.');
      if (active) {
        setActivityEntries(data.activity as ActivityEntry[]);
        setActivityStatus(data.activity.length ? '' : 'No results yet. Enable an instruction and wait for a completed candle.');
      }
    }).catch(() => { if (active) setActivityStatus('Recent analysis could not be loaded.'); });
    const refreshMarketStructure = async () => {
      try {
        const headers = { Authorization: `Bearer ${session.access_token}` };
        const [patternResponse, regimeResponse] = await Promise.all([
          fetch(`${apiBase}/api/analysis/patterns?limit=50`, { headers }),
          fetch(`${apiBase}/api/analysis/regimes`, { headers }),
        ]);
        const [patternData, regimeData] = await Promise.all([patternResponse.json(), regimeResponse.json()]);
        if (!patternResponse.ok || !regimeResponse.ok) throw new Error('Market structure could not be loaded.');
        if (active) {
          setMarketPatterns(patternData.patterns as MarketPattern[]);
          setMarketRegimes(regimeData.regimes as MarketRegime[]);
          setStructureStatus('Market structure updates as the scheduler processes completed candles.');
        }
      } catch {
        if (active) setStructureStatus('Market structure could not be loaded.');
      }
    };
    void refreshStatus();
    void refreshActivity();
    void refreshMarketStructure();
    const timer = window.setInterval(() => { void refreshStatus(); void refreshActivity(); void refreshMarketStructure(); }, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, [session?.access_token]);

  useEffect(() => {
    if (!session?.access_token) return;
    fetch(`${apiBase}/api/market/pairs?timeframe=${timeframe}`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail ?? 'Market data could not be loaded.');
        return data;
      })
      .then((data) => {
        setPairs(data.pairs as MarketPair[]);
        if (data.pairs.length > 0) setSelectedPair((current) => current || data.pairs[0].symbol);
        const hasCandles = (data.pairs as MarketPair[]).some((pair) => pair.latest_close !== null);
        setMarketStatus(hasCandles ? `${timeframe} · completed candles from PostgreSQL` : `No completed ${timeframe} candles in the database yet.`);
      })
      .catch((error) => setMarketStatus(error instanceof Error ? error.message : 'Market data could not be loaded.'));
  }, [session?.access_token, timeframe, marketRefresh]);

  useEffect(() => {
    if (!session?.access_token) return;
    fetch(`${apiBase}/api/instructions`, { headers: { Authorization: `Bearer ${session.access_token}` } })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail ?? 'Instructions could not be loaded.');
        return data.instructions as Instruction[];
      })
      .then(setInstructions)
      .catch((error) => setInstructionStatus(error instanceof Error ? error.message : 'Instructions could not be loaded.'));
  }, [session?.access_token]);

  useEffect(() => {
    if (!session?.access_token || !selectedPair) {
      setCandles([]);
      setChartStatus('Choose an enabled currency pair to view its candles.');
      return;
    }
    const instrument = encodeURIComponent(selectedPair.replace('/', '_'));
    setCandles([]);
    setIndicators(null);
    setIndicatorCandleCount(null);
    setChartStatus('Loading completed candles…');
    fetch(`${apiBase}/api/market/history/${instrument}?timeframe=${timeframe}&limit=1000`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail ?? 'Candles could not be loaded.');
        return data;
      })
      .then((data) => {
        const loaded = data.candles as Candle[];
        setCandles(loaded);
        setChartStatus(loaded.length
          ? `${loaded.length} completed ${timeframe} candles · ${data.source ?? 'database'}`
          : `No completed ${timeframe} candles for ${selectedPair} yet.`);
      })
      .catch((error) => setChartStatus(error instanceof Error ? error.message : 'Candles could not be loaded.'));
    fetch(`${apiBase}/api/market/indicators/${instrument}?timeframe=${timeframe}&limit=1000`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail ?? 'Indicators could not be loaded.');
        return data as IndicatorData & { candle_count: number };
      })
      .then((data) => { setIndicators(data); setIndicatorCandleCount(data.candle_count); })
      .catch(() => { setIndicators(null); setIndicatorCandleCount(0); });
  }, [session?.access_token, selectedPair, timeframe, marketRefresh]);

  function signIn(value: AuthSession) {
    sessionStorage.setItem(sessionKey, JSON.stringify(value));
    setSession(value);
  }
  function signOut() {
    sessionStorage.removeItem(sessionKey);
    setSession(null);
  }

  async function importCsv(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file || !session) return;
    setImportStatus('Importing candles…');
    try {
      const response = await fetch(`${apiBase}/api/market/import/csv`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'text/csv' },
        body: await file.text(),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Import failed.');
      setImportStatus(`${data.inserted} candles imported; ${data.skipped_duplicates} duplicates skipped.`);
      setMarketRefresh((value) => value + 1);
    } catch (reason) {
      setImportStatus(reason instanceof Error ? reason.message : 'Import failed.');
    }
  }

  async function saveInstruction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session) return;
    setInstructionStatus('Saving instruction…');
    try {
      const response = await fetch(`${apiBase}/api/instructions`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...instructionForm, threshold: Number(instructionForm.threshold), priority: Number(instructionForm.priority), enabled: false }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Instruction could not be saved.');
      setInstructions((current) => [...current, data as Instruction].sort((a, b) => a.priority - b.priority));
      setInstructionForm({ name: '', description: '', indicator: 'rsi14', operator: 'below', threshold: '30', priority: '100' });
      setInstructionStatus('Instruction saved disabled. Enable it when you are ready to use it.');
    } catch (error) {
      setInstructionStatus(error instanceof Error ? error.message : 'Instruction could not be saved.');
    }
  }

  async function toggleInstruction(instruction: Instruction) {
    if (!session) return;
    setInstructionStatus('Updating instruction…');
    try {
      const response = await fetch(`${apiBase}/api/instructions/${instruction.instruction_id}`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: instruction.name, description: instruction.description, ...instruction.configuration, priority: instruction.priority, enabled: !instruction.enabled }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Instruction could not be updated.');
      setInstructions((current) => current.map((item) => item.instruction_id === instruction.instruction_id ? data as Instruction : item));
      setInstructionStatus('Instruction updated.');
    } catch (error) {
      setInstructionStatus(error instanceof Error ? error.message : 'Instruction could not be updated.');
    }
  }

  async function simulatorRequest(path: string, method = 'GET', body?: object) {
    if (!session) return null;
    const response = await fetch(`${apiBase}${path}`, { method, headers: { Authorization: `Bearer ${session.access_token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail ?? 'Simulator request failed.');
    return data;
  }

  async function openPaperTrade(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSimStatus('Opening paper position…');
    try { await simulatorRequest('/api/simulation/positions', 'POST', { ...tradeForm, quantity: Number(tradeForm.quantity) }); setMarketRefresh((value) => value + 1); setSimStatus('Paper position opened at the latest completed H1 close.'); }
    catch (error) { setSimStatus(error instanceof Error ? error.message : 'Could not open paper position.'); }
  }

  async function closePaperTrade(positionId: number) {
    setSimStatus('Closing paper position…');
    try { await simulatorRequest(`/api/simulation/positions/${positionId}/close`, 'POST'); setMarketRefresh((value) => value + 1); setSimStatus('Paper position closed at the latest completed H1 close.'); }
    catch (error) { setSimStatus(error instanceof Error ? error.message : 'Could not close paper position.'); }
  }

  async function submitBacktest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSimStatus('Running historical backtest…');
    try { const result = await simulatorRequest('/api/simulation/backtests', 'POST', { ...backtestForm, oversold: Number(backtestForm.oversold), overbought: Number(backtestForm.overbought), quantity: Number(backtestForm.quantity), spread_pips: Number(backtestForm.spread_pips), slippage_pips: Number(backtestForm.slippage_pips), limit: Number(backtestForm.limit) }) as Backtest; setBacktests((current) => [result, ...current.filter((item) => item.backtest_id !== result.backtest_id)]); setSimStatus('Backtest complete. Results were saved to your history.'); }
    catch (error) { setSimStatus(error instanceof Error ? error.message : 'Backtest failed.'); }
  }

  async function togglePaperAi() {
    try { const result = await simulatorRequest('/api/simulation/ai', 'PUT', { enabled: !paperAiEnabled }) as { enabled: boolean }; setPaperAiEnabled(result.enabled); setSimStatus(result.enabled ? 'Automated paper trading enabled. It will act on newly completed H1 candles.' : 'Automated paper trading paused.'); }
    catch (error) { setSimStatus(error instanceof Error ? error.message : 'Could not update AI setting.'); }
  }

  if (!session) return <LoginScreen onLogin={signIn} />;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><Activity size={20} /></div><div><strong>FOREX<span>-AI</span></strong><small>MARKET INTELLIGENCE</small></div></div>
        <div className="workspace"><span className="workspace-dot" /> Research workspace <ChevronDown size={14} /></div>
        <div className="nav-label">WORKSPACE</div>
        <nav>{nav.map(({ label, icon: Icon }) => <button className={`nav-item ${active === label ? 'selected' : ''}`} key={label} onClick={() => setActive(label)}><Icon size={17} /><span>{label}</span>{label === 'AI instructions' && <span className="nav-count">{instructions.length}</span>}</button>)}</nav>
        <div className="sidebar-bottom"><div className="nav-label">SYSTEM</div><div className="system-card"><div className="system-title"><span className="live-dot" /> System status <span className="operational">Ready</span></div><p>Background analysis is standing by.</p></div><button className="nav-item"><Settings2 size={17} /><span>Settings</span></button><button className="nav-item"><CircleHelp size={17} /><span>Help & documentation</span></button></div>
        <div className="profile"><div className="avatar">{session.username.slice(0, 1).toUpperCase()}</div><div><strong>{session.username}</strong><small>{session.role}</small></div><button className="profile-logout" title="Sign out" onClick={signOut}><LogOut size={15}/></button></div>
      </aside>

      <main className="main-content">
        <header className="topbar"><div className="breadcrumbs">Workspace <span>/</span> <strong>{active}</strong></div><div className="topbar-right"><div className="market-open"><span className="live-dot" /> Market open</div><button className="icon-button" aria-label="Notifications"><Bell size={17} /><i /></button><div className="top-divider"/><div className="date-label"><Clock3 size={15}/> Tuesday, 4 Dec</div></div></header>
        <div className="page-content">
          {active === 'Trading simulator' ? <section className="instruction-page">
            <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> PAPER TRADING & RESEARCH</div><h1>Trading simulator<span className="title-dot">.</span></h1><p className="subtitle">Practice positions and test an RSI strategy on stored completed candles.</p></div></section>
            {simStatus && <p className="import-status" role="status">{simStatus}</p>}
            <div className="sim-stat-grid">{[['Starting balance', paperAccount ? `$${paperAccount.starting_balance.toFixed(2)}` : '—'], ['Cash balance', paperAccount ? `$${paperAccount.balance.toFixed(2)}` : '—'], ['Paper equity', paperAccount ? `$${paperAccount.equity.toFixed(2)}` : '—'], ['Open P&L', paperAccount ? `${paperAccount.unrealized_pnl >= 0 ? '+' : ''}$${paperAccount.unrealized_pnl.toFixed(2)}` : '—']].map(([label, value]) => <article className="panel sim-stat" key={label}><span>{label}</span><strong>{value}</strong></article>)}</div>
            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Automated paper trader</h2><p>RSI 14 on completed H1 candles · 1,000 units · virtual fills only · strategy changes require separate validation</p></div>{['admin', 'researcher'].includes(session.role) && <button className="outline-action" onClick={() => void togglePaperAi()}>{paperAiEnabled ? 'Pause AI' : 'Enable AI'}</button>}</div><div className="sim-learning-copy"><strong>Shared learning pool</strong><span>{sharedLearning.observations} closed trade outcomes · {sharedLearning.win_rate}% winning · net P&amp;L ${sharedLearning.net_pnl.toFixed(2)} across participating accounts</span><small>Accounts share anonymized trade features and outcomes. Results are recorded for analysis; the live strategy stays fixed until a separate out of sample validation process is implemented.</small></div></section>
            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Paper positions</h2><p>Fills use the latest completed H1 close; P&L excludes spread and slippage.</p></div></div>
              {['admin', 'researcher'].includes(session.role) && <form className="instruction-form" onSubmit={openPaperTrade}><label>Pair<select value={tradeForm.symbol} onChange={(event) => setTradeForm({ ...tradeForm, symbol: event.target.value })}>{['EUR/USD', 'GBP/USD', 'USD/JPY', 'AUD/USD'].map((pair) => <option key={pair}>{pair}</option>)}</select></label><label>Side<select value={tradeForm.side} onChange={(event) => setTradeForm({ ...tradeForm, side: event.target.value as 'long' | 'short' })}><option value="long">Long</option><option value="short">Short</option></select></label><label>Quantity<input type="number" min="0.01" max="1000000" step="any" required value={tradeForm.quantity} onChange={(event) => setTradeForm({ ...tradeForm, quantity: event.target.value })}/></label><button className="login-submit" type="submit">Open paper position →</button></form>}
              <div className="sim-position-list">{paperPositions.length ? paperPositions.map((position) => <article className="instruction-card" key={position.position_id}><div className="instruction-card-copy"><strong>{position.symbol} · {position.side.toUpperCase()} · {Number(position.quantity).toLocaleString()}</strong><span>Entry {formatPrice(Number(position.entry_price))} · Mark {formatPrice(Number(position.mark_price))} · {new Date(position.opened_at).toLocaleString()}</span><small>{position.closed_at ? `Realized P&L ${Number(position.realized_pnl).toFixed(2)}` : `Unrealized P&L ${Number(position.unrealized_pnl).toFixed(2)}`}</small></div>{!position.closed_at && ['admin', 'researcher'].includes(session.role) && <button className="outline-action" onClick={() => void closePaperTrade(position.position_id)}>Close at latest H1</button>}</article>) : <div className="instruction-empty">No paper positions yet. Open one after importing completed H1 candles.</div>}</div>
            </section>
            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Historical RSI backtest</h2><p>Long at RSI ≤ oversold, short at RSI ≥ overbought; exit at the opposite threshold. Uses next available close and modeled transaction costs.</p></div></div>
              {['admin', 'researcher'].includes(session.role) && <form className="instruction-form" onSubmit={submitBacktest}><label>Pair<select value={backtestForm.symbol} onChange={(event) => setBacktestForm({ ...backtestForm, symbol: event.target.value })}>{['EUR/USD', 'GBP/USD', 'USD/JPY', 'AUD/USD'].map((pair) => <option key={pair}>{pair}</option>)}</select></label><label>Timeframe<select value={backtestForm.timeframe} onChange={(event) => setBacktestForm({ ...backtestForm, timeframe: event.target.value })}>{['M1','M5','M15','M30','H1','H4','D1','W1','MN1'].map((item) => <option key={item}>{item}</option>)}</select></label><label>Oversold RSI<input type="number" min="1" max="49" value={backtestForm.oversold} onChange={(event) => setBacktestForm({ ...backtestForm, oversold: event.target.value })}/></label><label>Overbought RSI<input type="number" min="51" max="99" value={backtestForm.overbought} onChange={(event) => setBacktestForm({ ...backtestForm, overbought: event.target.value })}/></label><label>Units<input type="number" min="0.01" max="1000000" step="any" value={backtestForm.quantity} onChange={(event) => setBacktestForm({ ...backtestForm, quantity: event.target.value })}/></label><label>Spread (pips)<input type="number" min="0" max="100" step="any" value={backtestForm.spread_pips} onChange={(event) => setBacktestForm({ ...backtestForm, spread_pips: event.target.value })}/></label><label>Slippage (pips)<input type="number" min="0" max="100" step="any" value={backtestForm.slippage_pips} onChange={(event) => setBacktestForm({ ...backtestForm, slippage_pips: event.target.value })}/></label><label>Max candles<input type="number" min="100" max="20000" step="100" value={backtestForm.limit} onChange={(event) => setBacktestForm({ ...backtestForm, limit: event.target.value })}/></label><button className="login-submit" type="submit">Run backtest →</button></form>}
              <div className="sim-position-list">{backtests.length ? backtests.map((item) => <article className="instruction-card" key={item.backtest_id}><div className="instruction-card-copy"><strong>{item.symbol} · {item.timeframe} · RSI {item.parameters.oversold}/{item.parameters.overbought}</strong><span>{item.parameters.candles} candles · {item.results.trade_count} closed trades · {item.results.win_rate}% wins · Max drawdown $ {item.results.max_drawdown.toFixed(2)}</span><small>Net P&L {item.results.net_pnl >= 0 ? '+' : ''}${item.results.net_pnl.toFixed(2)} · {new Date(item.created_at).toLocaleString()}</small></div></article>) : <div className="instruction-empty">No backtests saved yet. Import historical completed candles, then run a test.</div>}</div>
            </section>
          </section> : active === 'AI instructions' ? <section className="instruction-page">
            <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> RULE BASED RESEARCH</div><h1>AI instructions<span className="title-dot">.</span></h1><p className="subtitle">Create simple indicator conditions for future analysis.</p></div></section>
            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Instruction repository</h2><p>Instructions are stored disabled and do not place trades.</p></div><span className="instruction-count">{instructions.length} saved</span></div>
              {instructionStatus && <p className="import-status" role="status">{instructionStatus}</p>}
              <div className="instruction-list">{instructions.length ? instructions.map((instruction) => <article className="instruction-card" key={instruction.instruction_id}><div className="instruction-card-copy"><strong>{instruction.name}</strong><span>{instruction.description || 'No description'} · Priority {instruction.priority}</span><small>When {instruction.configuration.indicator.toUpperCase()} is {instruction.configuration.operator} {instruction.configuration.threshold}</small></div><div className="instruction-state"><span className={instruction.enabled ? 'instruction-enabled' : ''}>{instruction.enabled ? 'Enabled' : 'Disabled'}</span>{['admin', 'researcher'].includes(session.role) && <button className="outline-action" onClick={() => void toggleInstruction(instruction)}>{instruction.enabled ? 'Disable' : 'Enable'}</button>}</div></article>) : <div className="instruction-empty">No instructions saved yet.</div>}</div>
            </section>
            {['admin', 'researcher'].includes(session.role) && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Create an instruction</h2><p>Choose a built-in indicator and a threshold condition.</p></div></div>
              <form className="instruction-form" onSubmit={saveInstruction}><label>Name<input required minLength={3} maxLength={120} value={instructionForm.name} onChange={(event) => setInstructionForm({ ...instructionForm, name: event.target.value })}/></label><label>Description<input maxLength={1000} value={instructionForm.description} onChange={(event) => setInstructionForm({ ...instructionForm, description: event.target.value })}/></label><label>Indicator<select value={instructionForm.indicator} onChange={(event) => setInstructionForm({ ...instructionForm, indicator: event.target.value as 'rsi14' | 'macd' })}><option value="rsi14">RSI · 14</option><option value="macd">MACD · 12/26/9</option></select></label><label>Condition<select value={instructionForm.operator} onChange={(event) => setInstructionForm({ ...instructionForm, operator: event.target.value as 'below' | 'above' })}><option value="below">Below</option><option value="above">Above</option></select></label><label>Threshold<input type="number" step="any" required min={instructionForm.indicator === 'rsi14' ? 0 : -1000} max={instructionForm.indicator === 'rsi14' ? 100 : 1000} value={instructionForm.threshold} onChange={(event) => setInstructionForm({ ...instructionForm, threshold: event.target.value })}/></label><label>Priority<input type="number" min="0" max="10000" value={instructionForm.priority} onChange={(event) => setInstructionForm({ ...instructionForm, priority: event.target.value })}/></label><button className="login-submit" type="submit">Save instruction <span>→</span></button></form>
            </section>}
          </section> : <>
          <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> YOUR MARKET AT A GLANCE</div><h1>Good evening<span className="title-dot">.</span></h1><p className="subtitle">A clear view of the market, with your analysis in one place.</p></div><button className="period-button">Today <ChevronDown size={15}/></button></section>

          <section className="status-banner"><div className="banner-icon"><ShieldCheck size={18}/></div><div className="banner-copy"><strong>Your research workspace is ready</strong><span>Connect a data source when you’re ready to start collecting market data.</span></div><span className={`api-pill ${apiStatus === 'API connected' ? 'connected' : ''}`}><span className="live-dot"/>{apiStatus}</span><button className="banner-action" onClick={() => setActive('Settings')}>Configure sources <span>↗</span></button></section>

          <div className="section-heading"><div><h2>Market overview</h2><p>{marketStatus}</p>{importStatus && <p className="import-status" role="status">{importStatus}</p>}</div><div className="section-actions"><select className="timeframe-picker" value={timeframe} onChange={(event) => setTimeframe(event.target.value)} aria-label="Candle timeframe"><option>M1</option><option>M15</option><option>M30</option><option>H1</option><option>H4</option><option>D1</option></select>{['admin', 'researcher'].includes(session.role) && <label className="import-button">Import CSV<input type="file" accept=".csv,text/csv" onChange={importCsv}/></label>}<button className="text-action" onClick={() => setActive('Market analysis')}>View analysis <span>→</span></button></div></div>
          <section className="pair-grid">{pairs.map((pair) => {
            const direction = pair.change_percent === null ? 'neutral' : pair.change_percent >= 0 ? 'up' : 'down';
            const symbol = pair.symbol.replace('/', ' / ');
            return <article className="pair-card" key={pair.symbol}>
              <div className="pair-top"><div><div className="pair-symbol">{symbol}</div><div className="pair-name">{pair.base_currency} · {pair.quote_currency} · {pair.timeframe}</div></div><button className="more-button" aria-label={`More about ${pair.symbol}`}>···</button></div>
              <div className="pair-price-row"><div className={`pair-price ${pair.latest_close === null ? 'price-empty' : ''}`}>{formatPrice(pair.latest_close)}</div><span className={`change ${direction}`}>{direction === 'up' ? <ArrowUpRight size={14}/> : direction === 'down' ? <ArrowDownRight size={14}/> : null} {formatChange(pair.change_percent)}</span></div>
              <MiniChart values={pair.closes} chartId={pair.symbol.replace('/', '_')}/>
            </article>;
          })}</section>

          <section className="panel candle-panel">
            <div className="panel-heading"><div><h2>Interactive candlestick chart</h2><p>{chartStatus}</p></div><div className="chart-controls"><label htmlFor="chart-pair">Pair</label><select id="chart-pair" className="timeframe-picker" value={selectedPair} onChange={(event) => setSelectedPair(event.target.value)} disabled={!pairs.length}>{pairs.map((pair) => <option key={pair.symbol} value={pair.symbol}>{pair.symbol}</option>)}</select></div></div>
            {candles.length ? <CandlestickChart candles={candles} indicators={indicators} resetKey={`${selectedPair}-${timeframe}`} /> : <div className="candle-empty"><Activity size={20}/><strong>No candles to display</strong><span>{chartStatus}</span><small>Import a CSV or fetch practice candles, then refresh the chart.</small></div>}
            <section className="indicator-panel" aria-label="Core technical indicators">
              <div className="indicator-heading"><strong>Core technical indicators</strong><span>Calculated from completed {timeframe} candles</span></div>
              <div className="indicator-grid">
                <IndicatorValue label="SMA · 20" value={formatIndicator(indicators?.latest.sma20, 5, (indicatorCandleCount ?? 0) >= 20)}/>
                <IndicatorValue label="SMA · 50" value={formatIndicator(indicators?.latest.sma50, 5, (indicatorCandleCount ?? 0) >= 50)}/>
                <IndicatorValue label="EMA · 12" value={formatIndicator(indicators?.latest.ema12, 5, (indicatorCandleCount ?? 0) >= 12)}/>
                <IndicatorValue label="EMA · 26" value={formatIndicator(indicators?.latest.ema26, 5, (indicatorCandleCount ?? 0) >= 26)}/>
                <IndicatorValue label="RSI · 14" value={formatIndicator(indicators?.latest.rsi14, 2, (indicatorCandleCount ?? 0) >= 15)}/>
                <IndicatorValue label="MACD · 12/26/9" value={formatIndicator(indicators?.latest.macd, 6, (indicatorCandleCount ?? 0) >= 26)} detail={`Signal ${formatIndicator(indicators?.latest.macd_signal, 6, (indicatorCandleCount ?? 0) >= 34)} · Hist ${formatIndicator(indicators?.latest.macd_histogram, 6, (indicatorCandleCount ?? 0) >= 34)}`}/>
                <IndicatorValue label="ATR · 14" value={formatIndicator(indicators?.latest.atr14, 5, (indicatorCandleCount ?? 0) >= 14)}/>
              </div>
              <div className="indicator-legend"><span className="legend-sma">— SMA 20</span><span className="legend-ema">— EMA 26</span><span>“Need more candles” means there isn’t enough history yet</span></div>
            </section>
            <div className="chart-attribution"><span>Drag to pan · scroll to zoom · crosshair for candle values</span><a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">Charting by TradingView</a></div>
          </section>

          <div className="lower-grid"><section className="panel activity-panel"><div className="panel-heading"><div><h2>Analysis activity</h2><p>Recent checks from enabled instructions</p></div><button className="subtle-button"><span className="live-dot"/> Live</button></div>{activityEntries.length ? <div className="activity-list">{activityEntries.map((entry) => <article className="activity-entry" key={entry.log_id}><span className={`activity-mark ${entry.output.matched ? 'matched' : entry.execution_status === 'skipped' ? 'skipped' : ''}`}/><div className="activity-entry-copy"><strong>{entry.instruction_name}</strong><span>{entry.output.symbol} · {entry.output.timeframe} · {entry.output.indicator?.toUpperCase() ?? 'Indicator'} {entry.output.value == null ? 'not ready' : entry.output.value.toFixed(5)}</span><small>{entry.output.message}{entry.output.value == null ? '' : ` · ${entry.output.operator} ${entry.output.threshold}`}</small></div><div className="activity-entry-meta"><strong className={entry.output.matched ? 'matched-text' : ''}>{entry.execution_status === 'skipped' ? 'Waiting' : entry.output.matched ? 'Matched' : 'No match'}</strong><time>{new Date(entry.executed_at).toLocaleString()}</time></div></article>)}</div> : <div className="activity-empty"><div className="empty-icon"><Sparkles size={19}/></div><strong>No analysis results yet</strong><p>{activityStatus}</p><button className="outline-action" onClick={() => setActive('AI instructions')}>Review instructions <span>→</span></button></div>}</section>
            <section className="panel readiness-panel"><div className="panel-heading"><div><h2>System readiness</h2><p>What’s connected to your workspace</p></div><button className="more-button">···</button></div><div className="readiness-list"><Readiness label="Market data" detail="PostgreSQL candles" state="Connected"/><Readiness label="Database" detail="PostgreSQL" state="Connected"/><Readiness label="Background tasks" detail={analysisStatus.last_run_at ? `Last check ${new Date(analysisStatus.last_run_at).toLocaleTimeString()}` : 'Waiting for scheduler'} state={analysisStatus.status === 'running' ? 'Running' : analysisStatus.status === 'stale' ? 'Stale' : 'Not running'}/></div><div className="readiness-foot"><BookOpen size={15}/><span>Analysis checks completed candles for enabled rules.</span><span className="arrow">→</span></div></section></div>
          <div className="market-structure-grid"><section className="panel structure-panel"><div className="panel-heading"><div><h2>Detected candle patterns</h2><p>Simple OHLC geometry rules · newest results first</p></div></div>{marketPatterns.length ? <div className="structure-list">{marketPatterns.map((pattern) => <article className="structure-entry" key={pattern.pattern_id}><span className={`direction-badge ${pattern.direction}`}>{pattern.direction}</span><div><strong>{pattern.pattern_type.replaceAll('_', ' ')}</strong><span>{pattern.symbol} · {pattern.timeframe} · {formatLocalTime(pattern.candle_time)}.toLocaleString()</span></div><small>{(pattern.confidence * 100).toFixed(0)}% rule score</small></article>)}</div> : <div className="structure-empty">No candle patterns detected yet. {structureStatus}</div>}</section>
            <section className="panel structure-panel"><div className="panel-heading"><div><h2>Market regimes</h2><p>EMA 12/26 direction scaled by ATR 14</p></div></div>{marketRegimes.length ? <div className="structure-list">{marketRegimes.map((regime) => <article className="structure-entry" key={regime.regime_id}><span className={`regime-badge ${regime.regime_type}`}>{regime.regime_type === 'insufficient_data' ? 'collecting history' : regime.regime_type}</span><div><strong>{regime.symbol} · {regime.timeframe}</strong><span>{new Date(regime.candle_time).toLocaleString()}{typeof regime.details.ema_distance_atr === 'number' ? ` · EMA gap ${regime.details.ema_distance_atr.toFixed(2)} ATR` : ''}</span></div><small>{regime.regime_type === 'insufficient_data' ? 'Need 26 candles' : `${(regime.confidence * 100).toFixed(0)}% rule score`}</small></article>)}</div> : <div className="structure-empty">{structureStatus}</div>}</section></div>
          <footer><span>FOREX-AI <i>·</i> Version 0.1</span><span>For research and simulation only <i>·</i> Not financial advice</span><span className="footer-status"><span className="live-dot"/> {apiStatus}</span></footer>
          </>}

        </div>
      </main>
    </div>
  );
}

function LoginScreen({ onLogin }: { onLogin: (value: AuthSession) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/api/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Sign-in failed.');
      onLogin(data as AuthSession);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not reach the API.');
    } finally {
      setBusy(false);
    }
  }

  return <main className="login-page">
    <section className="login-card">
      <div className="brand login-brand"><div className="brand-mark"><Activity size={20}/></div><div><strong>FOREX<span>-AI</span></strong><small>MARKET INTELLIGENCE</small></div></div>
      <div className="login-eyebrow"><span className="live-dot"/> PRIVATE RESEARCH WORKSPACE</div>
      <h1>Welcome back<span className="title-dot">.</span></h1>
      <p className="login-subtitle">Sign in with your workspace account.</p>
      <form className="login-form" onSubmit={submit}>
        <label htmlFor="username">Username</label>
        <input id="username" autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required maxLength={80}/>
        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required maxLength={256}/>
        {error && <div className="login-error" role="alert">{error}</div>}
        <button className="login-submit" type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'} <span>→</span></button>
      </form>
      <div className="login-foot"><ShieldCheck size={14}/> Passwords are stored as secure hashes.</div>
    </section>
  </main>;
}

function Readiness({ label, detail, state }: { label: string; detail: string; state: string }) {
  return <div className="readiness-item"><div className="readiness-indicator"/><div className="readiness-copy"><strong>{label}</strong><span>{detail}</span></div><span className="readiness-state">{state}</span></div>;
}

function IndicatorValue({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return <div className="indicator-value"><span>{label}</span><strong>{value}</strong>{detail && <small>{detail}</small>}</div>;
}

function MiniChart({ values, chartId }: { values: number[]; chartId: string }) {
  if (values.length < 2) return <div className="mini-chart chart-empty">Waiting for completed candles</div>;
  const min = Math.min(...values);
  const range = Math.max(...values) - min || 1;
  const points = values.map((value, index) => {
    const x = (index / (values.length - 1)) * 110;
    const y = 32 - ((value - min) / range) * 26;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  const up = values[values.length - 1] >= values[0];
  const color = up ? '#39c996' : '#e77979';
  const fillId = `fill-${chartId}`;
  return <div className="mini-chart"><svg viewBox="0 0 110 36" preserveAspectRatio="none"><defs><linearGradient id={fillId} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={color} stopOpacity=".2"/><stop offset="1" stopColor={color} stopOpacity="0"/></linearGradient></defs><polygon points={`0,36 ${points} 110,36`} fill={`url(#${fillId})`}/><polyline points={points} fill="none" stroke={color} strokeWidth="1.7" vectorEffect="non-scaling-stroke"/></svg></div>;
}

const VISIBLE_CANDLES = 100;  // how many candles to show on load
const RIGHT_OFFSET = 5;       // empty bars to the right of the newest candle
const localTime = (seconds: number, options: Intl.DateTimeFormatOptions) =>
  new Date(seconds * 1000).toLocaleString([], options);

const timeZoneLabel = new Intl.DateTimeFormat([], { timeZoneName: 'short' })
  .formatToParts(new Date()).find((part) => part.type === 'timeZoneName')?.value ?? '';

function formatLocalTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}

function CandlestickChart({ candles, indicators, resetKey }: { candles: Candle[]; indicators: IndicatorData | null; resetKey: string }) {
  const container = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<{ candle: ISeriesApi<'Candlestick'>; sma: ISeriesApi<'Line'>; ema: ISeriesApi<'Line'> } | null>(null);
  const fittedFor = useRef('');

  useEffect(() => {
    if (!container.current) return;
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#101722' }, textColor: '#91a0b4' },
      grid: { vertLines: { color: '#202a36' }, horzLines: { color: '#202a36' } },
      rightPriceScale: { borderColor: '#2a3542' },
      localization: { timeFormatter: (time: Time) => localTime(Number(time), { dateStyle: 'medium', timeStyle: 'short' }) },
      timeScale: {
        borderColor: '#2a3542', timeVisible: true, secondsVisible: false, rightOffset: RIGHT_OFFSET,
        tickMarkFormatter: (time: Time, type: TickMarkType) => type >= TickMarkType.Time
          ? localTime(Number(time), { hour: '2-digit', minute: '2-digit' })
          : localTime(Number(time), { day: 'numeric', month: 'short' }),
      },
      crosshair: { mode: CrosshairMode.Normal },
    });
    seriesRef.current = {
      candle: chart.addSeries(CandlestickSeries, {
        upColor: '#39c996', downColor: '#e77979', borderVisible: false,
        wickUpColor: '#39c996', wickDownColor: '#e77979',
      }),
      sma: chart.addSeries(LineSeries, { color: '#72a7ff', lineWidth: 2, title: 'SMA 20', priceLineVisible: false, lastValueVisible: true }),
      ema: chart.addSeries(LineSeries, { color: '#f5bd62', lineWidth: 2, title: 'EMA 26', priceLineVisible: false, lastValueVisible: true }),
    };
    chartRef.current = chart;
    return () => { chart.remove(); chartRef.current = null; seriesRef.current = null; fittedFor.current = ''; };
  }, []);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;
    const timeScale = chart.timeScale();
    const firstView = fittedFor.current !== resetKey;
    const atLatest = !firstView && timeScale.scrollPosition() >= RIGHT_OFFSET - 1;  // measured before the data changes

    series.candle.setData(candles.map((candle) => ({ ...candle, time: candle.time as UTCTimestamp })));
    series.sma.setData((indicators?.series.sma20 ?? []).map((point) => ({ time: point.time as UTCTimestamp, value: point.value })));
    series.ema.setData((indicators?.series.ema26 ?? []).map((point) => ({ time: point.time as UTCTimestamp, value: point.value })));

    if (candles.length && firstView) {
      timeScale.setVisibleLogicalRange({ from: Math.max(0, candles.length - VISIBLE_CANDLES), to: candles.length - 1 + RIGHT_OFFSET });
      fittedFor.current = resetKey;
    } else if (atLatest) {
      timeScale.scrollToPosition(RIGHT_OFFSET, false);  // keep following the newest candle
    }
  }, [candles, indicators, resetKey]);

  return <div className="candlestick-canvas" ref={container} role="img" aria-label="Interactive candlestick chart"/>;
}
export default App;
