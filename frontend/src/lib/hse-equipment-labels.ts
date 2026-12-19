import QRCode from "qrcode";
import { toast } from "sonner";
import type { HseRow } from "@/lib/hse";

export type EquipmentLabel = Pick<HseRow, "number" | "title" | "category">;

/** Printed labels carry only details that stay the same. Inspection status is shown after a scan. */
export const plantName = "Chakan Plant";
export const scanNote = "Scan for current inspection status";
export const labelsPerPage = 10;
/** The QR holds the tracking ID and nothing else. */
export const equipmentQr = (trackingId: string) => QRCode.create(trackingId, { errorCorrectionLevel: "M" });

/** Every line of text on the label, in order. */
export const labelText = (label: EquipmentLabel) => ({
  id: label.number, name: label.title,
  details: [["Category", label.category || "—"], ["Plant", plantName]] as const, note: scanNote,
});

// 95 x 54 mm at 12 pixels per millimetre, so ten labels fill an A4 page.
const width = 1140;
const height = 648;
const quiet = 4;

function fitLines(context: CanvasRenderingContext2D, text: string, limit: number, maxLines: number): string[] {
  const lines: string[] = [];
  let line = "";
  const fits = (value: string) => context.measureText(value).width <= limit;
  for (const word of text.split(/\s+/)) {
    let rest = word;
    if (line && fits(`${line} ${rest}`)) { line += ` ${rest}`; continue; }
    if (line) lines.push(line);
    while (!fits(rest)) {
      let cut = rest.length - 1;
      while (cut > 1 && !fits(rest.slice(0, cut))) cut -= 1;
      lines.push(rest.slice(0, cut));
      rest = rest.slice(cut);
    }
    line = rest;
  }
  if (line) lines.push(line);
  if (lines.length <= maxLines) return lines;
  let last = lines[maxLines - 1] ?? "";
  while (!fits(`${last}…`)) last = last.slice(0, -1);
  return [...lines.slice(0, maxLines - 1), `${last}…`];
}

export function renderEquipmentLabel(label: EquipmentLabel): string {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("This browser cannot create QR labels.");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, width, height);
  context.fillStyle = "#000";

  const { size, data } = equipmentQr(label.number).modules;
  const module = Math.floor(528 / (size + 2 * quiet));
  const left = 16 + quiet * module;
  const top = Math.round((height - size * module) / 2);
  for (let row = 0; row < size; row += 1) {
    for (let column = 0; column < size; column += 1) {
      if (data[row * size + column]) context.fillRect(left + column * module, top + row * module, module, module);
    }
  }

  const text = labelText(label);
  const x = 560;
  const room = width - x - 24;
  let y = 84;
  let idSize = 46;
  do context.font = `bold ${idSize -= 2}px monospace`; while (context.measureText(text.id).width > room && idSize > 20);
  context.fillText(text.id, x, y);
  y += 26;
  const write = (text: string, font: string, lineHeight: number, maxLines: number) => {
    context.font = font;
    for (const line of fitLines(context, text, room, maxLines)) context.fillText(line, x, y += lineHeight);
  };
  write(text.name, "bold 40px Arial, sans-serif", 46, 3);
  for (const [name, value] of text.details) {
    y += 20;
    write(name, "26px Arial, sans-serif", 30, 1);
    write(value, "bold 36px Arial, sans-serif", 42, 2);
  }
  context.font = "26px Arial, sans-serif";
  context.fillText(text.note, x, height - 36);
  return canvas.toDataURL("image/png");
}

export function downloadEquipmentLabel(label: EquipmentLabel) {
  const link = document.createElement("a");
  link.href = renderEquipmentLabel(label);
  link.download = `${label.number}.png`;
  link.click();
}

async function printEquipmentLabels(labels: EquipmentLabel[]) {
  const popup = window.open("", "_blank", "width=900,height=900");
  if (!popup) throw new Error("Allow pop-ups to print QR labels.");
  try {
    const page = popup.document;
    page.title = labels.length === 1 && labels[0] ? labels[0].number : `${labels.length} equipment QR labels`;
    const style = page.createElement("style");
    style.textContent = "@page { size: A4; margin: 10mm; } body { margin: 0; background: #fff; } " +
      "section { display: grid; grid-template-columns: repeat(2, 95mm); grid-auto-rows: 54mm; } " +
      "section + section { break-before: page; } img { box-sizing: border-box; width: 95mm; height: 54mm; border: 0.2mm dashed #888; }";
    page.head.append(style);
    for (let start = 0; start < labels.length; start += labelsPerPage) {
      const sheet = page.createElement("section");
      for (const label of labels.slice(start, start + labelsPerPage)) {
        const image = page.createElement("img");
        image.alt = `QR label ${label.number}`;
        image.src = renderEquipmentLabel(label);
        sheet.append(image);
      }
      page.body.append(sheet);
    }
    await Promise.all(Array.from(page.images, image => image.decode()));
  } catch (error) {
    popup.close();
    throw error;
  }
  popup.focus();
  popup.print();
}

/** Opens an A4 sheet with two columns of five labels. Call it from a click so the browser allows the window. */
export const printLabels = (labels: EquipmentLabel[]) => void printEquipmentLabels(labels)
  .catch(error => toast.error(error instanceof Error ? error.message : "Unable to print QR labels."));
