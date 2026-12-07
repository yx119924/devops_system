import { request } from '/@/utils/service';
import { PageQuery, InfoReq } from '@fast-crud/fast-crud';

/**
 * ★ 路径前缀说明同其它模块：外层前缀由 baseURL 承担（生产 `/devops`），
 *   这里只写 `/jenkins/build_record/`，nginx 剥掉前缀后命中 django 同名路由。
 */
export const apiPrefix = '/jenkins/build_record/';

export function GetList(query: PageQuery) {
	return request({ url: apiPrefix, method: 'get', params: query });
}

export function GetObj(id: InfoReq) {
	return request({ url: apiPrefix + id + '/', method: 'get' });
}

/**
 * 回填非终态记录（把 Jenkins 上的构建号 / 结果 / 耗时拉回来）。
 *
 * ★ 必须显式传 timeout：`/@/utils/service.ts` 里 `request()` 的默认超时只有 **5000ms**，
 *   而后端这个动作的预算就是 **8 秒**（它要挨个去问 Jenkins）。不传的话前端会在第 5 秒
 *   报"请求超时"，后端却还在正常跑 —— 这个坑在 Jenkins 拉 Job 列表那次已经踩过。
 *
 * 传 ids 时只刷指定记录（详情抽屉的「刷新本条」）；不传则由后端挑
 * 「最近 10 分钟优先 + 更早欠账补齐」的一批。
 */
export function Sync(ids?: number[]) {
	return request({
		url: apiPrefix + 'sync/',
		method: 'post',
		data: ids && ids.length ? { ids } : {},
		timeout: 30000,
	});
}
