import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { resetStore } from "../stores/appStore";
import { FakeEventSource, installMockServer, type MockState } from "./mockServer";

let server: MockState;

function rowNames(): string[] {
  const table = screen.getByRole("table", { name: "Directory contents" });
  return within(table)
    .getAllByRole("row")
    .slice(1)
    .map((r) => r.querySelector(".entry-label")?.textContent ?? "");
}

async function renderAt(hash: string) {
  window.location.hash = hash;
  render(<App />);
  await screen.findByRole("table", { name: "Directory contents" });
  await waitFor(() => expect(rowNames().length).toBeGreaterThan(0));
}

beforeEach(() => {
  resetStore();
  try {
    window.localStorage.clear();
  } catch {
    /* ignore */
  }
  server = installMockServer();
});

describe("directory browser", () => {
  it("shows sizes, recursive file counts, links and inaccessible entries", async () => {
    await renderAt("#/browse/1");
    // Sorted by size, directories and files mixed.
    expect(rowNames().slice(0, 3)).toEqual(["giant.iso", "Movies/", "many/"]);
    const movies = screen.getByText("Movies/").closest("tr")!;
    expect(within(movies).getByText("15.0 GiB")).toBeInTheDocument();
    expect(movies.querySelector(".c-files")?.textContent).toBe("2");
    const link = screen.getByText("Some Link").closest("tr")!;
    expect(link.querySelector(".entry-name")?.className).toContain("t-link");
    expect(within(link).getByText(/→ \/elsewhere/)).toBeInTheDocument();
    const priv = screen.getByText("private-data/").closest("tr")!;
    expect(within(priv).getByText("Inaccessible")).toBeInTheDocument();
    expect(priv.querySelector(".c-size")?.textContent).toBe("--");
  });

  it("navigates into directories and back with ..", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.click(screen.getByText("Movies/"));
    await waitFor(() => expect(rowNames()).toContain("Movie.mkv"));
    expect(rowNames()[0]).toBe("..");
    expect(window.location.hash).toBe("#/browse/1?dir=2");
    await user.click(screen.getByText("old/"));
    await waitFor(() => expect(rowNames()).toContain("movie3.mkv"));
    await user.click(screen.getByText(".."));
    await waitFor(() => expect(rowNames()).toContain("Movie.mkv"));
    await user.click(screen.getByText(".."));
    await waitFor(() => expect(rowNames()).toContain("giant.iso"));
    expect(rowNames()).not.toContain("..");
  });

  it("supports keyboard navigation", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.keyboard("{ArrowDown}{Enter}"); // second row = Movies
    await waitFor(() => expect(rowNames()).toContain("Movie.mkv"));
    await user.keyboard("{Backspace}");
    await waitFor(() => expect(rowNames()).toContain("giant.iso"));
  });

  it("sorts by name and reverses order", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.click(screen.getByRole("button", { name: "Name" }));
    await waitFor(() => expect(rowNames()[0]).toBe("a.txt"));
    expect(rowNames()).toEqual(
      [...rowNames()].sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase())),
    );
    await user.click(screen.getByRole("button", { name: /Name/ }));
    await waitFor(() => expect(rowNames()[0]).toBe("Some Link"));
    const last = server.requests.filter((r) => r.path === "/browse").at(-1)!;
    expect(last.params.get("sort")).toBe("name");
    expect(last.params.get("order")).toBe("desc");
  });

  it("shows the page range for small directories", async () => {
    await renderAt("#/browse/1?dir=100");
    expect(screen.getByText(/1–30 of 30/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });

  it("shows excluded placeholders and opens the root that indexes them", async () => {
    const user = userEvent.setup();
    server.entries.push(
      {
        id: 30,
        parent_id: 1,
        root_id: 1,
        name: "nas",
        type: "dir",
        size: 0,
        excluded: true,
        linked_root: { id: 2, name: "Backups" },
      },
      { id: 31, parent_id: 1, root_id: 1, name: ".snapshot", type: "dir", size: 0, excluded: true },
    );
    await renderAt("#/browse/1");
    const nas = screen.getByText("nas/").closest("tr")!;
    expect(within(nas).getByText("excluded · see Backups")).toBeInTheDocument();
    expect(nas.querySelector(".c-size")?.textContent).toBe("--");
    expect(nas.querySelector(".c-files")?.textContent).toBe("--");
    const snap = screen.getByText(".snapshot/").closest("tr")!;
    expect(within(snap).getByText("excluded")).toBeInTheDocument();
    expect(snap.querySelector(".c-name a")).toBeNull();
    await user.click(screen.getByText("nas/"));
    await waitFor(() => expect(rowNames()).toEqual(["backup.tar"]));
    expect(window.location.hash).toBe("#/browse/2");
  });

  it("shows when the last scan ran and when the next one is due", async () => {
    const now = Date.now() / 1000;
    server.roots[0]!.last_scan_completed = now - 25 * 60;
    server.roots[0]!.next_scan_at = now + 35 * 60 - 5;
    await renderAt("#/browse/1");
    const times = screen.getByLabelText("Scan schedule");
    expect(times.textContent).toBe("Last scan: 25 min ago · Next scan: in 35 min");
  });

  it("says when automatic scans are off", async () => {
    await renderAt("#/browse/1");
    expect(screen.getByLabelText("Scan schedule").textContent).toContain("Next scan: automatic scans off");
  });

  it("shows no scanner banner while the scanner is online", async () => {
    expect(server.scannerOnline).toBe(true);
    await renderAt("#/browse/1");
    expect(screen.queryByText(/scanner service is not running/)).toBeNull();
  });

  it("shows a banner while the scanner service is offline", async () => {
    server.scannerOnline = false;
    await renderAt("#/browse/1");
    expect(screen.getByRole("alert")).toHaveTextContent("The scanner service is not running");
  });

  it("switches roots with the selector", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.selectOptions(screen.getByRole("combobox", { name: "Filesystem root" }), "2");
    await waitFor(() => expect(rowNames()).toEqual(["backup.tar"]));
    expect(screen.getByRole("heading", { name: "Backups" })).toBeInTheDocument();
  });
});

