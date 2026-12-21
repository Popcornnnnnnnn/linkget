import { progressLabel, progressMarkdown } from "../src/lib/progress.ts";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  detectArticleArchive,
  formatBytes,
  formatCompactTaskDate,
  formatDuration,
  formatTaskDate,
  readArticleLocalMeta,
  readArticleMarkdown,
  rewriteArticleImageLinksForRaycast,
} from "../src/lib/articles.ts";
import {
  augmentedEnv,
  buildBatchDownloadArgs,
  buildCleanArgs,
  buildCollectionArgs,
  buildDownloadArgs,
  buildInspectArgs,
  buildLibraryHistoryArgs,
  buildLibrarySearchArgs,
  buildReadArgs,
  buildRecoverArgs,
  buildScanQrArgs,
  buildSniffArgs,
  buildTasksArgs,
  detectPanOrTransferLink,
  effectiveSaveMode,
  extractUrlInput,
  extractUrlInputs,
  getLibraryHistory,
  isArticleFolderRequiredError,
  isArticleInspectTarget,
  latestProgress,
  listCollection,
  normalizeLinkgetError,
  parseInspectFormats,
  parseLinkgetJson,
  resolveDefaultDownloadTarget,
  resolveEffectiveArticleFolder,
  resolveEffectiveAudioFolder,
  resolveErrorRecovery,
  resolveInputTarget,
  resolveLinkgetBinary,
  resolveReadOutputFolder,
  runLinkgetJson,
  runLinkgetJsonDetached,
  scanClipboardQr,
  searchLibrary,
  sniffMedia,
} from "../src/lib/cli.ts";
import {
  allowsPhotosDestination,
  buildQualityDropdownItems,
  buildSavePreviewText,
  formatLinkBadgeText,
  isXArticlePhotoCapable,
  isXUrl,
  resolveBatchArticleFallbackFolder,
  resolveBatchDefaultTarget,
  summarizeUrlHosts,
} from "../src/lib/save-helpers.ts";
import {
  detectArticleFolderFromFiles,
  formatMachineFilenameTitle,
  inferTitleFromArchiveFolder,
  isPhotosLibraryFile,
  shortenHomePath,
  summarizeMediaFiles,
} from "../src/lib/task-format.ts";

test("augmentedEnv prepends Homebrew paths cleanly and disables update checks", () => {
  const env = augmentedEnv({ PATH: "/usr/bin:/opt/homebrew/bin:/bin" });
  const parts = env.PATH.split(path.delimiter);
  assert.equal(parts[0], "/opt/homebrew/bin");
  assert.equal(parts[1], "/usr/local/bin");
  assert.equal(parts.filter((p) => p === "/opt/homebrew/bin").length, 1);
  assert.equal(env.LINKGET_NO_UPDATE_CHECK, "1");
});

test("extractUrlInput and resolveInputTarget handle URLs, share text, and local paths", () => {
  assert.equal(
    extractUrlInput("https://x.com/404jsh/status/2124506790020948428"),
    "https://x.com/404jsh/status/2124506790020948428",
  );
  assert.equal(
    extractUrlInput("38 【分享】看这篇 https://xhslink.com/o/abc123 复制打开！"),
    "https://xhslink.com/o/abc123",
  );
  assert.equal(
    extractUrlInput("See (https://en.wikipedia.org/wiki/Python_(language))."),
    "https://en.wikipedia.org/wiki/Python_(language)",
  );
  assert.equal(extractUrlInput("just plain text without links"), null);
  assert.equal(resolveInputTarget("/tmp/sample.mp4"), "/tmp/sample.mp4");
  assert.equal(resolveInputTarget("not a path or url"), null);
});

test("argument builders produce exact CLI flag arrays", () => {
  assert.deepEqual(
    buildInspectArgs("https://x.com/u/status/1", {
      article: true,
      noNetwork: true,
      browser: "chrome",
    }),
    ["inspect", "https://x.com/u/status/1", "--article", "--no-network", "--browser", "chrome", "--json"],
  );

  assert.deepEqual(
    buildDownloadArgs("https://youtu.be/abc", {
      mode: "audio",
      audioFormat: "mp3",
      folder: "/tmp/Audio",
      clip: "0:30-1:45",
      maxDuration: "10m",
      maxSize: "100MB",
      browser: "none",
    }),
    [
      "https://youtu.be/abc",
      "--audio-format",
      "mp3",
      "--folder",
      "/tmp/Audio",
      "--clip",
      "0:30-1:45",
      "--max-duration",
      "10m",
      "--max-size",
      "100MB",
      "--browser",
      "none",
      "--non-interactive",
      "--json",
    ],
  );

  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/status/2", {
      mode: "article",
      noAssets: true,
      folder: "/tmp/Articles",
    }),
    [
      "https://x.com/u/status/2",
      "--article",
      "--no-assets",
      "--folder",
      "/tmp/Articles",
      "--non-interactive",
      "--json",
    ],
  );

  assert.deepEqual(
    buildReadArgs("/tmp/clip.mp4", { frameOcr: true, browser: "none" }),
    ["read", "/tmp/clip.mp4", "--frame-ocr", "--browser", "none", "--non-interactive", "--json"],
  );

  assert.deepEqual(buildRecoverArgs("task-1", { verify: true }), [
    "recover",
    "task-1",
    "--verify",
    "--non-interactive",
    "--json",
  ]);
  assert.deepEqual(buildRecoverArgs("task-1", { verify: true, item: 3 }), [
    "recover",
    "task-1",
    "--item",
    "3",
    "--verify",
    "--non-interactive",
    "--json",
  ]);

  assert.deepEqual(
    resolveErrorRecovery({
      taskId: "task-1",
      category: "photos_verification_pending",
      nextStep: "Resolve the verification error, then run linkget recover task-1 --item 2 --verify.",
      retryable: false,
    }),
    {
      action: "recover_verify",
      title: "Verify Photos Import",
      command: "linkget recover task-1 --item 2 --verify",
      item: 2,
    },
  );
  assert.deepEqual(
    resolveErrorRecovery({
      taskId: "task-2",
      category: "postprocessing",
      retryable: false,
    }),
    {
      action: "retry",
      title: "Retry / Recover Task",
      command: "linkget retry task-2",
    },
  );

  assert.deepEqual(buildTasksArgs({ limit: 50, kind: "download" }), [
    "tasks",
    "--kind",
    "download",
    "--limit",
    "50",
    "--json",
    "--non-interactive",
  ]);

  assert.deepEqual(buildCleanArgs({ olderThan: "7d", apply: true }), [
    "clean",
    "--older-than",
    "7d",
    "--apply",
    "--json",
    "--non-interactive",
  ]);
});

