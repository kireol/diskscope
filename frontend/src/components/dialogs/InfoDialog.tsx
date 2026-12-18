import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { actions } from "../../stores/appStore";
import type { EntryDetails } from "../../types/api";
import { formatBytes, formatCount, formatDate } from "../../utils/format";
import { navigate } from "../../utils/route";
import { Modal } from "./Modal";
import { CopyButton } from "../CopyButton";

function modeString(mode: number | null): string {
  if (mode === null) return "--";
  const chars = "rwxrwxrwx";
  let out = "";
  for (let i = 0; i < 9; i++) out += mode & (1 << (8 - i)) ? chars[i] : "-";
  return `${out} (${(mode & 0o7777).toString(8)})`;
}

export function InfoDialog({ entryId, onClose }: { entryId: number; onClose: () => void }) {
  const [d, setD] = useState<EntryDetails | null>(null);
  useEffect(() => {
    api.entry(entryId).then(setD).catch(actions.error);
  }, [entryId]);
  return (
    <Modal title={d ? d.name || "/" : "Details"} onClose={onClose}>
      {!d ? (
        <p className="muted">Loading…</p>
      ) : (
        <dl className="details">
          <dt>Path</dt>
          <dd>
            <code>{d.path}</code> <CopyButton text={d.path} />
          </dd>
          <dt>Type</dt>
          <dd>{d.type}{d.ext ? ` (.${d.ext})` : ""}</dd>
          {d.excluded ? (
            <>
              <dt>Scanning</dt>
              <dd>
                Excluded by an exclude pattern (Settings), so its size and contents are not counted.
                {d.linked_root && (
                  <>
                    {" "}
                    Indexed by root{" "}
                    <a
                      href="#"
                      onClick={(ev) => {
                        ev.preventDefault();
                        onClose();
                        navigate({ page: "browse", rootId: d.linked_root!.id, dirId: null, focus: null });
                      }}
                    >
                      {d.linked_root.name}
                    </a>
                    .
                  </>
                )}
              </dd>
            </>
          ) : d.type === "dir" ? (
            <>
              <dt>Total size</dt>
              <dd>
                {formatBytes(d.total_size)} ({formatCount(d.total_size)} bytes)
              </dd>
              <dt>Files (recursive)</dt>
              <dd>{formatCount(d.file_count)}</dd>
              <dt>Folders (recursive)</dt>
              <dd>{formatCount(d.dir_count)}</dd>
              <dt>Direct items</dt>
              <dd>{formatCount(d.child_count)}</dd>
            </>
          ) : (
            <>
              <dt>Size</dt>
              <dd>
                {formatBytes(d.size)} ({formatCount(d.size)} bytes)
              </dd>
            </>
          )}
          {d.link_target !== null && (
            <>
              <dt>Link target</dt>
              <dd>
                <code>{d.link_target}</code> <span className="muted">(not followed)</span>
              </dd>
            </>
          )}
          <dt>Modified</dt>
          <dd>{formatDate(d.mtime)}</dd>
          <dt>Permissions</dt>
          <dd>
            <code>{modeString(d.mode)}</code>
          </dd>
          {d.error && (
            <>
              <dt>Error</dt>
              <dd className="text-error">{d.error}</dd>
            </>
          )}
          {d.error_count > 0 && (
            <>
              <dt>Inaccessible inside</dt>
              <dd className="text-warn">{formatCount(d.error_count)}</dd>
            </>
          )}
        </dl>
      )}
    </Modal>
  );
}