describe("pagination with cursors", () => {
  it("moves between pages", async () => {
    const user = userEvent.setup();
    server.settings.page_size = 100;
    window.location.hash = "#/browse/1?dir=100";
    // Enough entries for three pages of 100.
    for (let i = 30; i < 250; i++) {
      server.entries.push({
        id: 1000 + i,
        parent_id: 100,
        root_id: 1,
        name: `f${i}`,
        type: "file",
        size: i + 1,
      });
    }
    render(<App />);
    await screen.findByText(/1–100 of 250/);
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText(/101–200 of 250/);
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText(/201–250 of 250/);
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Previous page" }));
    await screen.findByText(/101–200 of 250/);
  });
});

describe("search", () => {
  it("clears the search and returns to the page shown before searching", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1?dir=2");
    expect(screen.queryByRole("button", { name: "x clear" })).toBeNull();
    const box = screen.getByRole("searchbox", { name: "Search files and folders" });
    await user.type(box, "movie{Enter}");
    await screen.findByRole("table", { name: "Search results" });
    await user.clear(box);
    await user.type(box, "iso{Enter}");
    await waitFor(() => expect(window.location.hash).toContain("q=iso"));
    await user.click(screen.getByRole("button", { name: "x clear" }));
    await waitFor(() => expect(window.location.hash).toBe("#/browse/1?dir=2"));
    await waitFor(() => expect(rowNames()).toContain("Movie.mkv"));
    expect(box).toHaveValue("");
    expect(screen.queryByRole("button", { name: "x clear" })).toBeNull();
  });

  it("searches case-insensitively and jumps to the result location", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    const box = screen.getByRole("searchbox", { name: "Search files and folders" });
    await user.type(box, "movie{Enter}");
    const results = await screen.findByRole("table", { name: "Search results" });
    await waitFor(() => expect(within(results).getByText("movie3.mkv")).toBeInTheDocument());
    expect(within(results).getByText("Movie.mkv")).toBeInTheDocument();
    expect(within(results).getByText("/Movies/old/movie3.mkv")).toBeInTheDocument();
    await user.click(within(results).getByText("movie3.mkv"));
    await waitFor(() => expect(window.location.hash).toBe("#/browse/1?dir=4&focus=5"));
    await waitFor(() => expect(document.querySelector("tr.flash")?.textContent).toContain("movie3.mkv"));
    expect(document.querySelector("tr.active")?.textContent).toContain("movie3.mkv");
  });

  it("opens directory results directly", async () => {
    const user = userEvent.setup();
    window.location.hash = "#/search?q=old&root=1";
    render(<App />);
    const results = await screen.findByRole("table", { name: "Search results" });
    await user.click(await within(results).findByText("old/"));
    await waitFor(() => expect(window.location.hash).toBe("#/browse/1?dir=4"));
  });

  it("toggles case sensitivity", async () => {
    const user = userEvent.setup();
    window.location.hash = "#/search?q=movie&root=1";
    render(<App />);
    const results = await screen.findByRole("table", { name: "Search results" });
    await within(results).findByText("Movie.mkv");
    await user.click(screen.getByRole("checkbox", { name: "Case sensitive" }));
    await waitFor(() =>
      expect(
        within(screen.getByRole("table", { name: "Search results" })).queryByText("Movie.mkv"),
      ).toBeNull(),
    );
    expect(
      server.requests
        .filter((r) => r.path === "/search")
        .at(-1)!
        .params.get("case_sensitive"),
    ).toBe("true");
  });
});

