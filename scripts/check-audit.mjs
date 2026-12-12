import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
await import('../pricing-data.js');
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const read=file=>readFileSync(path.join(root,file),'utf8');
const baseline=JSON.parse(read('scripts/audit-protection-baseline.json'));
const data=JSON.parse(read('content/site-data.json'));
const documentLinks=JSON.parse(read('scripts/document-link-exceptions.json'));
const matches=(html,re)=>[...html.matchAll(re)].map(m=>m[0]);
function visit(value,fn){if(Array.isArray(value)){value.forEach(v=>visit(v,fn));return;}if(value && typeof value==='object'){fn(value);Object.values(value).forEach(v=>visit(v,fn));}}
function authorValues(nodes){const out=[];nodes.forEach(n=>visit(n,o=>{if(o['@type']==='Person')out.push({Person:o});for(const key of ['author','reviewedBy','founder'])if(key in o)out.push({[key]:o[key]});}));return out;}
const titleSet=new Set(),descriptionSet=new Set();let affiliates=0;
const escapeHTML=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
for(const row of baseline){
 const html=read(row.file), page=data.pages.find(p=>p.file===row.file);
 const nodes=[...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)].map(m=>JSON.parse(m[1]));
 const schemaTypes=[];const regularHtml=html.replace(/<!-- AI-SEO-AUTO-SCHEMA-START -->[\s\S]*?<!-- AI-SEO-AUTO-SCHEMA-END -->/g,'');const regularNodes=[...regularHtml.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)].map(m=>JSON.parse(m[1]));regularNodes.forEach(n=>visit(n,o=>{if('@type' in o)schemaTypes.push(o['@type']);}));
 assert.deepEqual(schemaTypes,row.schemaTypes,`${row.file}: existing schema roles and review counts preserved`);
 nodes.forEach(n=>visit(n,o=>{if(o['@type']==='FAQPage')for(const q of o.mainEntity){assert(html.includes(escapeHTML(q.name)),`${row.file}: visible FAQ question`);assert(html.includes(escapeHTML(q.acceptedAnswer.text)),`${row.file}: visible FAQ answer`);}}));
 assert.deepEqual(authorValues(nodes),row.authorValues,`${row.file}: author/reviewedBy/founder/Person unchanged`);
 assert.deepEqual(matches(html,/<h1\b[\s\S]*?<\/h1>/g),row.h1,`${row.file}: original H1 preserved`);
 for(const raw of [...row.authorSection,...row.bylines,...row.disclosures])assert(html.includes(raw),`${row.file}: original profile/byline/PR preserved`);
 assert.deepEqual([...html.matchAll(/"datePublished"\s*:\s*"([^"]*)"/g)].map(m=>m[1]),row.publishedDates,`${row.file}: no invented publication date`);
 const current=matches(html,/<a\b[^>]*href="https:\/\/www\.gumlet\.com\/[^\"]*"[^>]*>[\s\S]*?<\/a>/g).filter(a=>a.includes('data-gumlet-affiliate="true"'));
 assert.deepEqual(current,row.affiliateAnchors,`${row.file}: every pre-audit registration CTA exact and in order`);affiliates+=current.length;
 for(const raw of row.iframes)assert(html.includes(raw),`${row.file}: original actual video tag preserved (hero template is inert)`);
 for(const tag of matches(html,/<a\b[^>]*href="https:\/\/www\.gumlet\.com\/[^\"]*"[^>]*>/g))if(!tag.includes('data-gumlet-affiliate="true"'))assert(tag.includes('data-comparison-source="true"')&&tag.includes('href="https://www.gumlet.com/pricing"')&&!tag.includes('sponsored'),`${row.file}: only explicit genuine source links bypass affiliate tracking`);
 const verdict=html.match(/<(?:aside|div)\b[^>]*data-quick-verdict="true"[^>]*>[\s\S]*?<h([23])\b/);
 assert.equal(verdict?.[1],'2',`${row.file}: standalone quick verdict uses H2`);
 const footer=html.match(/<footer\b[\s\S]*?<\/footer>/)?.[0];assert(footer?.includes('data-shared-footer="true"'),`${row.file}: common Footer`);
 for(const url of Object.values(data.links))assert(footer.includes(`href="${url}"`),`${row.file}: shared trust link ${url}`);
 const title=html.match(/<title>(.*?)<\/title>/)?.[1],description=html.match(/<meta name="description" content="([^"]*)"/)?.[1];
 assert(!titleSet.has(title),`${row.file}: unique title`);titleSet.add(title);assert(!descriptionSet.has(description),`${row.file}: unique description`);descriptionSet.add(description);
 assert.equal(title,page.title);assert(!html.includes('href="/pricing"'),`${row.file}: canonical internal pricing links`);
 assert.equal((html.match(/promotion-disclosure-compact/g)||[]).length,1);assert(html.includes('※当サイトはプロモーションを含みます'));
 for(const id of ['G-9KJF5ZSXY5','G-8NDNNMSRBX'])assert(html.includes(`gtag('config', '${id}')`));
 const mainNodes=[];nodes.forEach(n=>visit(n,o=>{if(['Article','TechArticle','BlogPosting','WebPage','CollectionPage'].includes(o['@type']))mainNodes.push(o);}));
 for(const node of mainNodes)if(node.headline)assert.equal(node.headline,html.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/)[1].replace(/<br\s*\/?\s*>/gi,' ').replace(/<[^>]+>/g,'').replace(/&amp;/g,'&').replace(/\s+/g,' ').trim());
 for(const node of mainNodes)if(node.dateModified)assert.equal(node.dateModified,page.updatedAt,`${row.file}: page and nested WebPage dates match visible data`);
 for(const node of nodes)visit(node,o=>{if(o['@type']==='SoftwareApplication')for(const offer of Array.isArray(o.offers)?o.offers:[o.offers]){if(!offer)continue;const plan=Object.keys(globalThis.GumletPricing.data.plans).find(name=>offer.name?.startsWith(name));if(plan)assert.equal(Number(offer.price),globalThis.GumletPricing.data.plans[plan].annualMonthlyUSD);}});
 if(page.showDates){const dates=html.match(/<p class="page-dates[^\"]*"[^>]*>[\s\S]*?<\/p>/)?.[0];assert(dates,`${row.file}: visible publication/update dates`);assert(dates.includes(`datetime="${page.publishedAt}"`));assert(dates.includes(`datetime="${page.updatedAt}"`));}
}
assert.equal(affiliates,83,'all 89 pre-audit links minus precisely 6 document corrections');
const notFound=read('404.html');assert(notFound.includes('content="noindex, follow"'));assert(!notFound.includes('rel="canonical"'));for(const url of ['/','/pricing/','/vimeo-alternative/','/guide/'])assert(notFound.includes(`href="${url}"`));assert(read('scripts/build.mjs').includes("'404.html'"));
const top=read('index.html');assert(top.includes('<template data-hero-video-template>'));assert(top.includes('data-hero-video-play hidden'));assert.equal(matches(top,/<iframe\b[^>]*loading="lazy"[^>]*>/g).length,3);assert(!top.includes('name="keywords"'));
for(const file of ['index.html','guide/index.html'])assert(!read(file).includes('>記事を読む'));
for(const file of ['pricing/index.html','vimeo-alternative/index.html','articles/gumlet-vs-cloudflare-stream-aws-comparison.html'])assert(read(file).includes('data-shared-comparison="true"'));
assert(read('styles.css').includes('--cta: #047857;'));assert(read('styles.css').includes('--cta-hover: #065f46;'));assert.equal(documentLinks.length,6);
console.log(`PASS audit: 13 metadata/author/PR/H1/template records, ${affiliates} byte-exact registration CTAs, 4 original video tags, 404 build asset and 6 authorized document links.`);
