/**
 * 小程序页面逻辑测试：用 wx 模拟跑真实的 pages/index/index.js。
 * 运行： node --test tests/miniprogram
 */
const test = require('node:test')
const assert = require('node:assert')

const { createWx, loadPage, parseResult } = require('./wx-mock')
const { API_BASE_URL } = require('../../miniprogram/config')

const IG_URL = 'https://www.instagram.com/reel/AbC123defXY/'
const flush = () => new Promise((resolve) => setImmediate(resolve))

function start(options) {
  const { wx, calls, clipboard } = createWx(options)
  const page = loadPage(wx)
  return { page, calls, clipboard }
}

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
