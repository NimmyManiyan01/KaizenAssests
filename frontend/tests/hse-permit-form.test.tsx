import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { JSDOM } from "jsdom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ListSelect, useHseList } from "../src/components/hse/hse-fields";
import { maxPermitHours, permitWindowError, shiftPermitTime } from "../src/lib/hse";

vi.mock("@/lib/api-client", () => ({ api: {} }));

let dom: JSDOM;
beforeEach(() => {
  dom = new JSDOM();
  vi.stubGlobal("window", dom.window);
  vi.stubGlobal("document", dom.window.document);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); dom.window.close(); });

test("permits start from now and stay live for at most nine hours", () => {
  const now = Date.parse("2026-12-18T09:00:00+05:30");
  const start = "2026-12-18T09:00";
  expect(permitWindowError(start, shiftPermitTime(start, maxPermitHours), now)).toBeUndefined();
  expect(permitWindowError(start, "2026-12-18T18:01", now)).toMatch(/no longer than 9 hours/);
  expect(permitWindowError("2026-12-18T08:50", "2026-12-18T10:00", now)).toMatch(/earlier than now/);
  expect(permitWindowError(start, start, now)).toMatch(/after it starts/);
  expect(permitWindowError(start, "", now)).toMatch(/Enter when/);
  expect(shiftPermitTime("2026-12-31T20:00", 9)).toBe("2027-01-01T05:00");
});

test("a list that fails to load can be retried and then shows its options", async () => {
  const load = vi.fn<() => Promise<string[]>>().mockRejectedValueOnce(new Error("Service unavailable")).mockResolvedValue(["Zone A"]);
  function Fixture() {
    const list = useHseList(load);
    return <ListSelect label="Zone" name="zone" value="" onChange={() => undefined} list={list} empty="No zones yet."
      options={(list.data ?? []).map(value => ({ value, label: value }))} />;
  }
  const screen = render(<Fixture />);
  expect((await screen.findByRole("alert")).textContent).toContain("Service unavailable");
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("option", { name: "Zone A" })).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
  load.mockResolvedValue([]);
  fireEvent.click(screen.getByRole("button", { name: "Refresh Zone" }));
  await waitFor(() => expect(screen.getByText("No zones yet.")).toBeTruthy());
});
