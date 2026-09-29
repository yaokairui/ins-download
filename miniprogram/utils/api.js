const { API_BASE_URL } = require('../config')

const NETWORK_ERROR = '网络出了点问题，请重试'
const UNKNOWN_ERROR = '暂时解析失败，请稍后再试'
// 隧道重启后随机域名会变，config.js 没跟着改时微信是直接拦掉的，
// 这种情况必须说清楚是地址的问题，不然大半夜只会看到一句「网络出了点问题」。
const DOMAIN_ERROR = '连不上服务器，请检查 config.js 里的后端地址'

function request(path, data, method) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: API_BASE_URL + path,
      method: method || 'GET',
      data,
      timeout: 40000,
      header: { 'content-type': 'application/json' },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data)
          return
        }
        // 后端已经把错误翻译成人话了，直接用它给的文案
        const message = res.data && res.data.message
        reject(new Error(message || (res.statusCode >= 500 ? UNKNOWN_ERROR : NETWORK_ERROR)))
      },
      fail(err) {
        const detail = (err && err.errMsg) || ''
        // 「域名没配」和「网线断了」是两个完全不同的处理动作，不能都说成网络问题
        if (/domain|合法域名|url\s*not\s*in/i.test(detail)) {
          reject(new Error(DOMAIN_ERROR))
          return
        }
        reject(new Error(NETWORK_ERROR))
      },
    })
  })
}

function parseLink(url) {
  return request('/api/instagram/parse', { url }, 'POST')
}

/**
 * 后端返回的是绝对地址。换成小程序实际连的那个 origin，
 * 这样后端 PUBLIC_BASE_URL 没配或配错时，本机调试依然能下载。
 */
function toApiUrl(absoluteUrl) {
  const path = String(absoluteUrl || '').replace(/^https?:\/\/[^/]+/, '')
  return API_BASE_URL + path
}

module.exports = { parseLink, toApiUrl, NETWORK_ERROR, UNKNOWN_ERROR, DOMAIN_ERROR }
