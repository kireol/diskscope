import { useEffect, useRef, useState } from "react";
import { actions } from "../stores/appStore";
import { Icon } from "./Icon";

/** Copy text to the clipboard, falling back to execCommand on plain-HTTP (insecure) origins. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-1000px";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  const prevFocus = document.activeElement as HTMLElement | null;
  ta.select();
  try {
    if (!document.execCommand("copy")) throw new Error("Copy to clipboard is not supported by this browser");
  } finally {
    document.body.removeChild(ta);
    prevFocus?.focus?.();
  }
}

/** Small icon button that copies `text` (a path) to the clipboard. */
export function CopyButton({ text, label = "Copy path" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return (
    <button
      type="button"
      className={`btn btn-icon copy-btn${copied ? " copied" : ""}`}
      title={copied ? "Copied!" : `${label}: ${text}`}
      aria-label={label}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        copyText(text).then(
          () => {
            setCopied(true);
            window.clearTimeout(timer.current);
            timer.current = window.setTimeout(() => setCopied(false), 1500);
          },
          (err: unknown) => actions.error(err),
        );
      }}
    >
      <Icon name={copied ? "check" : "copy"} />
    </button>
  );
}
