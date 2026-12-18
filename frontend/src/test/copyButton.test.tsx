import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CopyButton } from "../components/CopyButton";

describe("CopyButton", () => {
  it("copies the path via execCommand on insecure origins", async () => {
    const exec = vi.fn(() => true);
    document.execCommand = exec;
    let copied = "";
    exec.mockImplementation(() => {
      copied = document.querySelector("textarea")?.value ?? "";
      return true;
    });
    render(<CopyButton text="/media/movies/a.mkv" />);
    await userEvent.click(screen.getByRole("button", { name: "Copy path" }));
    expect(exec).toHaveBeenCalledWith("copy");
    expect(copied).toBe("/media/movies/a.mkv");
    expect(screen.getByRole("button", { name: "Copy path" })).toHaveAttribute("title", "Copied!");
  });
});
