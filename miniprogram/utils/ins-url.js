/**
 * 客户端只做「像不像 Instagram 链接」的判断，用于剪贴板自动填入。
 * 真正的校验在后端，这里宽松一点没关系，误填了也只是多一次解析失败提示。
 *
 * 三处守卫都不是多余的：
 *   1. 开头的 (^|[^A-Za-z0-9._-]) 是左边界。协议头改成可选之后，少了它就
 *      会从 notinstagram.com/p/xxx 里截出 "instagram.com/p/xxx" 当成有效链接。
 *      没用后行断言（(?<!…)），因为老版本 iOS 的 JS 引擎不支持。
 *   2. instag(?:ram\.com|r\.am) 与后端接受的两个域名一一对应。写成
 *      instagr(?:am|r)\. 是匹配不到 instagr.am 的。
 *   3. 结尾的 (?![A-Za-z0-9_-]) 是右边界：编号超过 15 位时整条都不认，
 *      否则会把 16 位默默截成前 15 位——用户以为在下这条，实际下到了另一条帖子。
 */
const INSTAGRAM_URL_RE =
  /(^|[^A-Za-z0-9._-])((?:https?:\/\/)?(?:www\.|m\.)?instag(?:ram\.com|r\.am)\/(?:p|reel|reels|tv|s)\/[A-Za-z0-9_-]{2,15}(?![A-Za-z0-9_-])\/?)/i

function findInstagramUrl(text) {
  const matched = String(text || '').match(INSTAGRAM_URL_RE)
  if (!matched) return ''
  return `https://${matched[2].replace(/^https?:\/\//i, '')}`
}

module.exports = { findInstagramUrl }
