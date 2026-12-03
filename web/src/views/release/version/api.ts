import { request } from '/@/utils/service';
import { PageQuery, AddReq, DelReq, EditReq, InfoReq } from '@fast-crud/fast-crud';

/**
 * ★ 路径前缀说明：外层前缀统一由 baseURL 承担（生产 `/devops`），
 * 这里只写业务段 `/release/version/`，实际请求是 `/devops/release/version/`；
 * nginx 的 `rewrite ^/devops/(.*)$ /$1 break;` 剥掉外层后，django 收到
 * `/release/version/`，命中后端 `path("release/...")`。
 */
export const apiPrefix = '/release/version/';
export const itemPrefix = '/release/version_item/';

// ---------------- 版本主表 ----------------
export function GetList(query: PageQuery) {
	return request({ url: apiPrefix, method: 'get', params: query });
}

export function GetObj(id: InfoReq) {
	return request({ url: apiPrefix + id + '/', method: 'get' });
}

export function AddObj(obj: AddReq) {
	return request({ url: apiPrefix, method: 'post', data: obj });
}

export function UpdateObj(obj: EditReq) {
	return request({ url: apiPrefix + obj.id + '/', method: 'put', data: obj });
}

export function DelObj(id: DelReq) {
	return request({ url: apiPrefix + id + '/', method: 'delete', data: { id } });
}

// ---------------- 版本明细 ----------------
/**
 * ★ 这里在 api 层就把 `{code,data,msg}` 解开成数组：
 *   明细接口关掉了分页（`pagination_class = None`），后端返回的是
 *   `SuccessResponse(data=[...])`；如果让组件自己判 `res.data.records || res.data`，
 *   将来接口一改（比如恢复分页）就会静默变成空表格 —— 解包只写一处。
 */
export async function GetItems(versionId: number): Promise<any[]> {
	const res: any = await request({ url: itemPrefix, method: 'get', params: { version_id: versionId } });
	const rows = res?.data;
	return Array.isArray(rows) ? rows : rows?.records || [];
}

export function AddItem(obj: any) {
	return request({ url: itemPrefix, method: 'post', data: obj });
}

export function UpdateItem(obj: any) {
	return request({ url: itemPrefix + obj.id + '/', method: 'put', data: obj });
}

export function DelItem(id: number) {
	return request({ url: itemPrefix + id + '/', method: 'delete', data: { id } });
}

// ---------------- 复制 / 下拉 ----------------
/** 把源版本的全部明细复制到目标版本（一律 is_changed=false） */
export function CopyItems(versionId: number, fromVersionId: number) {
	return request({
		url: apiPrefix + versionId + '/copy_items/',
		method: 'post',
		data: { from_version_id: fromVersionId },
	});
}

/** 服务名候选（历史 distinct，零维护） */
export async function GetServiceOptions(): Promise<any[]> {
	const res: any = await request({ url: apiPrefix + 'service_options/', method: 'get' });
	return res?.data || [];
}

/**
 * 环境 / 实验室的下拉候选：同样来自已登记的历史值。
 * 返回 `{ environments: [{label,value}], labs: [...] }`。
 */
export async function GetLabelOptions(): Promise<{ environments: any[]; labs: any[] }> {
	const res: any = await request({ url: apiPrefix + 'label_options/', method: 'get' });
	const d = res?.data || {};
	return { environments: d.environments || [], labs: d.labs || [] };
}

/** 版本下拉（复制来源用）。取一页足够，台账一年也就几十条 */
export async function GetVersionOptions(): Promise<any[]> {
	const res: any = await request({ url: apiPrefix, method: 'get', params: { page: 1, limit: 500 } });
	const rows = res?.data?.records || res?.data;
	return Array.isArray(rows) ? rows : [];
}
