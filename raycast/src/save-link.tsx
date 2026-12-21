import {
  Action,
  ActionPanel,
  Clipboard,
  Color,
  Detail,
  environment,
  Form,
  getPreferenceValues,
  Icon,
  launchCommand,
  LaunchProps,
  LaunchType,
  List,
  openExtensionPreferences,
  showToast,
  Toast,
  useNavigation,
  Keyboard,
} from "@raycast/api";
import { useEffect, useRef, useState } from "react";
import { progressLabel, progressMarkdown } from "./lib/progress";
import { ResultDetail } from "./components/ResultDetail";
import { formatBytes, formatDuration } from "./lib/articles";
import { getFrontmostBrowserUrl } from "./lib/browser";
import {
  type DownloadProgress,
  detectPanOrTransferLink,
  downloadBatch,
  downloadLink,
  effectiveSaveMode,
  ensureFolderExists,
  extractUrlInputs,
  getConfig,
  inspectUrl,
  isArticleFolderRequiredError,
  isArticleInspectTarget,
  normalizeLinkgetError,
  parseInspectFormats,
  resolveDefaultDownloadTarget,
  resolveEffectiveArticleFolder,
  resolveInputTarget,
  resolveReadOutputFolder,
  scanClipboardQr,
  sniffMedia,
  startBackgroundBatchDownload,
  startBackgroundDownload,
  submitReadTask,
} from "./lib/cli";
import {
  allowsPhotosDestination,
  BATCH_ALLOWED_MODES,
  buildQualityDropdownItems,
  buildSavePreviewText,
  CODEC_PREFERENCE_OPTIONS,
  formatLinkBadgeText,
  isXArticlePhotoCapable,
  isXUrl,
  resolveBatchDefaultTarget,
  SUBFOLDER_MODE_OPTIONS,
} from "./lib/save-helpers";
import { shortenHomePath } from "./lib/task-format";
import type {
  AudioFormat,
  BatchDownloadResponse,
  BrowserOption,
  CodecPreference,
  ConfigResponse,
  DestinationChoice,
  ExtensionPreferences,
  InspectResponse,
  QualityPreset,
  SaveMode,
  SniffResponse,
  SubfolderMode,
} from "./lib/types";

interface SaveLinkLaunchContext {
  url?: string;
}

const MODE_LABELS: { value: SaveMode; title: string }[] = [
  { value: "auto", title: "Auto" },
  { value: "photo", title: "Photos" },
  { value: "video", title: "Video" },
  { value: "article", title: "Article" },
  { value: "audio", title: "Audio" },
  { value: "read", title: "Transcript or Text" },
];

const AUDIO_FORMATS: { value: AudioFormat; title: string }[] = [
  { value: "original", title: "Original Best Audio" },
  { value: "mp3", title: "MP3" },
  { value: "m4a", title: "M4A" },
  { value: "flac", title: "FLAC" },
  { value: "wav", title: "WAV" },
  { value: "opus", title: "OPUS" },
];

const BROWSER_OPTIONS: { value: BrowserOption; title: string }[] = [
  { value: "auto", title: "Auto (Public First, Then Saved)" },
  { value: "none", title: "Public Only (No Browser)" },
  { value: "chrome", title: "Google Chrome" },
  { value: "safari", title: "Safari" },
  { value: "firefox", title: "Firefox" },
  { value: "edge", title: "Microsoft Edge" },
  { value: "brave", title: "Brave" },
];

function summarizeInspect(res: InspectResponse | null): string {
  if (!res) {
    return "Paste a URL or share text to detect site capabilities automatically.";
  }
  if (!res.ok) {
    const err = normalizeLinkgetError(res.error, "Unsupported target");
    return `Cannot inspect: ${err.message}`;
  }

  const tags: string[] = [];
  if (res.site) tags.push(res.site);
  if (res.engine) tags.push(`engine: ${res.engine}`);
  if (isArticleInspectTarget(res)) tags.push("article archive");
  else if (res.supports_article_download) tags.push("media or X article");
  else if (res.effective_audio_mode || res.audio_only) tags.push("audio");
  else if (res.kind === "local_file") tags.push("local file (read/OCR)");
  if (res.session_state && res.session_state !== "not_applicable") {
    tags.push(`session: ${res.session_state}`);
  }
  if (res.tools_missing && res.tools_missing.length > 0) {
    tags.push(`missing tools: ${res.tools_missing.join(", ")}`);
  }

  const parts = [tags.join(" · ")];
  const meta = res.metadata;
  if (meta) {
    const details: string[] = [];
    if (meta.title) details.push(String(meta.title));
    if (meta.author || meta.uploader || meta.artist) {
      details.push(`by ${String(meta.author || meta.uploader || meta.artist)}`);
    }
    if (typeof meta.duration === "number") {
      details.push(formatDuration(meta.duration));
    }
    const size = meta.filesize ?? meta.size_bytes;
    if (typeof size === "number") {
      details.push(formatBytes(size));
    }
    if (details.length > 0) {
      parts.push(details.join(" · "));
    }
  }
  return parts.join("\n");
}

function SniffResultsView(props: {
  response: SniffResponse;
  onSelectUrl: (url: string) => void;
}) {
  const { pop } = useNavigation();
  const { response, onSelectUrl } = props;
  const media = response.media || [];

  return (
    <List
      navigationTitle="Sniffed Page Media"
      searchBarPlaceholder="Filter discovered streams…"
    >
      {response.drm_detected && (
        <List.Section title="DRM Notice">
          <List.Item
            icon={{ source: Icon.Lock, tintColor: Color.Orange }}
            title="DRM Protected Stream Detected"
            subtitle={
              response.drm_reason ||
              "DRM streams cannot be bypassed or downloaded."
            }
          />
        </List.Section>
      )}
      {media.length === 0 ? (
        <List.EmptyView
          icon={Icon.MagnifyingGlass}
          title="No Playable Media Streams Found"
          description={
            response.errors?.join(" · ") ||
            "No direct video, audio, HLS, or DASH streams were detected on this page."
          }
        />
      ) : (
        <List.Section title={`Discovered Streams (${media.length})`}>
          {media.map((item, idx) => {
            const tags: List.Item.Accessory[] = [
              {
                tag: {
                  value: item.kind.toUpperCase(),
                  color: item.is_drm
                    ? Color.Orange
                    : item.is_ad_or_preview
                      ? Color.SecondaryText
                      : Color.Blue,
                },
              },
            ];
            if (item.resolution) {
              tags.push({ text: item.resolution });
            }
            if (item.is_ad_or_preview) {
              tags.push({
                tag: { value: "Preview/Ad", color: Color.SecondaryText },
              });
            }
            if (item.is_drm) {
              tags.push({ tag: { value: "DRM", color: Color.Orange } });
            }
            return (
              <List.Item
                key={`${item.url}-${idx}`}
                icon={
                  item.kind === "audio"
                    ? Icon.Music
                    : item.is_drm
                      ? Icon.Lock
                      : Icon.Video
                }
                title={item.url}
                subtitle={[item.codec, item.source].filter(Boolean).join(" · ")}
                accessories={tags}
                actions={
                  <ActionPanel>
                    <Action
                      title="Use Stream URL in Save Link"
                      icon={Icon.Download}
                      onAction={() => {
                        onSelectUrl(item.url);
                        pop();
                      }}
                    />
                    <Action.CopyToClipboard
                      title="Copy Stream URL"
                      content={item.url}
                    />
                  </ActionPanel>
                }
              />
            );
          })}
        </List.Section>
      )}
    </List>
  );
}

