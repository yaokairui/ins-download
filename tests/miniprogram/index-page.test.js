/**
 * 小程序页面逻辑测试：用 wx 模拟跑真实的 pages/index/index.js。
 * 运行： node --test tests/miniprogram/index-page.test.js
 * （必须写到底下这个文件，只写目录 `node --test tests/miniprogram` 在 Node 24/Windows 上会报错）
 */
const test = require('node:test')
const assert = require('node:assert')

const { createWx, loadPage, parseResult } = require('./wx-mock')
const { API_BASE_URL } = require('../../miniprogram/config')
const { findInstagramUrl } = require('../../miniprogram/utils/ins-url')
const { connectError, DOMAIN_ERROR, TUNNEL_ERROR, NETWORK_ERROR } = require('../../miniprogram/utils/api')

const IG_URL = 'https://www.instagram.com/reel/AbC123defXY/'
const flush = () => new Promise((resolve) => setImmediate(resolve))

function start(options) {
  const { wx, calls, clipboard } = createWx(options)
  const page = loadPage(wx)
  return { page, calls, clipboard }
}

// ---------------------------------------------------------------- 链接识别

test('超过 15 位的编号整条不认，绝不能截成 15 位下错内容', () => {
  assert.strictEqual(findInstagramUrl('https://www.instagram.com/p/ABCDEFGHIJKLMNOP/'), '')
  assert.strictEqual(findInstagramUrl('看看这个 https://www.instagram.com/reel/ABCDEFGHIJKLMNOP/ 分享'), '')
})

test('正好 15 位照样认，短的也认', () => {
  assert.strictEqual(
    findInstagramUrl('https://www.instagram.com/p/ABCDEFGHIJKLMNO/'),
    'https://www.instagram.com/p/ABCDEFGHIJKLMNO/',
  )
})

test('instagr.am 短链也要认，后端一直支持这个域名', () => {
  assert.strictEqual(
    findInstagramUrl('https://instagr.am/p/AbC123def/'),
    'https://instagr.am/p/AbC123def/',
  )
})

test('左边界：拼着 instagram 的别的域名不能截出"有效"链接', () => {
  // 协议头改成可选之后，没有左边界就会从 notinstagram.com 里截出
  // "instagram.com/p/AbC123def/"，用户以为粘的是自己那条。
  assert.strictEqual(findInstagramUrl('https://notinstagram.com/p/AbC123def/'), '')
  assert.strictEqual(findInstagramUrl('xinstagram.com/p/AbC123def/'), '')
  assert.strictEqual(findInstagramUrl('https://instagram.com.evil.test/p/AbC123def/'), '')
})

test('网页版和小程序的两份正则必须一字不差', () => {
  const grab = (file) => {
    const source = require('fs').readFileSync(file, 'utf8')
    const matched = source.match(/const (?:IG_URL_RE|INSTAGRAM_URL_RE) =\s*\/([\s\S]*?)\/i/)
    return matched && matched[1]
  }
  const mp = grab(require('path').join(__dirname, '../../miniprogram/utils/ins-url.js'))
  const web = grab(require('path').join(__dirname, '../../backend/app/web/app.js'))
  assert.ok(mp && web, '两份正则都没抓到，检查写法是否变了')
  assert.strictEqual(web, mp)
})

test('分享文案里没写 https:// 也认，并且补上 https://', () => {
  assert.strictEqual(
    findInstagramUrl('看看这个 www.instagram.com/p/AbC12_3/ 分享'),
    'https://www.instagram.com/p/AbC12_3/',
  )
  assert.strictEqual(
    findInstagramUrl('http://www.instagram.com/p/AbC123defXY/'),
    'https://www.instagram.com/p/AbC123defXY/',
  )
})

// ---------------------------------------------------------------- 剪贴板

test('打开就自动读取剪贴板里的 Instagram 链接，但不会自动解析', async () => {
  const { page, calls } = start({ clipboard: `看看这个 ${IG_URL} 分享` })
  page.onLoad()
  await flush()
  assert.strictEqual(page.data.url, IG_URL)
  assert.strictEqual(page.data.fromClipboard, true)
  assert.strictEqual(page.data.canParse, true)
  assert.strictEqual(calls.request.length, 0, '不能未经用户点击就发起请求')
})

