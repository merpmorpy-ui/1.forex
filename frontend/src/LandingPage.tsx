import { useEffect, useState, type ReactNode } from 'react';

// Illustrative candles, not market data: [wick top, wick bottom, body top, body height, rising]
const candles = [
  [62, 108, 72, 26, 0], [70, 112, 80, 22, 1], [58, 96, 64, 24, 1], [50, 84, 56, 18, 0], [56, 100, 66, 26, 0],
  [60, 104, 68, 28, 1], [34, 76, 40, 30, 1], [24, 62, 30, 22, 1], [28, 66, 36, 20, 0], [8, 50, 14, 30, 1],
] as const;

const features = [
  ['Reads completed candles', 'Candlestick patterns, indicators and market conditions across several timeframes.'],
  ['Follows the news', 'Economic news and scheduled events sit beside the charts.'],
  ['Practises with simulated money', 'A paper-trading AI takes positions and learns from the results. No real orders are ever placed.'],
];

export default function LandingPage({ children }: { children: ReactNode }) {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onChange = () => setHash(window.location.hash);
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  if (hash === '#signin') return <>{children}</>;

  return <main className="landing">
    <header>
      <strong>FOREX<span>-AI</span></strong>
      <a href="#signin">Sign in</a>
    </header>
    <section className="landing-hero">
      <div>
        <h1>Study the forex market without risking money</h1>
        <p>FOREX-AI watches currency pairs in the background, explains what it sees, and tests its ideas on a paper account.</p>
        <a className="landing-cta" href="#signin">Open FOREX-AI</a>
      </div>
      <svg viewBox="0 0 300 120" role="img" aria-label="Illustration of a candlestick chart">
        {candles.map(([top, bottom, y, height, up], i) => <g key={i} className={up ? 'up' : 'down'}>
          <line x1={i * 30 + 15} x2={i * 30 + 15} y1={top} y2={bottom} />
          <rect x={i * 30 + 7} y={y} width="16" height={height} rx="1" />
        </g>)}
      </svg>
    </section>
    <ul>
      {features.map(([title, text]) => <li key={title}><h2>{title}</h2><p>{text}</p></li>)}
    </ul>
    <footer>For research and simulation only. Not financial advice.</footer>
  </main>;
}