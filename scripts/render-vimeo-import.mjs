import { readFileSync } from 'node:fs';

const escapeHtml = value => String(value).replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));

export const markerStart = key => `<!-- VIMEO-IMPORT-FACTS-START:${key} -->`;
export const markerEnd = key => `<!-- VIMEO-IMPORT-FACTS-END:${key} -->`;

export function renderVimeoImportBlocks(data) {
  const source = `<p class="small-note" data-vimeo-import-source="true">一次資料：<a class="inline-link" href="${escapeHtml(data.source.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(data.source.title)}</a> ／ 仕様確認日：<time datetime="${escapeHtml(data.source.checkedAt)}">${escapeHtml(data.source.checkedAt)}</time></p>`;
  const requirements = `<ul class="check-list">${data.requirements.map(row => `<li><strong>${escapeHtml(row.label)}</strong>：${escapeHtml(row.text)}</li>`).join('')}</ul>\n${source}\n<p>${escapeHtml(data.source.scope)}</p>`;
  const table = `<div class="table-scroll" tabindex="0" role="region" aria-label="${escapeHtml(data.table.caption)}"><table class="comparison-table article-table"><caption>${escapeHtml(data.table.caption)}</caption><thead><tr>${data.table.columns.map(col => `<th scope="col">${escapeHtml(col)}</th>`).join('')}</tr></thead><tbody>${data.items.map(row => `<tr data-vimeo-import-item="${escapeHtml(row.id)}"><th scope="row">${escapeHtml(row.label)}</th><td>${escapeHtml(row.description)}</td><td>${escapeHtml(row.verification)}</td></tr>`).join('')}</tbody></table></div>\n${source}\n<p>${escapeHtml(data.source.scope)}</p>`;
  const acceptance = `<div class="implementation-card" data-vimeo-import-acceptance="${escapeHtml(data.acceptance.verificationStatus)}"><h3>${escapeHtml(data.acceptance.heading)}</h3><p>${escapeHtml(data.acceptance.intro)}</p><ol class="article-list">${data.acceptance.steps.map(step => `<li>${escapeHtml(step)}</li>`).join('')}</ol><p>${escapeHtml(data.acceptance.closing)}</p></div>`;
  const embed = `<p>${escapeHtml(data.embed.text)}</p><p>${escapeHtml(data.embed.caution)}</p>`;
  return { requirements, table, acceptance, embed };
}

// Pass the parsed content/vimeo-import.json and page HTML from the parent build.
// This renders static HTML: no browser-side fetch or JS is needed.
export function synchronizeVimeoImport(html, data) {
  for (const [key, content] of Object.entries(renderVimeoImportBlocks(data))) {
    const start = markerStart(key);
    const end = markerEnd(key);
    const startAt = html.indexOf(start);
    if (startAt === -1) continue;
    if (html.indexOf(start, startAt + start.length) !== -1) throw new Error(`Duplicate Vimeo marker: ${key}`);
    const endAt = html.indexOf(end, startAt + start.length);
    if (endAt === -1) throw new Error(`Missing Vimeo end marker: ${key}`);
    html = html.slice(0, startAt + start.length) + '\n' + content + '\n' + html.slice(endAt);
  }
  return html;
}

export function loadVimeoImport(filePath) {
  return JSON.parse(readFileSync(filePath, 'utf8'));
}