test('剪贴板文案里的链接没写 https:// 时也能自动填进输入框', async () => {
  const { page } = start({ clipboard: '看看这个 www.instagram.com/p/AbC12_3/ 分享' })
  page.onLoad()
  await flush()
  assert.strictEqual(page.data.url, 'https://www.instagram.com/p/AbC12_3/')
})

test('剪贴板不是 Instagram 链接时输入框保持空白', async () => {
  const { page } = start({ clipboard: 'https://www.tiktok.com/@a/video/1' })
  page.onLoad()
  await flush()
  assert.strictEqual(page.data.url, '')
})

test('回到前台时不覆盖用户已经输入的内容', async () => {
  const { page, clipboard } = start({ clipboard: '先空着' })
  page.onLoad()
  await flush()
  page.onInput({ detail: { value: IG_URL } })
  clipboard.value = 'https://www.instagram.com/p/OtherCode12/'
  page.onShow()
  await flush()
  assert.strictEqual(page.data.url, IG_URL)
})

test('粘贴链接按钮：剪贴板没有链接时只给一行提示', async () => {
  const { page, calls } = start({ clipboard: '随便一段文字' })
  await page.onPasteTap()
  assert.match(page.data.error, /剪贴板/)
  assert.strictEqual(calls.request.length, 0)
})

test('读剪贴板被拒绝：要说是没允许，不能骗用户说剪贴板是空的', async () => {
  const { page, clipboard } = start({ clipboardFail: true, clipboard: '其实里面有字' })
  page.onLoad()
  await flush()
  assert.strictEqual(page.data.url, '', '自动读取失败时保持安静')
  await page.onPasteTap()
  assert.match(page.data.error, /没允许/)
  assert.doesNotMatch(page.data.error, /空的/)
  assert.match(page.data.error, /粘贴/)
  assert.ok(clipboard.value)
})

// ---------------------------------------------------------------- 解析

test('解析成功后按后端顺序展示，并把下载地址换成自己的域名', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  assert.strictEqual(calls.request.length, 1)
  assert.strictEqual(calls.request[0].url, `${API_BASE_URL}/api/instagram/parse`)
  assert.deepStrictEqual(calls.request[0].body, { url: IG_URL })
  assert.strictEqual(page.data.error, '')
  assert.strictEqual(page.data.result.items.length, 2)
  assert.deepStrictEqual(page.data.result.items.map((i) => i.type), ['image', 'video'])
  assert.strictEqual(page.data.result.items[0].downloadUrl, `${API_BASE_URL}/media/token1`)
  assert.match(page.data.summary, /@nasa/)
  assert.match(page.data.summary, /1 张图 \+ 1 个视频/)
})

test('一个图集里有 6 个内容时按钮写「保存全部 6 个」', async () => {
  const items = Array.from({ length: 6 }, (_, i) => ({ type: 'image', url: `https://x/media/t${i}`, index: i }))
  const { page } = start({ request: () => ({ statusCode: 200, data: parseResult({ items }) }) })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  assert.strictEqual(page.data.saveLabel, '保存全部 6 个')
})

test('单张图片显示「保存图片」，单个视频显示「保存视频」', async () => {
  const image = start({ request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items: [{ type: 'image', url: 'https://x/media/a', index: 0 }] }) }) })
  image.page.onInput({ detail: { value: IG_URL } })
  await image.page.onParse()
  assert.strictEqual(image.page.data.saveLabel, '保存图片')

  const video = start({ request: () => ({ statusCode: 200, data: parseResult({ type: 'video', items: [{ type: 'video', url: 'https://x/media/b', index: 0 }] }) }) })
  video.page.onInput({ detail: { value: IG_URL } })
  await video.page.onParse()
  assert.strictEqual(video.page.data.saveLabel, '保存视频')
})

test('后端返回的中文错误文案原样显示', async () => {
  const { page } = start({
    request: () => ({ statusCode: 400, data: { code: 'unsupported_story', message: '当前版本暂不支持 Story' } }),
  })
  page.onInput({ detail: { value: 'https://www.instagram.com/stories/a/1/' } })
  await page.onParse()
  assert.strictEqual(page.data.error, '当前版本暂不支持 Story')
  assert.strictEqual(page.data.result, null)
})

