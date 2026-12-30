// Uses the existing acceptance EPUB. Only submit temporary standalone conversions.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import {fileURLToPath} from 'node:url'
import {chromium} from 'playwright'

process.chdir(fileURLToPath(new URL('../..', import.meta.url)))
const root = process.env.BOOKFORGE_URL || 'http://127.0.0.1:18088'
const out = '.cache/workbench/epub-converter/'
const epub = process.env.BOOKFORGE_CHECK_EPUB || 'output/bookforge-phase1.epub'
fs.mkdirSync(out, {recursive:true})
const browser = await chromium.launch({executablePath:process.env.BOOKFORGE_CHROME || '/usr/bin/google-chrome'})
const page = await browser.newPage({viewport:{width:1280,height:820}, acceptDownloads:true})
const errors = []
page.on('pageerror', problem => errors.push(problem.message))
await page.route('**/api/**', route => {
  const req = route.request()
  if (req.method() === 'GET' || (req.method() === 'POST' && new URL(req.url()).pathname === '/api/epub-conversions'))
    return route.continue()
  errors.push(req.method() + ' ' + req.url())
  return route.abort()
})
const button = name => page.getByRole('button', {name,exact:true})
const link = name => page.getByRole('link', {name,exact:true})
const shot = name => page.screenshot({path:out + name + '.png',fullPage:true})
const fits = async () => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
const file = page.locator('input[type=file]')
const start = button('开始转换')
const download = async name => {
  const [item] = await Promise.all([page.waitForEvent('download'),link(name).click()])
  assert.equal(await item.failure(),null)
  return {name:item.suggestedFilename(), data:fs.readFileSync(await item.path())}
}
const projectIds = async () => (await (await page.request.get(root+'/api/jobs')).json()).map(p=>p.id).sort()
try {
  const before = await projectIds()
  await page.goto(root)
  await link('EPUB 转 AZW3').waitFor()
  await page.getByText('本地服务在线').waitFor()
  await page.getByText('正在加载项目…').waitFor({state:'hidden'})
  await shot('dashboard')
  for (const width of [820,650,441,400,320,375]) {
    await page.setViewportSize({width,height:760})
    await fits()
  }
  await link('EPUB 转 AZW3').click()
  await page.getByRole('heading', {name:'EPUB 转 AZW3'}).waitFor()
  await fits()
  await shot('select-mobile')
  assert.ok(await start.isDisabled())
  await file.setInputFiles({name:'错误.txt',mimeType:'text/plain',buffer:Buffer.from('test')})
  await page.getByRole('alert').filter({hasText:'.epub'}).waitFor()
  assert.ok(await start.isDisabled())
  await file.setInputFiles({name:'错误.epub',mimeType:'application/epub+zip',buffer:Buffer.from('broken')})
  await start.click()
  await page.getByRole('alert').filter({hasText:'无法打开'}).waitFor()
  await page.setViewportSize({width:1280,height:820})
  await file.setInputFiles({name:'物理教材（测试）.EPUB',mimeType:'application/epub+zip',buffer:fs.readFileSync(epub)})
  await shot('selected')
  await start.click()
  await page.waitForURL(/task=[0-9a-f-]{36}/)
  await page.reload()
  await link('下载 AZW3').waitFor({timeout:490000})
  await shot('converted')
  const book = await download('下载 AZW3')
  assert.equal(book.name,'物理教材（测试）.azw3')
  assert.equal(book.data.toString('ascii',60,68),'BOOKMOBI')
  const repairs = Number(process.env.BOOKFORGE_CHECK_REPAIRS || 0)
  if (repairs) {
    await page.getByText('已按原书导航修复 ' + repairs + ' 处目录链接', {exact:false}).waitFor()
    const fixed = await download('下载修复后的 EPUB')
    assert.equal(fixed.name,'物理教材（测试）（目录已修复）.epub')
    assert.equal(fixed.data.toString('ascii',0,2),'PK')
    assert.match((await download('原始报告')).data.toString(),/RSC-012/)
  } else {
    assert.equal(await link('下载修复后的 EPUB').count(),0)
  }
  const report = await download(repairs ? '复检报告' : '校验报告')
  assert.match(report.data.toString(),/0 errors \/ 0 warnings/)
  await button('传到 Kindle').click()
  await page.getByRole('dialog',{name:'通过 USB 传到 Kindle'}).waitFor()
  assert.ok((await download('下载 USB 导入包')).data.includes(book.data))
  await button('关闭').click()
  await page.setViewportSize({width:320,height:740})
  await fits()
  await shot('converted-mobile')
  await button('转换另一本').click()
  assert.ok(!page.url().includes('task='))
  assert.ok(await start.isDisabled())
  await page.setViewportSize({width:1280,height:820})
  await shot('select')
  await page.goto(root+'/?tool=epub-to-azw3&task=00000000-0000-0000-0000-000000000000')
  await page.getByRole('alert').filter({hasText:'过期'}).waitFor()
  await button('重新选择').click()
  await start.waitFor()
  assert.deepEqual(await projectIds(), before)
  assert.deepEqual(errors, [])
  console.log('PASS · 首页入口、文件校验、刷新恢复、EPUBCheck、中文下载名、USB 导入包、过期提示、窄屏、项目列表不变',book.data.length)
} catch (e) {
  await shot('failed')
  throw e
} finally { await browser.close() }
