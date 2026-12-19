import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearAuthSession, storeAuthSession } from "@/lib/auth-utils";

describe("GRN document content", () => {
  beforeEach(() => {
    vi.stubGlobal("location", new URL("http://localhost:18080"));
  });
  afterEach(() => {
    clearAuthSession();
    vi.unstubAllGlobals();
  });

  it("fetches a document by its parent and document IDs with the current session", async () => {
    const { api } = await import("@/lib/api-client");
    const fetch = vi.fn().mockResolvedValue(new Response("synthetic document", {
      headers: { "Content-Type": "application/pdf" },
    }));
    vi.stubGlobal("fetch", fetch);
    storeAuthSession({ token: "synthetic-session", username: "fixture", roles: ["GRN"] }, false);
    const signal = new AbortController().signal;

    const blob = await api.getGrnDocumentContent("grn-id", "document-id", signal);

    expect(fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/receiving\/grn\/grn-id\/documents\/document-id\/content$/),
      { headers: { Authorization: "Bearer synthetic-session" }, cache: "no-store", signal },
    );
    expect(blob.type).toBe("application/pdf");
    expect(await blob.text()).toBe("synthetic document");
  });

  it("does not request protected bytes without a session", async () => {
    const { api } = await import("@/lib/api-client");
    clearAuthSession();
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);

    await expect(api.getGrnDocumentContent("grn-id", "document-id", new AbortController().signal))
      .rejects.toThrow("Sign in");
    expect(fetch).not.toHaveBeenCalled();
  });
});
