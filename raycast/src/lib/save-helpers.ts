import os from "node:os";
import path from "node:path";
import type {
  CodecPreference,
  ConfigResponse,
  DestinationChoice,
  DetectedLinkBadge,
  ExtensionPreferences,
  FormatOption,
  InspectResponse,
  QualityPreset,
  SaveMode,
  SubfolderMode,
} from "./types";

function shortenHome(targetPath: string): string {
  const home = os.homedir();
  if (targetPath === home) {
    return "~";
  }
  if (targetPath.startsWith(home + path.sep)) {
    return `~/${targetPath.slice(home.length + 1)}`;
  }
  return targetPath;
}

const X_HOSTS = new Set([
  "x.com",
  "www.x.com",
  "mobile.x.com",
  "twitter.com",
  "www.twitter.com",
  "mobile.twitter.com",
]);

export const BATCH_ALLOWED_MODES: SaveMode[] = [
  "auto",
  "photo",
  "video",
  "article",
  "audio",
];

export const QUALITY_PRESET_OPTIONS: { value: QualityPreset; title: string }[] =
  [
    { value: "best", title: "Best Available" },
    { value: "4k", title: "4K (2160p)" },
    { value: "1440p", title: "1440p" },
    { value: "1080p", title: "1080p" },
    { value: "720p", title: "720p" },
    { value: "480p", title: "480p" },
    { value: "audio", title: "Audio Only" },
  ];

export const CODEC_PREFERENCE_OPTIONS: {
  value: CodecPreference | "";
  title: string;
}[] = [
  { value: "", title: "Default" },
  { value: "compat", title: "Compat (H.264 / Apple Photos)" },
  { value: "size", title: "Smallest Size (AV1 / H.265 / VP9)" },
  { value: "quality", title: "Highest Bitrate Quality" },
  { value: "h264", title: "H.264 (AVC)" },
  { value: "h265", title: "H.265 (HEVC)" },
  { value: "av1", title: "AV1" },
  { value: "vp9", title: "VP9" },
];

export const SUBFOLDER_MODE_OPTIONS: {
  value: SubfolderMode | "";
  title: string;
}[] = [
  { value: "", title: "Default (CLI Config)" },
  { value: "none", title: "Flat (No Subfolder)" },
  { value: "site", title: "By Site" },
  { value: "site-author", title: "By Site & Author" },
];

export function buildQualityDropdownItems(formats: FormatOption[]): {
  presets: { value: string; title: string }[];
  exactFormats: { value: string; title: string }[];
} {
  const presetValues = new Set(QUALITY_PRESET_OPTIONS.map((p) => p.value));
  const exactFormats: { value: string; title: string }[] = [];
  for (const fmt of formats) {
    if (!fmt.format_id || presetValues.has(fmt.format_id)) {
      continue;
    }
    const label = fmt.label?.trim() || fmt.format_id;
    exactFormats.push({
      value: fmt.format_id,
      title: `${label} [${fmt.format_id}]`,
    });
  }
  return {
    presets: QUALITY_PRESET_OPTIONS.map((p) => ({
      value: String(p.value),
      title: p.title,
    })),
    exactFormats,
  };
}

export function formatLinkBadgeText(
  badge?: DetectedLinkBadge | null,
): string | null {
  if (!badge || badge.kind === "standard") {
    return null;
  }
  return `Detected: ${badge.label}`;
}

