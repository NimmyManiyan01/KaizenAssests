import { useEffect, useState } from "react";
import { Download, Paperclip } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api-client";
import { toast } from "sonner";

export function AsnDocuments({ reference }: { reference: string }) {
  const [documents, setDocuments] = useState<Awaited<ReturnType<typeof api.listAsnDocuments>>>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string>();

  useEffect(() => {
    let active = true;
    setDocuments(undefined);
    setError("");
    void api.listAsnDocuments(reference).then((items) => {
      if (active) setDocuments(items);
    }).catch(() => {
      if (active) setError("Unable to load the supplier’s attachments.");
    });
    return () => { active = false; };
  }, [reference]);

  const download = async (document: { id: string; file_name: string }) => {
    setBusy(document.id);
    try {
      const blob = await api.getAsnDocument(reference, document.id);
      const url = URL.createObjectURL(blob);
      const link = window.document.createElement("a");
      link.href = url;
      link.download = document.file_name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Unable to download the attachment.");
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <section className="space-y-2 rounded-xl border border-border bg-muted/30 p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><Paperclip className="size-4 text-primary" />Supplier ASN attachments</h3>
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p>
        : !documents ? <p className="text-sm text-muted-foreground">Loading attachments…</p>
        : documents.length === 0 ? <p className="text-sm text-muted-foreground">No documents attached to this ASN.</p>
        : <ul className="divide-y">
          {documents.map((document) => (
            <li key={document.id} className="flex min-w-0 flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <span className="min-w-0 break-all">{document.file_name}</span>
              <Button type="button" variant="outline" size="sm" disabled={!!busy} onClick={() => void download(document)}>
                <Download className="size-4" />{busy === document.id ? "Downloading…" : "Download"}
              </Button>
            </li>
          ))}
        </ul>}
    </section>
  );
}
