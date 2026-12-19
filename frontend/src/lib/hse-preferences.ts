import { useCallback, useEffect, useState } from "react";
import { getUserInfo } from "./auth-utils";

export const photoQualities = { High: [2000, 0.85], Medium: [1400, 0.7], Low: [1000, 0.55] } as const;
export const uploadModes = ["Wi-Fi and mobile data", "Wi-Fi only"] as const;
export type HsePreferences = {
  site: string;
  uploading: (typeof uploadModes)[number]; photoQuality: keyof typeof photoQualities;
};
const defaults: HsePreferences = {
  site: "", uploading: "Wi-Fi and mobile data", photoQuality: "Medium",
};
const storageKey = () => `hse-preferences:${getUserInfo()?.username ?? ""}`;

/** Settings belong to this device, so a shared tablet keeps one set per signed-in user. */
export function readHsePreferences(): HsePreferences {
  try { return { ...defaults, ...JSON.parse(window.localStorage.getItem(storageKey()) ?? "{}") }; }
  catch { return defaults; }
}

export function saveHsePreferences(change: Partial<HsePreferences>): HsePreferences {
  const next = { ...readHsePreferences(), ...change };
  try { window.localStorage.setItem(storageKey(), JSON.stringify(next)); }
  catch { /* Private browsing can refuse storage. The choice then lasts for this page only. */ }
  return next;
}

export function useHsePreferences() {
  const [preferences, setPreferences] = useState<HsePreferences>(defaults);
  useEffect(() => setPreferences(readHsePreferences()), []);
  const update = useCallback((change: Partial<HsePreferences>) => setPreferences(saveHsePreferences(change)), []);
  return [preferences, update] as const;
}

/** Shrinks a camera photograph to the chosen quality so it fits the 2 MB upload limit. */
export async function preparePhoto(file: File): Promise<File> {
  const { uploading, photoQuality } = readHsePreferences();
  const connection = (navigator as Navigator & { connection?: { type?: string } }).connection;
  if (uploading === "Wi-Fi only" && connection?.type === "cellular") {
    throw new Error("Photos are set to upload on Wi-Fi only. Connect to Wi-Fi or change this in HSE Settings.");
  }
  const [edge, quality] = photoQualities[photoQuality];
  const image = await createImageBitmap(file).catch(() => { throw new Error(`${file.name} is not a readable photo.`); });
  const scale = Math.min(1, edge / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
  if (!blob) throw new Error(`${file.name} could not be prepared for upload.`);
  return new File([blob], file.name.replace(/\.[^.]*$/, "").slice(0, 200) + ".jpg", { type: "image/jpeg" });
}
