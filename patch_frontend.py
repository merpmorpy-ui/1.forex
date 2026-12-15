"""Applies the FOREX-AI front-end changes to frontend/src/App.tsx.
Run from the project root (the folder that contains backend and frontend):   python patch_frontend.py
Every change is checked first. If a piece of code is not where it should be, nothing is written and the script says which.
Already-applied changes are skipped, so it is safe to run twice. A backup (.bak) is kept next to each file.
"""
import re
import sys
from pathlib import Path

def load(path):
    p = Path(path)
    if not p.exists():
        sys.exit(f"Cannot find {path}. Run this from the project root.")
    return p, p.read_text(encoding="utf-8")

def apply(text, label, old, new, marker, problems, regex=False):
    if marker in text:
        print(f"  skip   {label} (already applied)")
        return text
    found = len(re.findall(old, text)) if regex else text.count(old)
    if found != 1:
        problems.append(f"{label}: expected to find the original code once, found {found}")
        return text
    print(f"  apply  {label}")
    return re.sub(old, lambda _m: new, text, count=1) if regex else text.replace(old, new, 1)

def finish(path, original, text, problems):
    if problems:
        print("\nNOTHING WAS WRITTEN to " + str(path) + ". Fix these first:")
        for item in problems:
            print("  - " + item)
        return False
    if text != original:
        backup = Path(str(path) + ".bak")
        if not backup.exists():
            backup.write_text(original, encoding="utf-8")
        Path(path).write_text(text, encoding="utf-8")
        print(f"Saved {path} (backup: {backup.name})")
    else:
        print(f"{path} already up to date")
    return True