test("folder resolution respects CLI config -> Raycast pref -> Downloads fallback", () => {
  const prefs = {
    defaultArticleFolder: "/tmp/CustomArticles",
    defaultMediaFolder: "/tmp/CustomMedia",
    defaultBrowser: "auto",
  };
  assert.equal(
    resolveEffectiveArticleFolder(prefs, {
      ok: true,
      article_destination: { mode: "folder", path: "/tmp/ConfigArticles" },
      destination: { mode: "photos" },
    }),
    "/tmp/ConfigArticles",
  );
  assert.equal(
    resolveEffectiveArticleFolder(prefs, {
      ok: true,
      article_destination: null,
      destination: { mode: "photos" },
    }),
    "/tmp/CustomArticles",
  );
  assert.equal(
    resolveEffectiveArticleFolder({ defaultBrowser: "auto" }, null),
    path.join(os.homedir(), "Downloads"),
  );
  assert.equal(isArticleFolderRequiredError("Article downloads require a folder."), true);
  assert.equal(
    isArticleFolderRequiredError({
      message: "Article downloads require a folder. Use --folder [PATH].",
    }),
    true,
  );
  assert.equal(
    isArticleFolderRequiredError({
      message: "Articles cannot be imported into Photos. Use --folder [PATH] or omit --photos.",
    }),
    true,
  );
  assert.equal(
    isArticleFolderRequiredError({
      message: "--live-photos cannot be used with article downloads.",
    }),
    true,
  );
  assert.equal(isArticleFolderRequiredError("Network timeout"), false);
  assert.equal(
    resolveEffectiveAudioFolder(prefs, {
      ok: true,
      audio_destination: null,
      destination: { mode: "photos" },
    }),
    "/tmp/CustomMedia",
  );

  const defaultPrefs = { defaultBrowser: "auto" };
  assert.deepEqual(
    resolveDefaultDownloadTarget("media", defaultPrefs, {
      ok: true,
      destination: { mode: "cwd" },
    }),
    { destination: "photos" },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget("article", defaultPrefs, {
      ok: true,
      destination: { mode: "photos" },
      article_destination: null,
    }),
    { destination: "default", folder: path.join(os.homedir(), "Downloads") },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget("audio", defaultPrefs, {
      ok: true,
      destination: { mode: "photos" },
      audio_destination: null,
    }),
    { destination: "default", folder: path.join(os.homedir(), "Downloads") },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget(
      "auto",
      defaultPrefs,
      {
        ok: true,
        destination: { mode: "photos" },
        article_destination: { mode: "folder", path: "~/Downloads" },
      },
      { ok: true, domain: "x.com", engine: "gallery-dl" },
    ),
    { destination: "default" },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget(
      "auto",
      defaultPrefs,
      {
        ok: true,
        destination: { mode: "cwd" },
        article_destination: null,
      },
      { ok: true, domain: "x.com", engine: "gallery-dl" },
    ),
    { destination: "photos" },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget(
      "auto",
      defaultPrefs,
      {
        ok: true,
        destination: { mode: "cwd" },
      },
      null,
    ),
    { destination: "photos" },
  );
  assert.deepEqual(normalizeLinkgetError("Rate limited"), {
    title: "Command Failed",
    message: "Rate limited",
    retryable: false,
  });
  assert.deepEqual(
    normalizeLinkgetError({
      category: "network",
      label: "Timeout",
      message: "Timed out",
      next_step: "Retry later",
      retryable: true,
    }),
    {
      title: "Timeout",
      message: "Timed out",
      nextStep: "Retry later",
      category: "network",
      retryable: true,
    },
  );
});

test("parseLinkgetJson extracts clean or trailing JSON and structured errors", () => {
  const clean = parseLinkgetJson('{"ok":true,"version":"0.3.2"}', "", 0);
  assert.equal(clean.ok, true);
  assert.equal(clean.version, "0.3.2");

  const noisy = parseLinkgetJson(
    'Starting job...\n{"ok":false,"error":{"category":"network","message":"Timed out","retryable":true}}\n',
    "",
    1,
  );
  assert.equal(noisy.ok, false);
  assert.equal(noisy.error.retryable, true);

  assert.throws(
    () => parseLinkgetJson("", "fatal shell error", 2),
    /fatal shell error/,
  );
});

