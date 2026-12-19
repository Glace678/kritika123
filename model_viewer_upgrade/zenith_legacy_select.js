// 【模块职责】读取旧查看器当前选择，向本机摄影棚申请一次交接。
// 【上游入口与下游输出】只传模型编号，成功后用短期令牌打开同源摄影棚。
// 【线程模型与不变量】失败不切走旧界面；不会从网页提交文件路径或网格摘要。
// 【安全修改指南】保留同源接口与短票格式；模型的真实授权由本机服务器检查。
const button = document.getElementById('zenith-owned-select');
button.addEventListener('click', async () => {
  const info = document.getElementById('zenith-owned-status');
  const item = document.querySelector('.model-item.selected[data-id]');
  if (!item) {
    info.textContent = '先选择已获准的模型。';
    return;
  }
  const modelId = Number(item.dataset.id);
  if (!Number.isSafeInteger(modelId) || modelId < 0) {
    return;
  }
  try {
    const reply = await fetch('/zenith-legacy/select', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({modelId}),
    });
    if (!reply.ok) {
      throw Error('当前模型没有获准的摄影剪辑。');
    }
    const {grant} = await reply.json();
    if (!/^[A-Za-z0-9_-]{32}$/.test(grant)) {
      throw Error('未取得本机摄影选择。');
    }
    location.assign('/zenith#legacy=' + grant);
  } catch (error) {
    info.textContent = error.message;
  }
});
