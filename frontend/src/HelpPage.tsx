import { useState } from 'react';

type Block = { title: string; note?: string; lines: string[] };
type Section = { heading: string; intro: string; blocks: Block[] };

const sections: Section[] = [
  {
    heading: 'Start the app (every time)',
    intro: 'Open three PowerShell terminals. Leave them running; closing one stops that part.',
    blocks: [
      { title: '1. API', note: 'Serves the website’s data on http://127.0.0.1:8000', lines: ['cd C:\\Users\\PC\\1.forex\\backend', '.venv\\Scripts\\Activate.ps1', 'uvicorn app.main:app --reload'] },
      { title: '2. Scheduler', note: 'Collects candles and news, runs the analysis and lets the paper AI decide. Only one can run at a time.', lines: ['cd C:\\Users\\PC\\1.forex\\backend', '.venv\\Scripts\\Activate.ps1', 'python -m app.scheduler'] },
      { title: '3. Website', note: 'Opens on http://localhost:5173', lines: ['cd C:\\Users\\PC\\1.forex\\frontend', 'npm run dev'] },
    ],
  },
  {
    heading: 'First-time setup',
    intro: 'PostgreSQL must be installed and running, with the forex_ai database and the forex_app user.',
    blocks: [
      { title: 'Backend', lines: ['cd C:\\Users\\PC\\1.forex\\backend', 'python -m venv .venv', '.venv\\Scripts\\Activate.ps1', 'pip install -r requirements.txt', 'Copy-Item .env.example .env'] },
      { title: 'Edit .env', note: 'Set DB_PASSWORD and a long random AUTH_SECRET. API keys are optional and listed under Settings.', lines: ['notepad .env'] },
      { title: 'Database and first admin', lines: ['python -m app.apply_schema', 'python -m app.create_admin'] },
      { title: 'Website', lines: ['cd ..\\frontend', 'npm install'] },
      { title: 'Load candles (no account needed)', note: 'Run --help to see the other timeframes. Importing is safe to repeat; duplicates are skipped.', lines: ['cd ..\\backend', 'python -m app.import_biquote --timeframe H1 --count 1000', 'python -m app.import_biquote --help'] },
    ],
  },
  {
    heading: 'Optional features',
    intro: 'Each one is off until you set it up.',
    blocks: [
      { title: 'News and event calendar', note: 'Put FINNHUB_API_KEY and FRED_API_KEY in .env, restart the scheduler, then test by hand.', lines: ['python -m app.news_runner run', 'python -m app.news_runner list-events', 'python -m app.news_runner add-event --currency EUR --name "ECB rate decision" --at "2027-01-28 14:15" --tz Europe/Berlin --importance high'] },
      { title: 'Replay history and learn weights', note: 'Needs a few months of candles. Look at the untouched test period only once, at the end.', lines: ['python -m app.paper_ai_replay --timeframes H1,H4', 'python -m app.paper_ai_replay --timeframes H1,H4 --save', 'python -m app.paper_ai_replay --timeframes H1,H4 --final-test'] },
      { title: 'After adding database changes', note: 'Append the new SQL to backend\\app\\db\\schema.sql, then apply it. It runs as the app user, so permissions come out right.', lines: ['python -m app.apply_schema'] },
    ],
  },
  {
    heading: 'Privacy and security',
    intro: 'What the system keeps, and how to check that your own setup is safe before going online.',
    blocks: [
      { title: 'What is stored about a user', note: 'A username and a hashed password. No email, name or phone number. Each user\u2019s paper account, decisions, deposits and backtests are visible only to that user, and deleting an account in Settings removes all of them.', lines: [] },
      { title: 'Check your setup', note: 'Run from backend. Every line must say ok or WARN you understand. Needs the live settings, so run it on the server too.', lines: ['python -m app.security_selfcheck', 'python test_security_basics.py'] },
      { title: 'Check the libraries (needs internet)', note: 'Report known vulnerabilities in the packages you use. Run before every deployment.', lines: ['pip install pip-audit bandit', 'pip-audit -r requirements.txt', 'bandit -r app', 'cd ..\\frontend', 'npm audit --omit=dev'] },
      { title: 'Settings that protect the live server', note: 'Set these on the host, never in the repository.', lines: ['PRODUCTION=1', 'TRUST_PROXY=1', 'SIGNUP_ENABLED=1', 'MAX_USERS=200', 'PAPER_AI_MAX_PAIRS=4'] },
    ],
  },
  {
    heading: 'When something goes wrong',
    intro: 'The usual causes and fixes.',
    blocks: [
      { title: '“Another scheduler instance already holds the database lock”', note: 'A scheduler is already running in another terminal. Close it, or wait a minute after stopping it.', lines: [] },
      { title: '“permission denied for table …”', note: 'The table was created by another database user. Run this as postgres, naming the table from the error:', lines: ['psql -h 127.0.0.1 -U postgres -d forex_ai', 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE table_name TO forex_app;', 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO forex_app;'] },
      { title: '“must be owner of table …” from apply_schema', note: 'Same cause. Run this as postgres, then apply the schema again:', lines: ['ALTER TABLE table_name OWNER TO forex_app;'] },
      { title: 'The AI never trades (ai_actions is 0 in the scheduler log)', note: 'ai_actions only counts positions opened or closed in that one pass, so it is 0 most of the time. To see why the AI waits, and whether it is failing quietly, run this from backend. Add --sweep to test other score thresholds.', lines: ['python -m app.diagnose_ai', 'python -m app.diagnose_ai --sweep'] },
      { title: 'The top bar says “API offline”', note: 'Start the API (terminal 1) and check that it prints no errors.', lines: [] },
      { title: 'A key shows “Not set” in Settings', note: 'Edit backend\\.env, then restart both the API and the scheduler. They read the file only when they start.', lines: [] },
    ],
  },
];

function CommandBlock({ block }: { block: Block }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(block.lines.join('\n')); setCopied(true); window.setTimeout(() => setCopied(false), 1500); } catch { setCopied(false); }
  }
  return <div style={{ marginBottom: 14 }}>
    <strong style={{ fontSize: 13 }}>{block.title}</strong>
    {block.note && <div style={{ fontSize: 12, color: '#91a0b4', margin: '2px 0 6px' }}>{block.note}</div>}
    {block.lines.length > 0 && <div style={{ position: 'relative' }}>
      <pre style={{ margin: 0, padding: '10px 70px 10px 12px', background: '#0b111a', border: '1px solid #202a36', borderRadius: 8, fontSize: 12, lineHeight: 1.6, overflowX: 'auto', color: '#d6deea' }}>{block.lines.join('\n')}</pre>
      <button className="outline-action" style={{ position: 'absolute', top: 8, right: 8 }} onClick={() => void copy()}>{copied ? 'Copied' : 'Copy'}</button>
    </div>}
  </div>;
}

export default function HelpPage() {
  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> HELP</div><h1>Help &amp; documentation<span className="title-dot">.</span></h1><p className="subtitle">The commands to set up and run FOREX-AI on this computer. Paper trading only: nothing here places real orders.</p></div></section>
    {sections.map((section) => <section className="panel instruction-panel" key={section.heading}>
      <div className="panel-heading"><div><h2>{section.heading}</h2><p>{section.intro}</p></div></div>
      {section.blocks.map((block) => <CommandBlock block={block} key={block.title}/>)}
    </section>)}
    <p className="sim-learning-copy"><small>FOREX-AI is for research and simulation only and is not financial advice.</small></p>
  </section>;
}