test('请求发不出去时提示网络问题，而不是抛异常', async () => {
  const { page } = start({ request: { networkError: true } })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  assert.strictEqual(page.data.error, '网络出了点问题，请重试')
  assert.strictEqual(page.data.parsing, false)
})

test('配置的后端地址被微信拦掉时，直接说要检查地址', async () => {
  const { page } = start({ request: { failMsg: 'request:fail url not in domain list' } })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  assert.strictEqual(page.data.error, '连不上服务器，请检查 config.js 里的后端地址')
  assert.strictEqual(page.data.parsing, false)
})

test('请求要带上超时时间和 content-type，模拟器不能把这两个字段吞掉', async () => {
  const { page, calls } = start({ request: () => ({ statusCode: 200, data: parseResult() }) })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  assert.strictEqual(calls.request[0].timeout, 40000, '后端解析慢，超时必须传下去')
  assert.strictEqual(calls.request[0].header['content-type'], 'application/json')
})

test('解析中重复点击不会发起第二次请求', async () => {
  let release
  const { page, calls } = start({
    request: () => new Promise((resolve) => { release = () => resolve({ statusCode: 200, data: parseResult() }) }),
  })
  page.onInput({ detail: { value: IG_URL } })
  const first = page.onParse()
  await page.onParse()
  await page.onParse()
  assert.strictEqual(calls.request.length, 1)
  release()
  await first
})

test('输入框为空时点解析不会发起请求', async () => {
  const { page, calls } = start({})
  await page.onParse()
  assert.strictEqual(calls.request.length, 0)
})

// ---------------------------------------------------------------- 预览

test('点九宫格用原生全屏预览，顺序和类型保持一致', async () => {
  const { page, calls } = start({ request: () => ({ statusCode: 200, data: parseResult() }) })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  page.onPreview({ currentTarget: { dataset: { index: '1' } } })
  assert.strictEqual(calls.preview.length, 1)
  assert.strictEqual(calls.preview[0].current, 1)
  assert.deepStrictEqual(calls.preview[0].sources.map((s) => s.type), ['image', 'video'])
  assert.strictEqual(calls.preview[0].sources[0].url, `${API_BASE_URL}/media/token1`)
})

// ---------------------------------------------------------------- 保存到相册

test('逐个下载并保存，进度写在按钮上，最后只提示一次', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()

  assert.deepStrictEqual(calls.downloadFile, [`${API_BASE_URL}/media/token1`, `${API_BASE_URL}/media/token2`])
  assert.strictEqual(calls.saveImage.length, 1, '图片走 saveImageToPhotosAlbum')
  assert.strictEqual(calls.saveVideo.length, 1, '视频走 saveVideoToPhotosAlbum')
  assert.strictEqual(page.data.doneLabel, '已保存 2 个文件')
  assert.strictEqual(page.data.saveLabel, '保存全部 2 个', '按钮文案要还原')
  assert.strictEqual(page.data.saving, false)
  assert.strictEqual(calls.toast.length, 1)
  assert.strictEqual(calls.toast[0].title, '已保存 2 个文件')
  assert.strictEqual(calls.toast[0].icon, 'none', '标题超过 7 个字就不能用 success 图标')
})

test('保存过程中按钮显示「正在保存 n / 总数」', async () => {
  const seen = []
  const { page } = start({ request: () => ({ statusCode: 200, data: parseResult() }), authSetting: true })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const original = page.setData
  page.setData = function (patch) {
    if (patch && typeof patch.saveLabel === 'string' && patch.saveLabel.startsWith('正在保存')) {
      seen.push(patch.saveLabel)
    }
    return original.call(this, patch)
  }
  await page.onSaveAll()
  assert.deepStrictEqual(seen, ['正在保存 1 / 2', '正在保存 2 / 2'])
})

