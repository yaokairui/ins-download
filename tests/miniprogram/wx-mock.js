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
    downloadOpts: [],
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

  // 相册写入的真实失败原因有好几种，以前只能测到其中一种，
  // 剩下几个分支一直是 unreachable 的，所以「22 个测试全绿」也会漏掉真机坏掉的 iPhone。
  // saveDenyAfter = 前 N 次先存成功，第 N+1 次开始报没权限（模拟权限中途被关掉）。
  let albumWrites = 0
  function albumFailError(api) {
    if (options.saveDenyAfter !== undefined && albumWrites >= options.saveDenyAfter) {
      return { errMsg: `${api}:fail auth deny` }
    }
    if (options.saveFailsWith === 'deny') return { errMsg: `${api}:fail auth deny` }
    if (options.saveFailsWith === 'filetype') return { errMsg: `${api}:fail invalid file type` }
    if (options.saveFailsWith === 'error') return { errMsg: `${api}:fail system error` }
    return null
  }

  const wx = {
    getClipboardData({ success, fail }) {
      // 真机上用户拒绝过剪贴板授权就会走 fail，不能永远成功
      if (options.clipboardFail) {
        fail({ errMsg: 'getClipboardData:fail auth deny' })
        return
      }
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
    request({ url, method, data, timeout, header, success, fail }) {
      // 调用方给的 timeout 和 header 也要照实记下来，不然测试看不到它们有没有传
      calls.request.push({ url, method, body: data, timeout, header })
      const handler = options.request
      if (handler && handler.networkError) {
        fail({ errMsg: handler.failMsg || 'request:fail' })
        return
      }
      if (handler && handler.failMsg) {
        fail({ errMsg: handler.failMsg })
        return
      }
      const done = (res) => success({ statusCode: res.statusCode || 200, data: res.data })
      const outcome = handler ? handler({ url, method, data }) : { statusCode: 200, data: {} }
      if (outcome && typeof outcome.then === 'function') outcome.then(done)
      else done(outcome)
    },
    downloadFile({ url, timeout, success, fail }) {
      const which = calls.downloadFile.length + 1
      // 真机没传 timeout 时用 60000（app.json 的 networkTimeout 默认值），
      // 这里照抄，免得"没传超时"在测试里看起来和"传了个大超时"一模一样。
      const budget = typeof timeout === 'number' ? timeout : 60000
      const delay = options.downloadDelay || 0
      calls.downloadFile.push(url)
      calls.downloadOpts.push({ url, timeout })
      calls.inFlight += 1
      calls.maxInFlight = Math.max(calls.maxInFlight, calls.inFlight)
      // downloadDelay 代表"这一整条下载要多久"。超出预算就必须真的失败一次：
      // 上一回真机事故就是因为模拟把调用方传的参数吞了，22 条测试全绿也看不见。
      if (delay > budget) {
        setTimeout(() => {
          calls.inFlight -= 1
          fail({ errMsg: 'downloadFile:fail timeout' })
        }, 0)
        return
      }
      // 真实接口是异步回调；这里也必须异步，否则并发数测不出来
      setTimeout(() => {
        calls.inFlight -= 1
        if (Array.isArray(options.downloadFails) && options.downloadFails.includes(which)) {
          fail({ errMsg: options.downloadFailMsg || 'downloadFile:fail abort' })
          return
        }
        if (options.downloadFailMsg) {
          fail({ errMsg: options.downloadFailMsg })
          return
        }
        const status = options.downloadStatus || 200
        // 文件名带上 URL 尾巴，这样能断言"哪个文件对应哪个内容"没有错位。
        const tail = String(url).split('/').pop() || `file${which}`
        // 真实接口只给 tempFilePath，不会回显调用方传的 filePath
        const result = { statusCode: status }
        if (!options.downloadNoTempFile) result.tempFilePath = `wxfile://tmp/${tail}`
        success(result)
      }, options.downloadDelay || 0)
    },
    saveImageToPhotosAlbum({ filePath, success, fail }) {
      calls.saveImage.push(filePath)
      const err = albumFailError('saveImageToPhotosAlbum')
      albumWrites += 1
      if (err) fail(err)
      else success({})
    },
    saveVideoToPhotosAlbum({ filePath, success, fail }) {
      calls.saveVideo.push(filePath)
      const err = albumFailError('saveVideoToPhotosAlbum')
      albumWrites += 1
      if (err) fail(err)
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
