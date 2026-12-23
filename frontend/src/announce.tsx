import { useEffect, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";

type Announcement = { id: number; message: string; undo?: () => Promise<unknown> };
const listeners = new Set<(a: Announcement) => void>();
let nextId = 1;

/** Tell the person what just happened, with Undo when it can be taken back (AMY-98). One
 * toast for every view, instead of asking first where the trash already protects. */
export function announce(message: string, undo?: () => Promise<unknown>) {
  const a = { id: nextId++, message, undo };
  listeners.forEach((l) => l(a));
}

/** The toast that shows the latest announcement, for the app shell. */
export function Announcements({ onError }: { onError: (e: unknown) => void }) {
  const [shown, setShown] = useState<Announcement | null>(null);
  useEffect(() => {
    let timer = 0;
    const l = (a: Announcement) => {
      setShown(a);
      clearTimeout(timer);
      timer = window.setTimeout(() => setShown((s) => (s?.id === a.id ? null : s)), a.undo ? 8000 : 4000);
    };
    listeners.add(l);
    return () => {
      listeners.delete(l);
      clearTimeout(timer);
    };
  }, []);
  if (!shown) return null;
  return (
    <div className="toast undo-toast" role="status">
      <span>{shown.message}</span>
      {shown.undo && (
        <button
          className="link"
          onClick={async () => {
            const undo = shown.undo!;
            setShown(null);
            try {
              await undo();
              announce("Undone.");
            } catch (e) {
              onError(e);
            }
          }}
        >
          <Icon name="undo" size={14} /> Undo
        </button>
      )}
      <button className="link small" aria-label="Dismiss" onClick={() => setShown(null)}>
        <Icon name="close" size={14} />
      </button>
    </div>
  );
}