describe("refresh and scan progress", () => {
  it("starts a scan and reports duplicates", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.click(screen.getByRole("button", { name: "Refresh Now" }));
    await screen.findByText(/Refresh of Main started/);
    await user.click(screen.getByRole("button", { name: "Refresh Now" }));
    await screen.findByText("Scan already in progress");
  });

  it("rescans only the current folder", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1?dir=2");
    await user.click(screen.getByRole("button", { name: "Rescan Folder" }));
    await screen.findByText("Folder rescan started");
    expect(server.requests.filter((r) => r.path === "/scans").at(-1)!.body).toMatchObject({
      root_id: 1,
      entry_id: 2,
    });
    expect(screen.getByText("Folder rescan queued…")).toBeInTheDocument();
  });

  it("shows live scan progress and refreshes when the scan finishes", async () => {
    await renderAt("#/browse/1");
    const es = FakeEventSource.instances[0]!;
    act(() => {
      es.emit("scan_started", { root_id: 1, trigger: "manual" });
      es.emit("scan_progress", {
        root_id: 1,
        started_at: 0,
        elapsed: 3,
        files: 4823102,
        dirs: 182341,
        links: 0,
        others: 0,
        errors: 0,
        bytes: 1,
        changes: 0,
        current_path: "/Movies/2026",
        estimated_total: 100,
        percent: 68,
      });
    });
    expect(await screen.findByText("Files scanned: 4,823,102")).toBeInTheDocument();
    expect(screen.getByText("Directories scanned: 182,341")).toBeInTheDocument();
    expect(screen.getByText("68%")).toBeInTheDocument();
    expect(screen.getByText(/Current path: \/Movies\/2026/)).toBeInTheDocument();
    // Browsing still works during the scan.
    expect(rowNames()).toContain("giant.iso");

    server.entries.push({ id: 500, parent_id: 1, root_id: 1, name: "new-file.bin", type: "file", size: 1 });
    act(() => es.emit("scan_finished", { root_id: 1, status: "complete", changes: 1 }));
    await waitFor(() => expect(rowNames()).toContain("new-file.bin"));
    expect(screen.queryByText(/Files scanned/)).toBeNull();
  });
});

describe("file operations", () => {
  it("requires explicit confirmation to delete a non-empty directory", async () => {
    const user = userEvent.setup();
    await renderAt("#/browse/1");
    await user.keyboard("{ArrowDown}"); // Movies
    await user.click(screen.getByRole("button", { name: /^Delete/ }));
    const dialog = await screen.findByRole("dialog", { name: "Delete permanently?" });
    expect(within(dialog).getByText("/Movies/")).toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: "Delete 1 item" });
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox"));
    expect(confirm).toBeEnabled();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hides mutation controls on read-only roots", async () => {
    await renderAt("#/browse/2");
    expect(screen.queryByRole("button", { name: /^Delete/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Folder" })).toBeNull();
    expect(screen.getByText("read-only")).toBeInTheDocument();
  });
});
