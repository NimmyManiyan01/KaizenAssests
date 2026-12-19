import QRCode from "qrcode";
import type { ChildLabel } from "@/lib/material-packages";
import { displayMaterialCode } from "@/lib/material-code-display";

export async function renderChildLabel(masterCode: string, child: ChildLabel) {
  const qr = await QRCode.toCanvas(child.payload, { errorCorrectionLevel: "M", scale: 9, margin: 4 });
  const canvas = document.createElement("canvas");
  canvas.width = 520;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("This browser cannot render labels");
  context.font = "bold 20px sans-serif";
  const lines: string[] = [];
  let line = "";
  for (const word of child.name.split(/\s+/)) {
    for (const segment of word.match(/.{1,20}/gu) ?? []) {
      const next = line ? line + " " + segment : segment;
      if (context.measureText(next).width > 476) {
        lines.push(line);
        line = segment;
      } else line = next;
    }
  }
  if (line) lines.push(line);
  const qrTop = 95 + lines.length * 25;
  canvas.height = qrTop + qr.height + 65;
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = "#132443";
  context.textAlign = "center";
  context.font = "bold 29px sans-serif";
  context.fillText("WareHub", 260, 40);
  context.font = "bold 20px sans-serif";
  context.fillText(displayMaterialCode(masterCode), 260, 72);
  lines.forEach((text, index) => context.fillText(text, 260, 104 + index * 25));
  context.drawImage(qr, (canvas.width - qr.width) / 2, qrTop);
  context.font = "bold 18px monospace";
  context.fillText(child.payload, 260, qrTop + qr.height + 20);
  context.font = "17px sans-serif";
  context.fillText(child.quantity + " " + child.uom, 260, qrTop + qr.height + 45);
  return canvas.toDataURL("image/png");
}

export function downloadLabelFile(url: string, filename: string) {
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
}

export function labelDocument(labels: string[]) {
  return '<!doctype html><html lang="en"><meta charset="utf-8"><title>WareHub QR Labels</title>' +
    '<style>body{display:flex;flex-wrap:wrap;align-items:start;gap:8mm}img{width:75mm;break-inside:avoid}</style>' +
    labels.map((image) => '<img alt="WareHub child QR label" src="' + image + '">').join("") + "</html>";
}
