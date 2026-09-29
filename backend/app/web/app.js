const urlInput = document.getElementById('url')
const parseBtn = document.getElementById('parse')
const pasteBtn = document.getElementById('paste')
const clearBtn = document.getElementById('clear')
const hintEl = document.getElementById('hint')
const errorEl = document.getElementById('error')
const resultEl = document.getElementById('result')
const summaryEl = document.getElementById('summary')
const gridEl = document.getElementById('grid')

// 与 miniprogram/utils/ins-url.js 保持一致，改这里也要改那边。
// 三个守卫缺一不可：开头的左边界防止从 notinstagram.com 里截出"有效"链接
// （协议头可选之后尤其需要；不用 (?<!…) 是因为老 iOS 不支持后行断言）；
// instag(?:ram\.com|r\.am) 对应后端接受的两个域名；结尾的 (?![A-Za-z0-9_-])
// 让超过 15 位的编号整条不认，而不是默默截成前 15 位下成另一条帖子。
const IG_URL_RE =
  /(^|[^A-Za-z0-9._-])((?:https?:\/\/)?(?:www\.|m\.)?instag(?:ram\.com|r\.am)\/(?:p|reel|reels|tv|s)\/[A-Za-z0-9_-]{2,15}(?![A-Za-z0-9_-])\/?)/i

function findInstagramUrl(text) {
  const matched = String(text || '').match(IG_URL_RE)
  if (!matched) return ''
  return `https://${matched[2].replace(/^https?:\/\//i, '')}`
}

function setError(message) {
  errorEl.hidden = !message
  errorEl.textContent = message || ''
}

function syncButtons() {
  const hasUrl = Boolean(urlInput.value.trim())
  parseBtn.disabled = !hasUrl || parseBtn.dataset.busy === '1'
  clearBtn.hidden = !hasUrl
}

// 后端解析本身最多 25 秒，这里给 45 秒：隧道卡住时按钮不能一直写「解析中」。
const PARSE_TIMEOUT_MS = 45000

async function parseLink(url) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), PARSE_TIMEOUT_MS)
  try {
    const response = await fetch('/api/instagram/parse', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ url }),
      signal: controller.signal,
    })
    const body = await response.json().catch(() => null)
    if (!response.ok) {
      // 后端已经把错误翻译成人话了，直接用它给的文案
      throw new Error((body && body.message) || '暂时解析失败，请稍后再试')
    }
    return body
  } catch (error) {
    if (error && error.name === 'AbortError') {
      throw new Error('等太久了，请再试一次')
    }
    throw error
  } finally {
    clearTimeout(timer)
  }
}

/**
 * 后端给的是绝对地址，但那个地址是从请求的 Host 头拼出来的，可能被伪造。
 * 只取路径，重新拼成当前站点，手机加载的内容就一定还在本机。
 */
function toSameOriginUrl(absoluteUrl) {
  const withoutOrigin = String(absoluteUrl || '')
    .replace(/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*/i, '')
    .replace(/^\/+/, '/')
  return `${window.location.origin}${withoutOrigin || '/'}`
}

function summaryText(data) {
  const owner = data.uploader ? `@${data.uploader}` : 'Instagram'
  const total = data.items.length
  const videos = data.items.filter((item) => item.type === 'video').length
  if (total === 1) {
    return `${owner} · ${videos ? '视频' : '图片'}`
  }
  const parts = []
  if (total - videos) parts.push(`${total - videos} 张图`)
  if (videos) parts.push(`${videos} 个视频`)
  return `${owner} · 图集 ${total} 个内容（${parts.join(' + ')}）`
}

function renderItem(item, index, total) {
  const box = document.createElement('div')
  box.className = 'item'

  const url = toSameOriginUrl(item.url)
  const isVideo = item.type === 'video'
  // 隧道只有 ~20KB/s，原图动辄 1.8MB：网页版统一走省流量档（长边 1080）。
  // 要看原图就在家里用小程序走局域网，那条路快 15~50 倍且不压质量。
  const shown = isVideo ? url : `${url}?lite=1`
  const media = document.createElement(isVideo ? 'video' : 'img')
  media.src = shown
  if (isVideo) {
    media.controls = true
    media.playsInline = true
    media.setAttribute('webkit-playsinline', 'true')
    media.preload = 'metadata'
  } else {
    // 不用 loading="lazy"：微信内置浏览器对懒加载不可靠，第一张在屏幕上也可能不触发，
    // 用户看到的就是一个裂开的灰块。一条链接最多六张，省这点流量不值。
    media.decoding = 'async'
    media.alt = ''
  }
  media.onerror = () => {
    box.classList.add('failed')
    setError('第 ' + (index + 1) + ' 个没加载出来：可能是隧道太慢或这一张的图床节点不通，再点一次「开始解析」')
  }

  const bar = document.createElement('div')
  bar.className = 'bar'
  const order = document.createElement('span')
  order.className = 'order'
  order.textContent = `${index + 1} / ${total}`

  const download = document.createElement('a')
  download.className = 'download'
  download.href = `${shown}${shown.includes('?') ? '&' : '?'}dl=1`
  download.download = url.split('/').pop() || 'media'
  download.textContent = '下载'

  bar.append(order, download)
  box.append(media, bar)
  return box
}

function render(data) {
  gridEl.textContent = ''
  summaryEl.textContent = summaryText(data)
  data.items.forEach((item, index) => gridEl.append(renderItem(item, index, data.items.length)))
  resultEl.hidden = false
}

parseBtn.addEventListener('click', async () => {
  const url = urlInput.value.trim()
  if (!url || parseBtn.dataset.busy === '1') return
  parseBtn.dataset.busy = '1'
  parseBtn.disabled = true
  parseBtn.textContent = '解析中…'
  setError('')
  resultEl.hidden = true
  try {
    const data = await parseLink(url)
    if (!data || !Array.isArray(data.items) || !data.items.length) {
      throw new Error('暂时解析失败，请稍后再试')
    }
    render(data)
  } catch (error) {
    setError(error.message || '暂时解析失败，请稍后再试')
  } finally {
    delete parseBtn.dataset.busy
    parseBtn.textContent = '开始解析'
    syncButtons()
  }
})

pasteBtn.addEventListener('click', async () => {
  try {
    const found = findInstagramUrl(await navigator.clipboard.readText())
    if (!found) {
      setError('剪贴板里还没有 Instagram 链接')
      return
    }
    urlInput.value = found
    hintEl.textContent = '已读取剪贴板'
    setError('')
    syncButtons()
  } catch (error) {
    setError('浏览器没允许读取剪贴板，请长按上面的输入框粘贴')
  }
})

urlInput.addEventListener('input', () => {
  hintEl.textContent = ''
  setError('')
  syncButtons()
})

urlInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') parseBtn.click()
})

clearBtn.addEventListener('click', () => {
  urlInput.value = ''
  hintEl.textContent = ''
  resultEl.hidden = true
  setError('')
  syncButtons()
  urlInput.focus()
})

// 打开页面时不读剪贴板：iOS 没有用户操作根本读不到，桌面 Chrome 还会莫名弹一次
// 「xxx 想读取你的剪贴板」。要读就点上面的「粘贴链接」，也不自动解析。
syncButtons()
