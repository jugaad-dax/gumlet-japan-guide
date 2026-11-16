import { mkdirSync, rmSync, copyFileSync, statSync } from 'node:fs';

import { fileURLToPath } from 'node:url';

import path from 'node:path';



const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const out = path.join(root, 'dist');

const files = ['index.html', 'styles.css', 'script.js', 'pricing-data.js', 'calculator.js', '_headers', '_redirects', 'favicon.svg', 'og-image.svg', 'og-image.png', 'assets/og-image.png', 'assets/gumlet-image-delivery.webp', 'assets/gumlet-video-api.webp', 'llms.txt', 'robots.txt', 'sitemap.xml'];

const pages = ['articles/wordpress-video-speed-optimization.html', 'articles/gumlet-vs-cloudflare-stream-aws-comparison.html', 'articles/online-course-video-drm-protection.html', 'articles/vimeo-domain-restriction-security.html', 'articles/vimeo-to-gumlet-migration-guide.html', 'articles/vimeo-bandwidth-overage-guide.html', 'coupler-io-supermetrics-alternative/index.html', 'scrapingbee-python-api-guide/index.html', 'vimeo-alternative/index.html', 'pricing/index.html', 'guide/index.html', 'guide/embed/index.html', 'guide/paid-plan/index.html', 'guide/vimeo-migration/index.html'];

rmSync(out, { recursive: true, force: true });

mkdirSync(out, { recursive: true });

for (const file of [...files, ...pages]) {
  
  const destination = path.join(out, file);
  
  mkdirSync(path.dirname(destination), { recursive: true });
  
  copyFileSync(path.join(root, file), destination);
  
}

const built = [...files, ...pages];

console.log(`Static build complete: ${built.length} files in dist/ (${built.reduce((sum, file) => sum + statSync(path.join(out, file)).size, 0)} bytes).`);


