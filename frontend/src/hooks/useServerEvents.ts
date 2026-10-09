import { useEffect } from "react";
import { actions, handleServerEvent } from "../stores/appStore";

const EVENTS = [
  "hello",
  "scan_queued",
  "scan_started",
  "scan_progress",
  "scan_finished",
  "cache_changed",
  "roots_changed",
  "settings_changed",
  "job",
  "resync",
];

/** Subscribe to the server's SSE stream while `enabled`. EventSource reconnects on its own. */
export function useServerEvents(enabled: boolean): void {
  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") return;
    const source = new EventSource("/api/v1/events");
    let wasOpen = false;
    source.onopen = () => {
      actions.setConnected(true);
      if (wasOpen) {
        // Reconnected: we may have missed events.
        handleServerEvent("resync", {});
      }
      wasOpen = true;
    };
    source.onerror = () => actions.setConnected(false);
    const handlers = EVENTS.map((type) => {
      const fn = (ev: MessageEvent<string>) => {
        let data: unknown;
        try {
          data = JSON.parse(ev.data);
        } catch {
          return;
        }
        handleServerEvent(type, data);
      };
      source.addEventListener(type, fn as EventListener);
      return [type, fn] as const;
    });
    return () => {
      handlers.forEach(([type, fn]) => source.removeEventListener(type, fn as EventListener));
      source.close();
    };
  }, [enabled]);
}
