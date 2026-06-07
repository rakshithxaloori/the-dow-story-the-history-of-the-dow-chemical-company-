import fs from 'node:fs/promises';
import path from 'node:path';

const DEFAULT_IDENTIFIER = 'dowstoryhistoryo00whit';

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function pageUrl(identifier, leaf, mode = '2up') {
  return `https://archive.org/details/${identifier}/page/n${leaf}/mode/${mode}`;
}

function parseStartLeaf(url) {
  const match = /\/page\/n(\d+)\//.exec(url);
  return match ? Number(match[1]) : null;
}

async function currentVisibleBookImages(tab) {
  return tab.playwright.evaluate(() => {
    const reader = document.querySelector('#BookReader');
    const readerRect = reader?.getBoundingClientRect();
    const candidates = Array.from(document.querySelectorAll('img[alt="Book page image"]'))
      .map((img, index) => {
        const rect = img.getBoundingClientRect();
        const visibleWidth = Math.max(0, Math.min(rect.right, innerWidth) - Math.max(rect.left, 0));
        const visibleHeight = Math.max(0, Math.min(rect.bottom, innerHeight) - Math.max(rect.top, 0));
        return {
          index,
          x: Math.round(rect.x),
          y: Math.round(rect.y),
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          visibleArea: Math.round(visibleWidth * visibleHeight),
          src: img.currentSrc || img.src || '',
        };
      })
      .filter((rect) => rect.width > 100 && rect.height > 100 && rect.visibleArea > 10000)
      .sort((a, b) => a.x - b.x);

    return {
      url: location.href,
      title: document.title,
      readerRect: readerRect
        ? {
            x: Math.round(readerRect.x),
            y: Math.round(readerRect.y),
            width: Math.round(readerRect.width),
            height: Math.round(readerRect.height),
          }
        : null,
      images: candidates,
    };
  });
}

async function waitForBookImages(tab, timeoutMs = 20000, expectedImages = 2) {
  const start = Date.now();
  let last = null;
  while (Date.now() - start < timeoutMs) {
    last = await currentVisibleBookImages(tab);
    if (last.images.length >= expectedImages) return last;
    await sleep(500);
  }
  if (last?.images?.length > 0) return last;
  throw new Error(`Timed out waiting for BookReader page images at ${last?.url || 'unknown URL'}`);
}

async function captureCurrentSpread(tab, outputDir, spreadIndex, expectedStartLeaf = null) {
  const state = await waitForBookImages(tab);
  const startLeaf = parseStartLeaf(state.url) ?? expectedStartLeaf;
  const pages = [];
  const readerCenter = state.readerRect ? state.readerRect.x + state.readerRect.width / 2 : null;

  for (let i = 0; i < state.images.length; i += 1) {
    const image = state.images[i];
    const sideIndex =
      state.images.length > 1 ? i : readerCenter === null || image.x < readerCenter ? 0 : 1;
    const leaf = startLeaf === null ? null : startLeaf + sideIndex;
    const leafPart = leaf === null ? `spread_${spreadIndex + 1}_page_${i + 1}` : `leaf_${String(leaf).padStart(4, '0')}`;
    const filename = `${leafPart}.jpg`;
    const filePath = path.join(outputDir, 'images', filename);
    const bytes = await tab.screenshot({
      clip: {
        x: image.x,
        y: image.y,
        width: image.width,
        height: image.height,
      },
    });
    await fs.writeFile(filePath, bytes);
    pages.push({
      leaf,
      spreadIndex,
      side: sideIndex === 0 ? 'left' : 'right',
      image: `images/${filename}`,
      sourceUrl: state.url,
      rect: image,
    });
  }

  return { state, pages };
}

