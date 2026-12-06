import type { ReactNode } from "react";

interface PaneProps {
  title: string;
  /** Short text set into the top-right of the frame (counts, filters). */
  meta?: ReactNode;
  /** Key hints or actions set into the bottom frame. */
  footer?: ReactNode;
  tone?: "default" | "accent";
  className?: string;
  bodyClassName?: string;
  children: ReactNode;
}

/**
 * A tmux-style pane: a 1px frame with the title cut into the top border.
 * Panes sit directly on the ink background, so the labels mask the frame.
 */
export function Pane({
  title,
  meta,
  footer,
  tone = "default",
  className = "",
  bodyClassName = "",
  children,
}: PaneProps) {
  const frame = tone === "accent" ? "border-accent/55" : "border-line-strong/70";
  const titleColor = tone === "accent" ? "text-accent" : "text-fg";
  return (
    <section className={`relative min-w-0 border ${frame} ${className}`}>
      <h2 className="absolute -top-[9px] left-2.5 flex items-center gap-1.5 bg-ink px-1.5 font-mono text-[12px] font-semibold leading-4">
        <span className="text-faint" aria-hidden="true">
          ─
        </span>
        <span className={`lowercase ${titleColor}`}>{title}</span>
      </h2>
      {meta !== undefined && (
        <div className="absolute -top-[9px] right-2.5 bg-ink px-1.5 font-mono text-[11px] leading-4 text-muted">
          {meta}
        </div>
      )}
      <div className={`pt-3 ${bodyClassName}`}>{children}</div>
      {footer !== undefined && (
        <div className="absolute -bottom-[9px] left-2.5 flex flex-wrap gap-x-3 bg-ink px-1.5 font-mono text-[11px] leading-4 text-faint">
          {footer}
        </div>
      )}
    </section>
  );
}

export function Key({ children }: { children: ReactNode }) {
  return <kbd className="text-accent">[{children}]</kbd>;
}
