/**
 * 客户端只做「像不像 Instagram 链接」的判断，用于剪贴板自动填入。
 * 真正的校验在后端，这里宽松一点没关系，误填了也只是多一次解析失败提示。
 */
const INSTAGRAM_URL_RE =
  /https?:\/\/(?:www\.|m\.)?instagr(?:am|r)\.[a-z]{2,6}\/(?:p|reel|reels|tv|s)\/[A-Za-z0-9_-]{2,15}\/?/i

function findInstagramUrl(text) {
  const matched = String(text || '').match(INSTAGRAM_URL_RE)
  return matched ? matched[0] : ''
}

module.exports = { findInstagramUrl }