export async function captureBookReaderSpreads(options = {}) {
  const tab = options.tab ?? globalThis.tab;
  if (!tab) throw new Error('No tab supplied. Claim or create an Archive.org tab first and pass { tab }.');

  const identifier = options.identifier ?? DEFAULT_IDENTIFIER;
  const startLeaf = options.startLeaf ?? 1;
  const maxSpreads = options.maxSpreads ?? 3;
  const delayMs = options.delayMs ?? 1800;
  const outputDir =
    options.outputDir ??
    path.join(globalThis.nodeRepl?.tmpDir ?? '/tmp', `${identifier}_chrome_capture_${Date.now()}`);
  const manifestPath = path.join(outputDir, 'manifest.json');

  await fs.mkdir(path.join(outputDir, 'images'), { recursive: true });

  if (!options.startFromCurrent) {
    await tab.goto(pageUrl(identifier, startLeaf, '2up'));
    await tab.playwright.waitForLoadState({ state: 'domcontentloaded', timeoutMs: 20000 });
    await sleep(options.initialDelayMs ?? 5000);
  }

  let manifest;
  if (options.append && (await exists(manifestPath))) {
    manifest = JSON.parse(await fs.readFile(manifestPath, 'utf8'));
    manifest.resumeEvents ??= [];
    manifest.resumeEvents.push({
      resumedAt: new Date().toISOString(),
      currentUrl: await tab.url(),
      requestedMaxSpreads: maxSpreads,
    });
  } else {
    manifest = {
      identifier,
      sourceUrl: `https://archive.org/details/${identifier}`,
      captureMode: 'chrome-bookreader-2up-screenshots',
      startedAt: new Date().toISOString(),
      startLeaf,
      requestedMaxSpreads: maxSpreads,
      pages: [],
      spreads: [],
    };
  }

  let previousUrl = null;
  const existingLeaves = new Set(
    manifest.pages.map((page) => page.leaf).filter((leaf) => typeof leaf === 'number'),
  );
  for (let spreadIndex = 0; spreadIndex < maxSpreads; spreadIndex += 1) {
    const absoluteSpreadIndex = manifest.spreads.length;
    const expectedStartLeaf = startLeaf + absoluteSpreadIndex * 2;
    const captured = await captureCurrentSpread(tab, outputDir, absoluteSpreadIndex, expectedStartLeaf);
    const currentUrl = captured.state.url;
    const newPages = captured.pages.filter((page) => page.leaf === null || !existingLeaves.has(page.leaf));
    for (const page of newPages) {
      if (typeof page.leaf === 'number') existingLeaves.add(page.leaf);
    }
    manifest.spreads.push({
      spreadIndex: absoluteSpreadIndex,
      url: currentUrl,
      pageCount: newPages.length,
      readerRect: captured.state.readerRect,
    });
    manifest.pages.push(...newPages);
    await writeManifest(manifestPath, manifest);

    if (currentUrl === previousUrl) break;
    previousUrl = currentUrl;

    await tab.cua.keypress({ keys: ['ArrowRight'] });
    await sleep(delayMs);

    const next = await currentVisibleBookImages(tab);
    if (next.url === currentUrl && spreadIndex + 1 < maxSpreads) {
      await sleep(delayMs);
      const retry = await currentVisibleBookImages(tab);
      if (retry.url === currentUrl) break;
    }
  }

  manifest.finishedAt = new Date().toISOString();
  manifest.pageCount = manifest.pages.length;
  manifest.spreadCount = manifest.spreads.length;

  await writeManifest(manifestPath, manifest);

  return {
    outputDir,
    manifestPath,
    pageCount: manifest.pageCount,
    spreadCount: manifest.spreadCount,
    firstPage: manifest.pages[0],
    lastPage: manifest.pages[manifest.pages.length - 1],
  };
}

export async function recaptureBookReaderSpreads(options = {}) {
  const tab = options.tab ?? globalThis.tab;
  if (!tab) throw new Error('No tab supplied. Claim or create an Archive.org tab first and pass { tab }.');

  if (!options.outputDir) throw new Error('recaptureBookReaderSpreads requires outputDir.');
  const outputDir = options.outputDir;
  const manifestPath = path.join(outputDir, 'manifest.json');
  const manifest = JSON.parse(await fs.readFile(manifestPath, 'utf8'));
  const startLeaf = manifest.startLeaf ?? options.startLeaf ?? 1;
  const spreadIndexes = options.spreadIndexes ?? [];
  const delayMs = options.delayMs ?? 5000;

  const existingBySpread = new Map();
  for (const page of manifest.pages) {
    const list = existingBySpread.get(page.spreadIndex) ?? [];
    list.push(page);
    existingBySpread.set(page.spreadIndex, list);
  }

  for (const spreadIndex of spreadIndexes) {
    const spread = manifest.spreads.find((item) => item.spreadIndex === spreadIndex);
    if (!spread) throw new Error(`No spread ${spreadIndex} in manifest.`);

    await tab.goto(spread.url);
    await tab.playwright.waitForLoadState({ state: 'domcontentloaded', timeoutMs: 20000 });
    await sleep(delayMs);

    const expectedStartLeaf = startLeaf + spreadIndex * 2;
    const captured = await captureCurrentSpread(tab, outputDir, spreadIndex, expectedStartLeaf);
    const oldPages = existingBySpread.get(spreadIndex) ?? [];
    const oldLeaves = new Set(oldPages.map((page) => page.leaf));

    manifest.pages = manifest.pages.filter((page) => page.spreadIndex !== spreadIndex);
    manifest.pages.push(...captured.pages);

    spread.url = captured.state.url;
    spread.pageCount = captured.pages.length;
    spread.readerRect = captured.state.readerRect;
    spread.recapturedAt = new Date().toISOString();
    spread.replacedLeaves = Array.from(oldLeaves).filter((leaf) => leaf !== null);

    await writeManifest(manifestPath, manifest);
  }

  manifest.pages.sort((a, b) => {
    const left = typeof a.leaf === 'number' ? a.leaf : a.spreadIndex * 2;
    const right = typeof b.leaf === 'number' ? b.leaf : b.spreadIndex * 2;
    return left - right;
  });
  manifest.finishedAt = new Date().toISOString();
  manifest.pageCount = manifest.pages.length;
  manifest.spreadCount = manifest.spreads.length;
  await writeManifest(manifestPath, manifest);

  return {
    outputDir,
    manifestPath,
    recapturedSpreadCount: spreadIndexes.length,
    pageCount: manifest.pageCount,
    remainingShortSpreads: manifest.spreads.filter((spread) => spread.pageCount < 2).map((spread) => spread.spreadIndex),
  };
}

async function writeManifest(manifestPath, manifest) {
  manifest.finishedAt = new Date().toISOString();
  manifest.pageCount = manifest.pages.length;
  manifest.spreadCount = manifest.spreads.length;
  await fs.writeFile(manifestPath, JSON.stringify(manifest, null, 2));
}

async function exists(filePath) {
  try {
    await fs.access(filePath);
    return true;
  } catch {
    return false;
  }
}
