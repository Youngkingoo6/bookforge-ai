// Preview an existing local PDF without uploading it or creating a project.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

process.chdir(fileURLToPath(new URL('../..', import.meta.url)))
const root = process.env.BOOKFORGE_URL || 'http://127.0.0.1:18088'
const book = process.env.BOOKFORGE_REVIEW_JOB || 'e91620d4-6fc6-481d-ba39-8307f1ac5e1a'
const out = '.cache/workbench/review-editor/'
fs.mkdirSync(out, {recursive:true})
const browser = await chromium.launch({executablePath: process.env.BOOKFORGE_CHROME || '/usr/bin/google-chrome'})
const page = await browser.newPage({viewport:{width:1370,height:890}})
page.setDefaultTimeout(12000)
const errors = []
page.on('pageerror', e => errors.push(e.message))
page.on('console', e => { if (e.type() === 'error') console.error(e.text().slice(0,200)) })
await page.route('**/*', route => {
  const request = route.request()
  if (request.method() === 'GET' && new URL(request.url()).origin === new URL(root).origin) return route.continue()
  errors.push(request.url())
  return route.abort()
})
const button = name => page.getByRole('button',{name,exact:true})
const label = name => page.getByLabel(name,{exact:true})
const shot = name => page.screenshot({path:out+name+'.png'})
async function painted(pageNo) {
  const canvas = label('PDF 第 ' + pageNo + ' 页预览')
  await canvas.waitFor()
  await page.waitForFunction(() => {
    const c = document.querySelector('canvas')
    if (!c || !c.width || c.style.visibility === 'hidden') return false
    return c.getContext('2d').getImageData(0,0,c.width,c.height).data.some((n,i) => i % 4 === 0 && n < 180)
  })
}
try {
  await page.goto(root)
  await page.getByText('本地服务在线',{exact:true}).waitFor()
  await button('新建项目').click()
  await page.locator('.device-title').waitFor()
  await shot('new-project')
  await label('PDF 文件').setInputFiles('bookforge-data/jobs/' + book + '/input.pdf')
  await painted(1)
  await page.getByText('已选 566 / 566 页').waitFor()
  await button('前 10 页').click()
  await page.getByText('已选 10 / 566 页').waitFor()
  await shot('cover')
  await label('调整起始页').fill('3')
  await page.getByText('已选 8 / 566 页').waitFor()
  await label('结束页').fill('31')
  await painted(31)
  await button('预览上一页').click()
  await painted(30)
  const width = await page.locator('canvas').evaluate(c => c.width)
  await button('放大预览').click()
  await page.waitForFunction(w => document.querySelector('canvas').width > w,width)
  await button('预览适应整页').click()
  await button('多段页码').click()
  await label('转换页码范围').fill('2-3,9,3,30—31')
  await page.getByText('已选 5 / 566 页').waitFor()
  await label('预览页码').fill('30')
  await label('预览页码').press('Enter')
  await painted(30)
  await shot('pick-range')
  await label('转换页码范围').fill('1-567')
  assert.ok(await button('开始解析').isDisabled())
  await label('转换页码范围').fill('9-2')
  assert.ok(await button('开始解析').isDisabled())
  await label('转换页码范围').fill('2-3,9')
  await page.getByText('已选 3 / 566 页').waitFor()
  await page.locator('select[name=mode]').selectOption('basic')
  await page.getByText('CPU · ONNX').waitFor()
  await label('PDF 文件').setInputFiles('output/pdf/benchmark.pdf')
  await painted(1)
  await page.getByText('已选 26 / 26 页').waitFor()
  for (const width of [768,375,320]) {
    await page.setViewportSize({width,height:815})
    await page.locator('.new-project').evaluate(el => el.getBoundingClientRect())
    assert.ok(await page.locator('.new-project,.import-body,.import-options').evaluateAll(list => list.every(el => el.scrollWidth <= el.clientWidth+1)))
    if (width === 375) await shot('pick-mobile')
  }
  await label('PDF 文件').setInputFiles({name:'error.pdf',mimeType:'application/pdf',buffer:Buffer.from('invalid')})
  await page.getByText(/无法打开 PDF/).waitFor()
  assert.ok(await button('开始解析').isDisabled())
  await button('取消').click()
  await button('新建项目').click()
  assert.ok(await button('开始解析').isDisabled())
  assert.deepEqual(errors,[])
  console.log('PASS · 本地预览、选页、换文件、模式与设备、无上传、移动端')
} catch(e) {
  await shot('import-failed')
  console.error((await page.locator('.new-project').innerText({timeout:1500}).catch(()=>'' )).slice(-320), errors)
  throw e
} finally {
  await browser.close()
}
