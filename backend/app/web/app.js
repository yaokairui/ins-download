const urlInput = document.getElementById('url')
const parseBtn = document.getElementById('parse')
const pasteBtn = document.getElementById('paste')
const clearBtn = document.getElementById('clear')
const hintEl = document.getElementById('hint')
const errorEl = document.getElementById('error')
const resultEl = document.getElementById('result')
const summaryEl = document.getElementById('summary')
const gridEl = document.getElementById('grid')

const IG_URL_RE =
  /https?:\/\/(?:www\.|m\.)?instagr(?:am|r)\.[a-z]{2,6}\/(?:p|reel|reels|tv|s)\/[A-Za-z0-9_-]{2,15}\/?/i

function findInstagramUrl(text) {
  const matched = String(text || '').match(IG_URL_RE)
  return matched ? matched[0] : ''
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

async function parseLink(url) {
  const response = await fetch('/api/instagram/parse', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ url }),
  })
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    // 后端已经把错误翻译成人话了，直接用它给的文案
    throw new Error((body && body.message) || '暂时解析失败，请稍后再试')
  }
  return body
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

  const media = document.createElement(item.type === 'video' ? 'video' : 'img')
  media.src = item.url
  if (item.type === 'video') {
    media.controls = true
    media.playsInline = true
    media.setAttribute('webkit-playsinline', 'true')
    media.preload = 'metadata'
  } else {
    media.loading = 'lazy'
    media.alt = ''
  }

  const bar = document.createElement('div')
  bar.className = 'bar'
  const order = document.createElement('span')
  order.className = 'order'
  order.textContent = `${index + 1} / ${total}`

  const download = document.createElement('a')
  download.className = 'download'
  download.href = `${item.url}?dl=1`
  download.download = item.url.split('/').pop() || 'media'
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

// 打开页面时安静地试一次剪贴板；iOS 要求先有用户操作，被拒就算了
if (navigator.clipboard && navigator.clipboard.readText) {
  navigator.clipboard
    .readText()
    .then((text) => {
      const found = findInstagramUrl(text)
      if (found && !urlInput.value) {
        urlInput.value = found
        hintEl.textContent = '已读取剪贴板'
        syncButtons()
      }
    })
    .catch(() => {})
}

syncButtons()
