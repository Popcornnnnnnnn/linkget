import type { DownloadProgress } from "./cli";

function svgImage(width: number, height: number, body: string) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">${body}</svg>`;
  return "data:image/svg+xml;base64," + Buffer.from(svg).toString("base64");
}

export function progressLabel({
  percent,
  phase,
  done,
  total,
}: DownloadProgress) {
  if (total > 1) return `${done}/${total}`;
  return percent == null ? phase : `${percent}%`;
}

export function progressRing(percent: number) {
  const circle = '<circle cx="16" cy="16" r="13" fill="none" stroke-width="4"';
  return svgImage(
    32,
    32,
    `${circle} stroke="#8894ac" stroke-opacity=".32"/>
    ${circle} stroke="#4285ff" stroke-linecap="round" transform="rotate(-90 16 16)" stroke-dasharray="${(26 * Math.PI * percent) / 100} 82"/>`,
  );
}

export function progressMarkdown(
  event: DownloadProgress,
  appearance: string,
  formatBytes: (bytes: number) => string,
  compact = false,
) {
  const { percent, bytes, phase, total, done, speed } = event;
  const dark = appearance === "dark";
  const width = compact ? 416 : 672;
  const position =
    percent == null ? (1 + Math.sin(Date.now() / 600)) * width * 0.38 : 0;
  const length = percent == null ? width * 0.24 : (width * percent) / 100;
  const amount =
    total > 1 ? `${done} of ${total} saved` : bytes ? formatBytes(bytes) : "";
  const rate = speed && speed > 0 ? formatBytes(speed) + "/s" : "";
  const label = percent == null ? amount : percent + "%";
  const detail = [percent == null ? "" : amount, rate]
    .filter(Boolean)
    .join("   ·   ");
  const graphic = svgImage(
    width,
    80,
    `
    <g font-family="Helvetica Neue, Helvetica, sans-serif">
      <text x="0" y="36" font-size="32" font-weight="600" fill="${dark ? "#f6f7fb" : "#171c30"}">${label}</text>
      <text x="${width}" y="35" text-anchor="end" font-size="16" fill="${dark ? "#c2c9d8" : "#535d72"}">${detail}</text>
    </g>
    <rect y="54" width="${width}" height="8" rx="4" fill="#8693ac" fill-opacity=".24"/>
    <rect x="${position}" y="54" width="${length}" height="8" rx="4" fill="${dark ? "#61adff" : "#307aff"}"/>`,
  );
  const heading =
    event.source && !compact ? `${phase} · ${event.source}` : phase;
  return `## ${heading}\n\n![${[label, detail].filter(Boolean).join(" · ")}](${graphic})`;
}
