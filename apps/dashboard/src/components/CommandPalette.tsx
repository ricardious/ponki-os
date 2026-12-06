import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";

export interface PaletteCommand {
  id: string;
  label: string;
  hint?: string;
  run: () => void;
}

interface CommandPaletteProps {
  commands: PaletteCommand[];
  onClose: () => void;
}

function normalize(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
}

export function CommandPalette({ commands, onClose }: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const visible = useMemo(() => {
    const q = normalize(query.trim());
    if (!q) return commands;
    return commands.filter((cmd) => normalize(cmd.label).includes(q) || cmd.hint === q);
  }, [commands, query]);

  const safeCursor = Math.min(cursor, Math.max(visible.length - 1, 0));

  function runAt(index: number) {
    const cmd = visible[index];
    if (!cmd) return;
    onClose();
    cmd.run();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      setCursor((c) => (visible.length ? (Math.min(c, visible.length - 1) + 1) % visible.length : 0));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setCursor((c) =>
        visible.length ? (Math.min(c, visible.length - 1) - 1 + visible.length) % visible.length : 0,
      );
    } else if (event.key === "Enter") {
      event.preventDefault();
      runAt(safeCursor);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 px-3 pt-[14vh]">
      <div className="fixed inset-0" onClick={onClose} aria-hidden="true" />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Paleta de comandos"
        className="relative w-full max-w-lg border border-line-strong bg-panel font-mono shadow-[0_24px_80px_-20px_rgb(0_0_0/0.8)]"
      >
        <div className="flex items-center gap-2 border-b border-line px-3.5">
          <span className="text-accent">:</span>
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setCursor(0);
            }}
            onKeyDown={handleKeyDown}
            placeholder="escribe un comando"
            aria-label="Buscar comando"
            className="h-11 flex-1 bg-transparent text-sm text-fg placeholder:text-faint focus:outline-none"
          />
          <kbd className="text-[10.5px] text-faint">esc</kbd>
        </div>
        <ul className="max-h-80 overflow-y-auto py-1.5 text-[13px]" role="listbox">
          {visible.length === 0 ? (
            <li className="px-3.5 py-2 text-faint">Ningún comando coincide.</li>
          ) : (
            visible.map((cmd, index) => (
              <li key={cmd.id} role="option" aria-selected={index === safeCursor}>
                <button
                  type="button"
                  onMouseEnter={() => setCursor(index)}
                  onClick={() => runAt(index)}
                  className={`flex w-full items-center justify-between px-3.5 py-1.5 text-left ${
                    index === safeCursor ? "bg-accent text-ink" : "text-slate-200"
                  }`}
                >
                  <span>{cmd.label}</span>
                  {cmd.hint && (
                    <kbd className={index === safeCursor ? "text-ink/70" : "text-faint"}>
                      {cmd.hint}
                    </kbd>
                  )}
                </button>
              </li>
            ))
          )}
        </ul>
      </div>
    </div>
  );
}