test("runLinkgetJson runs executable stubs cleanly, parses non-zero error JSON, and supports AbortSignal", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "linkget-raycast-cli-"));
  const stubBin = path.join(tmpDir, "linkget-stub");
  fs.writeFileSync(
    stubBin,
    `#!/bin/sh
if [ "$1" = "ok" ]; then
  printf '{"ok":true,"command":"test","path_check":"%s"}\\n' "$LINKGET_NO_UPDATE_CHECK"
  exit 0
elif [ "$1" = "fail" ]; then
  printf '{"ok":false,"error":{"category":"auth","label":"Login required","message":"Need login","retryable":false}}\\n'
  exit 1
elif [ "$1" = "slow" ]; then
  sleep 5
  printf '{"ok":true}\\n'
  exit 0
fi
`,
    { mode: 0o755 },
  );

  try {
    assert.equal(resolveLinkgetBinary(stubBin), stubBin);
    const altBin = path.join(tmpDir, "alt-linkget");
    fs.writeFileSync(altBin, "#!/bin/sh\nexit 0\n", { mode: 0o755 });
    assert.equal(
      resolveLinkgetBinary("/opt/homebrew/bin/linkget", [stubBin, altBin]),
      "/opt/homebrew/bin/linkget",
    );
    assert.equal(resolveLinkgetBinary("", [stubBin, altBin]), stubBin);
    assert.equal(
      resolveLinkgetBinary("", [path.join(tmpDir, "missing"), altBin]),
      altBin,
    );

    const okRes = await runLinkgetJson(["ok"], { binaryPath: stubBin });
    assert.equal(okRes.ok, true);
    assert.equal(okRes.path_check, "1");

    const failRes = await runLinkgetJson(["fail"], { binaryPath: stubBin });
    assert.equal(failRes.ok, false);
    assert.equal(failRes.error.category, "auth");

    const ac = new AbortController();
    setTimeout(() => ac.abort(), 50);
    await assert.rejects(
      () => runLinkgetJson(["slow"], { binaryPath: stubBin, signal: ac.signal }),
      { name: "AbortError" },
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("article helpers read saved bundle metadata, markdown, and tolerate missing folders", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "linkget-raycast-art-"));
  const artDir = path.join(tmpDir, "2026-11-24-demo-article");
  const assetsDir = path.join(artDir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });

  const htmlPath = path.join(artDir, "article.html");
  const mdPath = path.join(artDir, "article.md");
  const jsonPath = path.join(artDir, "content.json");
  const coverPath = path.join(assetsDir, "cover.jpg");

  fs.writeFileSync(htmlPath, "<html><body>Hello</body></html>");
  fs.writeFileSync(
    mdPath,
    "---\ntitle: Test Title\n---\n\n# Test Title\n\nBody paragraph ![cover](assets/cover.jpg)\n",
  );
  fs.writeFileSync(
    jsonPath,
    JSON.stringify({
      title: "Test Title",
      author: "Alice",
      author_handle: "@alice",
      site: "X Article",
      published_at: "2026-11-24",
      canonical_url: "https://x.com/alice/article/123",
      reference: "x.com/alice/article/123",
      cover_local_path: "assets/cover.jpg",
      assets_downloaded: 1,
      assets_failed: 0,
      assets: [{ status: "downloaded", local_path: "assets/cover.jpg" }],
    }),
  );
  fs.writeFileSync(coverPath, Buffer.from([0xff, 0xd8, 0xff, 0xd9]));

  try {
    const detected = detectArticleArchive([htmlPath, mdPath, jsonPath, coverPath], artDir);
    assert.ok(detected);
    assert.equal(detected.folderPath, artDir);
    assert.equal(detected.coverPath, coverPath);

    const meta = await readArticleLocalMeta(detected);
    assert.equal(meta.exists, true);
    assert.equal(meta.title, "Test Title");
    assert.equal(meta.author, "Alice");
    assert.equal(meta.site, "X Article");
    assert.equal(meta.coverPath, coverPath);
    assert.equal(meta.assetsDownloaded, 1);
    assert.match(meta.excerpt || "", /Body paragraph/);

    const md = await readArticleMarkdown(mdPath);
    const rewritten = rewriteArticleImageLinksForRaycast(md.markdown, artDir);
    assert.match(rewritten, /file:\/\//);

    const missingMeta = await readArticleLocalMeta({
      folderPath: path.join(tmpDir, "missing-dir"),
      htmlPath: path.join(tmpDir, "missing-dir", "article.html"),
      mdPath: null,
      jsonPath: null,
      txtPath: null,
      sourcePath: null,
      coverPath: null,
      assetPaths: [],
    });
    assert.equal(missingMeta.exists, false);

    assert.equal(formatBytes(1536), "1.5 KB");
    assert.equal(formatDuration(125), "2:05");
    assert.match(formatTaskDate("20261124T105751-6f203dc53c50") || "", /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("isArticleInspectTarget distinguishes actual article targets from ordinary X media posts", () => {
  assert.equal(
    isArticleInspectTarget({
      ok: true,
      site: "X",
      engine: "gallery-dl",
      domain: "x.com",
      supports_article_download: true,
    }),
    false,
  );
  assert.equal(
    isArticleInspectTarget({
      ok: true,
      site: "X Article",
      engine: "x_article",
      domain: "x.com",
      supports_article_download: true,
    }),
    true,
  );
  assert.equal(
    isArticleInspectTarget({
      ok: true,
      site: "WeChat",
      engine: "web_article",
      supports_article_download: true,
    }),
    true,
  );
  assert.equal(
    isArticleInspectTarget({
      ok: true,
      site: "Toutiao",
      engine: "rendered_page",
      domain: "toutiao.com",
      canonical_url: "https://www.toutiao.com/article/123/",
    }),
    true,
  );
});

test("resolveReadOutputFolder returns a non-existent leaf under an existing parent and supports content.md archives", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "linkget-raycast-read-"));
  try {
    const leaf = resolveReadOutputFolder(path.join(tmpDir, "notes"));
    assert.equal(fs.existsSync(path.dirname(leaf)), true);
    assert.equal(fs.existsSync(leaf), false);

    const readArchiveDir = path.join(tmpDir, "read-article");
    fs.mkdirSync(path.join(readArchiveDir, "assets"), { recursive: true });
    fs.writeFileSync(path.join(readArchiveDir, "article.html"), "<html></html>");
    fs.writeFileSync(path.join(readArchiveDir, "content.md"), "# Read Title\n");
    fs.writeFileSync(path.join(readArchiveDir, "assets", "cover.jpg"), Buffer.from([1, 2, 3]));

    const detected = detectArticleArchive([], readArchiveDir);
    assert.ok(detected);
    assert.equal(detected.mdPath, path.join(readArchiveDir, "content.md"));

    const escaped = rewriteArticleImageLinksForRaycast(
      "![alt \\[tag\\]](assets/cover.jpg)",
      readArchiveDir,
    );
    assert.match(escaped, /file:\/\//);

    const start = Date.now();
    const tricky = `![${"\\a".repeat(200)}](https://example.com/a.png)`;
    assert.equal(rewriteArticleImageLinksForRaycast(tricky, readArchiveDir), tricky);
    assert.ok(Date.now() - start < 200);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("unified save types preserve Auto detection and map explicit overrides to CLI flags", () => {
  const article = { ok: true, engine: "web_article" };
  assert.equal(effectiveSaveMode("auto", article), "article");
  assert.equal(effectiveSaveMode("video", article), "video");
  assert.equal(effectiveSaveMode("auto", { ok: true, engine: "gallery-dl" }), "auto");
  for (const mode of ["photo", "video"]) {
    const url = "https://example.com/post";
    assert.deepEqual(buildInspectArgs(url, { saveAs: mode, noNetwork: true }), [
      "inspect", url, "--as", mode, "--no-network", "--json",
    ]);
    assert.deepEqual(buildDownloadArgs(url, { mode, destination: "photos", livePhotos: true }), [
      url, "--as", mode, "--photos", "--non-interactive", "--json",
    ]);
  }
  const routed = resolveDefaultDownloadTarget(
    "auto",
    { defaultBrowser: "auto" },
    { ok: true, destination: { mode: "photos" }, save_types: ["auto", "photo", "video", "article"] },
    { ok: true, domain: "x.com", engine: "gallery-dl" },
  );
  assert.deepEqual(routed, {
    destination: "default", articleFolder: path.join(os.homedir(), "Downloads"),
  });
  assert.deepEqual(buildDownloadArgs("https://x.com/user/status/1", { mode: "auto", ...routed }), [
    "https://x.com/user/status/1", "--article-folder", path.join(os.homedir(), "Downloads"),
    "--non-interactive", "--json",
  ]);
});

test("buildDownloadArgs forwards --live-photos for Photos and default destinations, never for article/audio/folder", () => {
  assert.deepEqual(
    buildDownloadArgs("https://xhslink.com/o/live", {
      mode: "auto",
      destination: "photos",
      livePhotos: true,
    }),
    [
      "https://xhslink.com/o/live",
      "--photos",
      "--live-photos",
      "--non-interactive",
      "--json",
    ],
  );
  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/status/1", {
      mode: "auto",
      destination: "default",
      livePhotos: true,
    }),
    [
      "https://x.com/u/status/1",
      "--live-photos",
      "--non-interactive",
      "--json",
    ],
  );
  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/article/1", {
      mode: "article",
      destination: "default",
      folder: "/tmp/Downloads",
      livePhotos: true,
    }),
    [
      "https://x.com/u/article/1",
      "--article",
      "--folder",
      "/tmp/Downloads",
      "--non-interactive",
      "--json",
    ],
  );
  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/article/1", {
      mode: "article",
      folder: "/tmp/Downloads",
      clip: "0:10-0:30",
      maxDuration: "5m",
      maxSize: "100MB",
      livePhotos: true,
    }),
    [
      "https://x.com/u/article/1",
      "--article",
      "--folder",
      "/tmp/Downloads",
      "--non-interactive",
      "--json",
    ],
  );
  assert.deepEqual(
    buildDownloadArgs("https://xhslink.com/o/live", {
      mode: "media",
      destination: "photos",
      clip: "0:05-0:15",
      livePhotos: true,
    }),
    [
      "https://xhslink.com/o/live",
      "--photos",
      "--clip",
      "0:05-0:15",
      "--non-interactive",
      "--json",
    ],
  );
});

