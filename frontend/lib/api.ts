export type Config = {
  engine: "cpu" | "gpu" | "aws";
  days: number;
  maxBytes: number;
  maxSeconds: number;
};
export function videoLimits(config: Config | null) {
  const maxBytes = config?.maxBytes ?? 2 * 1024 ** 3;
  const maxSeconds = config?.maxSeconds ?? 15 * 60;
  const size = `${maxBytes / 1024 ** 3} GiB`;
  const label = `Up to ${maxSeconds / 60} minutes · ${size}`;
  return { maxBytes, maxSeconds, size, label };
}
export type Summary = {
  id: string;
  title: string;
  cook: string;
  state: "ready" | "queued" | "running" | "failed";
  updated: number;
  phase: string;
  error: string | null;
};
export type Source = {
  start: number;
  end: number;
  quote: string;
  flags: string[];
  matched: boolean;
  motion?: boolean;
  caption: string;
  suggested: number;
  translation?: string;
};
export type Step = {
  instruction: string;
  cue: string;
  source: number | null;
  moment: number;
  checked: boolean;
};
export type Recipe = Summary & {
  method: Config["engine"] | "notes" | "sample";
  ingredients: { name: string; amount: string }[];
  steps: Step[];
  sources: Source[];
  duration: number;
  frames: number;
  revision: number;
  transcript: { start_s: number; end_s: number; text: string }[];
  checks?: {
    seconds: number;
    ingredient: string;
    screen: string;
    generated: string | null;
    status: string;
  }[];
};
export const stamp = (time: number) =>
  [Math.floor(time / 60), Math.floor(time % 60)]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
export const message = (err: unknown) =>
  err instanceof Error
    ? err.message
    : "Something went wrong. Please try again.";
export const frame = (id: string, index: number) =>
  "/api/recipes/" +
  id +
  "/media/frame_" +
  String(index).padStart(3, "0") +
  ".jpg";
export const endpoint = (id: string) => "/api/recipes/" + id;
export async function api<T>(
  url: string,
  method = "GET",
  body?: FormData | string,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch(url, {
    method,
    body,
    signal,
    cache: "no-store",
    headers: {
      "X-Andaaz": "1",
      ...(typeof body === "string"
        ? { "Content-Type": "application/json" }
        : {}),
    },
  });
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok || data === null)
    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : data?.detail?.[0]?.msg ||
            "Could not reach the kitchen. Check the server and try again.",
    );
  return data as T;
}
export function download(recipe: Recipe) {
  const file = URL.createObjectURL(
    new Blob([JSON.stringify(recipe, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = file;
  a.download = recipe.title.replace(/[^\p{L}\p{N}_-]+/gu, "-") + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(file), 2000);
}
