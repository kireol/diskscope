import { actions, useApp } from "../stores/appStore";

export function Toasts() {
  const toasts = useApp((s) => s.toasts);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast-${t.kind}`} role={t.kind === "error" ? "alert" : "status"}>
          <span>{t.message}</span>
          <button type="button" className="btn btn-icon" aria-label="Dismiss" onClick={() => actions.dismissToast(t.id)}>
            ✕
          </button>
        </div>
      ))}
    </div>
  );
}
