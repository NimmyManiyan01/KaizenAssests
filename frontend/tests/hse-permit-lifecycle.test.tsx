import React, { type ReactNode } from "react";
import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { JSDOM } from "jsdom";
import { expect, test, vi } from "vitest";
import { HseWorkspace } from "../src/components/hse/hse-workspace";
import { api } from "../src/lib/api-client";
import { permitStatuses, workflowPermitStatuses } from "../src/lib/hse";

vi.mock("@/components/wms/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("@/components/ui/dialog", () => ({
  Dialog: ({ children }: { children: ReactNode }) => children,
  DialogContent: ({ children }: { children: ReactNode }) => <div role="dialog">{children}</div>,
  DialogHeader: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogFooter: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: ReactNode }) => <h2>{children}</h2>,
  DialogDescription: ({ children }: { children: ReactNode }) => <p>{children}</p>,
}));
vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children: ReactNode }) => children,
  DropdownMenuTrigger: ({ children }: { children: ReactNode }) => children,
  DropdownMenuContent: ({ children }: { children: ReactNode }) => children,
  DropdownMenuItem: ({ children, onSelect }: { children: ReactNode; onSelect: () => void }) =>
    <button onClick={onSelect}>{children}</button>,
}));
vi.mock("@/lib/api-client", () => ({
  api: { getHseTemplates: vi.fn(), getHsePermits: vi.fn(), transitionHsePermit: vi.fn() },
}));

test("filters legacy statuses and submits only the action advertised for completion review", async () => {
  const dom = new JSDOM();
  vi.stubGlobal("window", dom.window);
  vi.stubGlobal("document", dom.window.document);
  vi.stubGlobal("FormData", dom.window.FormData);
  try {
  const date = "2026-12-17T05:00:00Z";
  const row = {
    id: "fixture", number: "DEMO-1", permit_type: "COLD_WORK", template_name: "Cold Work",
    status: "Completion Review", location: "Fixture", responsible_person: "Fixture",
    worker_count: 1, created_by: "fixture", approved_by: null,
    created_at: date, starts_at: date, ends_at: date, attachment_name: null,
    actions: ["close"], demo_only: true,
  } as const;
  vi.mocked(api.getHseTemplates).mockResolvedValue([]);
  vi.mocked(api.getHsePermits).mockResolvedValue({
    items: [{ ...row, actions: ["close"] }], total: 1, counts: {}, can_write: true,
  });
  vi.mocked(api.transitionHsePermit).mockResolvedValue({
    ...row, status: "Closed", actions: [], description: "Fixture", remarks: "", decision_note: null,
    checks: [{ id: "1", question: "Fixture check", mandatory: true }],
    responses: { "1": { answer: "Yes", remarks: "Checked on site" } }, history: [],
    required_ppe: "Face shield", field_values: [{ id: "fire_watch", label: "Fire watch", value: "A. Fixture" }],
  });
  const screen = render(<HseWorkspace permitsPage />);
  expect(permitStatuses).toBe(workflowPermitStatuses);
  fireEvent.change(screen.getByLabelText("Permit status"), { target: { value: "Pending Approval" } });
  await waitFor(() => expect(vi.mocked(api.getHsePermits).mock.lastCall?.[0].get("status")).toBe("Pending Approval"));
  expect(screen.queryByRole("button", { name: "Authorize issue" })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Close permit" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Close permit" }));
  await waitFor(() => expect(api.transitionHsePermit).toHaveBeenCalledWith("fixture", "close", ""));
  expect(await screen.findByText("Yes")).toBeTruthy();
  for (const text of ["Checked on site", "Face shield", "Fire watch", "A. Fixture"]) expect(screen.getByText(text)).toBeTruthy();
  } finally {
    cleanup();
    vi.unstubAllGlobals();
    dom.window.close();
  }
});
