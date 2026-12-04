// Run against a directory of exported pN.xhtml files, book.css and assets/.
import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { chromium } from '../frontend/node_modules/playwright/index.mjs';

const [directory, output] = process.argv.slice(2);
const files = (await fs.readdir(directory)).filter(name => /^p\d+\.xhtml$/.test(name))
  .sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
if (!files.length) throw new Error('No exported XHTML pages found');
const browser = await chromium.launch({executablePath: process.env.CHROME_BIN || '/usr/bin/google-chrome'});
const records = [];
try {
  for (const width of [344, 635]) {
    let next = 0;
    await Promise.all(Array.from({ length: 4 }, async () => {
      const page = await browser.newPage({viewport: {width, height: 900}});
      while (next < files.length) {
        const file = files[next++];
        await page.goto(pathToFileURL(path.resolve(directory, file)).href);
        const number = Number(file.slice(1, -6));
        const metrics = await page.evaluate(async number => {
          if (!document.getElementById('page-' + number)) throw new Error('Missing page anchor ' + number);
          document.documentElement.style.fontSize = '13px';
          const broken = [];
          for (const img of document.images) {
            try { await img.decode(); } catch { broken.push(img.closest('figure')?.id); }
          }
          const narrow = [...document.querySelectorAll('.page-lane')].flatMap(lane => {
            const paragraph = [...lane.querySelectorAll('p')].find(p => p.textContent.trim().length >= 35);
            return paragraph && lane.clientWidth < 5 * parseFloat(getComputedStyle(paragraph).fontSize) ? [paragraph.id] : [];
          });
          return {overflow: document.documentElement.scrollWidth - innerWidth, broken, narrow,
                  textColumns: document.querySelectorAll('.text-columns').length,
                  figures: document.images.length};
        }, number);
        records.push({page: number, width, ...metrics});
      }
      await page.close();
    }));
  }
} finally { await browser.close(); }
records.sort((a,b) => a.width-b.width || a.page-b.page);
await fs.writeFile(output, JSON.stringify(records));
for (const width of [344,635]) {
  const rows=records.filter(r=>r.width===width);
  console.log({width, pages:rows.length, overflow:rows.filter(r=>r.overflow>1).map(r=>r.page),
    broken:rows.filter(r=>r.broken.length).map(r=>r.page), narrow:rows.filter(r=>r.narrow.length).map(r=>r.page)});
}
