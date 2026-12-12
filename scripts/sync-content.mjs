import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { loadVimeoImport, synchronizeVimeoImport } from './render-vimeo-import.mjs';
import { synchronizeVisiblePrices } from './render-pricing.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = file => readFileSync(path.join(root, file), 'utf8');
const data = JSON.parse(read('content/site-data.json'));
const method = JSON.parse(read('content/comparison-method.json'));
const footerTemplate = read('components/footer.html').trimEnd();
const vimeo = loadVimeoImport(path.join(root, 'content/vimeo-import.json'));
const writeMode = process.argv.includes('--write');
if (process.argv.some(arg => arg.startsWith('--') && !['--write', '--check'].includes(arg)) || (writeMode && process.argv.includes('--check'))) throw new Error('Use --write or --check');
const htmlEscape = value => String(value).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
const jsonString = value => JSON.stringify(value).replace(/</g, '\\u003c').replace(/>/g, '\\u003e').replace(/&/g, '\\u0026');
const escapeRE = value => String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const text = value => String(value).replace(/<br\s*\/?\s*>/gi, ' ').replace(/<[^>]*>/g, '').replace(/&#(x[\da-f]+|\d+);/gi, (_, code) => String.fromCodePoint(code[0].toLowerCase() === 'x' ? parseInt(code.slice(1), 16) : Number(code))).replace(/&(amp|quot|apos|lt|gt|nbsp);/g, (_, key) => ({ amp: '&', quot: '"', apos: "'", lt: '<', gt: '>', nbsp: ' ' }[key])).replace(/\s+/g, ' ').trim();
const date = value => /^\d{4}-\d{2}-\d{2}$/.test(value || '') ? value : null;
const newest = (...values) => values.map(date).filter(Boolean).sort().at(-1);
const dateLabel = value => new Date(`${value}T00:00:00Z`).toLocaleDateString('ja-JP', { timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric' });
const timeTag = value => `<time datetime="${htmlEscape(value)}">${dateLabel(value)}</time>`;
const requiredReplace = (source, pattern, replacement, label) => {
  if (!pattern.test(source)) throw new Error(`未検出: ${label}`);
  return source.replace(pattern, replacement);
};

// Hide both automation-owned sections before touching any HTML or JSON. Restore the exact bytes.
function protectAutomation(source) {
  const blocks = [];
  const html = source.replace(/<!-- AI-SEO-AUTO(-SCHEMA)?-START -->[\s\S]*?<!-- AI-SEO-AUTO\1-END -->/g, block => {
    const token = `<!-- SHARED-CONTENT-PROTECTED:${blocks.length} -->`;
    if (source.includes(token)) throw new Error('Reserved protection marker already exists');
    blocks.push({ token, block });
    return token;
  });
  return { html, restore: rendered => blocks.reduce((out, { token, block }) => {
    if (out.split(token).length !== 2) throw new Error('Protected automation block was moved or removed');
    return out.replace(token, () => block);
  }, rendered) };
}

// A small JSON syntax tree retains source spans. Only selected property-value spans are edited;
// author/reviewedBy/publisher/founder/Person and all unrelated properties retain their raw bytes.
function parseSpans(source) {
  let at = 0;
  const ws = () => { while (/\s/.test(source[at] || '') && at < source.length) at++; };
  const string = () => {
    const start = at++;
    while (at < source.length) { if (source[at] === '\\') at += 2; else if (source[at++] === '"') return { start, end: at, value: JSON.parse(source.slice(start, at)) }; }
    throw new Error('Unterminated JSON string');
  };
  const parse = () => {
    ws(); const start = at;
    if (source[at] === '"') return string();
    if (source[at] === '{') {
      at++; ws(); const properties = new Map();
      while (source[at] !== '}') {
        const key = string(); ws(); if (source[at++] !== ':') throw new Error('Invalid JSON property');
        const node = parse(); properties.set(key.value, node); ws();
        if (source[at] === '}') break;
        if (source[at++] !== ',') throw new Error('Invalid JSON object'); ws();
      }
      at++; return { start, end: at, properties, value: JSON.parse(source.slice(start, at)) };
    }
    if (source[at] === '[') {
      at++; ws(); const elements = [];
      while (source[at] !== ']') { elements.push(parse()); ws(); if (source[at] === ']') break; if (source[at++] !== ',') throw new Error('Invalid JSON array'); }
      at++; return { start, end: at, elements, value: JSON.parse(source.slice(start, at)) };
    }
    while (at < source.length && !/[\s,}\]]/.test(source[at])) at++;
    return { start, end: at, value: JSON.parse(source.slice(start, at)) };
  };
  const node = parse(); ws(); if (at !== source.length) throw new Error('Trailing JSON data'); return node;
}
const prop = (node, key) => node.properties?.get(key);
const hasType = (node, ...types) => types.some(type => [node.value?.['@type']].flat().includes(type));
function pageNodes(node) {
  if (node.elements) return node.elements.flatMap(pageNodes);
  const graph = (prop(node, '@graph')?.elements || []).flatMap(pageNodes);
  const mainPage = prop(node, 'mainEntityOfPage');
  return [node, ...graph, ...(mainPage?.properties ? pageNodes(mainPage) : [])];
}
const ldPattern = /(<script\b[^>]*\btype=["']application\/ld\+json["'][^>]*>)([\s\S]*?)(<\/script>)/gi;
function existingPageDate(html) {
  const dates = [];
  for (const match of html.matchAll(ldPattern)) {
    for (const node of pageNodes(parseSpans(match[2]))) {
      if (hasType(node, 'Article', 'BlogPosting', 'TechArticle', 'WebPage', 'CollectionPage')) dates.push(node.value.dateModified);
    }
  }
  return newest(...dates);
}
const pricingContext = vm.createContext({});
vm.runInContext(read('pricing-data.js'), pricingContext, { timeout: 1000 });
const pricing = pricingContext.GumletPricing?.data;
if (!pricing?.plans) throw new Error('pricing-data.js did not expose GumletPricing.data');

function synchronizeJSON(html, page, updatedAt, headline) {
  let mainFaqs = 0;
  html = html.replace(ldPattern, (script, open, source, close) => {
    const tree = parseSpans(source); const edits = [];
    const set = (node, key, value) => {
      const target = prop(node, key);
      if (target && value !== undefined && value !== null && target.value !== value) edits.push({ start: target.start, end: target.end, value: jsonString(value) });
    };
    for (const node of pageNodes(tree)) {
      if (String(node.value?.['@id'] || '').includes('ai-seo-auto')) continue;
      if (hasType(node, 'WebSite', 'WebPage', 'CollectionPage')) { set(node, 'name', page.title); set(node, 'description', page.description); }
      if (hasType(node, 'Article', 'BlogPosting', 'TechArticle')) { set(node, 'headline', headline); set(node, 'description', page.description); }
      if (hasType(node, 'Article', 'BlogPosting', 'TechArticle', 'WebPage', 'CollectionPage')) {
        set(node, 'dateModified', updatedAt);
        if (page.publishedAt) set(node, 'datePublished', page.publishedAt);
      }
      if (hasType(node, 'FAQPage')) {
        const target = prop(node, 'mainEntity');
        if (!target) throw new Error(`${page.file}: main FAQ has no mainEntity`);
        mainFaqs++;
        const faq = page.faqs.filter(row => row.structured).map(row => ({ '@type': 'Question', name: row.question, acceptedAnswer: { '@type': 'Answer', text: row.answer } }));
        if (JSON.stringify(target.value) !== JSON.stringify(faq)) edits.push({ start: target.start, end: target.end, value: jsonString(faq) });
      }
      if (page.path === '/pricing/' && hasType(node, 'SoftwareApplication')) {
        const offers = prop(node, 'offers');
        for (const offer of offers?.elements || (offers ? [offers] : [])) {
          const plan = Object.keys(pricing.plans).find(name => new RegExp(`^${escapeRE(name)}(?:\\s|$)`).test(offer.value.name || ''));
          if (plan && hasType(offer, 'Offer')) {
            const price = prop(offer, 'price');
            if (price) set(offer, 'price', typeof price.value === 'number' ? pricing.plans[plan].annualMonthlyUSD : String(pricing.plans[plan].annualMonthlyUSD));
          }
        }
      }
    }
    edits.sort((a, b) => b.start - a.start);
    let next = source; let lastStart = source.length;
    for (const edit of edits) { if (edit.end > lastStart) throw new Error('Overlapping JSON edit'); next = next.slice(0, edit.start) + edit.value + next.slice(edit.end); lastStart = edit.start; }
    JSON.parse(next);
    return open + next + close;
  });
  if (page.faqs.some(row => row.structured) && mainFaqs !== 1) throw new Error(`${page.file}: expected exactly one regular FAQPage, found ${mainFaqs}`);
  return html;
}

function synchronizeFAQs(html, page) {
  const rows = new Map(page.faqs.map(row => [text(row.question), row]));
  const seen = new Map();
  const record = question => seen.set(question, (seen.get(question) || 0) + 1);
  html = html.replace(/<details\b[^>]*>[\s\S]*?<\/details>/gi, block => {
    const question = block.match(/<summary\b[^>]*>([\s\S]*?)<\/summary>/i);
    const row = question && rows.get(text(question[1]));
    if (!row) return block;
    record(text(row.question));
    return block.replace(/(<summary\b[^>]*>)[\s\S]*?(<\/summary>)/i, (_, a, b) => a + htmlEscape(row.question) + b).replace(/(<p\b[^>]*>)[\s\S]*?(<\/p>)/i, (_, a, b) => a + htmlEscape(row.answer) + b);
  });
  // The embed guide's existing visible FAQs use headings, not details. Keep that layout.
  if (page.path === '/guide/embed/') {
    html = html.replace(/(<h3\b[^>]*>)([\s\S]*?)(<\/h3>\s*<p\b[^>]*>)([\s\S]*?)(<\/p>)/gi, (block, a, q, b, answer, c) => {
      const row = rows.get(text(q)); if (!row) return block; record(text(row.question));
      return a + htmlEscape(row.question) + b + htmlEscape(row.answer) + c;
    });
  }
  for (const row of page.faqs) if (seen.get(text(row.question)) !== 1) throw new Error(`${page.file}: regular visible FAQ missing/duplicated: ${row.question}`);
  return html;
}

function synchronizeDates(html, page, updatedAt) {
  const updateTimes = block => block
    .replace(/(公開：\s*)<time\b[^>]*>[\s\S]*?<\/time>/g, (_, label) => label + timeTag(page.publishedAt))
    .replace(/(最終更新：\s*)<time\b[^>]*>[\s\S]*?<\/time>/g, (_, label) => label + timeTag(updatedAt));
  if (page.publishedAt && updatedAt) {
    // Keep all author/signature bytes in existing metadata paragraphs and only change their times.
    html = html.replace(/<p\b[^>]*>[\s\S]*?<\/p>/gi, block => /^<p\b[^>]*>\s*公開：/.test(block) ? updateTimes(block) : block);
    html = html.replace(/<(dl|p|div)\b[^>]*class=["'][^"']*\b(?:operator-meta|article-meta)\b[^"']*["'][^>]*>[\s\S]*?<\/\1>/gi, block => {
      let next = updateTimes(block);
      next = next.replace(/(<dt>公開日<\/dt>\s*<dd>)<time\b[^>]*>[\s\S]*?<\/time>/, (_, label) => label + timeTag(page.publishedAt));
      next = next.replace(/(<dt>最終更新日<\/dt>\s*<dd>)<time\b[^>]*>[\s\S]*?<\/time>/, (_, label) => label + timeTag(updatedAt));
      return next;
    });
  }
  if (!page.showDates || !page.publishedAt || !updatedAt) return html;
  // Remove only the newly inserted author-free date-only paragraphs, not arbitrary small notes.
  html = html.replace(/<p\b[^>]*>\s*公開：\s*<time\b[^>]*>[^<]*<\/time>\s*／\s*最終更新：\s*<time\b[^>]*>[^<]*<\/time>\s*<\/p>/g, '');
  const paragraph = `<p class="page-dates small-note" data-source="content/site-data.json">公開：${timeTag(page.publishedAt)} ／ 最終更新：${timeTag(updatedAt)}</p>`;
  // Place immediately after the main hero H1. Do not edit the H1 or insert in a table/callout.
  return requiredReplace(html, /<h1\b[^>]*>[\s\S]*?<\/h1>/i, h1 => h1 + paragraph, `${page.file} main H1 for dates`);
}

function renderComparison() {
  const labels = { storage: '保存量', bandwidth: '配信量・換算', fx: '為替', quality: '画質', billingPeriod: '課金周期', tax: '税・手数料', exclusions: '除外費用', drmDifference: '保護機能の差' };
  return `<aside class="callout comparison-method" data-shared-comparison="true" data-source="content/comparison-method.json" data-independent-measurement="${method.independentMeasurement}" aria-labelledby="comparison-method-title"><h2 id="comparison-method-title">比較方法・共通の前提</h2><p>${htmlEscape(method.purpose)}</p><p><strong>対象用途：</strong>${htmlEscape(method.targetUse)}</p><ul class="article-list">${method.chosenServices.map(row => `<li><strong>${htmlEscape(row.name)}</strong>：${htmlEscape(row.reason)}</li>`).join('')}</ul><dl>${Object.entries(method.assumptions).map(([key, value]) => `<dt>${htmlEscape(labels[key] || key)}</dt><dd>${htmlEscape(Array.isArray(value) ? value.join('、') : value)}</dd>`).join('')}</dl><p>一次資料の確認日：<time datetime="${htmlEscape(method.sourcesCheckedAt)}">${htmlEscape(method.sourcesCheckedAt)}</time>（記事更新日とは別）。独自実測：${method.independentMeasurement ? 'あり' : 'なし'}。</p><ul class="article-list">${method.sources.map(url => `<li><a class="inline-link" data-comparison-source="true" href="${htmlEscape(url)}" target="_blank" rel="noopener noreferrer">${htmlEscape(url)}</a></li>`).join('')}</ul><p>${htmlEscape(method.measurementNote)}</p><p class="offer-note">${htmlEscape(method.affiliateDisclosure)}</p><h3>独自検証に必要な資料（提供待ち）</h3><ul class="article-list">${method.materialsPending.map(value => `<li>${htmlEscape(value)}</li>`).join('')}</ul></aside>`;
}
function synchronizeComparison(html, page) {
  if (!['/pricing/', '/vimeo-alternative/', '/articles/gumlet-vs-cloudflare-stream-aws-comparison'].includes(page.path)) return html;
  const start = '<!-- SHARED-COMPARISON-START -->'; const end = '<!-- SHARED-COMPARISON-END -->';
  const block = start + '\n<div class="container">' + renderComparison() + '</div>\n' + end;
  if (html.includes(start)) return requiredReplace(html, /<!-- SHARED-COMPARISON-START -->[\s\S]*?<!-- SHARED-COMPARISON-END -->/, () => block, `${page.file} comparison markers`);
  return requiredReplace(html, /<\/main>/i, close => block + close, `${page.file} main end`);
}
function synchronizeFooter(html, page) {
  const current = html.match(/<footer\b[^>]*>[\s\S]*?<\/footer>/i)?.[0];
  if (!current) throw new Error(`${page.file}: footer missing`);
  // Capture from the CURRENT complete file on every render, so other editors' changes survive.
  const brand = current.match(/<a\b[^>]*class=["']brand["'][^>]*>[\s\S]*?<\/a>/i)?.[0] || page.footerBrand;
  const cta = current.match(/<div\b[^>]*class=["']footer-cta["'][^>]*>([\s\S]*?)<\/div>/i)?.[1] ?? page.footerCTAraw;
  if (!brand || !cta || !/fpr=daisuke-okamoto-0d1593/.test(cta)) throw new Error(`${page.file}: preserved footer brand/affiliate CTA missing`);
  const values = { BRAND: brand, AFFILIATE_CTA: cta, COMPANY: htmlEscape(data.links.company), PRIVACY: htmlEscape(data.links.privacy), TERMS: htmlEscape(data.links.terms), CONTACT: htmlEscape(data.links.contact) };
  const footer = footerTemplate.replace(/\{\{([A-Z_]+)\}\}/g, (_, key) => { if (!(key in values)) throw new Error(`Unknown footer placeholder: ${key}`); return values[key]; });
  return html.replace(current, () => footer);
}

const sitemapFile = 'sitemap.xml';
const sitemapSource = existsSync(path.join(root, sitemapFile)) ? read(sitemapFile) : '';
const sitemapDates = new Map([...sitemapSource.matchAll(/<url>\s*<loc>([^<]+)<\/loc>\s*<lastmod>([^<]+)<\/lastmod>/g)].map(match => [match[1], match[2]]));
export function renderPage(original, page, { promoteSitemap = true } = {}) {
  const protectedHTML = protectAutomation(original); let html = protectedHTML.html;
  const canonical = `https://site-speedup.com${page.path}`;
  const contentDate = newest(page.updatedAt, existingPageDate(html));
  const hasAutomation = /<!-- AI-SEO-AUTO(?:-SCHEMA)?-START -->/.test(original);
  const sitemapDate = newest(contentDate, sitemapDates.get(canonical));
  // Source check accepts the optimizer's target-only sitemap update. Build/write render the
  // newer date into both visible times and page JSON-LD without changing protected blocks.
  const updatedAt = promoteSitemap || !hasAutomation ? sitemapDate : contentDate;
  const headline = text(html.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i)?.[1] || page.title);
  html = requiredReplace(html, /<title>[^<]*<\/title>/, () => `<title>${htmlEscape(page.title)}</title>`, `${page.file} title`);
  html = requiredReplace(html, /(<meta\s+name=["']description["']\s+content=["'])[^"']*(["'])/i, (_, a, b) => a + htmlEscape(page.description) + b, `${page.file} description`);
  html = html.replace(/<meta\b[^>]*>/gi, tag => {
    if (/\b(?:property|name)=["'](?:og:title|twitter:title)["']/i.test(tag)) return tag.replace(/(\bcontent=["'])[^"']*(["'])/i, (_, a, b) => a + htmlEscape(page.title) + b);
    if (/\b(?:property|name)=["'](?:og:description|twitter:description)["']/i.test(tag)) return tag.replace(/(\bcontent=["'])[^"']*(["'])/i, (_, a, b) => a + htmlEscape(page.description) + b);
    return tag;
  });
  html = synchronizeJSON(html, page, updatedAt, headline);
  html = synchronizeFAQs(html, page);
  html = synchronizeDates(html, page, updatedAt);
  html = synchronizeComparison(html, page);
  html = synchronizeVisiblePrices(html, pricing);
  if (['/guide/vimeo-migration/', '/articles/vimeo-to-gumlet-migration-guide'].includes(page.path)) html = synchronizeVimeoImport(html, vimeo);
  html = synchronizeFooter(html, page);
  html = protectedHTML.restore(html);
  for (const match of html.matchAll(ldPattern)) JSON.parse(match[2]);
  return html;
}

export function renderSitePage(original, file) {
  const page = data.pages.find(row => row.file === file);
  return page ? renderPage(original, page) : original;
}

export function synchronizeSite() {
const changed = []; const outputs = []; const effectiveDates = new Map();
for (const page of data.pages) {
  const original = read(page.file);
  const canonical = `https://site-speedup.com${page.path}`;
  effectiveDates.set(canonical, newest(page.updatedAt, existingPageDate(protectAutomation(original).html), sitemapDates.get(canonical)));
  const html = renderPage(original, page, { promoteSitemap: writeMode });
  if (html !== original) { changed.push(page.file); outputs.push([page.file, original, html]); }
}
let sitemap = sitemapSource;
for (const page of data.pages) {
  const canonical = `https://site-speedup.com${page.path}`;
  sitemap = sitemap.replace(new RegExp(`(<loc>${escapeRE(canonical)}<\\/loc>\\s*<lastmod>)[^<]+(<\\/lastmod>)`), (_, a, b) => a + effectiveDates.get(canonical) + b);
}
if (sitemap !== sitemapSource) { changed.push(sitemapFile); outputs.push([sitemapFile, sitemapSource, sitemap]); }
// Validate every output before writing any file, and refuse to overwrite concurrent body edits.
if (writeMode) {
  for (const [file, original] of outputs) if (read(file) !== original) throw new Error(`Concurrent edit detected: ${file}; rerun with current files`);
  for (const [file, , rendered] of outputs) writeFileSync(path.join(root, file), rendered);
}
console.log(`${writeMode ? '同期書き込み' : '同期チェック'}: ${changed.length ? changed.join(', ') : '差分なし'}`);
if (!writeMode && changed.length) process.exitCode = 1;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) synchronizeSite();
