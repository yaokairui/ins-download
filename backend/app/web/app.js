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

function renderItem(item, index, total, failures) {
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
    // 六张里坏三张时，只报最后一张等于把另外两张的线索抹掉了。
    if (!failures.includes(index + 1)) failures.push(index + 1)
    const which = failures.slice().sort((a, b) => a - b).join('、')
    setError(
      `${which} 号没加载出来（隧道太慢，或这几张所在的图床节点不通）。`
      + '已经显示出来的可以先长按存下，再点「开始解析」重来。',
    )
  }

  const bar = document.createElement('div')
  bar.className = 'bar'
  const order = document.createElement('span')
  order.className = 'order'
  order.textContent = `${index + 1} / ${total}`

  const download = document.createElement('a')
  download.className = 'download'
  download.href = `${shown}${shown.includes('?') ? '&' : '?'}dl=1`
  // 不写 download 属性：省流量档实际发出去的是 JPEG 还是 PNG 只有后端知道，
  // 名字由响应头的 Content-Disposition 定，才不会后缀和字节对不上。
  download.textContent = '下载'

  bar.append(order, download)
  box.append(media, bar)
  return box
}

function render(data) {
  gridEl.textContent = ''
  summaryEl.textContent = summaryText(data)
  const failures = []
  data.items.forEach((item, index) => gridEl.append(renderItem(item, index, data.items.length, failures)))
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
    remember()
    syncButtons()
  } catch (error) {
    setError('浏览器没允许读取剪贴板，请长按上面的输入框粘贴')
  }
})

urlInput.addEventListener('input', () => {
  hintEl.textContent = ''
  setError('')
  remember()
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
  remember()
  syncButtons()
  urlInput.focus()
})

// 点「下载」是有可能把这一页顶掉的（微信内置浏览器就经常不理 download 属性），
// 回来时链接还在输入框里，不至于重新复制一遍、再等一次解析。结果不存：地址里的
// token 半小时就过期，存下来的只会是一排裂开的图。
const LAST_URL_KEY = 'ins.last-url'

function remember() {
  try {
    sessionStorage.setItem(LAST_URL_KEY, urlInput.value)
  } catch (error) {
    // 无痕模式写不进去，少一点便利而已，不该挡住正事
  }
}

function restore() {
  try {
    const last = sessionStorage.getItem(LAST_URL_KEY)
    if (last && !urlInput.value.trim()) {
      urlInput.value = last
      hintEl.textContent = '上一条链接还在这里'
    }
  } catch (error) {
    // 同上
  }
}

// 打开页面时不读剪贴板：iOS 没有用户操作根本读不到，桌面 Chrome 还会莫名弹一次
// 「xxx 想读取你的剪贴板」。要读就点上面的「粘贴链接」，也不自动解析。
restore()
syncButtons()
