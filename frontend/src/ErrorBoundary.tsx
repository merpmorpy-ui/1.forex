import { Component, type ErrorInfo, type ReactNode } from 'react';

type Props = { children: ReactNode; resetKey?: string };
type State = { error: Error | null };

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error:', error, info.componentStack);
  }

  componentDidUpdate(previous: Props) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" style={{ margin: 24, padding: 16, border: '1px solid #e77979', borderRadius: 8, color: '#e77979' }}>
        <strong>This section hit an error and could not be displayed.</strong>
        <div style={{ marginTop: 8, color: '#91a0b4', fontSize: 13 }}>{this.state.error.message}</div>
        <button type="button" style={{ marginTop: 12 }} onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    );
  }
}