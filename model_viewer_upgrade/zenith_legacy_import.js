// 【模块职责】兑现本机摄影棚短票，将已许可动作送入原有上传流程。
// 【上游入口与下游输出】只从同源读取有界短票和包；复用动作文件输入的真实验证。
// 【线程模型与不变量】移除地址栏短票后才读取；失败不覆盖原有动作和画面。
// 【安全修改指南】不能用别的来源或绕过工坊验证；按字节校验响应长度和上限。
window.addEventListener('load', async () => {
  const selected = /^#legacy=([A-Za-z0-9_-]{32})$/.exec(location.hash);
  if (!selected) {
    return;
  }
  history.replaceState(null, '', location.pathname + location.search);
  const status = document.getElementById('zenith-owned-status');
  try {
    const response = await fetch('/zenith-legacy/claim', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({grant: selected[1]}),
    });
    if (!response.ok) {
      throw Error('本机摄影选择无效或已使用。');
    }
    const size = Number(response.headers.get('Content-Length'));
    if (!size || size > 8 * 1024 * 1024) {
      throw Error('已选本机动作超出上限。');
    }
    const bytes = await response.arrayBuffer();
    if (bytes.byteLength !== size) {
      throw Error('已选本机动作不完整。');
    }
    const target = document.getElementById('motion-file');
    const transfer = new DataTransfer();
    transfer.items.add(new File([bytes], 'approved-owned-motion.zip', {type: 'application/zip'}));
    target.files = transfer.files;
    target.dispatchEvent(new Event('change', {bubbles: true}));
    status.textContent = '已提交标准本机动作检验。';
  } catch (error) {
    status.textContent = error.message;
  }
});
