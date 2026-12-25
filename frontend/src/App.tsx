import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { Activity, ArrowDownRight, ArrowUpRight, Bell, BookOpen, ChartNoAxesCombined, ChevronDown, CircleHelp, Clock3, LayoutDashboard, LogOut, MessageCircle, Newspaper, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, WalletCards } from 'lucide-react';
import { createChart, ColorType, CrosshairMode, CandlestickSeries, LineSeries, TickMarkType, type Time, type UTCTimestamp, type IChartApi, type ISeriesApi } from 'lightweight-charts';
import SimulatorPage from './SimulatorPage';
import AuthScreen from './AuthScreen';
import PaperAiSettingsPanel from './PaperAiSettingsPanel';
import AiAnalysisPage from './AiAnalysisPage';
import EconomicNewsPage from './EconomicNewsPage';
import SettingsPage from './SettingsPage';
import HelpPage from './HelpPage';
import ChatPage from './ChatPage';
import LandingPage from './LandingPage';
type AuthSession = { access_token: string; token_type: string; username: string; role: 'admin' | 'researcher' | 'viewer' };
const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');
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
  { label: 'Assistant', icon: MessageCircle },
];

const TIMEFRAMES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'];

function greetingFor(now: Date) {
  const hour = now.getHours();
  return hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
}

// Forex trades from Sunday 5 pm to Friday 5 pm New York time.
function isForexOpen(date: Date) {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', weekday: 'short', hour: 'numeric', minute: 'numeric', hour12: false }).formatToParts(date);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? '';
  const day = get('weekday');
  const minutes = (Number(get('hour')) % 24) * 60 + Number(get('minute'));
  if (day === 'Sat') return false;
  if (day === 'Fri') return minutes < 17 * 60;
  if (day === 'Sun') return minutes >= 17 * 60;
  return true;
}

