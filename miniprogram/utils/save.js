const { toApiUrl, connectError, NETWORK_ERROR } = require('./api')

const ALBUM_SCOPE = 'scope.writePhotosAlbum'

function authError(message) {
  const error = new Error(message || '需要相册权限')
  error.needSetting = true
  return error
}

/**
 * 相册授权：没问过就问一次，被拒绝过就引导去设置页。
 * 放在批量保存之前，避免下到第 5 张才发现没权限。
 */
function ensureAlbumAuth() {
  return new Promise((resolve, reject) => {
    wx.getSetting({
      success(res) {
        const state = res.authSetting[ALBUM_SCOPE]
        if (state === true) {
          resolve(true)
        } else if (state === false) {
          reject(authError())
        } else {
          wx.authorize({
            scope: ALBUM_SCOPE,
            success: () => resolve(true),
            fail: () => reject(authError()),
          })
        }
      },
      // getSetting 本身失败不应该挡住流程，真正保存时系统还会再问
      fail: () => resolve(true),
    })
  })
}

function download(item) {
  return new Promise((resolve, reject) => {
    const url = toApiUrl(item.url)
    wx.downloadFile({
      url,
      // 免费隧道实测 14~60KB/s，Instagram 原图常见 1.8MB：三路并发分摊下来一张图
      // 就要四五分钟，微信默认只等 60 秒，大文件必被掐断。
      // 官方《网络能力》只写了「默认 60s」，没写上限，也没说 iOS 会不会把更大的值截回
      // 60s —— 这一点必须真机才能确认；即使被截，失败的只是那一张，重试只补它。
      timeout: 600000,
      success(res) {
        // wx.downloadFile 的结果只在 tempFilePath 里，没有 filePath 这个字段。
        // 之前顺着模拟数据写了 res.filePath，真机上等于把成功的下载判成失败。
        const saved = res.tempFilePath
        if (res.statusCode === 200 && saved) {
          resolve(saved)
        } else if (res.statusCode === 413) {
          reject(new Error('文件太大，暂时无法保存'))
        } else if (res.statusCode === 400) {
          reject(new Error('链接已失效，请重新解析'))
        } else if (res.statusCode === 200) {
          reject(new Error('下载没拿到文件'))
        } else {
          reject(new Error(`下载失败(${res.statusCode})`))
        }
      },
      fail(err) {
        const detail = (err && err.errMsg) || 'unknown'
        console.error('downloadFile fail:', url, detail)
        // 微信只告诉我们一个 errMsg，界面上一句「网络出了点问题」排查不了，
        // 所以把去掉前缀的原因带出来（个人自用工具，宁可多显示一点）。
        const short = detail.replace(/^downloadFile:fail\s*/i, '').slice(0, 40) || '未知原因'
        if (/interrupt/i.test(detail)) {
          // 官方《网络能力》原文：小程序进入后台后，5 秒内没结束的网络请求就回调
          // fail interrupted。这种失败是微信主动掐的，不是服务器坏了——要说清回来
          // 再点一次，而且现在重试只会补没存下的那几个，不会重复往相册塞。
          reject(new Error('切到后台时微信会掐掉下载，回到前台再点一次，只补没存下的那几个'))
        } else if (/url|domain|非法/i.test(detail)) {
          // 地址被微信的域名白名单拦掉了：这是配置问题，不是网络断了
          reject(new Error(`下载地址被拦：${short}`))
        } else if (connectError(detail) !== NETWORK_ERROR) {
          // 解析不了、连不上：多半是隧道重启后随机域名变了，照解析那边同一句话说
          reject(new Error(connectError(detail)))
        } else {
          reject(new Error(`下载未完成：${short}`))
        }
      },
    })
  })
}

function writeToAlbum(filePath, type) {
  const api = type === 'video' ? 'saveVideoToPhotosAlbum' : 'saveImageToPhotosAlbum'
  return new Promise((resolve, reject) => {
    wx[api]({
      filePath,
      success: () => resolve(true),
      fail(err) {
        const message = (err && err.errMsg) || ''
        console.error(`${api} fail:`, filePath, message)
        if (/auth deny|authorize denied|permission/i.test(message)) {
          reject(authError())
        } else if (/file type|invalid file|format/i.test(message)) {
          reject(new Error('相册认不出文件格式'))
        } else {
          reject(new Error(type === 'video' ? '视频保存失败' : '图片保存失败'))
        }
      },
    })
  })
}

const DOWNLOAD_CONCURRENCY = 3

/**
 * 并发把文件下到本地。串行下载是图集慢的主因（6 张图要等 6 次往返），
 * 3 路并发能把总时间压到接近最慢那一张。
 * 下载进度也报出去——隧道慢的时候这几秒整段卡在「准备中」，用户以为没反应。
 */
async function downloadAll(items, onProgress) {
  const results = new Array(items.length)
  let next = 0
  let done = 0
  onProgress(0, items.length, 'download')
  const workers = Array.from(
    { length: Math.min(DOWNLOAD_CONCURRENCY, items.length) },
    async () => {
      while (next < items.length) {
        const index = next
        next += 1
        try {
          results[index] = { path: await download(items[index]) }
        } catch (error) {
          results[index] = { error }
        }
        done += 1
        onProgress(done, items.length, 'download')
      }
    },
  )
  await Promise.all(workers)
  return results
}

/**
 * 先并发下载，再按 Instagram 的原始顺序逐个写相册（iOS 并发写相册不稳，
 * 而且顺序写入才能保证相册里的排列和图集一致）。
 * 单个文件失败只计数，不中断整批。
 * 相册权限中途被关掉时不再往外抛：已经存好的数量对用户有用，
 * 所以带着 saved 数量和 needSetting 一起返回，由页面两头都说到。
 */
async function saveAll(items, onProgress) {
  const downloaded = await downloadAll(items, onProgress)
  let saved = 0
  let failed = 0
  let reason = ''
  let needSetting = false
  const savedItems = []
  for (let index = 0; index < items.length; index += 1) {
    onProgress(index + 1, items.length, 'album')
    const entry = downloaded[index]
    try {
      if (entry.error) throw entry.error
      await writeToAlbum(entry.path, items[index].type)
      saved += 1
      // 哪几个已经进相册了要说得出来：剩下的下一次只补剩下的，
      // 不然重一次点就把好的那几个再存一遍，相册里全是重复。
      savedItems.push(items[index])
    } catch (err) {
      if (err && err.needSetting) {
        needSetting = true
        break
      }
      failed += 1
      if (!reason) reason = (err && err.message) || '保存失败'
    }
  }
  return { saved, failed, reason, needSetting, savedItems }
}

module.exports = { ensureAlbumAuth, saveAll }
