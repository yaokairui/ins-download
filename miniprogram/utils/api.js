const { API_BASE_URL } = require('../config')

const NETWORK_ERROR = '网络出了点问题，请重试'
const UNKNOWN_ERROR = '暂时解析失败，请稍后再试'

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
      fail() {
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

module.exports = { parseLink, toApiUrl, NETWORK_ERROR, UNKNOWN_ERROR }