test("extractUrlInputs, X Article Photos routing, batch args, and save-helpers work cleanly", () => {
  const mixed = [
    "看看这篇 https://x.com/alice/article/111，",
    "还有视频 https://www.bilibili.com/video/BV1bK411W797/?p=1",
    "重复一次 https://x.com/alice/article/111!",
  ].join("\n");
  assert.deepEqual(extractUrlInputs(mixed), [
    "https://x.com/alice/article/111",
    "https://www.bilibili.com/video/BV1bK411W797/?p=1",
  ]);
  assert.equal(extractUrlInput(mixed), "https://x.com/alice/article/111");
  assert.deepEqual(extractUrlInputs("no links here"), []);

  assert.equal(isXUrl("https://x.com/u/status/1"), true);
  assert.equal(isXUrl("https://twitter.com/u/article/2"), true);
  assert.equal(isXUrl("https://example.com/post"), false);
  assert.equal(isXArticlePhotoCapable("https://example.com/post", { ok: true, engine: "web_article" }), false);
  assert.equal(isXArticlePhotoCapable("https://x.com/u/article/1", null), true);

  assert.equal(allowsPhotosDestination("article", { target: "https://x.com/u/article/1" }), true);
  assert.equal(allowsPhotosDestination("article", { target: "https://example.com/a" }), false);
  assert.equal(
    allowsPhotosDestination("article", {
      batchUrls: ["https://x.com/a/article/1", "https://x.com/b/article/2"],
    }),
    true,
  );
  assert.equal(
    allowsPhotosDestination("article", {
      batchUrls: ["https://x.com/a/article/1", "https://example.com/post"],
    }),
    false,
  );

  // X Article -> Photos allowed when allowArticlePhotos=true
  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/article/1", {
      mode: "article",
      destination: "photos",
      allowArticlePhotos: true,
      livePhotos: true,
    }),
    ["https://x.com/u/article/1", "--article", "--photos", "--non-interactive", "--json"],
  );

  // Non-X article ignores destination=photos when allowArticlePhotos=false
  assert.deepEqual(
    buildDownloadArgs("https://example.com/post", {
      mode: "article",
      destination: "photos",
      folder: "/tmp/Articles",
      allowArticlePhotos: false,
    }),
    ["https://example.com/post", "--article", "--folder", "/tmp/Articles", "--non-interactive", "--json"],
  );

  // resolveDefaultDownloadTarget honors config.x_article_photos on X Articles & Auto X posts
  assert.deepEqual(
    resolveDefaultDownloadTarget(
      "article",
      { defaultBrowser: "auto" },
      { ok: true, destination: { mode: "photos" }, x_article_photos: true },
      { ok: true, engine: "x_article", supports_article_photos: true },
    ),
    { destination: "photos" },
  );
  assert.deepEqual(
    resolveDefaultDownloadTarget(
      "auto",
      { defaultBrowser: "auto" },
      { ok: true, destination: { mode: "photos" }, save_types: ["auto", "photo", "video", "article"], x_article_photos: true },
      { ok: true, domain: "x.com", engine: "gallery-dl" },
    ),
    { destination: "default" },
  );

  assert.deepEqual(
    buildBatchDownloadArgs(
      ["https://x.com/a/status/1", "https://www.bilibili.com/video/BV1bK411W797/"],
      {
        mode: "auto",
        destination: "photos",
        articleFolder: "/tmp/Articles",
        jobs: 2,
        browser: "none",
      },
    ),
    [
      "batch",
      "https://x.com/a/status/1",
      "https://www.bilibili.com/video/BV1bK411W797/",
      "--jobs",
      "2",
      "--photos",
      "--article-folder",
      "/tmp/Articles",
      "--browser",
      "none",
      "--non-interactive",
      "--json",
    ],
  );
  assert.throws(() => buildBatchDownloadArgs([], { mode: "auto" }), /At least one URL/);

  assert.equal(
    summarizeUrlHosts([
      "https://x.com/a",
      "https://www.bilibili.com/b",
      "https://youtube.com/c",
      "https://vimeo.com/d",
    ]),
    "x.com, bilibili.com, youtube.com +1 more",
  );
  assert.equal(
    buildSavePreviewText({
      isBatchMode: true,
      batchUrls: ["https://x.com/a", "https://www.bilibili.com/b"],
      previewMode: "auto",
      visibleDestination: "photos",
      destinationName: "Apple Photos",
      mediaType: "photos and videos",
      inspectResult: null,
      defaultTarget: { destination: "photos" },
      effectiveArticleFolder: "/tmp/Articles",
      xArticlePhotosEnabled: false,
    }),
    "Batch save 2 links (auto) to Apple Photos\nx.com, bilibili.com",
  );
  assert.equal(
    resolveBatchArticleFallbackFolder(
      "auto",
      "default",
      ["https://x.com/a/status/1", "https://vimeo.com/1"],
      { defaultBrowser: "auto" },
      { ok: true, x_article_photos: false },
      () => "/tmp/Articles",
    ),
    "/tmp/Articles",
  );
  assert.equal(
    resolveBatchArticleFallbackFolder(
      "auto",
      "default",
      ["https://x.com/a/status/1", "https://vimeo.com/1"],
      { defaultBrowser: "auto" },
      { ok: true, x_article_photos: true },
      () => "/tmp/Articles",
    ),
    undefined,
  );
  assert.equal(
    resolveBatchArticleFallbackFolder(
      "auto",
      "photos",
      ["https://x.com/a/status/1", "https://vimeo.com/1"],
      { defaultBrowser: "auto" },
      { ok: true, x_article_photos: false },
      () => "/tmp/Articles",
    ),
    undefined,
  );

  // Batch Auto + Default must omit --photos and route articles appropriately
  for (const xPhotos of [false, true]) {
    const nonXBatch = resolveBatchDefaultTarget({
      effectiveMode: "auto",
      batchUrls: ["https://mp.weixin.qq.com/s/abc", "https://zhuanlan.zhihu.com/p/123"],
      allowArticlePhotos: false,
      prefs: { defaultBrowser: "auto" },
      config: { ok: true, destination: { mode: "photos" }, x_article_photos: xPhotos },
      resolveDefaultTargetFn: resolveDefaultDownloadTarget,
      resolveArticleFolderFn: resolveEffectiveArticleFolder,
    });
    assert.deepEqual(nonXBatch, {
      destination: "default",
      articleFolder: path.join(os.homedir(), "Downloads"),
    });
    assert.deepEqual(
      buildBatchDownloadArgs(
        ["https://mp.weixin.qq.com/s/abc", "https://zhuanlan.zhihu.com/p/123"],
        { mode: "auto", ...nonXBatch },
      ),
      [
        "batch",
        "https://mp.weixin.qq.com/s/abc",
        "https://zhuanlan.zhihu.com/p/123",
        "--article-folder",
        path.join(os.homedir(), "Downloads"),
        "--non-interactive",
        "--json",
      ],
    );
  }

  const mixedXOff = resolveBatchDefaultTarget({
    effectiveMode: "auto",
    batchUrls: ["https://x.com/a/article/1", "https://vimeo.com/1"],
    allowArticlePhotos: false,
    prefs: { defaultBrowser: "auto" },
    config: { ok: true, destination: { mode: "photos" }, x_article_photos: false },
    resolveDefaultTargetFn: resolveDefaultDownloadTarget,
    resolveArticleFolderFn: resolveEffectiveArticleFolder,
  });
  assert.deepEqual(mixedXOff, {
    destination: "default",
    articleFolder: path.join(os.homedir(), "Downloads"),
  });

  const mixedXOn = resolveBatchDefaultTarget({
    effectiveMode: "auto",
    batchUrls: ["https://x.com/a/article/1", "https://vimeo.com/1"],
    allowArticlePhotos: false,
    prefs: { defaultBrowser: "auto" },
    config: { ok: true, destination: { mode: "photos" }, x_article_photos: true },
    resolveDefaultTargetFn: resolveDefaultDownloadTarget,
    resolveArticleFolderFn: resolveEffectiveArticleFolder,
  });
  assert.deepEqual(mixedXOn, { destination: "default" });

  // Article + Default + x_article_photos=true + noAssets=true falls back to folder (never --article --no-assets --photos)
  const singleNoAssets = resolveDefaultDownloadTarget(
    "article",
    { defaultBrowser: "auto" },
    { ok: true, destination: { mode: "photos" }, x_article_photos: true },
    { ok: true, engine: "x_article", supports_article_photos: true },
    { noAssets: true },
  );
  assert.deepEqual(singleNoAssets, {
    destination: "default",
    folder: path.join(os.homedir(), "Downloads"),
  });
  assert.deepEqual(
    buildDownloadArgs("https://x.com/u/article/1", {
      mode: "article",
      allowArticlePhotos: true,
      noAssets: true,
      ...singleNoAssets,
    }),
    [
      "https://x.com/u/article/1",
      "--article",
      "--no-assets",
      "--folder",
      path.join(os.homedir(), "Downloads"),
      "--non-interactive",
      "--json",
    ],
  );

  const batchNoAssets = resolveBatchDefaultTarget({
    effectiveMode: "article",
    batchUrls: ["https://x.com/u/article/1", "https://x.com/u/article/2"],
    allowArticlePhotos: true,
    noAssets: true,
    prefs: { defaultBrowser: "auto" },
    config: { ok: true, destination: { mode: "photos" }, x_article_photos: true },
    resolveDefaultTargetFn: resolveDefaultDownloadTarget,
    resolveArticleFolderFn: resolveEffectiveArticleFolder,
  });
  assert.deepEqual(batchNoAssets, {
    destination: "default",
    folder: path.join(os.homedir(), "Downloads"),
  });
  assert.deepEqual(
    buildBatchDownloadArgs(
      ["https://x.com/u/article/1", "https://x.com/u/article/2"],
      {
        mode: "article",
        allowArticlePhotos: true,
        noAssets: true,
        ...batchNoAssets,
      },
    ),
    [
      "batch",
      "https://x.com/u/article/1",
      "https://x.com/u/article/2",
      "--article",
      "--no-assets",
      "--folder",
      path.join(os.homedir(), "Downloads"),
      "--non-interactive",
      "--json",
    ],
  );
});

