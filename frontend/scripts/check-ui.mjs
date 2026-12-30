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
  const comparison = page.locator('#compare-page-25');
  const checkPaneAlignment = async () => {
    const boxes = await comparison.locator('.review-grid').evaluate(grid => {
      const edges = element => {
        const {top, bottom} = element.getBoundingClientRect();
        return [top, bottom];
      };
      return Array.from(grid.children, panel => {
        const paper = panel.querySelector('.page-paper[aria-current], .inspect-panel .page-paper:not([data-page])');
        assertNoInnerScroll(paper);
        const pane = panel.querySelector('.panel-body');
        if (getComputedStyle(pane).overflowY !== 'auto') throw new Error('Missing independent pane scroll');
        return [...edges(panel), pane.getBoundingClientRect().top];
      });

      function assertNoInnerScroll(element) {
        if (element.scrollHeight > element.clientHeight + 1) {
          throw new Error('The page surface clips or scrolls its contents');
        }
      }
    });
    for (const [index, coordinate] of boxes[0].entries()) {
      assert.ok(Math.abs(coordinate - boxes[1][index]) <= 1, `Pane boundaries differ: ${JSON.stringify(boxes)}`);
    }
  };
  await page.goto(root);
  await page.getByText('本地服务在线', { exact: true }).waitFor();
  await page.getByRole('heading', { name: '电子书项目', exact: true }).waitFor();
  assert.equal(await page.locator('.project-stats dt').count(), 3);
  await page.screenshot({ path: '.cache/workbench/projects.png' });
  await page.getByRole('button', { name: '新建项目', exact: true }).click();
  const { mineru_local, mineru_advanced_local } = await (await page.request.get(root + '/api/health')).json();
  if (mineru_local) {
    await page.locator('select[name=parser] option[value=ocr]').waitFor({ state: 'attached' });
    assert.equal(await page.getByLabel('文档解析').inputValue(), 'ocr');
    const mode = page.locator('.upload-dialog select[name=mode]');
    assert.equal(await mode.inputValue(), mineru_advanced_local ? 'advanced' : 'basic');
    if (mineru_advanced_local) {
      await mode.selectOption('basic');
      assert.equal(await mode.inputValue(), 'basic');
      await mode.selectOption('advanced');
    }
  }
  assert.equal(await page.locator('select[name=parser] option[value=native]').count(), 0);
  await page.getByLabel('PDF 文件').setInputFiles('output/pdf/benchmark.pdf');
  const title = '大学物理 · 浏览器验收 ' + Date.now().toString().slice(-6);
  await page.getByLabel('书名', { exact: true }).fill(title);
  assert.equal(await page.getByLabel('内容使用依据').count(), 0);
  await page.getByLabel('文档解析').selectOption('mineru');
  await page.locator('input[name=parser_file]').setInputFiles('.cache/mineru-result.zip');
  await page.getByRole('button', { name: '开始解析' }).click();
  await page.getByRole('heading', { name: title }).waitFor();
  await page.getByRole('button', { name: '目录', exact: true }).click({ timeout: 35000 });
  const editorTabs = page.getByRole('navigation', { name: '编辑器视图', exact: true });
  assert.deepEqual(await editorTabs.getByRole('button').allTextContents(), ['EPUB 预览', 'OCR 原文', '源码', '结构数据']);
  await page.getByRole('complementary', { name: '书籍导航', exact: true })
    .getByRole('button', { name: /Controlled mechanics worksheet/ }).click();
  assert.equal(await page.locator('.comparison-page').count(), 1);
  assert.equal(await page.locator('#compare-page-24').count(), 0);
  await page.getByRole('img', { name: '原始 PDF 第 25 页' }).waitFor();
  const pageActions = comparison.locator('.panel-actions');
  assert.deepEqual(await pageActions.getByRole('button').allTextContents(), ['用原图保留此页', '删除此页']);
  const reader = comparison.frameLocator('.ebook-reader');
  await reader.getByText('速度等于位移除以时间。').waitFor();
  assert.equal(await reader.locator('#page-25').evaluate(marker => marker.childElementCount), 0);
  await checkPaneAlignment();
  const previewBottomGap = await comparison.locator('.ebook-reader').evaluate(frame =>
    frame.parentElement.getBoundingClientRect().bottom - frame.getBoundingClientRect().bottom);
  assert.ok(Math.abs(previewBottomGap) <= 1, `Preview frame leaves a ${previewBottomGap}px gap`);
  await reader.locator('img').first().waitFor();
  assert.equal(await reader.locator('img').first().evaluate(img => img.decode().then(() => img.naturalWidth > 0)), true);
  const initialSize = await reader.locator('html').evaluate(el => getComputedStyle(el).fontSize);
  await page.getByRole('slider', { name: '预览字号' }).fill('22');
  await reader.getByText('速度等于位移除以时间。').waitFor();
  await reader.locator('html').evaluate(el => {
    if (getComputedStyle(el).fontSize !== '22px') throw new Error('Preview did not use selected font size');
  });
  assert.equal(initialSize, '13px');
  await checkPaneAlignment();
  assert.equal(await page.getByRole('button', { name: '预览审核', exact: true }).count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Advanced 复核', exact: true }).count(), 0);
  const previewHeading = reader.locator('#p25-1');
  const originalHeadingBox = await previewHeading.boundingBox();
  const previewTools = reader.getByRole('complementary', { name: '当前内容块审核' });
  const previewEditor = reader.getByRole('textbox', { name: '修正文字' });
  await previewHeading.click();
  await previewEditor.waitFor();
  assert.equal(await previewEditor.getAttribute('id'), 'p25-1');
  assert.equal(await previewEditor.getAttribute('contenteditable'), 'plaintext-only');
  assert.equal(await reader.locator('textarea').count(), 0);
  const actionRow = previewTools.locator('.move-controls');
  assert.deepEqual(await actionRow.getByRole('button').allTextContents(),
    ['定位原文', '保留此块原图', '删除此行', '取消修正', '保存修正']);
  const originalHeadingText = await previewHeading.innerText();
  await previewEditor.fill('Discard this change');
  assert.equal(await actionRow.getByRole('button', { name: '保留此块原图' }).isEnabled(), false);
  await actionRow.getByRole('button', { name: '取消修正' }).click();
  await previewTools.waitFor({ state: 'detached' });
  assert.equal(await previewHeading.innerText(), originalHeadingText);
  assert.equal(await previewHeading.getAttribute('data-review-selected'), null);
  assert.equal(await comparison.locator('.source-region.region').count(), 0);
  await previewHeading.click();
  await previewEditor.waitFor();
  const editingHeadingBox = await previewEditor.boundingBox();
  assert.ok(Math.abs(originalHeadingBox.x - editingHeadingBox.x) <= 1 &&
    Math.abs(originalHeadingBox.y - editingHeadingBox.y) <= 1);
  assert.equal(await comparison.getByRole('button', { name: '定位内容块 1', exact: true }).getAttribute('aria-pressed'), 'true');
  const savePreview = previewTools.getByRole('button', { name: '保存修正', exact: true });
  assert.equal(await savePreview.isEnabled(), false);
  await previewEditor.fill('Controlled mechanics worksheet\nReviewed in preview');
  const previewPanelHeading = comparison.getByRole('heading', { name: '电子书 · 第 25 页', exact: true });
  await previewPanelHeading.click();
  assert.equal(await previewEditor.innerText(), 'Controlled mechanics worksheet\nReviewed in preview');
  await reader.locator('#p25-2').click();
  assert.equal(await previewEditor.innerText(), 'Controlled mechanics worksheet\nReviewed in preview');
  assert.equal(await previewHeading.getAttribute('data-review-selected'), '');
  await previewHeading.evaluate(element => {
    element.dataset.testPreserved = 'save';
    element.ownerDocument.documentElement.dataset.testPreserved = 'save';
  });
  const originalPane = comparison.locator('.source-canvas');
  const continuous = comparison.getByRole('button', { name: '连续翻页' });
  assert.ok(await continuous.isDisabled());
  assert.equal(await comparison.locator('.ebook-stack iframe').count(), 1);
  await page.getByRole('button', { name: '放大', exact: true }).click();
  const saveScroll = await originalPane.evaluate(pane => { pane.scrollTop = 110; return pane.scrollTop });
  assert.ok(saveScroll > 50);
  const paperY = () => originalPane.locator('[data-page="25"]').evaluate(async p => {
    await new Promise(requestAnimationFrame);
    return p.getBoundingClientRect().y;
  });
  const saveY = await paperY();
  await savePreview.click();
  await reader.getByRole('heading', { name: 'Controlled mechanics worksheet Reviewed in preview' }).waitFor();
  assert.equal(await previewHeading.innerText(), 'Controlled mechanics worksheet\nReviewed in preview');
  const previewHistory = previewTools.getByRole('region', { name: '修正记录' });
  await previewHistory.getByText(/修改后：[\s\S]*Reviewed in preview/).waitFor();
  assert.equal(await previewHeading.getAttribute('data-test-preserved'), 'save');
  assert.equal(await reader.locator('html').getAttribute('data-test-preserved'), 'save');
  assert.equal(await continuous.getAttribute('aria-pressed'), 'true');
  await comparison.locator('.ebook-stack [data-page="26"] .ebook-neighbor').waitFor();
  await originalPane.locator('[data-source-id="p25-1"][data-group="corrected"]').waitFor();
  const restoredY = await paperY();
  assert.ok(Math.abs(restoredY - saveY) <= 1, `Saving moved the current PDF page from ${saveY} to ${restoredY}`);
  const correctedHeading = reader.locator('#p25-1[data-review-corrected]');
  await correctedHeading.waitFor();
  await page.locator('.correction-key').filter({hasText:'已修正'}).waitFor();
  assert.equal(await correctedHeading.getAttribute('aria-description'), '已修正');
  assert.notEqual(await correctedHeading.evaluate(element => getComputedStyle(element).boxShadow), 'none');
  assert.equal(await reader.locator('#p25-2[data-review-corrected]').count(), 0);
  await checkPaneAlignment();
  await previewPanelHeading.click();
  await previewTools.waitFor({ state: 'detached' });
  await page.getByRole('button', { name: '下一页', exact: true }).click();
  await page.getByRole('img', { name: '原始 PDF 第 26 页' }).waitFor();
  const indexButton = page.getByRole('button', { name: '修正记录', exact: true });
  const historyIndex = page.getByRole('dialog', { name: '全书修正记录' });
  await indexButton.click();
  await historyIndex.getByRole('button', { name: /第 25 页.*文字修正.*Reviewed in preview/ }).click();
  await historyIndex.waitFor({ state: 'hidden' });
  await reader.locator('#p25-1[data-review-selected]').waitFor();
  await previewHistory.getByText(/修改前：[\s\S]*Controlled mechanics worksheet/).waitFor();
  await previewHistory.locator('li:focus').waitFor();
  await previewHeading.evaluate(element => {
    element.dataset.testPreserved = 'undo';
    element.ownerDocument.documentElement.dataset.testPreserved = 'undo';
  });
  await previewHistory.getByRole('button', { name: '撤销此条', exact: true }).click();
  await reader.getByRole('heading', { name: 'Controlled mechanics worksheet', exact: true }).waitFor();
  await previewHistory.waitFor({ state: 'detached' });
  await correctedHeading.waitFor({ state: 'detached' });
  await page.locator('.correction-key').filter({hasText:'已修正'}).waitFor({ state: 'detached' });
  assert.equal(await previewHeading.getAttribute('data-test-preserved'), 'undo');
  assert.equal(await reader.locator('html').getAttribute('data-test-preserved'), 'undo');
  await previewHeading.click();
  await previewTools.getByRole('button', { name: '保留此块原图', exact: true }).click();
  await reader.locator('#p25-1 img').waitFor();
  assert.equal(await reader.locator('html').getAttribute('data-test-preserved'), 'undo');
  await previewHistory.getByText('原图调整', { exact: true }).waitFor();
  await previewHistory.getByRole('button', { name: '撤销此条', exact: true }).click();
  await reader.getByRole('heading', { name: 'Controlled mechanics worksheet', exact: true }).waitFor();
  await previewHistory.waitFor({ state: 'detached' });
  assert.equal(await reader.locator('html').getAttribute('data-test-preserved'), 'undo');
  await indexButton.click();
  await historyIndex.getByText('本书暂无修正记录。').waitFor();
  await historyIndex.getByRole('button', { name: '关闭修正记录' }).click();
  await reader.locator('img.table').first().click();
  await previewTools.getByRole('button', { name: '定位原文', exact: true }).waitFor();
  assert.equal(await previewTools.getByRole('button', { name: '修正错字', exact: true }).count(), 0);
  await comparison.getByRole('button', { name: '定位内容块 2', exact: true }).click();
  const locatedText = reader.locator('#p25-2');
  await reader.locator('#p25-2[data-review-selected]').waitFor();
  assert.equal(await previewTools.getByRole('button', { name: '关闭审核', exact: true }).count(), 0);
  await locatedText.press('Escape');
  await previewTools.waitFor({ state: 'detached' });
  await comparison.getByRole('button', { name: '定位内容块 2', exact: true }).click();
  await previewTools.waitFor();
  await previewPanelHeading.click();
  await previewTools.waitFor({ state: 'detached' });
  assert.ok(await reader.locator('[data-review-block]').count());
  await page.screenshot({ path: '.cache/workbench/epub-preview.png' });
  await page.getByRole('button', { name: '源码', exact: true }).click();
  const originalXhtml = await comparison.getByLabel('EPUB XHTML 源码').innerText();
  assert.match(originalXhtml, /<img class="table" src="assets\//);
  assert.doesNotMatch(originalXhtml, /contenteditable|data-review-|当前内容块审核/);
  await checkPaneAlignment();
  await comparison.getByRole('button', { name: '编辑源码', exact: true }).click();
  await comparison.getByRole('textbox',{name:'第 25 页 XHTML'}).fill(
    originalXhtml.replace('<h1 id="p25-1"', '<h1 style="text-align:center" id="p25-1"'));
  await comparison.getByRole('button', { name: '保存源码', exact: true }).click();
  await comparison.getByText(/text-align:center/).last().waitFor();
  await comparison.getByRole('button', { name: '编辑源码', exact: true }).waitFor();
  assert.match(await comparison.getByLabel('EPUB XHTML 源码').innerText(), /text-align:center/);
  await page.getByRole('button', { name: 'EPUB 预览', exact: true }).click();
  await indexButton.click();
  await historyIndex.getByRole('button', { name: /第 25 页.*源码修改/ }).click();
  await comparison.getByLabel('EPUB XHTML 源码').waitFor();
  await comparison.locator('.correction-history li:focus').filter({ hasText: '源码修改' }).waitFor();
  page.once('dialog', dialog => dialog.accept());
  await comparison.getByRole('button', { name: '删除此页', exact: true }).click();
  await comparison.getByText('此页已从电子书删除。恢复后可继续编辑。').waitFor();
  await comparison.getByRole('button', { name: '恢复此页', exact: true }).click();
  await comparison.getByRole('button', { name: '编辑源码', exact: true }).waitFor();
  await page.getByRole('button', { name: 'EPUB 预览', exact: true }).click();
  await reader.locator('#p25-1[data-review-block]').waitFor();
  await checkPaneAlignment();
  assert.equal(await page.getByLabel('页面工具', { exact: true }).count(), 0);
  assert.equal(await page.getByRole('button', { name: '下移内容块', exact: true }).count(), 0);
  await page.screenshot({ path: '.cache/workbench/desktop.png' });
  const openPublished = async () => {
    await page.getByRole('button', { name: '下载与导出' }).click({ timeout: 60000 });
    await page.getByRole('link', { name: '下载 Kindle AZW3' }).waitFor();
  };
  const closeExport = () => page.getByRole('button', {name: '关闭导出'}).click();
  await page.getByRole('button', { name: '导出电子书' }).click();
  await page.getByRole('button', { name: '导出 EPUB 与 AZW3' }).click({ timeout: 20000 });
  await openPublished();
  const epub = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载 EPUB3' }).click();
  assert.equal((await epub).suggestedFilename(), 'book.epub');
  await page.reload();
  await openPublished();
  await closeExport();
  await page.getByRole('button', { name: '返回项目', exact: true }).click();
  await page.getByRole('heading', { name: '电子书项目', exact: true }).waitFor();
  await page.locator('.project-row').filter({ hasText: title }).click();
  await openPublished();
  await closeExport();
  for (const width of [375, 768, 1024]) {
    await page.setViewportSize({ width, height: 850 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  }
  await page.setViewportSize({ width: 375, height: 850 });
  await page.screenshot({ path: '.cache/workbench/mobile.png' });
  const testedProject = new URL(page.url()).searchParams.get('job');
  await page.getByRole('button', { name: '返回项目', exact: true }).click();
  await page.getByLabel('搜索书名').fill(title);
  await page.getByLabel('项目状态').selectOption('review');
  await page.getByText('没有匹配的项目。').waitFor();
  await page.getByLabel('项目状态').selectOption('ready');
  await page.locator('.project-row').filter({ hasText: title }).waitFor();
  const remove = page.getByRole('button', { name: `删除项目 ${title}`, exact: true });
  await remove.click();
  await page.getByRole('button', { name: '取消', exact: true }).click();
  await remove.click();
  await page.getByRole('button', { name: '确认删除', exact: true }).click();
  await page.getByText(`已移除「${title}」。`, { exact: true }).waitFor();
  await page.getByText('没有匹配的项目。').waitFor();
  if (testedProject) {
    const removedResponse = await page.request.get(`${root}/api/jobs/${testedProject}`);
    assert.equal(removedResponse.status(), 404);
  }
  assert.deepEqual(errors, []);
  fs.writeFileSync('.cache/workbench/visual.json', JSON.stringify({
    projectDashboard:'passed', previewAssetsAndFontSize:'passed', xhtmlSource:'passed',
    projectNameAndStatusFilters:'passed', projectDeleteConfirmation:'passed', deletedTestProject:testedProject,
    reviewPaneBoundariesInAllModes:'passed', reviewTextCorrection:'passed',
    actionableUpload:'passed', tocJump:'passed', sourceHighlight:'passed', readingOrder:'passed', downloads:'passed',
    reload:'passed', horizontalOverflowAt:[], checkedViewportWidths:[375,768,1024,1440], browserErrors:[]
  }, null, 2) + '\n');
  await browser.close();
})().catch(error => { console.error(error); process.exit(1); });
