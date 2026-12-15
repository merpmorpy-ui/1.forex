import { Children, useState, type ReactNode } from 'react';

type Props = { children: ReactNode; initial?: number; noun?: string; className?: string; maxHeight?: number };

/** Shows the first few rows. "Show all" expands the list inside a scrolling box so a panel never grows without limit. */
export function CollapsibleList({ children, initial = 6, noun = 'items', className, maxHeight = 440 }: Props) {
  const [open, setOpen] = useState(false);
  const items = Children.toArray(children);
  const shown = open ? items : items.slice(0, initial);
  return <>
    <div className={className} style={open ? { maxHeight, overflowY: 'auto' } : undefined}>{shown}</div>
    {items.length > initial && <button className="outline-action" style={{ marginTop: 10 }} onClick={() => setOpen(!open)}>{open ? 'Show fewer' : `Show all ${items.length} ${noun}`}</button>}
  </>;
}