test('下载阶段也要有进度，不能整段卡在准备中', async () => {
  const seen = []
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
    downloadDelay: 2,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const original = page.setData
  page.setData = function (patch) {
    if (patch && typeof patch.saveLabel === 'string') {
      seen.push({ label: patch.saveLabel, written: calls.saveImage.length + calls.saveVideo.length })
    }
    return original.call(this, patch)
  }
  await page.onSaveAll()
  const firstDownload = seen.findIndex((s) => s.label.startsWith('正在下载'))
  const firstAlbum = seen.findIndex((s) => s.label.startsWith('正在保存'))
  assert.notStrictEqual(firstDownload, -1, '下载中必须有提示')
  assert.ok(firstDownload < firstAlbum, '下载提示要出现在第一次写相册之前')
  assert.strictEqual(seen[firstDownload].written, 0, '报下载进度时一个文件都还没进相册')
  assert.deepStrictEqual(
    seen.slice(firstDownload, firstAlbum + 1).map((s) => s.label),
    ['正在下载 2 个', '正在下载 1 / 2', '正在下载 2 / 2', '正在保存 1 / 2'],
  )
})

test('用户之前拒绝过相册授权：先引导去设置，不下载任何文件', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: false,
    modalConfirm: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, 0)
  assert.strictEqual(calls.modal.length, 1)
  assert.strictEqual(calls.modal[0].title, '需要相册权限')
  assert.strictEqual(calls.openSetting, 1, '点「去设置」后打开设置页')
  assert.strictEqual(page.data.saving, false)
})

test('第一次弹窗就点了拒绝：同样只引导一次', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: undefined,
    denyAuthorize: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, 0)
  assert.strictEqual(calls.modal.length, 1)
})

test('单个文件下载失败不中断整批，结果里说明几个失败', async () => {
  const items = Array.from({ length: 3 }, (_, i) => ({ type: 'image', url: `https://x/media/t${i}`, index: i }))
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ items }) }),
    authSetting: true,
    downloadFails: [2],
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 2)
  assert.strictEqual(page.data.doneLabel, '已保存 2 个文件，1 个失败：下载未完成：abort')
  assert.strictEqual(calls.toast[0].icon, 'none')
})

test('图集并发下载（最多 3 路），但相册顺序仍严格按 Instagram 原顺序', async () => {
  const items = Array.from({ length: 8 }, (_, i) => ({
    type: 'image',
    url: `https://x/media/tok${i}/ins_a_${i + 1}.jpg`,
    index: i,
  }))
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ items }) }),
    authSetting: true,
    downloadDelay: 5,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.ok(calls.maxInFlight > 1, '应该是并发下载，不是一个个串行等')
  assert.ok(calls.maxInFlight <= 3, `并发不能超过 3 路，实际 ${calls.maxInFlight}`)
  assert.deepStrictEqual(
    calls.saveImage,
    items.map((_, i) => `wxfile://tmp/ins_a_${i + 1}.jpg`),
    '写相册的顺序必须和图集顺序一致，不能因为并发而错位',
  )
  assert.strictEqual(page.data.doneLabel, '已保存 8 个文件')
})

test('文件太大时提示明确原因', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items: [{ type: 'image', url: 'https://x/media/big', index: 0 }] }) }),
    authSetting: true,
    downloadStatus: 413,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 0)
  assert.strictEqual(page.data.doneLabel, '已保存 0 个文件，1 个失败：文件太大，暂时无法保存')
})

test('下载时保留后端给的带后缀地址（相册靠它认文件类型）', async () => {
  const items = [
    { type: 'image', url: 'https://ins.example.test/media/tok1/ins_AbC123_1.jpg', index: 0 },
    { type: 'video', url: 'https://ins.example.test/media/tok2/ins_AbC123_2.mp4', index: 1 },
  ]
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ items }) }),
    authSetting: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.deepStrictEqual(calls.downloadFile, [
    `${API_BASE_URL}/media/tok1/ins_AbC123_1.jpg`,
    `${API_BASE_URL}/media/tok2/ins_AbC123_2.mp4`,
  ])
  assert.strictEqual(calls.saveImage.length, 1)
  assert.strictEqual(calls.saveVideo.length, 1)
  // 真机回归：downloadFile 的结果在 tempFilePath 里，读错字段会把成功判成失败
  assert.strictEqual(calls.saveImage[0], 'wxfile://tmp/ins_AbC123_1.jpg')
  assert.strictEqual(calls.saveVideo[0], 'wxfile://tmp/ins_AbC123_2.mp4')
  assert.strictEqual(page.data.doneLabel, '已保存 2 个文件')
})