test("task-format helpers produce human-readable titles, paths, and dates", () => {
  assert.equal(
    isPhotosLibraryFile("/Users/forge/Pictures/Photos Library.photoslibrary/originals/6/626B5B59-54AD-41A9-9922-F538BEBF6D3B.jpeg"),
    true,
  );
  assert.equal(isPhotosLibraryFile("/Users/forge/Downloads/video.mp4"), false);

  const summary = summarizeMediaFiles([
    "/Users/forge/Pictures/Photos Library.photoslibrary/originals/6/626B5B59-54AD-41A9-9922-F538BEBF6D3B.jpeg",
    "/Users/forge/Pictures/Photos Library.photoslibrary/originals/B/B0F09614-FB1F-4EE9-AB1D-890A41476AF1.jpeg",
  ]);
  assert.equal(summary.photoCount, 2);
  assert.deepEqual(summary.extensions, [".jpeg"]);
  assert.equal(summary.label, "2 Photos");

  const folder = detectArticleFolderFromFiles([
    "/tmp/linkget-v032-smoke/2026-11-22-404jsh-一个月-0-美元-全球20-节点/source/x-article.json",
  ]);
  assert.equal(folder, "/tmp/linkget-v032-smoke/2026-11-22-404jsh-一个月-0-美元-全球20-节点");
  assert.equal(
    inferTitleFromArchiveFolder(folder),
    "一个月 0 美元 全球20 节点",
  );
  assert.equal(
    inferTitleFromArchiveFolder("/tmp/2026-11-24-404jsh-how-to-build-a-raycast-extension"),
    "how to build a raycast extension",
  );
  assert.equal(
    inferTitleFromArchiveFolder("/tmp/2026-11-24-alice-my-2026-年终总结"),
    "my 2026 年终总结",
  );
  assert.equal(
    detectArticleFolderFromFiles(["/tmp/2026-11-24-clips/douyin_123.mp4"]),
    null,
  );

  assert.deepEqual(
    formatMachineFilenameTitle(["/tmp/douyin_7710575727527169280_001_clean.mp4"]),
    { platform: "Douyin", title: "Douyin Video" },
  );
  assert.deepEqual(
    formatMachineFilenameTitle(["/tmp/bilibili_BV1NSy8z4EZc.mp4"]),
    { platform: "Bilibili", title: "Bilibili · BV1NSy8z4EZc" },
  );
  assert.equal(formatMachineFilenameTitle(["/tmp/vimeo_12345.mp4"]).platform, "Vimeo");
  assert.equal(formatMachineFilenameTitle(["/tmp/dailymotion_x123abc.mp4"]).platform, "Dailymotion");
  assert.equal(formatMachineFilenameTitle(["/tmp/pornhub_phexample.mp4"]).platform, "Pornhub");

  const now = new Date(2026, 10, 24, 21, 0, 0); // local 2026-11-24
  assert.match(formatCompactTaskDate("20261124T123540-77a6892bf380", now) || "", /^\d{2}:\d{2}$/);
  assert.equal(formatCompactTaskDate("20261121T040130-abcdef123456", now), "Nov 21");
  assert.equal(formatCompactTaskDate("20251015T040130-abcdef123456", now), "2025-10-15");
  assert.equal(shortenHomePath(path.join(os.homedir(), "Downloads", "a.mp4")), "~/Downloads/a.mp4");
});

