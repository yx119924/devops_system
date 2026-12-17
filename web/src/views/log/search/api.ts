import { Session } from '/@/utils/storage';
import { getBaseURL } from '/@/utils/baseUrl';
import { request } from '/@/utils/service';

/**
 * ★★ 必须显式传 timeout：`/@/utils/service.ts` 的 `createRequestFunction` 里
 *    `configDefault.timeout = 5000`，经 `Object.assign` **覆盖**了 axios 实例上的 20000
 *    ⇒ 全局 `request()` 的默认超时只有 **5s**。
 *
 *    日志检索必然 >5s：单日一个 ES 索引就有上亿条（aichem-service-log-2026.10.05
 *    = 39.3GB / 1.17 亿条），不限定时间范围时一次要扫 22 个索引。
 *    而后端 `dvadmin/log/views/source.py` 给 ES 的是 `requests.post(..., timeout=20)`。
 *
 *    ⇒ 外层 5s < 内层 20s 是**错的**：前端会先断开，把后端那句中文错误
 *      「ES 请求超时（20s）」永远埋掉，用户只看到 axios 原文
 *      `timeout of 5000ms exceeded`（本项目已踩过 3 次：Jenkins 拉取、权限面板、这里）。
 *
 *    ★ 原则：**外层超时必须 > 内层超时**。这里给 30s（> 后端 20s + nginx 600s 之下），
 *      真超时时用户看到的是后端友好的中文文案，而不是裸的 axios 报错。
 *      注意：Jenkins 那次是「把内层压到 <5s」，这里压不下去（上亿条文档），
 *      只能反向「把外层放大」——同一个 5000ms，两种相反解法。
 */
const ES_QUERY_TIMEOUT = 30000;

export function GetEsList() {
	return request({ url: '/log/es/all/', method: 'get' });
}

/** 索引模式列表（滚动索引已归并成通配模式） */
export function GetEsIndices(id: number, keyword?: string) {
	return request({ url: `/log/es/${id}/indices/`, method: 'get', params: { keyword }, timeout: ES_QUERY_TIMEOUT });
}

export function SearchLogs(id: number, params: any) {
	return request({ url: `/log/es/${id}/search/`, method: 'post', data: params, timeout: ES_QUERY_TIMEOUT });
}

/**
 * 检索页筛选项：主机 IP / 服务名。
 *
 * ★ 从 ES 做 terms 聚合取「当前索引里真实出现过的值」，不从 CMDB 或写死列表取：
 *   CMDB 会多出「有机器但没日志」的项，写死会漏掉新增服务 —— 两者都会让用户
 *   选中一个永远查不到结果的值，而页面上看不出哪里错了。
 */
export function GetEsFacets(id: number, index: string) {
	return request({ url: `/log/es/${id}/facets/`, method: 'get', params: { index }, timeout: ES_QUERY_TIMEOUT });
}

export interface SearchCriteria {
  source: number;
  index: string;
  keyword: string;
  mode: string;
  level: string;
  from: string;
  to: string;
  hosts: string[];
  services: string[];
}

export interface ExportJob {
  id: string;
  state: 'queued' | 'running' | 'ready' | 'failed';
  total: number | null;
  done: number;
  filename: string;
  size: number;
  error: string;
  updated: number;
}

export async function logExport(source: number, data: Record<string, unknown>) {
  const res: any = await request({ url: `/log/es/${source}/export/`, method: 'post', data, timeout: ES_QUERY_TIMEOUT });
  if (res.code !== 2000) throw new Error(res.msg || '操作失败');
  return res.data;
}

export async function saveExport(source: number, job: ExportJob) {
  const picker = (window as any).showSaveFilePicker;
  const handle = picker && await picker.call(window, { suggestedName: job.filename });
  const response = await fetch(getBaseURL(`/log/es/${source}/export/`), {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'JWT ' + Session.get('token') },
    body: JSON.stringify({ action: 'download', id: job.id }),
  });
  if (!response.ok || !response.body || !response.headers.get('content-type')?.includes('application/octet-stream')) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.msg || '下载失败，请检查登录状态或重新导出');
  }
  if (handle) {
    const out = await handle.createWritable();
    let bytes = 0;
    const check = new TransformStream({
      transform(chunk, controller) { bytes += chunk.byteLength; controller.enqueue(chunk); },
      flush() { if (bytes !== job.size) throw new Error('文件传输不完整'); },
    });
    await response.body.pipeThrough(check).pipeTo(out);
  } else {
    const blob = await response.blob();
    if (blob.size !== job.size) throw new Error('文件传输不完整');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = job.filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }
}