REQUIRED_FILES = ["ui.tsx", "SimulatorPage.tsx", "AiAnalysisPage.tsx", "EconomicNewsPage.tsx", "SettingsPage.tsx", "HelpPage.tsx"]
MARKET_BRANCHES = '<SimulatorPage session={session} refreshKey={marketRefresh} />\n           : active === \'AI analysis\' ? <AiAnalysisPage session={session} refreshKey={marketRefresh} />\n           : active === \'Economic news\' ? <EconomicNewsPage session={session} refreshKey={marketRefresh} />\n           : active === \'Settings\' ? <SettingsPage session={session} refreshKey={marketRefresh} onImportCsv={() => setActive(\'Overview\')} />\n           : active === \'Help\' ? <HelpPage />\n           : active === \'Market analysis\' ? <section className="instruction-page">\n            <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> TECHNICAL RESEARCH</div><h1>Market analysis<span className="title-dot">.</span></h1><p className="subtitle">One pair in depth: chart, indicators, candle patterns and the trend on every timeframe.</p></div></section>\n            <section className="panel candle-panel">\n              <div className="panel-heading"><div><h2>{selectedPair || \'Choose a pair\'} · {timeframe}</h2><p>{chartStatus}</p></div><div className="chart-controls"><label htmlFor="analysis-pair">Pair</label><select id="analysis-pair" className="timeframe-picker" value={selectedPair} onChange={(event) => setSelectedPair(event.target.value)} disabled={!pairs.length}>{pairs.map((pair) => <option key={pair.symbol} value={pair.symbol}>{pair.symbol}</option>)}</select><label htmlFor="analysis-timeframe">Timeframe</label><select id="analysis-timeframe" className="timeframe-picker" value={timeframe} onChange={(event) => setTimeframe(event.target.value)}>{[\'M1\', \'M15\', \'M30\', \'H1\', \'H4\', \'D1\'].map((item) => <option key={item}>{item}</option>)}</select></div></div>\n              {candles.length ? <CandlestickChart candles={candles} indicators={indicators} resetKey={`${selectedPair}-${timeframe}`} /> : <div className="candle-empty"><Activity size={20}/><strong>No candles to display</strong><span>{chartStatus}</span></div>}\n              <section className="indicator-panel" aria-label="Core technical indicators">\n                <div className="indicator-heading"><strong>Core technical indicators</strong><span>Calculated from completed {timeframe} candles</span></div>\n                <div className="indicator-grid">\n                  <IndicatorValue label="SMA · 20" value={formatIndicator(indicators?.latest.sma20, 5, (indicatorCandleCount ?? 0) >= 20)}/>\n                  <IndicatorValue label="SMA · 50" value={formatIndicator(indicators?.latest.sma50, 5, (indicatorCandleCount ?? 0) >= 50)}/>\n                  <IndicatorValue label="EMA · 12" value={formatIndicator(indicators?.latest.ema12, 5, (indicatorCandleCount ?? 0) >= 12)}/>\n                  <IndicatorValue label="EMA · 26" value={formatIndicator(indicators?.latest.ema26, 5, (indicatorCandleCount ?? 0) >= 26)}/>\n                  <IndicatorValue label="RSI · 14" value={formatIndicator(indicators?.latest.rsi14, 2, (indicatorCandleCount ?? 0) >= 15)}/>\n                  <IndicatorValue label="MACD · 12/26/9" value={formatIndicator(indicators?.latest.macd, 6, (indicatorCandleCount ?? 0) >= 26)} detail={`Signal ${formatIndicator(indicators?.latest.macd_signal, 6, (indicatorCandleCount ?? 0) >= 34)} · Hist ${formatIndicator(indicators?.latest.macd_histogram, 6, (indicatorCandleCount ?? 0) >= 34)}`}/>\n                  <IndicatorValue label="ATR · 14" value={formatIndicator(indicators?.latest.atr14, 5, (indicatorCandleCount ?? 0) >= 14)}/>\n                </div>\n              </section>\n            </section>\n            <div className="market-structure-grid">\n              <section className="panel structure-panel"><div className="panel-heading"><div><h2>Trend on every timeframe</h2><p>{(() => {\n                const known = marketRegimes.filter((regime) => regime.symbol === selectedPair && regime.regime_type !== \'insufficient_data\');\n                const up = known.filter((regime) => regime.regime_type === \'uptrend\').length;\n                const down = known.filter((regime) => regime.regime_type === \'downtrend\').length;\n                if (!known.length) return \'No regime stored for this pair yet.\';\n                return up === known.length ? \'All timeframes are in an uptrend.\' : down === known.length ? \'All timeframes are in a downtrend.\' : `Mixed: ${up} up, ${down} down, ${known.length - up - down} ranging.`;\n              })()}</p></div></div>\n                {marketRegimes.some((regime) => regime.symbol === selectedPair) ? <div className="structure-list">{[...marketRegimes].filter((regime) => regime.symbol === selectedPair).sort((a, b) => [\'M1\', \'M5\', \'M15\', \'M30\', \'H1\', \'H4\', \'D1\'].indexOf(a.timeframe) - [\'M1\', \'M5\', \'M15\', \'M30\', \'H1\', \'H4\', \'D1\'].indexOf(b.timeframe)).map((regime) => <article className="structure-entry" key={regime.regime_id}><span className={`regime-badge ${regime.regime_type}`}>{regime.regime_type === \'insufficient_data\' ? \'collecting history\' : regime.regime_type}</span><div><strong>{regime.timeframe}</strong><span>{formatLocalTime(regime.candle_time)}{typeof regime.details.ema_distance_atr === \'number\' ? ` · EMA gap ${regime.details.ema_distance_atr.toFixed(2)} ATR` : \'\'}</span><RegimeShiftBadge regime={regime}/></div><small>{regime.regime_type === \'insufficient_data\' ? \'Need 26 candles\' : `${(regime.confidence * 100).toFixed(0)}% rule score`}</small></article>)}</div> : <div className="structure-empty">{structureStatus}</div>}\n              </section>\n              <section className="panel structure-panel"><div className="panel-heading"><div><h2>Candle patterns</h2><p>{selectedPair} · {timeframe} · newest first</p></div></div>\n                {marketPatterns.some((pattern) => pattern.symbol === selectedPair && pattern.timeframe === timeframe) ? <CollapsibleList className="structure-list" noun="patterns">{marketPatterns.filter((pattern) => pattern.symbol === selectedPair && pattern.timeframe === timeframe).map((pattern) => <article className="structure-entry" key={pattern.pattern_id}><span className={`direction-badge ${pattern.direction}`}>{pattern.direction}</span><div><strong>{pattern.pattern_type.replaceAll(\'_\', \' \')}</strong><span>{formatLocalTime(pattern.candle_time)}</span><TrendContextBadge pattern={pattern}/></div><small>{(pattern.confidence * 100).toFixed(0)}% rule score</small></article>)}</CollapsibleList> : <div className="structure-empty">No patterns found for this pair and timeframe in the latest results.</div>}\n              </section>\n            </div>\n          </section>'

path, original = load("frontend/src/App.tsx")
for name in REQUIRED_FILES:
    if not (Path("frontend/src") / name).exists():
        print(f"  WARNING frontend/src/{name} is missing. Copy it there before starting the website.")
text, problems = original, []
def a(label, old, new, marker, regex=False):
    global text
    text = apply(text, label, old, new, marker, problems, regex)

a("imports", "import SimulatorPage from './SimulatorPage';",
  "import SimulatorPage from './SimulatorPage';\nimport AiAnalysisPage from './AiAnalysisPage';\nimport EconomicNewsPage from './EconomicNewsPage';\nimport SettingsPage from './SettingsPage';\nimport HelpPage from './HelpPage';\nimport { CollapsibleList } from './ui';",
  "import HelpPage from './HelpPage';")