test('保存中重复点击不会开始第二轮下载', async () => {
  const { page, calls } = start({ request: () => ({ statusCode: 200, data: parseResult() }), authSetting: true })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const running = page.onSaveAll()
  await page.onSaveAll()
  await running
  assert.strictEqual(calls.downloadFile.length, 2)
})

test('还没有解析结果时点保存什么都不发生', async () => {
  const { page, calls } = start({ authSetting: true })
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, 0)
})

test('相册权限存到一半被关掉：已存好的数量还是要告诉用户，再去引导设置', async () => {
  const items = Array.from({ length: 3 }, (_, i) => ({ type: 'image', url: `https://x/media/t${i}`, index: i }))
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ items }) }),
    authSetting: true,
    saveDenyAfter: 1,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 2, '第二个文件试过了，权限已经没了')
  assert.strictEqual(page.data.doneLabel, '已保存 1 个文件，还差 2 个（相册权限没开）',
    '已保存的数量要说，剩下那两个是"没来得及试"，报成失败会把人引去查网络')
  assert.strictEqual(page.data.saving, false)
  assert.strictEqual(calls.modal.length, 1)
  assert.strictEqual(calls.modal[0].title, '需要相册权限')
  assert.strictEqual(calls.toast.length, 0, '已经弹了设置框，不用再叠一个提示')
})

test('相册认不出文件格式：说清楚是格式问题，不是网络问题', async () => {
  const items = [{ type: 'image', url: 'https://x/media/t0', index: 0 }]
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items }) }),
    authSetting: true,
    saveFailsWith: 'filetype',
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 1)
  assert.strictEqual(page.data.doneLabel, '已保存 0 个文件，1 个失败：相册认不出文件格式')
})

test('下载说成功但没给文件路径：算失败，不能写相册', async () => {
  const items = [{ type: 'image', url: 'https://x/media/t0', index: 0 }]
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items }) }),
    authSetting: true,
    downloadNoTempFile: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 0)
  assert.strictEqual(page.data.doneLabel, '已保存 0 个文件，1 个失败：下载没拿到文件')
})

test('下载地址被域名白名单拦掉时，说的是被拦不是没下完', async () => {
  const items = [{ type: 'image', url: 'https://x/media/t0', index: 0 }]
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items }) }),
    authSetting: true,
    downloadFailMsg: 'downloadFile:fail url not in domain list',
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(calls.saveImage.length, 0)
  assert.match(page.data.doneLabel, /下载地址被拦/)
})

// ---------------------------------------------------------------- 清空

test('清空按钮把输入框和结果一起清掉', async () => {
  const { page } = start({ request: () => ({ statusCode: 200, data: parseResult() }) })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  page.onClear()
  assert.strictEqual(page.data.url, '')
  assert.strictEqual(page.data.result, null)
  assert.strictEqual(page.data.error, '')
})

// ---------------------------------------------------------------------------
// 2026-10-08 复查：一轮保存还没跑完就动别的东西，会发生什么
// ---------------------------------------------------------------------------
test('保存还没跑完就再点解析，不会把"保存中"的状态抹掉', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
    downloadDelay: 40,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const running = page.onSaveAll()
  await page.onParse()
  assert.strictEqual(page.data.saving, true, '上一轮还在写相册，界面不能变成"没在保存"')
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, 2, '不能同时跑两轮：相册顺序会乱，数量也说不清是谁的')
  await running
})

test('换了一条链接，上一轮保存的完成数不再写到当前界面', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
    downloadDelay: 40,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const running = page.onSaveAll()
  await page.onParse() // 换了内容：上一轮那几个文件说的是另一条帖子
  await running
  assert.strictEqual(page.data.doneLabel, '', '不能把旧那条帖子的"已保存 2 个"盖在新结果上')
  assert.strictEqual(page.data.saving, false, '旧的一轮确实跑完了，通道要还回来')
  assert.strictEqual(calls.toast.length, 0, '旧一轮的结果不该再弹提示打扰当前操作')
})

