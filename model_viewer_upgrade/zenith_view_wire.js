// 【模块职责】按原有本机端点获取明确选择的资源和 JSON 结果。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。

async function fetchData(path, file) {
  const options = {cache: 'no-store'};
  if (file) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/octet-stream'};
    options.body = file;
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const error = Error(data.error || '本机预览失败');
    error.motionGone = response.status === 404 && data.code === 'motion-gone';
    throw error;
  }
  return data;
}

export {fetchData};
