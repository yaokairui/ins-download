const { parseLink, toApiUrl } = require('../../utils/api')
const { findInstagramUrl } = require('../../utils/ins-url')
const { ensureAlbumAuth, saveAll } = require('../../utils/save')

/**
 * 剪贴板读失败和剪贴板是空的是两回事：前者要让用户去开权限、手动粘贴，
 * 后者只需要再说一句「没链接」。都返回 '' 会把前者说成后者。
 */
function readClipboard() {
  return new Promise((resolve) => {
    wx.getClipboardData({
      success: (res) => resolve({ ok: true, text: res.data || '' }),
      fail: () => resolve({ ok: false, text: '' }),
    })
  })
}

function saveLabelFor(result) {
  if (!result) return '保存全部'
  if (result.items.length === 1) {
    return result.items[0].type === 'video' ? '保存视频' : '保存图片'
  }
  return `保存全部 ${result.items.length} 个`
}

function summaryFor(result) {
  const owner = result.uploader ? `@${result.uploader}` : 'Instagram'
  const total = result.items.length
  const videos = result.items.filter((item) => item.type === 'video').length
  const images = total - videos
  if (total === 1) {
    return `${owner} · ${videos ? '视频' : '图片'}`
  }
  const parts = []
  if (images) parts.push(`${images} 张图`)
  if (videos) parts.push(`${videos} 个视频`)
  return `${owner} · 图集 ${total} 个内容（${parts.join(' + ')}）`
}

Page({
  data: {
    url: '',
    fromClipboard: false,
    parsing: false,
    saving: false,
    result: null,
    summary: '',
    error: '',
    saveLabel: '保存全部',
    doneLabel: '',
    canParse: false,
  },

  onLoad() {
    this.autoFillFromClipboard()
  },

  onShow() {
    // 用户可能是在小程序外复制的链接，回到前台再试一次
    if (!this.data.url && !this.data.result) {
      this.autoFillFromClipboard()
    }
  },

  async autoFillFromClipboard() {
    const clip = await readClipboard()
    // 自动读取失败不打扰用户，他要点「粘贴链接」时才会看到原因
    const found = clip.ok ? findInstagramUrl(clip.text) : ''
    if (found && !this.data.url) {
      this.setData({ url: found, fromClipboard: true, canParse: true, error: '' })
    }
  },

  onInput(event) {
    const url = event.detail.value
    this.setData({ url, canParse: !!url.trim(), fromClipboard: false, error: '' })
  },

  async onPasteTap() {
    const clip = await readClipboard()
    if (!clip.ok) {
      this.setData({ error: '没允许读取剪贴板，请长按上面的输入框粘贴' })
      return
    }
    const found = findInstagramUrl(clip.text)
    if (!found) {
      this.setData({ error: clip.text ? '剪贴板里还没有 Instagram 链接' : '剪贴板是空的' })
      return
    }
    this.setData({ url: found, fromClipboard: true, error: '', canParse: true, result: null, doneLabel: '' })
  },

  onClear() {
    this.setData({ url: '', result: null, error: '', doneLabel: '', fromClipboard: false, canParse: false })
  },

  async onParse() {
    const url = this.data.url.trim()
    if (!url || this.data.parsing) return
    this.setData({ parsing: true, error: '', result: null, doneLabel: '', saving: false })
    try {
      const result = await parseLink(url)
      if (!result || !result.items || !result.items.length) {
        this.setData({ parsing: false, error: '暂时解析失败，请稍后再试' })
        return
      }
      result.items.forEach((item) => {
        item.downloadUrl = toApiUrl(item.url)
      })
      this.setData({
        parsing: false,
        result,
        summary: summaryFor(result),
        saveLabel: saveLabelFor(result),
        error: '',
      })
    } catch (err) {
      this.setData({ parsing: false, error: err.message })
    }
  },

  onPreview(event) {
    const { result } = this.data
    if (!result || this.data.saving) return
    wx.previewMedia({
      current: Number(event.currentTarget.dataset.index) || 0,
      sources: result.items.map((item) => ({ url: item.downloadUrl, type: item.type })),
      fail: () => {},
    })
  },

  async onSaveAll() {
    const { result } = this.data
    if (!result || this.data.saving) return
    this.setData({ saving: true, doneLabel: '', saveLabel: '准备中' })
    try {
      await ensureAlbumAuth()
    } catch (err) {
      this.setData({ saving: false, saveLabel: saveLabelFor(result) })
      this.guideToSettings()
      return
    }
    try {
      const { saved, failed, reason, needSetting } = await saveAll(
        result.items,
        (current, total, phase) => {
          const label = phase === 'download' ? '正在下载' : '正在保存'
          // 下载是并发的，还没下完第一个时不好报具体数字，先说在下几个
          this.setData({
            saveLabel: current > 0 ? `${label} ${current} / ${total}` : `${label} ${total} 个`,
          })
        },
      )
      const doneLabel = `已保存 ${saved} 个文件${failed ? `，${failed} 个失败${reason ? `：${reason}` : ''}` : ''}`
      this.setData({ saving: false, saveLabel: saveLabelFor(result), doneLabel })
      if (needSetting) {
        // 权限中途被关掉：前面存好的数量还是要告诉用户，然后再引导去设置
        this.guideToSettings()
        return
      }
      wx.showToast({
        title: failed ? `${saved} 个已保存，${failed} 个失败` : `已保存 ${saved} 个文件`,
        icon: 'none',
        duration: 2000,
      })
    } catch (err) {
      this.setData({ saving: false, saveLabel: saveLabelFor(result) })
      if (err && err.needSetting) {
        this.guideToSettings()
      } else {
        wx.showToast({ title: err.message || '保存失败', icon: 'none' })
      }
    }
  },

  guideToSettings() {
    wx.showModal({
      title: '需要相册权限',
      content: '保存到你的相册需要授权。点「去设置」打开「保存到相册」。',
      confirmText: '去设置',
      cancelText: '稍后',
      success: (res) => {
        if (res.confirm) {
          wx.openSetting({ fail: () => {} })
        }
      },
    })
  },
})
