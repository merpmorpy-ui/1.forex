import { useEffect, useRef, useState, type FormEvent } from 'react';

const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');
const suggestions = ['Why did the AI hold EUR/USD?', 'What is the current regime?', 'Any recent patterns?', 'Any news or events?', 'How is my paper account doing?', 'What does RSI mean?'];

type Props = { session: { access_token: string } };
type Message = { from: 'you' | 'assistant'; text: string };

export default function ChatPage({ session }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const log = useRef<HTMLDivElement>(null);

  // keep the newest message in view
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [messages, busy]);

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

  return <section className="chat">
    <header className="chat-head"><strong>Ask FOREX-AI</strong><span>Paper trading only, not financial advice</span></header>
    <div className="chat-log" ref={log} role="log" aria-live="polite">
      <div className="chat-bubble">Hi! Tap a question below or type your own.</div>
      {messages.map((message, index) => <div className={`chat-bubble ${message.from === 'you' ? 'mine' : ''}`} key={index}>{message.text}</div>)}
      {busy && <div className="chat-bubble">…</div>}
    </div>
    <div className="chat-chips">{suggestions.map((item) => <button className="outline-action" key={item} disabled={busy} onClick={() => void ask(item)}>{item}</button>)}</div>
    <form className="chat-input" onSubmit={(event: FormEvent) => { event.preventDefault(); void ask(draft); }}>
      <input aria-label="Your question" maxLength={200} placeholder="Type a question" value={draft} onChange={(event) => setDraft(event.target.value)}/>
      <button className="outline-action" type="submit" disabled={busy || !draft.trim()}>Send</button>
    </form>
  </section>;
}