test('重一次点保存只补剩下的那几个，不重复往相册里塞', async () => {
  const items = [
    { type: 'image', url: 'https://x/media/t0', index: 0 },
    { type: 'image', url: 'https://x/media/t1', index: 1 },
  ]
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ items }) }),
    authSetting: true,
    downloadFails: [1], // 第一轮里第一个下载失败
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.strictEqual(page.data.doneLabel, '已保存 1 个文件，1 个失败：下载未完成：abort')
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, 3, '只该重下失败那一个：2 + 1')
  assert.strictEqual(calls.saveImage.length, 2, '已经进相册的那张不能再塞一遍，喂给 AI 的全是重复图')
  assert.strictEqual(page.data.doneLabel, '已保存 2 个文件')
})

test('全部存好之后再点保存不重跑一遍', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  const before = calls.downloadFile.length
  await page.onSaveAll()
  assert.strictEqual(calls.downloadFile.length, before, '一张都不该再下')
  assert.ok(calls.toast.some((t) => t.title === '这一批都已经存好了'))
})

test('每个下载都带超时预算，而且模拟会真的执行它', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  const budgets = calls.downloadOpts.map((entry) => entry.timeout)
  // 真机默认只等 60 秒；隧道实测 14~60KB/s，三路并发分摊下来一张 1.8MB 原图就要
  // 几分钟。少了这个参数，测试全绿而手机上必挂——和上次 filePath 是同一类坑。
  assert.strictEqual(budgets.length, 2)
  assert.ok(budgets.every((t) => typeof t === 'number' && t >= 300000), `超时预算太小：${budgets}`)
})

test('隧道慢过预算就是失败，不会假装下完了', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult({ type: 'image', items: [{ type: 'image', url: 'https://x/media/t0', index: 0 }] }) }),
    authSetting: true,
    downloadDelay: 700000, // 比 save.js 给的预算还慢
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.match(page.data.doneLabel, /下载未完成：timeout/)
  assert.strictEqual(calls.saveImage.length, 0, '没下完的文件不能写进相册')
})

test('预览走省流量档，存进相册的仍然是原图', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  const [image, video] = page.data.result.items
  assert.ok(image.previewUrl.endsWith('?lite=1'), '九宫格里的缩略图不该拉 1.8MB 原图')
  assert.ok(!image.downloadUrl.includes('lite'), '存相册的那条地址必须还是原图')
  assert.strictEqual(video.previewUrl, video.downloadUrl, '视频不压：压一次省的那点带宽不值 CPU')
  await page.onSaveAll()
  assert.ok(calls.downloadFile.every((url) => !url.includes('lite=1')), '进相册的不能是被压过的版本')
})

test('隧道域名解析不了时，说的是域名可能换了', () => {
  const tunnel = 'https://screensaver-animals-moscow.trycloudflare.com'
  const lan = 'http://192.168.0.96:8000'
  assert.strictEqual(connectError('request:fail ERR_NAME_NOT_RESOLVED', tunnel), TUNNEL_ERROR)
  assert.strictEqual(connectError('request:fail url not in domain list', tunnel), DOMAIN_ERROR)
  assert.strictEqual(connectError('request:fail', lan), NETWORK_ERROR)
  assert.strictEqual(connectError('request:fail ERR_CONNECTION_REFUSED', lan), DOMAIN_ERROR)
})

test('切到后台被微信掐断：说的是"回来再点一次"，不是"网络出了点问题"', async () => {
  const { page, calls } = start({
    request: () => ({ statusCode: 200, data: parseResult() }),
    authSetting: true,
    downloadFailMsg: 'downloadFile:fail interrupted',
  })
  page.onInput({ detail: { value: IG_URL } })
  await page.onParse()
  await page.onSaveAll()
  assert.match(page.data.doneLabel, /回到前台再点一次/)
  assert.ok(!/网络出了点问题/.test(page.data.doneLabel), '这种失败不该推给网络')
  assert.strictEqual(calls.saveImage.length + calls.saveVideo.length, 0)
})

test('app.json 也写了下载超时：接口参数被运行时忽略时还有一道', () => {
  const fs = require('node:fs')
  const path = require('node:path')
  const cfg = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../../miniprogram/app.json'), 'utf8'))
  // 官方文档说接口传的 timeout 优先于 app.json；两处都写，是为了赌"其中一个真的生效"，
  // 因为 iOS 会不会把超过 60s 的值截掉，文档没写、离线无法证实。
  assert.ok(cfg.networkTimeout && cfg.networkTimeout.downloadFile >= 300000,
    JSON.stringify(cfg.networkTimeout))
})