export default function SaveLinkCommand(
  props: LaunchProps<{ launchContext?: SaveLinkLaunchContext }>,
) {
  const prefs = getPreferenceValues<ExtensionPreferences>();
  const { push } = useNavigation();

  const [urlInput, setUrlInput] = useState<string>(
    props.launchContext?.url || "",
  );
  const [urlError, setUrlError] = useState<string | undefined>();
  const [mode, setMode] = useState<SaveMode>("auto");

  const [destination, setDestination] = useState<DestinationChoice>("default");
  const [folderPaths, setFolderPaths] = useState<string[]>([]);
  const [folderError, setFolderError] = useState<string | undefined>();
  const [downloadAssets, setDownloadAssets] = useState<boolean>(true);
  const [audioFormat, setAudioFormat] = useState<AudioFormat>("original");
  const [quality, setQuality] = useState<QualityPreset>("best");
  const [codec, setCodec] = useState<CodecPreference | "">("");
  const [allowHdr, setAllowHdr] = useState<boolean>(true);
  const [clipRange, setClipRange] = useState<string>("");
  const [clipAccurate, setClipAccurate] = useState<boolean>(false);
  const [maxDuration, setMaxDuration] = useState<string>("");
  const [maxSize, setMaxSize] = useState<string>("");
  const [itemsSpec, setItemsSpec] = useState<string>("");
  const [saveCover, setSaveCover] = useState<boolean>(false);
  const [embedCover, setEmbedCover] = useState<boolean>(false);
  const [saveSubs, setSaveSubs] = useState<boolean>(false);
  const [embedSubs, setEmbedSubs] = useState<boolean>(false);
  const [asGif, setAsGif] = useState<boolean>(false);
  const [danmaku, setDanmaku] = useState<boolean>(false);
  const [subfolder, setSubfolder] = useState<SubfolderMode | "">("");
  const [filenameTemplate, setFilenameTemplate] = useState<string>("");
  const [proxyUrl, setProxyUrl] = useState<string>("");
  const [uploadGdrive, setUploadGdrive] = useState<boolean>(false);
  const [extractFrames, setExtractFrames] = useState<boolean>(false);
  const [frameOcr, setFrameOcr] = useState<boolean>(false);
  const [livePhotos, setLivePhotos] = useState<boolean>(false);
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [browser, setBrowser] = useState<BrowserOption>(
    prefs.defaultBrowser || "auto",
  );

  const [inspection, setInspection] = useState<{
    key: string;
    result: InspectResponse;
  } | null>(null);
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [isInspecting, setIsInspecting] = useState<boolean>(false);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [progress, setProgress] = useState<DownloadProgress>();
  const activeRunAbortRef = useRef<AbortController | null>(null);
  const inspectReqIdRef = useRef<number>(0);
  const batchUrls = extractUrlInputs(urlInput);
  const isBatchMode = batchUrls.length > 1;
  const target = isBatchMode ? null : resolveInputTarget(urlInput);
  const hasTarget = isBatchMode || Boolean(target);
  const isLocalPath = Boolean(
    target && !/^(?:https?:\/\/|magnet:\?|thunder:\/\/)/i.test(target),
  );
  const detectedLinkBadge = isBatchMode
    ? null
    : detectPanOrTransferLink(urlInput);
  const detectedBadgeText = formatLinkBadgeText(detectedLinkBadge);
  const effectiveFormMode: SaveMode = isLocalPath
    ? "read"
    : isBatchMode && mode === "read"
      ? "auto"
      : mode;
  const inspectionKey = JSON.stringify([target, effectiveFormMode, browser]);
  const inspectResult =
    !isBatchMode && inspection?.key === inspectionKey
      ? inspection.result
      : null;
  const inspectFormats = parseInspectFormats(inspectResult);
  const qualityDropdown = buildQualityDropdownItems(inspectFormats);
  const previewMode = isLocalPath
    ? "read"
    : isBatchMode
      ? effectiveFormMode
      : effectiveSaveMode(effectiveFormMode, inspectResult);
  const allowArticlePhotos = isBatchMode
    ? batchUrls.every((url) => isXUrl(url))
    : isXArticlePhotoCapable(target, inspectResult);
  const allowsPhotos = allowsPhotosDestination(previewMode, {
    target,
    inspect: inspectResult,
    batchUrls,
  });
  const showClipOptions = ["auto", "media", "video", "audio"].includes(
    previewMode,
  );
  const visibleDestination =
    destination === "photos" && !allowsPhotos ? "default" : destination;
  const defaultTarget =
    previewMode === "read"
      ? null
      : isBatchMode
        ? resolveBatchDefaultTarget({
            effectiveMode: previewMode,
            batchUrls,
            allowArticlePhotos,
            noAssets: !downloadAssets,
            prefs,
            config,
            resolveDefaultTargetFn: resolveDefaultDownloadTarget,
            resolveArticleFolderFn: resolveEffectiveArticleFolder,
          })
        : resolveDefaultDownloadTarget(
            previewMode,
            prefs,
            config,
            inspectResult,
            { noAssets: !downloadAssets },
          );
  const destinationName =
    visibleDestination === "folder"
      ? folderPaths[0]
        ? shortenHomePath(folderPaths[0])
        : "a folder"
      : visibleDestination === "photos"
        ? "Apple Photos"
        : defaultTarget?.destination === "photos"
          ? "Apple Photos"
          : defaultTarget?.folder
            ? shortenHomePath(defaultTarget.folder)
            : isBatchMode && defaultTarget?.destination === "default"
              ? "default destinations"
              : defaultTarget
                ? "Apple Photos"
                : "the default read folder";
  const mediaType =
    previewMode === "photo" ||
    (previewMode === "auto" && inspectResult?.engine === "pixiv")
      ? "photos"
      : previewMode === "video" ||
          (previewMode === "auto" &&
            ["yt-dlp", "kuaishou"].includes(inspectResult?.engine || ""))
        ? "video"
        : previewMode === "auto" || previewMode === "media"
          ? "photos and videos"
          : previewMode;
  const previewText = buildSavePreviewText({
    isBatchMode,
    batchUrls,
    previewMode,
    visibleDestination,
    destinationName,
    mediaType,
    inspectResult,
    defaultTarget,
    effectiveArticleFolder: resolveEffectiveArticleFolder(prefs, config),
    xArticlePhotosEnabled: Boolean(config?.x_article_photos),
  });

  useEffect(() => {
    const controller = new AbortController();
    void getConfig({ binaryPath: prefs.linkgetPath, signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted && result.ok) setConfig(result);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [prefs.linkgetPath]);

  useEffect(() => {
    if (props.launchContext?.url || prefs.autoDetectClipboard === false) {
      return;
    }
    let cancelled = false;
    async function loadClipboard() {
      try {
        const text = await Clipboard.readText();
        const urls = extractUrlInputs(text);
        if (!cancelled && urls.length > 0) {
          const formatted = urls.length > 1 ? urls.join("\n") : urls[0];
          setUrlInput((prev) => (prev ? prev : formatted));
        }
      } catch {
        // clipboard unavailable
      }
    }
    void loadClipboard();
    return () => {
      cancelled = true;
    };
  }, [props.launchContext?.url, prefs.autoDetectClipboard]);

  useEffect(() => {
    if (isBatchMode || !target) {
      inspectReqIdRef.current += 1;
      setIsInspecting(false);
      return;
    }

    const reqId = ++inspectReqIdRef.current;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setIsInspecting(true);
      void inspectUrl(
        target,
        {
          noNetwork: true,
          article: mode === "article" ? true : undefined,
          audio: mode === "audio" ? true : undefined,
          saveAs: mode === "photo" || mode === "video" ? mode : undefined,
          browser,
        },
        { binaryPath: prefs.linkgetPath, signal: controller.signal },
      )
        .then((res) => {
          if (controller.signal.aborted || reqId !== inspectReqIdRef.current) {
            return;
          }
          setInspection({ key: inspectionKey, result: res });
        })
        .catch(() => {
          // ignore aborted or transient inspection failures during typing
        })
        .finally(() => {
          if (reqId === inspectReqIdRef.current) {
            setIsInspecting(false);
          }
        });
    }, 350);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [target, mode, browser, prefs.linkgetPath, inspectionKey]);

  useEffect(() => {
    return () => {
      activeRunAbortRef.current?.abort();
    };
  }, []);

  const handleUseBrowserUrl = async () => {
    const activeUrl = await getFrontmostBrowserUrl();
    if (!activeUrl) {
      await showToast({
        style: Toast.Style.Failure,
        title: "No Active Browser Tab Found",
        message:
          "Open a page in Safari, Chrome, Arc, Brave, Edge, or BrowserOS.",
      });
      return;
    }
    setInspection(null);
    setMode("auto");
    setUrlError(undefined);
    setUrlInput(activeUrl);
    await showToast({
      style: Toast.Style.Success,
      title: "Loaded Active Browser URL",
    });
  };

  const handleScanClipboardQr = async () => {
    const toast = await showToast({
      style: Toast.Style.Animated,
      title: "Scanning Clipboard QR Code…",
    });
    try {
      const res = await scanClipboardQr({ binaryPath: prefs.linkgetPath });
      if (!res.ok) {
        const err = normalizeLinkgetError(res.error, "QR Scan Failed");
        toast.style = Toast.Style.Failure;
        toast.title = err.title;
        toast.message = err.message;
        return;
      }
      const supported = (res.supported || res.payloads || []).filter(
        (item) => item.supported && item.url,
      );
      if (supported.length === 0) {
        const skippedMsg = res.skipped?.[0]?.message;
        toast.style = Toast.Style.Failure;
        toast.title = "No Supported Link in QR Code";
        toast.message =
          skippedMsg ||
          "Copy an image containing a downloadable URL, magnet, or share QR code.";
        return;
      }
      const first = supported[0];
      const nextText = first.passcode
        ? `${first.url} 提取码: ${first.passcode}`
        : String(first.url);
      setInspection(null);
      setMode("auto");
      setUrlError(undefined);
      setUrlInput(nextText);
      toast.style = Toast.Style.Success;
      toast.title = "Loaded Link from Clipboard QR";
      toast.message = first.provider || first.kind;
    } catch (error) {
      toast.style = Toast.Style.Failure;
      toast.title = "QR Scan Failed";
      toast.message = error instanceof Error ? error.message : String(error);
    }
  };

  const handleSniffPage = async () => {
    if (isBatchMode) {
      await showToast({
        style: Toast.Style.Failure,
        title: "Single URL Required",
        message: "Media sniffing applies to a single http(s) URL.",
      });
      return;
    }
    const sniffTarget = resolveInputTarget(urlInput);
    if (!sniffTarget || !/^https?:\/\//i.test(sniffTarget)) {
      setUrlError("Enter a valid http(s) URL before sniffing page media.");
      return;
    }
    const toast = await showToast({
      style: Toast.Style.Animated,
      title: "Sniffing Page Media Streams…",
    });
    try {
      const res = await sniffMedia(
        sniffTarget,
        { browser },
        { binaryPath: prefs.linkgetPath },
      );
      if (!res.ok) {
        const err = normalizeLinkgetError(res.error, "Media Sniff Failed");
        toast.style = Toast.Style.Failure;
        toast.title = err.title;
        toast.message = err.message;
        return;
      }
      const count = res.media?.length ?? 0;
      toast.style = Toast.Style.Success;
      toast.title =
        count > 0
          ? `Found ${count} Stream(s)`
          : res.drm_detected
            ? "DRM Protected Page Detected"
            : "No Direct Streams Found";
      push(
        <SniffResultsView
          response={res}
          onSelectUrl={(chosenUrl) => {
            setInspection(null);
            setMode("video");
            setUrlError(undefined);
            setUrlInput(chosenUrl);
          }}
        />,
      );
    } catch (error) {
      toast.style = Toast.Style.Failure;
      toast.title = "Media Sniff Failed";
      toast.message = error instanceof Error ? error.message : String(error);
    }
  };

  const buildExtraDownloadOpts = () => ({
    quality: quality && quality !== "best" ? quality : undefined,
    codec: codec || undefined,
    allowHdr,
    clip: clipRange,
    clipAccurate: clipRange.trim() ? clipAccurate : undefined,
    maxDuration,
    maxSize,
    saveCover: saveCover || undefined,
    embedCover: embedCover || undefined,
    saveSubs: saveSubs || undefined,
    embedSubs: embedSubs || undefined,
    gif: asGif || undefined,
    items: itemsSpec.trim() || undefined,
    subfolder: subfolder || undefined,
    filenameTemplate: filenameTemplate.trim() || undefined,
    danmaku: danmaku || undefined,
    proxy: proxyUrl.trim() || undefined,
    uploadGdrive: uploadGdrive || undefined,
  });

  const handleProbeRemote = async () => {
    if (isBatchMode) {
      await showToast({
        style: Toast.Style.Failure,
        title: "Single URL Required",
        message: "Remote metadata probe applies to a single URL.",
      });
      return;
    }
    const probeTarget = resolveInputTarget(urlInput);
    if (!probeTarget) {
      setUrlError("Enter a valid http(s) URL or local file path first.");
      return;
    }
    const toast = await showToast({
      style: Toast.Style.Animated,
      title: "Probing Remote Metadata…",
    });
    const reqId = ++inspectReqIdRef.current;
    setIsInspecting(true);
    try {
      const res = await inspectUrl(
        probeTarget,
        {
          noNetwork: false,
          article: mode === "article" ? true : undefined,
          audio: mode === "audio" ? true : undefined,
          saveAs: mode === "photo" || mode === "video" ? mode : undefined,
          browser,
        },
        { binaryPath: prefs.linkgetPath },
      );
      if (reqId === inspectReqIdRef.current) {
        setInspection({ key: inspectionKey, result: res });
      }
      if (res.ok) {
        toast.style = Toast.Style.Success;
        toast.title = res.metadata?.title || res.site || "Metadata Loaded";
      } else {
        const err = normalizeLinkgetError(res.error, "Probe Failed");
        toast.style = Toast.Style.Failure;
        toast.title = err.title;
        toast.message = err.message;
      }
    } catch (error) {
      toast.style = Toast.Style.Failure;
      toast.title = "Probe Failed";
      toast.message = error instanceof Error ? error.message : String(error);
    } finally {
      if (reqId === inspectReqIdRef.current) {
        setIsInspecting(false);
      }
    }
  };

  type PreparedSave =
    | {
        kind: "read";
        target: string;
        chosenFolder?: string;
      }
    | {
        kind: "download";
        target: string;
        effectiveMode: Exclude<SaveMode, "read">;
        effectiveDest: DestinationChoice;
        downloadDest: DestinationChoice;
        chosenFolder?: string;
        articleFolder?: string;
        allowArticlePhotos: boolean;
        pairLivePhotos: boolean;
        cachedConfig: ConfigResponse | null;
      }
    | {
        kind: "batch";
        urls: string[];
        effectiveMode: Exclude<SaveMode, "read">;
        effectiveDest: DestinationChoice;
        downloadDest: DestinationChoice;
        chosenFolder?: string;
        articleFolder?: string;
        allowArticlePhotos: boolean;
        pairLivePhotos: boolean;
      };

  const prepareSaveTarget = async (
    toast: Toast,
    signal?: AbortSignal,
  ): Promise<PreparedSave | null> => {
    const failValidation = (message: string, title = "Check Inputs"): null => {
      toast.style = Toast.Style.Failure;
      toast.title = title;
      toast.message = message;
      return null;
    };

    const currentBatchUrls = extractUrlInputs(urlInput);
    if (currentBatchUrls.length > 1) {
      const effectiveMode: Exclude<SaveMode, "read"> =
        mode === "read" ? "auto" : mode;
      const allowBatchArticlePhotos = currentBatchUrls.every((url) =>
        isXUrl(url),
      );
      const effectiveDest: DestinationChoice =
        ((effectiveMode === "article" && !allowBatchArticlePhotos) ||
          effectiveMode === "audio") &&
        destination === "photos"
          ? "default"
          : destination;

      if (effectiveDest === "folder" && !folderPaths[0]) {
        const msg = "Choose a destination folder.";
        setFolderError(msg);
        return failValidation(msg, "Choose a Destination Folder");
      }

      const pairLivePhotos =
        livePhotos &&
        (effectiveMode === "auto" || effectiveMode === "media") &&
        effectiveDest !== "folder" &&
        (effectiveDest === "photos" || !prefs.defaultMediaFolder?.trim());
      if (pairLivePhotos && clipRange.trim()) {
        return failValidation(
          "Clip Range cannot be combined with Live Photos.",
          "Incompatible Options",
        );
      }

      let chosenFolder: string | undefined;
      let articleFolder: string | undefined;
      let downloadDest: DestinationChoice = effectiveDest;

      if (effectiveDest === "folder") {
        chosenFolder = ensureFolderExists(folderPaths[0]);
      } else if (effectiveDest === "default") {
        const cachedConfig =
          config ??
          (await getConfig({
            binaryPath: prefs.linkgetPath,
            signal,
          }).catch((err) => {
            if (err instanceof Error && err.name === "AbortError") {
              throw err;
            }
            return null;
          }));
        if (signal?.aborted) {
          const abortErr = new Error("Aborted");
          abortErr.name = "AbortError";
          throw abortErr;
        }
        const resolved = resolveBatchDefaultTarget({
          effectiveMode,
          batchUrls: currentBatchUrls,
          allowArticlePhotos: allowBatchArticlePhotos,
          noAssets: !downloadAssets,
          prefs,
          config: cachedConfig,
          resolveDefaultTargetFn: resolveDefaultDownloadTarget,
          resolveArticleFolderFn: resolveEffectiveArticleFolder,
        });
        downloadDest = resolved.destination;
        if (resolved.folder) {
          chosenFolder = ensureFolderExists(resolved.folder);
        }
        if (resolved.articleFolder) {
          articleFolder = ensureFolderExists(resolved.articleFolder);
        }
      }

      if (
        effectiveMode === "article" &&
        allowBatchArticlePhotos &&
        downloadDest === "photos" &&
        !downloadAssets
      ) {
        return failValidation(
          "Rendering X Articles for Apple Photos requires their assets. Enable Article Assets or pick a folder.",
          "Incompatible Options",
        );
      }

      return {
        kind: "batch",
        urls: currentBatchUrls,
        effectiveMode,
        effectiveDest,
        downloadDest,
        chosenFolder,
        articleFolder,
        allowArticlePhotos: allowBatchArticlePhotos,
        pairLivePhotos,
      };
    }

    const singleTarget = resolveInputTarget(urlInput);
    if (!singleTarget) {
      const msg =
        "Paste one or more valid URLs, share text, or a local file path.";
      setUrlError(msg);
      return failValidation(msg, "Invalid Link or Path");
    }

    const singleLocalPath =
      !singleTarget.startsWith("http://") &&
      !singleTarget.startsWith("https://") &&
      !/^(?:magnet:\?|thunder:\/\/)/i.test(singleTarget);
    let currentInspect = inspectResult;
    if (!currentInspect && !singleLocalPath && mode === "auto") {
      currentInspect = await inspectUrl(
        singleTarget,
        { noNetwork: true, browser },
        { binaryPath: prefs.linkgetPath, signal },
      ).catch((err) => {
        if (err instanceof Error && err.name === "AbortError") throw err;
        return null;
      });
    }
    const effectiveMode = singleLocalPath
      ? "read"
      : effectiveSaveMode(mode, currentInspect);
    const singleAllowArticlePhotos = isXArticlePhotoCapable(
      singleTarget,
      currentInspect,
    );
    const effectiveDest: DestinationChoice =
      ((effectiveMode === "article" && !singleAllowArticlePhotos) ||
        effectiveMode === "audio" ||
        effectiveMode === "read") &&
      destination === "photos"
        ? "default"
        : destination;

    if (effectiveDest === "folder" && !folderPaths[0]) {
      const msg = "Choose a destination folder.";
      setFolderError(msg);
      return failValidation(msg, "Choose a Destination Folder");
    }

    const pairLivePhotos =
      livePhotos &&
      (effectiveMode === "auto" || effectiveMode === "media") &&
      effectiveDest !== "folder" &&
      (effectiveDest === "photos" || !prefs.defaultMediaFolder?.trim()) &&
      !["yt-dlp", "kuaishou"].includes(currentInspect?.engine || "");
    if (pairLivePhotos && clipRange.trim()) {
      return failValidation(
        "Clip Range cannot be combined with Live Photos.",
        "Incompatible Options",
      );
    }

    if (signal?.aborted) {
      const abortErr = new Error("Aborted");
      abortErr.name = "AbortError";
      throw abortErr;
    }

    let chosenFolder: string | undefined;
    let articleFolder: string | undefined;
    let downloadDest: DestinationChoice = effectiveDest;
    let cachedConfig: ConfigResponse | null = null;

    if (effectiveMode === "read") {
      if (effectiveDest === "folder") {
        chosenFolder = resolveReadOutputFolder(folderPaths[0]);
      }
      return { kind: "read", target: singleTarget, chosenFolder };
    }

    if (effectiveDest === "folder") {
      chosenFolder = ensureFolderExists(folderPaths[0]);
    } else if (effectiveDest === "default") {
      cachedConfig =
        config ??
        (await getConfig({
          binaryPath: prefs.linkgetPath,
          signal,
        }).catch((err) => {
          if (err instanceof Error && err.name === "AbortError") {
            throw err;
          }
          return null;
        }));
      if (signal?.aborted) {
        const abortErr = new Error("Aborted");
        abortErr.name = "AbortError";
        throw abortErr;
      }
      const resolved = resolveDefaultDownloadTarget(
        effectiveMode,
        prefs,
        cachedConfig,
        currentInspect,
        { noAssets: !downloadAssets },
      );
      downloadDest = resolved.destination;
      articleFolder = resolved.articleFolder;
      if (resolved.folder) {
        chosenFolder = ensureFolderExists(resolved.folder);
      }
    }

    if (
      effectiveMode === "article" &&
      singleAllowArticlePhotos &&
      downloadDest === "photos" &&
      !downloadAssets
    ) {
      return failValidation(
        "Rendering an X Article for Apple Photos requires its assets. Enable Article Assets or pick a folder.",
        "Incompatible Options",
      );
    }

    return {
      kind: "download",
      target: singleTarget,
      effectiveMode,
      effectiveDest,
      downloadDest,
      chosenFolder,
      articleFolder,
      allowArticlePhotos: singleAllowArticlePhotos,
      pairLivePhotos,
      cachedConfig,
    };
  };

  const resetUrlForNextEntry = () => {
    setInspection(null);
    setMode("auto");
    setUrlError(undefined);
    setFolderError(undefined);
    setUrlInput("");
  };

  const openStatusBoardCommand = () =>
    void launchCommand({
      name: "status-board",
      type: LaunchType.UserInitiated,
    });

  const handleBackgroundSave = async () => {
    if (isSubmitting) {
      return;
    }
    setIsSubmitting(true);
    const toast = await showToast({
      style: Toast.Style.Animated,
      title: "Starting Download in Background…",
    });
    try {
      const prepared = await prepareSaveTarget(toast);
      if (!prepared) {
        return;
      }

      if (prepared.kind === "read") {
        const readRes = await submitReadTask(
          prepared.target,
          {
            folder: prepared.chosenFolder,
            frames: extractFrames,
            frameOcr,
            noAssets: !downloadAssets,
            browser,
          },
          { binaryPath: prefs.linkgetPath },
        );
        if (!readRes.ok) {
          const err = normalizeLinkgetError(
            readRes.error,
            "Read Submission Failed",
          );
          toast.style = Toast.Style.Failure;
          toast.title = err.title;
          toast.message = err.message;
          return;
        }
        toast.style = Toast.Style.Success;
        toast.title = "Read Task Queued in Background";
        toast.message = readRes.task_id || "Check Status Board for progress";
        toast.primaryAction = {
          title: "Open Status Board",
          onAction: openStatusBoardCommand,
        };
        resetUrlForNextEntry();
        return;
      }

      if (prepared.kind === "batch") {
        await startBackgroundBatchDownload(
          prepared.urls,
          {
            mode: prepared.effectiveMode,
            destination: prepared.downloadDest,
            folder: prepared.chosenFolder,
            articleFolder: prepared.articleFolder,
            allowArticlePhotos: prepared.allowArticlePhotos,
            noAssets: !downloadAssets,
            audioFormat,
            ...buildExtraDownloadOpts(),
            livePhotos: prepared.pairLivePhotos,
            browser,
          },
          { binaryPath: prefs.linkgetPath },
        );

        toast.style = Toast.Style.Success;
        toast.title = "Batch Download Started in Background";
        toast.message = `${prepared.urls.length} links queued — check Status Board`;
        toast.primaryAction = {
          title: "Open Status Board",
          onAction: openStatusBoardCommand,
        };
        resetUrlForNextEntry();
        return;
      }

      await startBackgroundDownload(
        prepared.target,
        {
          mode: prepared.effectiveMode,
          destination: prepared.downloadDest,
          folder: prepared.chosenFolder,
          articleFolder: prepared.articleFolder,
          allowArticlePhotos: prepared.allowArticlePhotos,
          noAssets: !downloadAssets,
          audioFormat,
          ...buildExtraDownloadOpts(),
          livePhotos: prepared.pairLivePhotos,
          browser,
        },
        { binaryPath: prefs.linkgetPath },
      );

      toast.style = Toast.Style.Success;
      toast.title = "Download Started in Background";
      toast.message = "Track progress and outputs in Status Board";
      toast.primaryAction = {
        title: "Open Status Board",
        onAction: openStatusBoardCommand,
      };
      resetUrlForNextEntry();
    } catch (error) {
      toast.style = Toast.Style.Failure;
      toast.title = "Background Start Failed";
      toast.message = error instanceof Error ? error.message : String(error);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSubmit = async () => {
    if (isSubmitting) {
      return;
    }
    const runController = new AbortController();
    activeRunAbortRef.current?.abort();
    activeRunAbortRef.current = runController;

    setIsSubmitting(true);
    const toast = await showToast({
      style: Toast.Style.Animated,
      title: "Preparing Linkget Task…",
    });

    try {
      const prepared = await prepareSaveTarget(toast, runController.signal);
      if (!prepared) {
        return;
      }

      if (prepared.kind === "read") {
        toast.title = "Submitting Read Task…";
        const readRes = await submitReadTask(
          prepared.target,
          {
            folder: prepared.chosenFolder,
            frames: extractFrames,
            frameOcr,
            noAssets: !downloadAssets,
            browser,
          },
          { binaryPath: prefs.linkgetPath, signal: runController.signal },
        );
        if (!readRes.ok) {
          const err = normalizeLinkgetError(
            readRes.error,
            "Read Submission Failed",
          );
          toast.style = Toast.Style.Failure;
          toast.title = err.title;
          toast.message = err.message;
          push(
            <ResultDetail
              kind="error"
              errorResult={{ ...err, taskId: readRes.task_id }}
              binaryPath={prefs.linkgetPath}
            />,
          );
          return;
        }
        toast.style = Toast.Style.Success;
        toast.title = "Read Task Queued";
        toast.message = readRes.task_id;
        push(
          <ResultDetail
            kind="read"
            readResult={readRes}
            binaryPath={prefs.linkgetPath}
          />,
        );
        return;
      }

      const runOptions = {
        binaryPath: prefs.linkgetPath,
        signal: runController.signal,
        detachOnAbort: true,
        onProgress(event: DownloadProgress) {
          setProgress(event);
          toast.message = progressLabel(event);
        },
      };

      if (prepared.kind === "batch") {
        toast.title = `Downloading ${prepared.urls.length} Links…`;
        toast.message = "Safe to close Raycast — batch continues in background";

        const batchRes: BatchDownloadResponse = await downloadBatch(
          prepared.urls,
          {
            mode: prepared.effectiveMode,
            destination: prepared.downloadDest,
            folder: prepared.chosenFolder,
            articleFolder: prepared.articleFolder,
            allowArticlePhotos: prepared.allowArticlePhotos,
            noAssets: !downloadAssets,
            audioFormat,
            ...buildExtraDownloadOpts(),
            livePhotos: prepared.pairLivePhotos,
            browser,
          },
          runOptions,
        );

        if (!batchRes.ok && (!batchRes.items || batchRes.items.length === 0)) {
          const err = normalizeLinkgetError(
            batchRes.error,
            "Batch Download Failed",
          );
          toast.style = Toast.Style.Failure;
          toast.title = err.title;
          toast.message = err.message;
          push(
            <ResultDetail
              kind="error"
              errorResult={{ ...err, taskId: batchRes.task_id }}
              binaryPath={prefs.linkgetPath}
            />,
          );
          return;
        }

        const total = batchRes.items?.length ?? prepared.urls.length;
        const completed = batchRes.completed_count ?? 0;
        const failed = batchRes.failed_count ?? 0;
        toast.style =
          batchRes.ok && failed === 0
            ? Toast.Style.Success
            : Toast.Style.Failure;
        toast.title =
          batchRes.ok && failed === 0
            ? `Batch Saved (${completed}/${total})`
            : `Batch Finished (${completed}/${total} succeeded)`;
        toast.message = failed > 0 ? `${failed} item(s) failed` : undefined;
        push(
          <ResultDetail
            kind="batch"
            batchResult={batchRes}
            binaryPath={prefs.linkgetPath}
          />,
        );
        return;
      }

      toast.title =
        prepared.effectiveMode === "article"
          ? "Archiving Article Offline…"
          : "Downloading via Linkget…";
      toast.message =
        "Safe to close Raycast — download continues in background";

      let res = await downloadLink(
        prepared.target,
        {
          mode: prepared.effectiveMode,
          destination: prepared.downloadDest,
          folder: prepared.chosenFolder,
          articleFolder: prepared.articleFolder,
          allowArticlePhotos: prepared.allowArticlePhotos,
          noAssets: !downloadAssets,
          audioFormat,
          ...buildExtraDownloadOpts(),
          livePhotos: prepared.pairLivePhotos,
          browser,
        },
        runOptions,
      );

      if (
        !res.ok &&
        prepared.effectiveMode === "auto" &&
        prepared.effectiveDest === "default" &&
        isArticleFolderRequiredError(res.error)
      ) {
        const fallbackArticleFolder = ensureFolderExists(
          resolveEffectiveArticleFolder(prefs, prepared.cachedConfig),
        );
        res = await downloadLink(
          prepared.target,
          {
            mode: "article",
            destination: "default",
            folder: fallbackArticleFolder,
            noAssets: !downloadAssets,
            livePhotos: false,
            browser,
          },
          runOptions,
        );
      }

      if (!res.ok) {
        const err = normalizeLinkgetError(res.error, "Download Failed");
        toast.style = Toast.Style.Failure;
        toast.title = err.title;
        toast.message = err.message;
        push(
          <ResultDetail
            kind="error"
            errorResult={{ ...err, taskId: res.task_id }}
            binaryPath={prefs.linkgetPath}
          />,
        );
        return;
      }

      toast.style = Toast.Style.Success;
      toast.title = res.title || "Saved Successfully";
      toast.message = `${res.saved_count ?? res.saved_files?.length ?? 0} file(s)`;
      push(
        <ResultDetail
          kind="download"
          downloadResult={res}
          binaryPath={prefs.linkgetPath}
        />,
      );
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") {
        return;
      }
      const message = error instanceof Error ? error.message : String(error);
      toast.style = Toast.Style.Failure;
      toast.title = "Linkget Error";
      toast.message = message;
      push(
        <ResultDetail
          kind="error"
          errorResult={{ title: "Linkget Error", message }}
          binaryPath={prefs.linkgetPath}
        />,
      );
    } finally {
      if (activeRunAbortRef.current === runController) {
        setProgress(undefined);
        setIsSubmitting(false);
      }
    }
  };

  if (progress) {
    return (
      <Detail
        navigationTitle="Linkget — Save Link"
        markdown={
          progressMarkdown(progress, environment.appearance, formatBytes) +
          "\n\n" +
          previewText +
          "\n\nYou can close Raycast and follow the download in Status Board."
        }
        actions={
          <ActionPanel>
            <Action
              title="Open Status Board"
              icon={Icon.List}
              onAction={openStatusBoardCommand}
            />
          </ActionPanel>
        }
      />
    );
  }

  return (
    <Form
      isLoading={isInspecting || isSubmitting}
      navigationTitle="Linkget — Save Link"
      actions={
        <ActionPanel>
          <Action.SubmitForm
            title="Save Link"
            icon={Icon.Download}
            onSubmit={() => void handleSubmit()}
          />
          <Action
            title="Save in Background"
            icon={Icon.Cloud}
            shortcut={{ modifiers: ["cmd"], key: "b" }}
            onAction={() => void handleBackgroundSave()}
          />
          <Action
            title="Use Frontmost Browser URL"
            icon={Icon.Globe}
            shortcut={{ modifiers: ["cmd", "shift"], key: "b" }}
            onAction={() => void handleUseBrowserUrl()}
          />
          <Action
            title="Probe Remote Metadata"
            icon={Icon.MagnifyingGlass}
            shortcut={{ modifiers: ["cmd"], key: "i" }}
            onAction={() => void handleProbeRemote()}
          />
          <Action
            title="Scan Clipboard QR Code"
            icon={Icon.Camera}
            shortcut={{ modifiers: ["cmd", "shift"], key: "q" }}
            onAction={() => void handleScanClipboardQr()}
          />
          <Action
            title="Sniff Page Media"
            icon={Icon.Waveform}
            shortcut={{ modifiers: ["cmd", "opt"], key: "s" }}
            onAction={() => void handleSniffPage()}
          />
          <Action
            title="Open Status Board"
            icon={Icon.List}
            shortcut={Keyboard.Shortcut.Common.Duplicate}
            onAction={openStatusBoardCommand}
          />
          <Action
            title="Open Extension Preferences"
            icon={Icon.Gear}
            shortcut={{ modifiers: ["cmd", "shift"], key: "," }}
            onAction={() => void openExtensionPreferences()}
          />
        </ActionPanel>
      }
    >
      <Form.TextArea
        id="url"
        title="URLs or Share Text"
        placeholder="Paste one or more URLs, share text, or a local file path"
        value={urlInput}
        error={urlError}
        onChange={(value) => {
          setUrlError(undefined);
          setInspection(null);
          setMode("auto");
          setUrlInput(value);
        }}
      />

      <Form.Dropdown
        id="mode"
        title="Save as"
        value={effectiveFormMode}
        onChange={(next) => setMode(next as SaveMode)}
      >
        {MODE_LABELS.filter(({ value }) => {
          if (isLocalPath) {
            return value === "read";
          }
          if (isBatchMode && !BATCH_ALLOWED_MODES.includes(value)) {
            return false;
          }
          return (
            (value !== "photo" && value !== "video") ||
            config?.save_types?.includes(value)
          );
        }).map((item) => (
          <Form.Dropdown.Item
            key={item.value}
            value={item.value}
            title={item.title}
          />
        ))}
      </Form.Dropdown>

      <Form.Dropdown
        id="destination"
        title="Destination"
        value={visibleDestination}
        onChange={(next) => {
          setFolderError(undefined);
          setDestination(next as DestinationChoice);
        }}
      >
        <Form.Dropdown.Item value="default" title="Default" />
        {allowsPhotos && (
          <Form.Dropdown.Item value="photos" title="Apple Photos" />
        )}
        <Form.Dropdown.Item value="folder" title="Choose Specific Folder…" />
      </Form.Dropdown>

      {destination === "folder" && (
        <Form.FilePicker
          id="folderPicker"
          title="Save Folder"
          allowMultipleSelection={false}
          canChooseDirectories
          canChooseFiles={false}
          value={folderPaths}
          error={folderError}
          onChange={(paths) => {
            setFolderError(undefined);
            setFolderPaths(paths);
          }}
        />
      )}

      {hasTarget && (
        <Form.Description
          title="Preview"
          text={
            !isBatchMode && inspectResult && !inspectResult.ok
              ? [detectedBadgeText, summarizeInspect(inspectResult)]
                  .filter(Boolean)
                  .join("\n")
              : [
                  detectedBadgeText,
                  previewText,
                  !isBatchMode
                    ? inspectResult?.metadata?.title || inspectResult?.site
                    : undefined,
                ]
                  .filter(Boolean)
                  .join("\n")
          }
        />
      )}

      {showClipOptions && previewMode !== "audio" && (
        <>
          <Form.Dropdown
            id="quality"
            title="Quality / Format"
            value={quality}
            onChange={(next) => setQuality(next as QualityPreset)}
          >
            <Form.Dropdown.Section title="Presets">
              {qualityDropdown.presets.map((preset) => (
                <Form.Dropdown.Item
                  key={preset.value}
                  value={preset.value}
                  title={preset.title}
                />
              ))}
            </Form.Dropdown.Section>
            {qualityDropdown.exactFormats.length > 0 && (
              <Form.Dropdown.Section title="Detected Formats">
                {qualityDropdown.exactFormats.map((fmt) => (
                  <Form.Dropdown.Item
                    key={fmt.value}
                    value={fmt.value}
                    title={fmt.title}
                  />
                ))}
              </Form.Dropdown.Section>
            )}
          </Form.Dropdown>

          <Form.Dropdown
            id="codec"
            title="Codec Strategy"
            value={codec}
            onChange={(next) => setCodec(next as CodecPreference | "")}
          >
            {CODEC_PREFERENCE_OPTIONS.map((item) => (
              <Form.Dropdown.Item
                key={item.value || "default"}
                value={item.value}
                title={item.title}
              />
            ))}
          </Form.Dropdown>

          <Form.Checkbox
            id="allowHdr"
            title="HDR / Dolby Vision"
            label="Allow HDR & Dolby Vision streams (uncheck for SDR only)"
            value={allowHdr}
            onChange={setAllowHdr}
          />
        </>
      )}

      {(previewMode === "auto" || previewMode === "media") &&
        mediaType !== "video" &&
        destination !== "folder" &&
        !isArticleInspectTarget(inspectResult) &&
        !inspectResult?.effective_audio_mode &&
        !inspectResult?.audio_only &&
        (destination === "photos" || !prefs.defaultMediaFolder?.trim()) && (
          <Form.Checkbox
            id="livePhotos"
            title="Live Photos"
            label="Import paired Live Photos into Apple Photos"
            value={livePhotos}
            onChange={setLivePhotos}
          />
        )}

      {(previewMode === "article" ||
        previewMode === "read" ||
        (effectiveFormMode === "auto" && showAdvanced)) && (
        <Form.Checkbox
          id="downloadAssets"
          title="Article Assets"
          label="Download embedded images & videos locally"
          value={downloadAssets}
          onChange={setDownloadAssets}
        />
      )}

      {previewMode === "audio" && (
        <Form.Dropdown
          id="audioFormat"
          title="Audio Format"
          value={audioFormat}
          onChange={(next) => setAudioFormat(next as AudioFormat)}
        >
          {AUDIO_FORMATS.map((fmt) => (
            <Form.Dropdown.Item
              key={fmt.value}
              value={fmt.value}
              title={fmt.title}
            />
          ))}
        </Form.Dropdown>
      )}

      {previewMode === "read" && (
        <>
          <Form.Checkbox
            id="frames"
            title="Video Keyframes"
            label="Extract representative frames into frames/"
            value={extractFrames}
            onChange={(checked) => {
              setExtractFrames(checked);
              if (!checked) setFrameOcr(false);
            }}
          />
          <Form.Checkbox
            id="frameOcr"
            title="Keyframe OCR"
            label="Run macOS Vision OCR on extracted keyframes"
            value={frameOcr}
            onChange={(checked) => {
              setFrameOcr(checked);
              if (checked) setExtractFrames(true);
            }}
          />
        </>
      )}

      <Form.Separator />

      <Form.Checkbox
        id="showAdvanced"
        title="Advanced"
        label="Show clip, cover, subtitles, GIF, danmaku, gallery items, layout & backup"
        value={showAdvanced}
        onChange={setShowAdvanced}
      />

      {showAdvanced && (
        <>
          {showClipOptions && (
            <>
              <Form.TextField
                id="clip"
                title="Clip Range"
                placeholder="Optional, e.g. 0:30-2:00 or 10-45"
                value={clipRange}
                onChange={setClipRange}
              />
              <Form.Checkbox
                id="clipAccurate"
                title="Accurate Clip"
                label="Frame-accurate re-encode for clipped range (--clip-accurate)"
                value={clipAccurate}
                onChange={setClipAccurate}
              />
              <Form.TextField
                id="maxDuration"
                title="Max Duration"
                placeholder="Optional cap, e.g. 10m or 90s"
                value={maxDuration}
                onChange={setMaxDuration}
              />
            </>
          )}
          {(showClipOptions || previewMode === "photo") && (
            <>
              <Form.TextField
                id="items"
                title="Gallery / List Items"
                placeholder="Optional 1-based selection, e.g. 1,3-5"
                value={itemsSpec}
                onChange={setItemsSpec}
              />
              <Form.TextField
                id="maxSize"
                title="Max Size"
                placeholder="Optional cap, e.g. 200MB or 1.5GB"
                value={maxSize}
                onChange={setMaxSize}
              />
            </>
          )}

          {showClipOptions && (
            <>
              <Form.Checkbox
                id="saveCover"
                title="Cover Image"
                label="Save sibling cover image (--save-cover)"
                value={saveCover}
                onChange={setSaveCover}
              />
              <Form.Checkbox
                id="embedCover"
                title="Embed Cover"
                label="Embed cover thumbnail into video container (--embed-cover)"
                value={embedCover}
                onChange={setEmbedCover}
              />
              <Form.Checkbox
                id="saveSubs"
                title="Subtitles"
                label="Save sibling .srt subtitles (--save-subs)"
                value={saveSubs}
                onChange={setSaveSubs}
              />
              <Form.Checkbox
                id="embedSubs"
                title="Embed Subtitles"
                label="Soft-embed subtitles into video container (--embed-subs)"
                value={embedSubs}
                onChange={setEmbedSubs}
              />
              <Form.Checkbox
                id="gif"
                title="X Animated GIF"
                label="Convert X animated video to <=1MB GIF (--gif)"
                value={asGif}
                onChange={setAsGif}
              />
              <Form.Checkbox
                id="danmaku"
                title="Bilibili Danmaku"
                label="Save / include Bilibili danmaku (--danmaku)"
                value={danmaku}
                onChange={setDanmaku}
              />
            </>
          )}

          <Form.Dropdown
            id="subfolder"
            title="Subfolder Layout"
            value={subfolder}
            onChange={(next) => setSubfolder(next as SubfolderMode | "")}
          >
            {SUBFOLDER_MODE_OPTIONS.map((opt) => (
              <Form.Dropdown.Item
                key={opt.value || "default"}
                value={opt.value}
                title={opt.title}
              />
            ))}
          </Form.Dropdown>

          <Form.TextField
            id="filenameTemplate"
            title="Filename Template"
            placeholder="Optional, e.g. {author}_{title}_{quality}"
            value={filenameTemplate}
            onChange={setFilenameTemplate}
          />

          <Form.TextField
            id="proxy"
            title="Proxy Override"
            placeholder="Optional, e.g. http://127.0.0.1:7890 or socks5://..."
            value={proxyUrl}
            onChange={setProxyUrl}
          />

          <Form.Checkbox
            id="uploadGdrive"
            title="Google Drive Backup"
            label="Upload saved media to Google Drive after download (--upload-gdrive)"
            value={uploadGdrive}
            onChange={setUploadGdrive}
          />

          {inspectResult?.ok && (
            <Form.Description
              title="Source Details"
              text={summarizeInspect(inspectResult)}
            />
          )}

          <Form.Dropdown
            id="browser"
            title="Browser Session"
            value={browser}
            onChange={(next) => setBrowser(next as BrowserOption)}
          >
            {BROWSER_OPTIONS.map((b) => (
              <Form.Dropdown.Item
                key={b.value}
                value={b.value}
                title={b.title}
              />
            ))}
          </Form.Dropdown>
        </>
      )}
    </Form>
  );
}
