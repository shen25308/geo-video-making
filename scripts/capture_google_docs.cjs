// Capture real, unmodified Google pages in the GitHub runner's Chrome.
// Only navigation, scrolling and pixel cropping are used; no content or CSS edits.
const fs = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require('playwright-core');

const targets = [
  { id: 'ai-requirements', url: 'https://developers.google.com/search/docs/appearance/ai-features?hl=zh-CN',
    heading: '出现在 AI 功能中的技术要求', paragraphs: 1, includeNotice: true },
  { id: 'url-inspection', url: 'https://support.google.com/webmasters/answer/9012289?hl=zh-Hans',
    heading: '网址检查工具', paragraphs: 1 }
];

(async () => {
  const folder = path.resolve('outputs/google-captures');
  await fs.mkdir(folder, { recursive: true });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 700, height: 1500 }, deviceScaleFactor: 2,
    locale: 'zh-CN', colorScheme: 'light' });
  const results = [];
  try {
    for (const target of targets) {
      const page = await context.newPage();
      const response = await page.goto(target.url, { waitUntil: 'networkidle', timeout: 60000 });
      if (!response || response.status() !== 200) throw new Error('Official page did not return HTTP 200');
      if (!['developers.google.com', 'support.google.com'].includes(new URL(page.url()).hostname)) {
        throw new Error('Official page redirected to an unexpected origin');
      }
      await page.evaluate(() => document.fonts.ready);
      await page.screenshot({ path: path.join(folder, target.id + '-context.png'), fullPage: true });
      const heading = page.getByRole('heading', { name: target.heading, exact: true }).first();
      await heading.waitFor({ state: 'visible', timeout: 15000 });
      await heading.evaluate(el => window.scrollTo(0, Math.max(0, window.scrollY + el.getBoundingClientRect().top - 260)));
      const region = await heading.evaluate((el, options) => {
        const paragraphs = [...document.querySelectorAll('p')].filter(p =>
          (el.compareDocumentPosition(p) & Node.DOCUMENT_POSITION_FOLLOWING) && p.innerText.trim()).slice(0, options.paragraphs);
        if (paragraphs.length !== options.paragraphs) throw new Error('Expected official paragraphs were not found');
        const elements = [el, ...paragraphs];
        if (options.includeNotice) {
          const notice = [...document.querySelectorAll('aside')].find(x =>
            (el.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING) && x.innerText.includes('并不表示 Google'));
          if (!notice) throw new Error('Official eligibility disclaimer not found');
          elements.push(notice);
        }
        const boxes = elements.map(x => x.getBoundingClientRect());
        const left = Math.max(0, Math.min(...boxes.map(b => b.left)) - 16);
        const right = Math.min(innerWidth, Math.max(...boxes.map(b => b.right)) + 16);
        const top = Math.max(0, boxes[0].top + scrollY - 12);
        const bottom = Math.max(...boxes.map(b => b.bottom + scrollY)) + 16;
        return { clip: { x: left, y: top, width: right - left, height: bottom - top },
                 text: elements.map(x => x.innerText).join('\n\n') };
      }, target);
      if (region.clip.height > 650 || region.clip.width < 400) throw new Error('Unexpected official-page layout: ' + JSON.stringify(region.clip));
      const filename = target.id + '.png';
      const bytes = await page.screenshot({ path: path.join(folder, filename), fullPage: true, clip: region.clip });
      results.push({ ...target, filename, actual_url: page.url(), title: await page.title(),
        captured_at: new Date().toISOString(), http_status: response.status(), css_clip: region.clip,
        page_text: region.text, sha256: crypto.createHash('sha256').update(bytes).digest('hex'), bytes: bytes.length,
        capture: 'Chrome page.screenshot; actual webpage pixels, no content or CSS edits' });
      await page.close();
    }
    await fs.writeFile(path.join(folder, 'provenance.json'), JSON.stringify(results, null, 2) + '\n');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
