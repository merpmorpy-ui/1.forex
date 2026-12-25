import { useState, type FormEvent } from 'react';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');
const suggestions = ['Why did the AI hold EUR/USD?', 'What is the current regime?', 'Any recent patterns?', 'Any news or events?', 'How is my paper account doing?', 'What does RSI mean?'];

type Props = { session: { access_token: string } };
type Message = { from: 'you' | 'assistant'; text: string };

export default function ChatPage({ session }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);

  async function ask(question: string) {
    if (!question.trim() || busy) return;
    setBusy(true);
    setDraft('');
    setMessages((current) => [...current, { from: 'you', text: question }]);
    let answer = 'The assistant could not be reached. Try again.';
    try {
      const response = await fetch(`${apiBase}/api/chat`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${session.access_token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
      });
      const data = await response.json();
      if (response.ok) answer = data.answer;
      else if (typeof data.detail === 'string') answer = data.detail;
    } catch { /* keep the default message */ }
    setMessages((current) => [...current, { from: 'assistant', text: answer }]);
    setBusy(false);
  }

  return <section className="instruction-page">
    <section className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line"/> ASSISTANT</div><h1>Ask FOREX-AI<span className="title-dot">.</span></h1><p className="subtitle">Explains what is stored in your workspace. Paper trading only, not financial advice.</p></div></section>
    <section className="panel instruction-panel">
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>{suggestions.map((item) => <button className="outline-action" key={item} disabled={busy} onClick={() => void ask(item)}>{item}</button>)}</div>
      <div className="instruction-list" role="log" aria-live="polite">
        {messages.map((message, index) => <article className="instruction-card" key={index} style={{ justifyContent: 'flex-start' }}><div className="instruction-card-copy"><strong>{message.from === 'you' ? 'You' : 'FOREX-AI'}</strong><span style={{ whiteSpace: 'pre-line', fontSize: 12, lineHeight: 1.6 }}>{message.text}</span></div></article>)}
      </div>
      <form className="instruction-form" style={{ gridTemplateColumns: '1fr auto' }} onSubmit={(event: FormEvent) => { event.preventDefault(); void ask(draft); }}>
        <input aria-label="Your question" maxLength={200} placeholder="Type a question" value={draft} onChange={(event) => setDraft(event.target.value)}/>
        <button className="outline-action" type="submit" disabled={busy || !draft.trim()} style={{ height: 32 }}>Ask</button>
      </form>
    </section>
  </section>;
}