export function isXUrl(rawUrl?: string | null): boolean {
  if (!rawUrl) {
    return false;
  }
  try {
    const parsed = new URL(rawUrl);
    return X_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

export function isXArticlePhotoCapable(
  target?: string | null,
  inspect?: InspectResponse | null,
): boolean {
  return Boolean(
    inspect?.supports_article_photos ||
    inspect?.engine === "x_article" ||
    isXUrl(target),
  );
}

export function allowsPhotosDestination(
  previewMode: SaveMode,
  options: {
    target?: string | null;
    inspect?: InspectResponse | null;
    batchUrls?: string[];
  } = {},
): boolean {
  if (["auto", "media", "photo", "video"].includes(previewMode)) {
    return true;
  }
  if (previewMode === "article") {
    if (options.batchUrls && options.batchUrls.length > 1) {
      return options.batchUrls.every((url) => isXUrl(url));
    }
    return isXArticlePhotoCapable(options.target, options.inspect);
  }
  return false;
}

export function summarizeUrlHosts(urls: string[], maxHosts = 3): string {
  const hosts: string[] = [];
  const seen = new Set<string>();
  for (const raw of urls) {
    try {
      const host = new URL(raw).hostname.replace(/^www\./, "");
      if (host && !seen.has(host)) {
        seen.add(host);
        hosts.push(host);
      }
    } catch {
      // ignore unparseable entry
    }
  }
  if (hosts.length === 0) {
    return "";
  }
  const head = hosts.slice(0, maxHosts).join(", ");
  const remaining = hosts.length - maxHosts;
  return remaining > 0 ? `${head} +${remaining} more` : head;
}

export function buildSavePreviewText(params: {
  isBatchMode: boolean;
  batchUrls: string[];
  previewMode: SaveMode;
  visibleDestination: DestinationChoice;
  destinationName: string;
  mediaType: string;
  inspectResult: InspectResponse | null;
  defaultTarget: {
    destination: DestinationChoice;
    folder?: string;
    articleFolder?: string;
  } | null;
  effectiveArticleFolder: string;
  xArticlePhotosEnabled: boolean;
}): string {
  const {
    isBatchMode,
    batchUrls,
    previewMode,
    visibleDestination,
    destinationName,
    mediaType,
    inspectResult,
    defaultTarget,
    effectiveArticleFolder,
    xArticlePhotosEnabled,
  } = params;

  if (isBatchMode) {
    const modeLabel = previewMode === "auto" ? "auto" : mediaType;
    const hostSummary = summarizeUrlHosts(batchUrls);
    const headline = `Batch save ${batchUrls.length} links (${modeLabel}) to ${destinationName}`;
    return hostSummary ? `${headline}\n${hostSummary}` : headline;
  }

  if (previewMode === "auto" && !inspectResult) {
    return "Detecting what to save…";
  }

  if (
    previewMode === "article" &&
    (visibleDestination === "photos" ||
      (visibleDestination === "default" &&
        defaultTarget?.destination === "photos"))
  ) {
    return "Save X Article image to Apple Photos";
  }

  if (
    previewMode === "auto" &&
    visibleDestination === "default" &&
    defaultTarget?.destination === "default" &&
    !defaultTarget.folder
  ) {
    if (xArticlePhotosEnabled && inspectResult?.domain === "x.com") {
      return "Save media or X Article image to Apple Photos";
    }
    return `Save media to Apple Photos or archive the article in ${shortenHome(effectiveArticleFolder)}`;
  }

  return `Save ${mediaType === "read" ? "extracted text" : mediaType} to ${destinationName}`;
}

export function resolveBatchArticleFallbackFolder(
  mode: Exclude<SaveMode, "read">,
  destination: DestinationChoice,
  batchUrls: string[],
  prefs: ExtensionPreferences,
  config: ConfigResponse | null,
  resolveArticleFolderFn: (
    p: ExtensionPreferences,
    c?: ConfigResponse | null,
  ) => string,
  options?: { noAssets?: boolean },
): string | undefined {
  if (mode !== "auto" || destination !== "default") {
    return undefined;
  }
  if (
    !options?.noAssets &&
    batchUrls.some((url) => isXUrl(url)) &&
    config?.x_article_photos
  ) {
    return undefined;
  }
  return resolveArticleFolderFn(prefs, config);
}

export function resolveBatchDefaultTarget(params: {
  effectiveMode: Exclude<SaveMode, "read">;
  batchUrls: string[];
  allowArticlePhotos: boolean;
  noAssets?: boolean;
  prefs: ExtensionPreferences;
  config?: ConfigResponse | null;
  resolveDefaultTargetFn: (
    effectiveMode: Exclude<SaveMode, "read">,
    prefs: ExtensionPreferences,
    config?: ConfigResponse | null,
    inspect?: InspectResponse | null,
    options?: { noAssets?: boolean },
  ) => {
    destination: DestinationChoice;
    folder?: string;
    articleFolder?: string;
  };
  resolveArticleFolderFn: (
    p: ExtensionPreferences,
    c?: ConfigResponse | null,
  ) => string;
}): {
  destination: DestinationChoice;
  folder?: string;
  articleFolder?: string;
} {
  const {
    effectiveMode,
    batchUrls,
    allowArticlePhotos,
    noAssets,
    prefs,
    config,
    resolveDefaultTargetFn,
    resolveArticleFolderFn,
  } = params;
  const batchInspect: InspectResponse | null =
    effectiveMode === "article" && allowArticlePhotos
      ? { ok: true, supports_article_photos: true, engine: "x_article" }
      : null;
  const resolved = resolveDefaultTargetFn(
    effectiveMode,
    prefs,
    config,
    batchInspect,
    { noAssets },
  );
  if (effectiveMode === "auto") {
    const articleFolder = resolveBatchArticleFallbackFolder(
      effectiveMode,
      "default",
      batchUrls,
      prefs,
      config ?? null,
      resolveArticleFolderFn,
      { noAssets },
    );
    if (!prefs.defaultMediaFolder?.trim()) {
      return articleFolder
        ? { destination: "default", articleFolder }
        : { destination: "default" };
    }
    return articleFolder ? { ...resolved, articleFolder } : resolved;
  }
  return resolved;
}