test("runLinkgetJsonDetached detaches running child on abort without killing it", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "linkget-raycast-detach-"));
  const markerPath = path.join(tmpDir, "finished.txt");
  const scriptBin = path.join(tmpDir, "detached-stub");
  fs.writeFileSync(
    scriptBin,
    `#!/bin/sh
if [ "$1" = "fast" ]; then
  printf '{"ok":true,"status":"completed"}\\n'
  exit 0
fi
sleep 0.25
printf 'done' > "${markerPath}"
printf '{"ok":true,"status":"completed"}\\n'
`,
    { mode: 0o755 },
  );

  try {
    const quick = await runLinkgetJsonDetached(["fast"], {
      binaryPath: scriptBin,
      detachOnAbort: true,
    });
    assert.equal(quick.ok, true);

    const ac = new AbortController();
    setTimeout(() => ac.abort(), 50);
    await assert.rejects(
      () =>
        runLinkgetJsonDetached(["slow"], {
          binaryPath: scriptBin,
          signal: ac.signal,
          detachOnAbort: true,
        }),
      { name: "AbortError" },
    );

    const deadline = Date.now() + 2000;
    while (!fs.existsSync(markerPath) && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 30));
    }
    assert.equal(fs.existsSync(markerPath), true);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("progress ignores diagnostics and torn writes and distinguishes unknown totals from batches", () => {
  const sample = { id: "20260101T123456-abcdef123456", phase: "Downloading", bytes: 512, percent: 50, done: 0, total: 1 };
  const line = "linkget-progress " + JSON.stringify(sample);
  assert.equal(latestProgress(line), undefined);
  assert.deepEqual(latestProgress("private diagnostics\n" + line + "\nlinkget-progress {"), sample);
  assert.equal(latestProgress(line.replace('"percent":50', '"percent":150') + "\n"), undefined);
  assert.equal(progressLabel(sample), "50%");
  assert.equal(progressLabel({ ...sample, percent: null }), "Downloading");
  assert.equal(progressLabel({ ...sample, done: 1, total: 2 }), "1/2");
  const markdown = progressMarkdown(sample, "light", formatBytes, true);
  assert.match(markdown, /50% · 512 B/);
  const svg = Buffer.from(markdown.split("base64,")[1].slice(0, -1), "base64").toString();
  assert.match(svg, /width="208" height="8" rx="4"/);
});