function marketSession(now: Date) {
  if (isForexOpen(now)) return { open: true, label: 'Market open', note: '' };
  let reopen = new Date(Math.ceil(now.getTime() / 900000) * 900000);
  for (let i = 0; i < 200 && !isForexOpen(reopen); i += 1) reopen = new Date(reopen.getTime() + 900000);
  const when = reopen.toLocaleString([], { weekday: 'long', hour: 'numeric', minute: '2-digit' });
  return { open: false, label: 'Market closed', note: `Forex is closed for the weekend, so no new candles are forming. It reopens ${when} your time.` };
}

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
  const [showNonMatching, setShowNonMatching] = useState(false);
  const [marketPatterns, setMarketPatterns] = useState<MarketPattern[]>([]);
  const [marketRegimes, setMarketRegimes] = useState<MarketRegime[]>([]);
  const [structureStatus, setStructureStatus] = useState('Loading market structure…');
  const [instructionStatus, setInstructionStatus] = useState('');
  const [instructionForm, setInstructionForm] = useState({ name: '', description: '', indicator: 'rsi14' as 'rsi14' | 'macd', operator: 'below' as 'below' | 'above', threshold: '30', priority: '100' });
  const [chartStatus, setChartStatus] = useState('Choose a pair to view its candles.');
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60000);
    return () => window.clearInterval(timer);
  }, []);
  const market = marketSession(now);
  const [periodDays, setPeriodDays] = useState(1);
  const [seenAlertId, setSeenAlertId] = useState(() => Number(localStorage.getItem('forex-ai-seen-alert') ?? 0));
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
          fetch(`${apiBase}/api/analysis/patterns?limit=200`, { headers }),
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
     fetch(`${apiBase}/api/market/pairs?timeframe=${timeframe}&days=${periodDays}`, {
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
  }, [session?.access_token, timeframe, marketRefresh, periodDays]);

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

  

  const visibleActivity = activityEntries.filter((entry) => showNonMatching || entry.output.matched || entry.execution_status === 'failed');
  const alerts = activityEntries.filter((entry) => entry.output.matched || entry.execution_status === 'failed');
  const unread = alerts.some((entry) => entry.log_id > seenAlertId);
  function markAlertsSeen() {
    const newest = Math.max(seenAlertId, ...alerts.map((entry) => entry.log_id));
    localStorage.setItem('forex-ai-seen-alert', String(newest));
    setSeenAlertId(newest);
  }

  if (!session) return <LandingPage><AuthScreen onLogin={signIn} /></LandingPage>;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><Activity size={20} /></div><div><strong>FOREX<span>-AI</span></strong><small>MARKET INTELLIGENCE</small></div></div>
        <div className="workspace"><span className="workspace-dot" /> Research workspace <ChevronDown size={14} /></div>
        <div className="nav-label">WORKSPACE</div>
        <nav>{nav.map(({ label, icon: Icon }) => <button className={`nav-item ${active === label ? 'selected' : ''}`} key={label} onClick={() => setActive(label)}><Icon size={17} /><span>{label}</span>{label === 'AI instructions' && <span className="nav-count">{instructions.length}</span>}</button>)}</nav>
        <div className="sidebar-bottom"><div className="nav-label">SYSTEM</div><div className="system-card"><div className="system-title"><span className="live-dot" /> System status <span className="operational">Ready</span></div><p>{analysisStatus.status === 'running' ? 'Background analysis is running.' : analysisStatus.status === 'stale' ? 'Background analysis has stopped updating.' : 'Background analysis is not running. Start the scheduler.'}</p></div><button className={`nav-item ${active === 'Settings' ? 'selected' : ''}`} onClick={() => setActive('Settings')}><Settings2 size={17} /><span>Settings</span></button><button className={`nav-item ${active === 'Help' ? 'selected' : ''}`} onClick={() => setActive('Help')}><CircleHelp size={17} /><span>Help & documentation</span></button></div>
        <div className="profile"><div className="avatar">{session.username.slice(0, 1).toUpperCase()}</div><div><strong>{session.username}</strong><small>{session.role}</small></div><button className="profile-logout" title="Sign out" onClick={signOut}><LogOut size={15}/></button></div>
      </aside>

      <main className="main-content">
        <header className="topbar"><div className="breadcrumbs">Workspace <span>/</span> <strong>{active}</strong></div><div className={`market-open ${market.open ? '' : 'closed'}`}><span className="live-dot" /> {market.label}<button className="icon-button" aria-label={unread ? 'Notifications, new' : 'Notifications'} popoverTarget="alerts" onClick={markAlertsSeen}><Bell size={17} />{unread && <i />}</button><div id="alerts" popover="auto" className="alerts-panel"><strong>Notifications</strong>{alerts.length ? alerts.slice(0, 10).map((entry) => <article key={entry.log_id}><b>{entry.instruction_name}</b><span>{entry.output.symbol} · {entry.output.timeframe} · {entry.output.message}</span><small>{formatLocalTime(entry.executed_at)}</small></article>) : <p>No rule matches or failures in the latest results.</p>}</div><div className="top-divider"/><div className="date-label"><Clock3 size={15}/> {new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'short' })}</div></div></header>
        <div className="page-content">
          {active === 'Trading simulator' ? <SimulatorPage session={session} refreshKey={marketRefresh} />
           : active === 'AI analysis' ? <AiAnalysisPage session={session} refreshKey={marketRefresh} />
           : active === 'Economic news' ? <EconomicNewsPage session={session} refreshKey={marketRefresh} />
           : active === 'Settings' ? <SettingsPage session={session} refreshKey={marketRefresh} onImportCsv={() => setActive('Overview')} />
           : active === 'Help' ? <HelpPage />
           : active === 'Assistant' ? <ChatPage session={session} />
           : active === 'Market analysis' ? <section className="instruction-page">
           
            <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> TECHNICAL RESEARCH</div><h1>Market analysis<span className="title-dot">.</span></h1><p className="subtitle">One pair in depth: chart, indicators, candle patterns and the trend on every timeframe.</p></div></section>
            <section className="panel candle-panel">
              <div className="panel-heading"><div><h2>{selectedPair || 'Choose a pair'} · {timeframe}</h2><p>{chartStatus}</p></div><div className="chart-controls"><label htmlFor="analysis-pair">Pair</label><select id="analysis-pair" className="timeframe-picker" value={selectedPair} onChange={(event) => setSelectedPair(event.target.value)} disabled={!pairs.length}>{pairs.map((pair) => <option key={pair.symbol} value={pair.symbol}>{pair.symbol}</option>)}</select><label htmlFor="analysis-timeframe">Timeframe</label><select id="analysis-timeframe" className="timeframe-picker" value={timeframe} onChange={(event) => setTimeframe(event.target.value)}>{TIMEFRAMES.map((item) => <option key={item}>{item}</option>)}</select></div></div>
              {candles.length ? <CandlestickChart candles={candles} indicators={indicators} resetKey={`${selectedPair}-${timeframe}`} /> : <div className="candle-empty"><Activity size={20}/><strong>No candles to display</strong><span>{chartStatus}</span></div>}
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
              </section>
            </section>
            <div className="market-structure-grid">
              <section className="panel structure-panel"><div className="panel-heading"><div><h2>Trend on every timeframe</h2><p>{(() => {
                const known = marketRegimes.filter((regime) => regime.symbol === selectedPair && regime.regime_type !== 'insufficient_data');
                const up = known.filter((regime) => regime.regime_type === 'uptrend').length;
                const down = known.filter((regime) => regime.regime_type === 'downtrend').length;
                if (!known.length) return 'No regime stored for this pair yet.';
                return up === known.length ? 'All timeframes are in an uptrend.' : down === known.length ? 'All timeframes are in a downtrend.' : `Mixed: ${up} up, ${down} down, ${known.length - up - down} ranging.`;
              })()}</p></div></div>
                {marketRegimes.some((regime) => regime.symbol === selectedPair) ? <div className="structure-list">{[...marketRegimes].filter((regime) => regime.symbol === selectedPair).sort((a, b) => ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'].indexOf(a.timeframe) - ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'].indexOf(b.timeframe)).map((regime) => <article className="structure-entry" key={regime.regime_id}><span className={`regime-badge ${regime.regime_type}`}>{regime.regime_type === 'insufficient_data' ? 'collecting history' : regime.regime_type}</span><div><strong>{regime.timeframe}</strong><span>{formatLocalTime(regime.candle_time)}{typeof regime.details.ema_distance_atr === 'number' ? ` · EMA gap ${regime.details.ema_distance_atr.toFixed(2)} ATR` : ''}</span><RegimeShiftBadge regime={regime}/></div><small>{regime.regime_type === 'insufficient_data' ? 'Need 26 candles' : `${(regime.confidence * 100).toFixed(0)}% rule score`}</small></article>)}</div> : <div className="structure-empty">{structureStatus}</div>}
              </section>
              <section className="panel structure-panel"><div className="panel-heading"><div><h2>Candle patterns</h2><p>{selectedPair} · {timeframe} · newest first</p></div></div>
                {marketPatterns.some((pattern) => pattern.symbol === selectedPair && pattern.timeframe === timeframe) ? <div className="structure-list">{marketPatterns.filter((pattern) => pattern.symbol === selectedPair && pattern.timeframe === timeframe).map((pattern) => <article className="structure-entry" key={pattern.pattern_id}><span className={`direction-badge ${pattern.direction}`}>{pattern.direction}</span><div><strong>{pattern.pattern_type.replaceAll('_', ' ')}</strong><span>{formatLocalTime(pattern.candle_time)}</span><TrendContextBadge pattern={pattern}/></div><small>{(pattern.confidence * 100).toFixed(0)}% rule score</small></article>)}</div> : <div className="structure-empty">No patterns found for this pair and timeframe in the latest results.</div>}
              </section>
            </div>
          </section>
           : active === 'AI instructions' ? <section className="instruction-page">
            <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> RULE BASED RESEARCH</div><h1>AI instructions<span className="title-dot">.</span></h1><p className="subtitle">Create simple indicator conditions for future analysis.</p></div></section>
            <PaperAiSettingsPanel session={session} refreshKey={marketRefresh} />
            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Instruction repository</h2><p>Instructions are stored disabled and do not place trades.</p></div><span className="instruction-count">{instructions.length} saved</span></div>
              {instructionStatus && <p className="import-status" role="status">{instructionStatus}</p>}
              <div className="instruction-list">{instructions.length ? instructions.map((instruction) => <article className="instruction-card" key={instruction.instruction_id}><div className="instruction-card-copy"><strong>{instruction.name}</strong><span>{instruction.description || 'No description'} · Priority {instruction.priority}</span><small>When {instruction.configuration.indicator.toUpperCase()} is {instruction.configuration.operator} {instruction.configuration.threshold}</small></div><div className="instruction-state"><span className={instruction.enabled ? 'instruction-enabled' : ''}>{instruction.enabled ? 'Enabled' : 'Disabled'}</span>{['admin', 'researcher'].includes(session.role) && <button className="outline-action" onClick={() => void toggleInstruction(instruction)}>{instruction.enabled ? 'Disable' : 'Enable'}</button>}</div></article>) : <div className="instruction-empty">No instructions saved yet.</div>}</div>
            </section>
            {['admin', 'researcher'].includes(session.role) && <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Create an instruction</h2><p>Choose a built-in indicator and a threshold condition.</p></div></div>
              <form className="instruction-form" onSubmit={saveInstruction}><label>Name<input required minLength={3} maxLength={120} value={instructionForm.name} onChange={(event) => setInstructionForm({ ...instructionForm, name: event.target.value })}/></label><label>Description<input maxLength={1000} value={instructionForm.description} onChange={(event) => setInstructionForm({ ...instructionForm, description: event.target.value })}/></label><label>Indicator<select value={instructionForm.indicator} onChange={(event) => setInstructionForm({ ...instructionForm, indicator: event.target.value as 'rsi14' | 'macd' })}><option value="rsi14">RSI · 14</option><option value="macd">MACD · 12/26/9</option></select></label><label>Condition<select value={instructionForm.operator} onChange={(event) => setInstructionForm({ ...instructionForm, operator: event.target.value as 'below' | 'above' })}><option value="below">Below</option><option value="above">Above</option></select></label><label>Threshold<input type="number" step="any" required min={instructionForm.indicator === 'rsi14' ? 0 : -1000} max={instructionForm.indicator === 'rsi14' ? 100 : 1000} value={instructionForm.threshold} onChange={(event) => setInstructionForm({ ...instructionForm, threshold: event.target.value })}/></label><label>Priority<input type="number" min="0" max="10000" value={instructionForm.priority} onChange={(event) => setInstructionForm({ ...instructionForm, priority: event.target.value })}/></label><button className="login-submit" type="submit">Save instruction <span>→</span></button></form>
            </section>}
          </section> : <>
          <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> YOUR MARKET AT A GLANCE</div><h1>{greetingFor(now)}<span className="title-dot">.</span></h1><p className="subtitle">A clear view of the market, with your analysis in one place.</p></div><select className="period-button" value={periodDays} onChange={(event) => setPeriodDays(Number(event.target.value))} aria-label="Change period"><option value={1}>Today</option><option value={7}>7 days</option><option value={30}>30 days</option></select></section>

          <section className="status-banner"><div className="banner-icon"><ShieldCheck size={18}/></div><div className="banner-copy"><strong>Your research workspace is ready</strong><span>Connect a data source when you’re ready to start collecting market data.</span></div><span className={`api-pill ${apiStatus === 'API connected' ? 'connected' : ''}`}><span className="live-dot"/>{apiStatus}</span><button className="banner-action" onClick={() => setActive('Settings')}>Configure sources <span>↗</span></button></section>
                    {!market.open && <section className="status-banner market-closed-banner"><div className="banner-icon"><Clock3 size={18}/></div><div className="banner-copy"><strong>Market closed</strong><span>{market.note}</span></div></section>}

          <div className="section-heading"><div><h2>Market overview</h2><p>{marketStatus}</p>{importStatus && <p className="import-status" role="status">{importStatus}</p>}</div><div className="section-actions"><select className="timeframe-picker" value={timeframe} onChange={(event) => setTimeframe(event.target.value)} aria-label="Candle timeframe">{TIMEFRAMES.map((item) => <option key={item}>{item}</option>)}</select>{['admin', 'researcher'].includes(session.role) && <label className="import-button">Import CSV<input type="file" accept=".csv,text/csv" onChange={importCsv}/></label>}<button className="text-action" onClick={() => setActive('Market analysis')}>View analysis <span>→</span></button></div></div>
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
  if (values.length < 2) return <div className="mini-chart chart-empty">No candles stored yet</div>;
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
