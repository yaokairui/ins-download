App({
  onError(message) {
    // 白屏比报错更难排查，兜底一句人话
    console.error(message)
    wx.showToast({ title: '出了点问题，请重试', icon: 'none' })
  },
})