test("buildDownloadArgs forwards all G04-G23 media, quality, layout, proxy, and backup flags safely", () => {
  assert.deepEqual(
    buildDownloadArgs("https://www.bilibili.com/video/BV1abc123", {
      mode: "video",
      destination: "folder",
      folder: "/tmp/Media",
      quality: "1080p",
      codec: "compat",
      allowHdr: false,
      clip: "0:10-0:35",
      clipAccurate: true,
      saveCover: true,
      embedCover: true,
      saveSubs: true,
      subLangs: "zh,en",
      embedSubs: true,
      gif: true,
      items: "1,3-5",
      subfolder: "site-author",
      filenameTemplate: "{author}_{title}_{quality}",
      danmaku: true,
      proxy: "http://127.0.0.1:7890",
      uploadGdrive: true,
      browser: "chrome",
    }),
    [
      "https://www.bilibili.com/video/BV1abc123",
      "--as",
      "video",
      "--folder",
      "/tmp/Media",
      "--quality",
      "1080p",
      "--codec",
      "compat",
      "--no-hdr",
      "--clip",
      "0:10-0:35",
      "--clip-accurate",
      "--save-cover",
      "--embed-cover",
      "--save-subs",
      "--sub-langs",
      "zh,en",
      "--embed-subs",
      "--gif",
      "--items",
      "1,3-5",
      "--subfolder",
      "site-author",
      "--filename-template",
      "{author}_{title}_{quality}",
      "--danmaku",
      "--proxy",
      "http://127.0.0.1:7890",
      "--upload-gdrive",
      "--browser",
      "chrome",
      "--non-interactive",
      "--json",
    ],
  );

  // quality="best" and allowHdr=true omit extra flags to keep default behavior clean
  assert.deepEqual(
    buildDownloadArgs("https://youtu.be/abc", {
      mode: "auto",
      quality: "best",
      allowHdr: true,
    }),
    ["https://youtu.be/abc", "--non-interactive", "--json"],
  );

  // Flag injection and control characters are rejected cleanly
  assert.throws(() => buildDownloadArgs("--exec", { mode: "auto" }), /must not start with '-'/);
  assert.throws(
    () => buildDownloadArgs("https://youtu.be/abc", { mode: "video", quality: "--exec" }),
    /must not start with '-'/
  );
  assert.throws(
    () => buildDownloadArgs("https://youtu.be/abc", { mode: "video", proxy: "http://127.0.0.1\n--bad" }),
    /control characters/
  );
  assert.throws(
    () => buildDownloadArgs("https://youtu.be/abc", { mode: "video", items: "-1" }),
    /must not start with '-'/
  );
});

test("new query argument builders construct injection-safe argv arrays", () => {
  assert.deepEqual(buildSniffArgs("https://site.example/watch/1", { noDynamic: true, browser: "safari" }), [
    "sniff",
    "https://site.example/watch/1",
    "--no-dynamic",
    "--browser",
    "safari",
    "--non-interactive",
    "--json",
  ]);
  assert.deepEqual(buildScanQrArgs({ clipboard: true }), [
    "qr",
    "--clipboard",
    "--non-interactive",
    "--json",
  ]);
  assert.deepEqual(buildScanQrArgs({ file: "/tmp/-weird.png" }), [
    "qr",
    "--non-interactive",
    "--json",
    "--",
    "/tmp/-weird.png",
  ]);
  assert.deepEqual(buildCollectionArgs("https://space.bilibili.com/12345", { limit: 25 }), [
    "list",
    "https://space.bilibili.com/12345",
    "--limit",
    "25",
    "--non-interactive",
    "--json",
  ]);
  assert.deepEqual(
    buildLibrarySearchArgs("rust tutorial", { folder: "Study", site: "YouTube", status: "completed", limit: 30 }),
    [
      "search",
      "--folder",
      "Study",
      "--site",
      "YouTube",
      "--status",
      "completed",
      "--limit",
      "30",
      "--non-interactive",
      "--json",
      "rust tutorial",
    ],
  );
  // Leading '-' search query is placed after all flags and '--' so argparse never treats it as a flag
  assert.deepEqual(buildLibrarySearchArgs("-flaglike", { limit: 10 }), [
    "search",
    "--limit",
    "10",
    "--non-interactive",
    "--json",
    "--",
    "-flaglike",
  ]);
  assert.deepEqual(buildLibraryHistoryArgs({ site: "Bilibili", limit: 20 }), [
    "history",
    "--site",
    "Bilibili",
    "--limit",
    "20",
    "--non-interactive",
    "--json",
  ]);
});

