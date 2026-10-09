import { Modal } from "./dialogs/Modal";

const KEYS: [string, string][] = [
  ["↑ ↓  j k", "Move selection"],
  ["PgUp PgDn  Home End", "Jump"],
  ["Enter  →  l", "Open directory / show file details"],
  ["Backspace  ←  h", "Parent directory (..)"],
  ["[  ]", "Previous / next page"],
  ["/", "Search"],
  ["r", "Refresh (rescan) this root"],
  ["R", "Rescan only the current folder"],
  ["s", "Cycle sort column"],
  ["o", "Reverse sort order"],
  ["t", "Toggle directories first"],
  ["Space", "Select / unselect item"],
  ["i", "Item details"],
  ["d  Delete", "Delete selected (writable roots)"],
  ["F2", "Rename"],
  ["m / c", "Move / copy selected"],
  ["N", "New folder"],
  ["?", "This help"],
];

const SEARCH_SYNTAX: [string, string][] = [
  ["movie", "Name contains “movie” (all words must match)"],
  ['"two words"', "Exact phrase"],
  ["*.mkv  ext:mkv,iso", "By extension"],
  ["movie*2026", "Glob pattern (* ? [abc])"],
  [">10GB  <100MB  >=1.5G", "Size (binary units: 1K = 1024)"],
  ["type:file  type:dir  type:link", "Entry type"],
];

export function HelpOverlay({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="Keyboard shortcuts" onClose={onClose} wide>
      <div className="help-grid">
        <table className="kv">
          <tbody>
            {KEYS.map(([k, v]) => (
              <tr key={k}>
                <th>
                  <kbd>{k}</kbd>
                </th>
                <td>{v}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div>
          <h3>Search syntax</h3>
          <table className="kv">
            <tbody>
              {SEARCH_SYNTAX.map(([k, v]) => (
                <tr key={k}>
                  <th>
                    <code>{k}</code>
                  </th>
                  <td>{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Modal>
  );
}