a("today's date", "<div className=\"date-label\"><Clock3 size={15}/> Tuesday, 4 Dec</div>",
  "<div className=\"date-label\"><Clock3 size={15}/> {new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'short' })}</div>",
  "toLocaleDateString([], { weekday: 'long'")
a("pattern list stray text", "{formatLocalTime(pattern.candle_time)}.toLocaleString()</span>",
  "{formatLocalTime(pattern.candle_time)}</span>", "{formatLocalTime(pattern.candle_time)}</span></div><small>")
a("load 200 patterns", "/api/analysis/patterns?limit=50", "/api/analysis/patterns?limit=200", "/api/analysis/patterns?limit=200")
a("non-matching toggle state", "const [activityStatus, setActivityStatus] = useState('Loading recent analysis\u2026');",
  "const [activityStatus, setActivityStatus] = useState('Loading recent analysis\u2026');\n  const [showNonMatching, setShowNonMatching] = useState(false);",
  "const [showNonMatching,")
a("visible activity", "if (!session) return <LoginScreen onLogin={signIn} />;",
  "const visibleActivity = activityEntries.filter((entry) => showNonMatching || entry.output.matched || entry.execution_status === 'failed');\n\n  if (!session) return <LoginScreen onLogin={signIn} />;",
  "const visibleActivity =")
a("activity toggle", "<button className=\"subtle-button\"><span className=\"live-dot\"/> Live</button>",
  "<label className=\"subtle-button\" style={{ cursor: 'pointer' }}><input type=\"checkbox\" checked={showNonMatching} onChange={() => setShowNonMatching(!showNonMatching)}/> Show non-matching</label>",
  "Show non-matching</label>")
a("activity list open", "{activityEntries.length ? <div className=\"activity-list\">{activityEntries.map((entry) =>",
  "{visibleActivity.length ? <CollapsibleList className=\"activity-list\" noun=\"checks\">{visibleActivity.map((entry) =>",
  "<CollapsibleList className=\"activity-list\"")
a("activity list close", "</article>)}</div> : <div className=\"activity-empty\">",
  "</article>)}</CollapsibleList> : <div className=\"activity-empty\">", "</article>)}</CollapsibleList> : <div className=\"activity-empty\">")
a("activity empty text", "<p>{activityStatus}</p>",
  "<p>{activityEntries.length ? 'No rule has matched recently. Turn on \u201cShow non-matching\u201d to see every check.' : activityStatus}</p>",
  "Turn on \u201cShow non-matching\u201d")
a("patterns list open", "<div className=\"structure-list\">{marketPatterns.map((pattern) =>",
  "<CollapsibleList className=\"structure-list\" noun=\"patterns\">{marketPatterns.map((pattern) =>",
  "<CollapsibleList className=\"structure-list\" noun=\"patterns\">{marketPatterns.map(")
a("patterns list close", "</article>)}</div> : <div className=\"structure-empty\">No candle patterns detected yet.",
  "</article>)}</CollapsibleList> : <div className=\"structure-empty\">No candle patterns detected yet.",
  "</article>)}</CollapsibleList> : <div className=\"structure-empty\">No candle patterns detected yet.")
a("regimes list open", "<div className=\"structure-list\">{marketRegimes.map((regime) =>",
  "<CollapsibleList className=\"structure-list\" noun=\"regimes\">{marketRegimes.map((regime) =>",
  "<CollapsibleList className=\"structure-list\" noun=\"regimes\">")
a("regimes list close", "</article>)}</div> : <div className=\"structure-empty\">{structureStatus}</div>}</section></div>",
  "</article>)}</CollapsibleList> : <div className=\"structure-empty\">{structureStatus}</div>}</section></div>",
  "</article>)}</CollapsibleList> : <div className=\"structure-empty\">{structureStatus}</div>}</section></div>")
a("new pages and Market analysis", "<SimulatorPage session={session} refreshKey={marketRefresh} />", MARKET_BRANCHES,
  "active === 'AI analysis' ?")
a("sidebar Settings and Help buttons",
  "<button className=\"nav-item\"><Settings2 size={17} /><span>Settings</span></button><button className=\"nav-item\"><CircleHelp size={17} /><span>Help & documentation</span></button>",
  "<button className={`nav-item ${active === 'Settings' ? 'selected' : ''}`} onClick={() => setActive('Settings')}><Settings2 size={17} /><span>Settings</span></button><button className={`nav-item ${active === 'Help' ? 'selected' : ''}`} onClick={() => setActive('Help')}><CircleHelp size={17} /><span>Help & documentation</span></button>",
  "setActive('Help')")
ok = finish(path, original, text, problems)
sys.exit(0 if ok else 1)
