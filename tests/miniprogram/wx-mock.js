/**
 * 微信 wx API 的最小可用模拟，用来在 Node 里跑真实的小程序页面逻辑。
 * 只实现页面真正调用到的那几个接口。
 */
const path = require('path')

const MINIROOT = path.resolve(__dirname, '../../miniprogram')

function createWx(options = {}) {
  const calls = {
    request: [],
    downloadFile: [],
    saveImage: [],
    saveVideo: [],
    toast: [],
    modal: [],
    openSetting: 0,
    preview: [],
    setClipboard: [],
    inFlight: 0,
    maxInFlight: 0,
  }

  const clipboard = { value: options.clipboard || '' }
  const authState = options.authSetting // true | false | undefined

  const wx = {
    getClipboardData({ success }) {
      success({ data: clipboard.value })
    },
    setClipboardData({ data }) {
      calls.setClipboard.push(data)
    },
    getSetting({ success }) {
      success({ authSetting: { 'scope.writePhotosAlbum': authState } })
    },
    authorize({ scope, success, fail }) {
      // authState === undefined 表示还没问过用户，这里模拟系统弹窗的结果
      if (authState === false || options.denyAuthorize) {
        fail({ errMsg: `authorize:fail auth deny:${scope}` })
      } else {
        success({})
      }
    },
    request({ url, method, data, success, fail }) {
      calls.request.push({ url, method, body: data })
      const handler = options.request
      if (handler && handler.networkError) {
        fail({ errMsg: 'request:fail' })
        return
      }
      const done = (res) => success({ statusCode: res.statusCode || 200, data: res.data })
      const outcome = handler ? handler({ url, method, data }) : { statusCode: 200, data: {} }
      if (outcome && typeof outcome.then === 'function') outcome.then(done)
      else done(outcome)
    },
    downloadFile({ url, filePath, success, fail }) {
      const which = calls.downloadFile.length + 1
      calls.downloadFile.push(url)
      calls.inFlight += 1
      calls.maxInFlight = Math.max(calls.maxInFlight, calls.inFlight)
      // 真实接口是异步回调；这里也必须异步，否则并发数测不出来
      setTimeout(() => {
        calls.inFlight -= 1
        if (Array.isArray(options.downloadFails) && options.downloadFails.includes(which)) {
          fail({ errMsg: 'downloadFile:fail abort' })
          return
        }
        const status = options.downloadStatus || 200
        // 真实接口把结果放在 tempFilePath；传了 filePath 才原样回显。
        // 文件名带上 URL 尾巴，这样能断言"哪个文件对应哪个内容"没有错位。
        const tail = String(url).split('/').pop() || `file${which}`
        const result = { statusCode: status, tempFilePath: `wxfile://tmp/${tail}` }
        if (filePath) result.filePath = filePath
        success(result)
      }, options.downloadDelay || 0)
    },
    saveImageToPhotosAlbum({ filePath, success, fail }) {
      calls.saveImage.push(filePath)
      if (options.saveFailsWith === 'deny') fail({ errMsg: 'saveImageToPhotosAlbum:fail auth deny' })
      else success({})
    },
    saveVideoToPhotosAlbum({ filePath, success, fail }) {
      calls.saveVideo.push(filePath)
      if (options.saveFailsWith === 'deny') fail({ errMsg: 'saveVideoToPhotosAlbum:fail auth deny' })
      else if (options.saveFailsWith === 'error') fail({ errMsg: 'saveVideoToPhotosAlbum:fail system error' })
      else success({})
    },
    previewMedia({ sources, current }) {
      calls.preview.push({ sources, current })
    },
    showToast({ title, icon }) {
      calls.toast.push({ title, icon })
    },
    showModal(opts) {
      calls.modal.push(opts)
      if (opts.success) opts.success({ confirm: !!options.modalConfirm, cancel: !options.modalConfirm })
    },
    openSetting() {
      calls.openSetting += 1
    },
  }

  return { wx, calls, clipboard }
}

/** 用给定的 wx 模拟加载一份干净的页面代码，返回页面实例。 */
function loadPage(wx) {
  global.wx = wx
  global.App = () => {}
  let page = null
  global.Page = (definition) => {
    page = {
      ...definition,
      data: { ...definition.data },
      setData(patch) {
        Object.assign(this.data, patch)
      },
    }
  }

  for (const key of Object.keys(require.cache)) {
    if (key.includes(MINIROOT)) delete require.cache[key]
  }
  require(path.join(MINIROOT, 'pages/index/index.js'))
  if (!page) throw new Error('页面没有调用 Page()')
  return page
}

function parseResult(overrides = {}) {
  return {
    type: 'carousel',
    shortcode: 'AbC123',
    uploader: 'nasa',
    items: [
      { type: 'image', url: 'https://ins.example.test/media/token1', index: 0 },
      { type: 'video', url: 'https://ins.example.test/media/token2', index: 1 },
    ],
    ...overrides,
  }
}

module.exports = { createWx, loadPage, parseResult, MINIROOT }
