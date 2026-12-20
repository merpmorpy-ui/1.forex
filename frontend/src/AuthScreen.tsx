import { useEffect, useState, type FormEvent } from 'react';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');

type Session = { access_token: string; token_type: string; username: string; role: 'admin' | 'researcher' | 'viewer' };
type Props = { onLogin: (session: Session) => void };

const box = { background: '#0b111a', border: '1px solid #202a36', borderRadius: 12, padding: 28, width: '100%', maxWidth: 400 } as const;
const field = { width: '100%', padding: '10px 12px', borderRadius: 8, border: '1px solid #2a3647', background: '#101826', color: '#e6edf6', fontSize: 14, boxSizing: 'border-box' } as const;
const label = { display: 'block', fontSize: 12, color: '#91a0b4', margin: '14px 0 6px' } as const;

function strength(password: string): { text: string; color: string } {
  const classes = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((pattern) => pattern.test(password)).length;
  if (password.length < 12) return { text: `${12 - password.length} more character${12 - password.length === 1 ? '' : 's'} needed`, color: '#e77979' };
  if (classes < 2 && password.length < 20) return { text: 'Add numbers or symbols, or make it a longer passphrase', color: '#f5bd62' };
  return { text: 'Long enough', color: '#39c996' };
}

export default function AuthScreen({ onLogin }: Props) {
  const [mode, setMode] = useState<'login' | 'signup'>('login');
  const [signupOpen, setSignupOpen] = useState(true);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch(`${apiBase}/api/auth/config`).then((response) => response.json()).then((data) => setSignupOpen(Boolean(data.signup_enabled))).catch(() => undefined);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    if (mode === 'signup' && password.length < 12) { setError('Use at least 12 characters for your password.'); return; }
    if (mode === 'signup' && password !== confirm) { setError('The two passwords are not the same.'); return; }
    setBusy(true);
    try {
      const response = await fetch(`${apiBase}/api/auth/${mode === 'login' ? 'login' : 'register'}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: username.trim(), password }),
      });
    const data = await response.json().catch(() => null);
      if (!response.ok) {
        const detail = Array.isArray(data?.detail) ? data.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join(' ') : data?.detail;
        throw new Error(typeof detail === 'string' && detail ? detail : 'Something went wrong. Please try again.');
      }
      if (!data || typeof data.access_token !== 'string') throw new Error('The server sent an unexpected reply. Please try again.');
      onLogin(data as Session);
    } catch (problem) {
      setError(problem instanceof TypeError ? 'The server cannot be reached. It may be waking up, so try again in a minute.' : problem instanceof Error ? problem.message : 'Something went wrong.');
    }
    setBusy(false);
  }

  const hint = strength(password);
  return <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#070b11', padding: 16 }}>
    <form style={box} onSubmit={submit} autoComplete="on">
      <div style={{ fontSize: 22, fontWeight: 700, color: '#e6edf6' }}>FOREX<span style={{ color: '#39c996' }}>-AI</span></div>
      <p style={{ color: '#91a0b4', fontSize: 13, margin: '4px 0 18px' }}>Paper trading and market research. Simulated money only.</p>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button" className="outline-action" style={{ flex: 1, opacity: mode === 'login' ? 1 : 0.6 }} onClick={() => { setMode('login'); setError(''); }}>Sign in</button>
        {signupOpen && <button type="button" className="outline-action" style={{ flex: 1, opacity: mode === 'signup' ? 1 : 0.6 }} onClick={() => { setMode('signup'); setError(''); }}>Create account</button>}
      </div>
      <label style={label} htmlFor="auth-username">Username</label>
      <input id="auth-username" style={field} value={username} onChange={(event) => setUsername(event.target.value)} required minLength={mode === 'signup' ? 3 : 1} maxLength={mode === 'signup' ? 32 : 80} autoComplete="username" />
      {mode === 'signup' && <div style={{ fontSize: 11, color: '#6f7f94', marginTop: 4 }}>3 to 32 letters, numbers, dots, dashes or underscores. Not case sensitive.</div>}
      <label style={label} htmlFor="auth-password">Password</label>
      <input id="auth-password" type="password" style={field} value={password} onChange={(event) => setPassword(event.target.value)} required maxLength={mode === 'signup' ? 128 : 256} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
      {mode === 'signup' && <>
        <div style={{ fontSize: 11, color: hint.color, marginTop: 4 }}>{hint.text}. At least 12 characters. A few random words make a strong password.</div>
        <label style={label} htmlFor="auth-confirm">Repeat password</label>
        <input id="auth-confirm" type="password" style={field} value={confirm} onChange={(event) => setConfirm(event.target.value)} required autoComplete="new-password" />
        <p style={{ fontSize: 11, color: '#6f7f94', marginTop: 14 }}>We store only your username and a scrambled (hashed) password. No email, name or phone number. Your paper account is private to you, and you can delete it with all its data at any time in Settings. There is no password reset by email: an administrator can set a temporary password if you forget yours.</p>
      </>}
      {error && <p role="alert" style={{ color: '#e77979', fontSize: 13, marginTop: 14 }}>{error}</p>}
      <button className="login-submit" type="submit" disabled={busy} style={{ width: '100%', marginTop: 18 }}>{busy ? 'Please wait…' : mode === 'login' ? 'Sign in →' : 'Create account →'}</button>
      <p style={{ fontSize: 11, color: '#6f7f94', marginTop: 14 }}>For research and simulation only. Not financial advice.</p>
    </form>
  </main>;
}
