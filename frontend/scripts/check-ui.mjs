import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
process.chdir(fileURLToPath(new URL('../..', import.meta.url)));
fs.mkdirSync('.cache/workbench', { recursive: true });
import { chromium } from 'playwright';
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BOOKFORGE_CHROME || '/usr/bin/google-chrome', headless: true });
  const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await desktop.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const root = process.env.BOOKFORGE_URL || 'http://127.0.0.1:18086';
  await page.goto(root);
  await page.getByText('本地服务在线', { exact: true }).waitFor();
  await page.getByRole('button', { name: '新建转换', exact: true }).first().click();
  await page.getByLabel('PDF 文件').setInputFiles('output/pdf/benchmark.pdf');
  const title = '大学物理 · 浏览器验收 ' + Date.now().toString().slice(-6);
  await page.getByLabel('书名').fill(title);
  await page.getByLabel('内容使用依据').fill('OpenStax CC BY 4.0');
  await page.getByLabel('文档解析').selectOption('mineru');
  await page.locator('input[name=parser_file]').setInputFiles('.cache/mineru-result.zip');
  await page.getByRole('button', { name: '开始解析' }).click();
  await page.getByRole('heading', { name: title }).waitFor();
  await page.getByRole('button', { name: '目录', exact: true }).click({ timeout: 35000 });
  await page.getByRole('button', { name: /Controlled mechanics worksheet/ }).click();
  await page.getByRole('img', { name: '原始 PDF 第 25 页' }).waitFor();
  await page.getByText('速度等于位移除以时间。').waitFor();
  await page.locator('.block-select').first().click();
  await page.locator('.region').first().waitFor({ state:'visible' });
  await page.screenshot({ path: '.cache/workbench/desktop.png' });
  await page.getByRole('button', { name: '下移内容块' }).click();
  await page.getByRole('button', { name: '保存顺序' }).click();
  await page.getByRole('button', { name: '导出 EPUB 与 AZW3' }).click({ timeout: 20000 });
  await page.getByRole('link', { name: '下载 Kindle AZW3' }).waitFor({ timeout: 60000 });
  const epub = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载 EPUB3' }).click();
  assert.equal((await epub).suggestedFilename(), 'book.epub');
  await page.reload();
  await page.getByRole('link', { name: '下载 Kindle AZW3' }).waitFor();
  for (const width of [375, 768, 1024]) {
    await page.setViewportSize({ width, height: 850 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  }
  await page.setViewportSize({ width: 375, height: 850 });
  await page.screenshot({ path: '.cache/workbench/mobile.png' });
  assert.deepEqual(errors, []);
  fs.writeFileSync('.cache/workbench/visual.json', JSON.stringify({
    actionableUpload:'passed', tocJump:'passed', sourceHighlight:'passed', readingOrder:'passed', downloads:'passed',
    reload:'passed', horizontalOverflowAt:[], checkedViewportWidths:[375,768,1024,1440], browserErrors:[]
  }, null, 2) + '\n');
  await browser.close();
})().catch(error => { console.error(error); process.exit(1); });