test("parseInspectFormats and buildQualityDropdownItems normalize formats for dropdowns", () => {
  const formats = parseInspectFormats({
    ok: true,
    formats: [
      { format_id: "137", height: 1080, vcodec: "h264", container: "mp4", label: "1080p · H.264 · MP4 · 45.0 MB" },
      { format_id: "137", height: 1080, vcodec: "h264", container: "mp4" }, // duplicate skipped
      { format_id: "401", height: 2160, vcodec: "av1", container: "mp4", is_hdr: true },
      { format_id: "140", acodec: "aac", container: "m4a", is_audio_only: true },
    ],
  });
  assert.equal(formats.length, 3);
  assert.equal(formats[0].label, "1080p · H.264 · MP4 · 45.0 MB");
  assert.equal(formats[1].label, "2160p · HDR · AV1 · MP4");
  assert.equal(formats[2].label, "Audio · AAC · M4A");

  const dropdown = buildQualityDropdownItems(formats);
  assert.ok(dropdown.presets.some((p) => p.value === "best"));
  assert.ok(dropdown.presets.some((p) => p.value === "4k"));
  assert.equal(dropdown.exactFormats.length, 3);
  assert.equal(dropdown.exactFormats[0].value, "137");
  assert.match(dropdown.exactFormats[0].title, /\[137\]$/);
});

test("detectPanOrTransferLink recognizes Channels, Collections, Magnet, Thunder, Pan+Passcode, and Telegram", () => {
  const channels = detectPanOrTransferLink("https://weixin.qq.com/sph/AbCdEf123");
  assert.equal(channels?.kind, "wechat_channels");
  assert.equal(formatLinkBadgeText(channels), "Detected: WeChat Channels");

  const magnet = detectPanOrTransferLink("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567");
  assert.equal(magnet?.kind, "magnet");
  assert.equal(resolveInputTarget(magnet?.url), magnet?.url);

  const thunder = detectPanOrTransferLink("thunder://QUFodHRwOi8vZXhhbXBsZS5jb20vYS5tcDRaWg==");
  assert.equal(thunder?.kind, "thunder");
  assert.equal(resolveInputTarget(thunder?.url), thunder?.url);

  const baidu = detectPanOrTransferLink("链接: https://pan.baidu.com/s/1abcXYZ 提取码: 8k2m");
  assert.equal(baidu?.kind, "pan_share");
  assert.equal(baidu?.provider, "Baidu Pan");
  assert.equal(baidu?.passcode, "8k2m");
  assert.equal(formatLinkBadgeText(baidu), "Detected: Baidu Pan (Code: 8k2m)");

  const telegram = detectPanOrTransferLink("https://t.me/channel_name/42");
  assert.equal(telegram?.kind, "telegram");

  const playlist = detectPanOrTransferLink("https://www.youtube.com/playlist?list=PL12345");
  assert.equal(playlist?.kind, "collection");

  assert.equal(detectPanOrTransferLink("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), null);
});

test("sniffMedia, scanClipboardQr, listCollection, searchLibrary, and getLibraryHistory execute safely via execFile", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "linkget-raycast-exec-"));
  const pwnMarker = path.join(tmpDir, "pwned");
  const stubBin = path.join(tmpDir, "linkget-stub");
  fs.writeFileSync(
    stubBin,
    `#!/usr/bin/env node
const args = process.argv.slice(2);
const cmd = args[0];
if (cmd === "sniff") {
  console.log(JSON.stringify({
    ok: true,
    command: "sniff",
    page_url: args[1],
    drm_detected: false,
    media: [{ url: "https://cdn.example/master.m3u8", kind: "hls", resolution: "1920x1080", source: "static" }]
  }));
} else if (cmd === "qr") {
  console.log(JSON.stringify({
    ok: true,
    command: "qr",
    total: 2,
    supported_count: 1,
    skipped_count: 1,
    supported: [{ raw: "https://pan.quark.cn/s/abc", kind: "pan_share", url: "https://pan.quark.cn/s/abc", passcode: "9x8y", provider: "quark", supported: true }],
    skipped: [{ raw: "https://u.wechat.com/M123", kind: "mini_program", supported: false, message: "Skipped mini-program" }]
  }));
} else if (cmd === "list") {
  console.log(JSON.stringify({
    ok: true,
    command: "list",
    site: "Bilibili",
    title: "My Playlist",
    entries: [{ index: 1, title: "Ep 1", url: "https://www.bilibili.com/video/BV1" }]
  }));
} else if (cmd === "search" || cmd === "history") {
  console.log(JSON.stringify({
    ok: true,
    command: cmd,
    query: args[args.length - 1],
    items: [{ id: 1, canonical_url: "https://youtu.be/abc", effective_title: "Saved Video", site: "YouTube", status: "completed", folder_name: "YouTube" }]
  }));
} else {
  console.log(JSON.stringify({ ok: false, error: { message: "unknown command" } }));
  process.exit(1);
}
`,
    { mode: 0o755 },
  );

  try {
    const sniffRes = await sniffMedia("https://site.example/watch", {}, { binaryPath: stubBin });
    assert.equal(sniffRes.ok, true);
    assert.equal(sniffRes.media?.length, 1);
    assert.equal(sniffRes.media?.[0].kind, "hls");

    const qrRes = await scanClipboardQr({ binaryPath: stubBin });
    assert.equal(qrRes.ok, true);
    assert.equal(qrRes.supported?.[0].passcode, "9x8y");
    assert.equal(qrRes.skipped_count, 1);

    const colRes = await listCollection("https://space.bilibili.com/42", { limit: 10 }, { binaryPath: stubBin });
    assert.equal(colRes.ok, true);
    assert.equal(colRes.entries?.length, 1);

    // Shell metacharacters in search query must NEVER be executed by a shell
    const injectionQuery = `$(touch ${pwnMarker}); echo injected`;
    const searchRes = await searchLibrary(injectionQuery, { site: "YouTube" }, { binaryPath: stubBin });
    assert.equal(searchRes.ok, true);
    assert.equal(searchRes.query, injectionQuery);
    assert.equal(fs.existsSync(pwnMarker), false);

    const histRes = await getLibraryHistory({ limit: 5 }, { binaryPath: stubBin });
    assert.equal(histRes.ok, true);
    assert.equal(histRes.items?.[0].effective_title, "Saved Video");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
