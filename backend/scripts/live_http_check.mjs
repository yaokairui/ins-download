/**
 * 真机链路检查：用 Node 走一遍小程序会发的 HTTP 请求。
 * 后端必须是真实启动的 uvicorn（不是 TestClient），解析和下载都打真实的 Instagram。
 *
 *   cd backend && uvicorn app.main:app --host 127.0.0.1 --port 8000
 *   node scripts/live_http_check.mjs [http://127.0.0.1:8000] [Instagram链接...]
 */
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const BASE = process.argv[2] && process.argv[2].startsWith('http') ? process.argv[2] : 'http://127.0.0.1:8000'
const EXTRA = process.argv.slice(BASE === process.argv[2] ? 3 : 2)

const CASES = EXTRA.length
  ? EXTRA.map((url, i) => ({ label: `自定义 ${i + 1}`, url }))
  : [
      { label: '单张公开图片', url: 'https://www.instagram.com/p/DSvblFnCXSq/' },
      { label: '公开 Reel', url: 'https://www.instagram.com/reel/DTqr4mTElos/' },
      { label: '图片+视频混合图集', url: 'https://www.instagram.com/p/DUrhXmwEUF_/' },
      { label: 'Story（应被拒绝）', url: 'https://www.instagram.com/stories/nasa/123/' },
      { label: '非 Instagram 链接', url: 'https://www.tiktok.com/@a/video/1' },
    ]

const outDir = path.resolve('live-out')
mkdirSync(outDir, { recursive: true })

async function parse(url) {
  const response = await fetch(`${BASE}/api/instagram/parse`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ url }),
  })
  return { status: response.status, body: await response.json() }
}

async function download(absoluteUrl, headers = {}) {
  const started = Date.now()
  const response = await fetch(absoluteUrl, { headers })
  const buffer = Buffer.from(await response.arrayBuffer())
  return { status: response.status, headers: response.headers, buffer, ms: Date.now() - started }
}

function looksLikeMedia(buffer, type) {
  const head = buffer.subarray(0, 12)
  const hex = head.toString('hex')
  const text = head.toString('latin1')
  if (type === 'image') {
    // 和后端 _magic_ok 同一套判断：漏了 PNG/GIF/WEBP 就会把自己的验收脚本
    // 变成"图没问题，是脚本说你有问题"。位置也要对，子串匹配曾经让 {"BM":true}
    // 冒充 PNG 过关。
    return hex.startsWith('ffd8ff')
      || hex.startsWith('89504e470d0a1a0a')
      || text.startsWith('GIF87a') || text.startsWith('GIF89a')
      || (text.startsWith('RIFF') && text.slice(8, 12) === 'WEBP')
  }
  return text.slice(4, 8) === 'ftyp' || text.slice(4, 8) === 'styp'
    || text.slice(4, 8) === 'moov' || text.slice(4, 8) === 'mdat'
    || hex.startsWith('1a45dfa3') || text.startsWith('OggS')
}

let failures = 0

async function run({ label, url }) {
  console.log(`\n${label}\n  ${url}`)
  const { status, body } = await parse(url)
  if (status !== 200) {
    const rejected = status >= 400 && status < 500
    console.log(`  [${rejected ? 'REJECT' : 'FAIL '}] ${status} ${body.code} -> ${body.message}`)
    if (!rejected) failures += 1
    return
  }

  const raw = JSON.stringify(body)
  if (raw.includes('cdninstagram') || raw.includes('instagram.com')) {
    console.log('  [FAIL ] 响应里出现了 Instagram 直链')
    failures += 1
    return
  }
  console.log(`  [ OK  ] type=${body.type} items=${body.items.length} @${body.uploader}`)

  for (const item of body.items) {
    const mediaUrl = new URL(item.url)
    const full = await download(`${BASE}${mediaUrl.pathname}`)
    const ok = full.status === 200 && looksLikeMedia(full.buffer, item.type)
    const declared = Number(full.headers.get('content-length'))
    const name = `${body.shortcode}_${item.index}.${item.type === 'video' ? 'mp4' : 'jpg'}`
    writeFileSync(path.join(outDir, name), full.buffer)
    console.log(
      `  ${ok ? '[ OK  ]' : '[FAIL ]'} #${item.index} ${item.type} ${full.buffer.length}B ` +
        `(content-length=${declared}) ${full.headers.get('content-type')} ${full.ms}ms -> live-out/${name}`
    )
    if (!ok || declared !== full.buffer.length) failures += 1

    if (item.type === 'image') {
      // 省流量档是网页版唯一的看图路径，真机上坏一次就是整页灰块，必须实测。
      const lite = await download(`${BASE}${mediaUrl.pathname}?lite=1`)
      const liteOk = lite.status === 200
        && looksLikeMedia(lite.buffer, 'image')
        && lite.buffer.length <= full.buffer.length
      console.log(
        `  ${liteOk ? '[ OK  ]' : '[FAIL ]'} lite 省流量档: HTTP ${lite.status} ${lite.buffer.length}B ` +
          `(原图 ${full.buffer.length}B) ${lite.headers.get('content-type')}`,
      )
      if (!liteOk) failures += 1
    }

    if (item.index === 0) {
      const partial = await download(`${BASE}${mediaUrl.pathname}`, { Range: 'bytes=0-1023' })
      console.log(`  ${partial.status === 206 ? '[ OK  ]' : '[FAIL ]'} Range 分片: HTTP ${partial.status} ` +
        `${partial.headers.get('content-range')} ${partial.buffer.length}B`)
      if (partial.status !== 206) failures += 1
    }
  }
}

console.log(`后端: ${BASE}`)
const health = await fetch(`${BASE}/healthz`).then((r) => r.json())
console.log(`healthz: ${JSON.stringify(health)}`)

// 路由是 /media/{token}/{name}：漏掉最后那一段会先撞上 404，于是这条永远报失败，
// 健康的后端也会被自己的验收脚本判成"1 项失败"。
const bad = await fetch(`${BASE}/media/not-a-real-token/ins_x_1.jpg`)
console.log(`乱造的 token: HTTP ${bad.status} ${JSON.stringify(await bad.json())}`)
if (bad.status !== 400) failures += 1

for (const testCase of CASES) await run(testCase)

console.log(failures === 0 ? '\n全部通过' : `\n${failures} 项失败`)
process.exit(failures === 0 ? 0 : 1)
