import { request } from '/@/utils/service';

export const apiPrefix = '/bastion/sftp/';

/**
 * ★ timeout 必须显式给：`/@/utils/service.ts` 的 `createRequestFunction`
 *   默认 `timeout = 5000`，覆盖 axios 实例的默认值。
 *   - 建连 + 列目录：远端握手 + listdir，20s 足够
 *   - 上传 / 下载：大文件可能几分钟，必须 0（不超时）
 */
const CONNECT_TIMEOUT = 20000;
const TRANSFER_TIMEOUT = 0;
/** 单片上传：最大 16M 一片，给 3 分钟足够；超时要能失败重试，不能 0（挂死） */
const CHUNK_TIMEOUT = 180000;

/** 我能操作的（write 级别）在线服务器 */
export function GetServers() {
	return request({ url: apiPrefix + 'servers/', method: 'get', timeout: CONNECT_TIMEOUT });
}

/** 某台服务器上我能用的凭据 —— 复用服务器详情下的接口，口径与 Web SSH 一致 */
export function GetCredentials(serverId: number) {
	return request({ url: `/cmdb/server/${serverId}/ssh_credentials/`, method: 'get', timeout: CONNECT_TIMEOUT });
}

export function ListDir(params: { server_id: number; credential_id: number; path?: string }) {
	return request({ url: apiPrefix + 'list/', method: 'get', params, timeout: CONNECT_TIMEOUT });
}

export function UploadFile(form: FormData, onProgress?: (percent: number) => void) {
	return request({
		url: apiPrefix + 'upload/',
		method: 'post',
		data: form,
		// ★ 必须显式声明 multipart：请求封装默认头是 application/json，
		//   axios 见到 JSON 头 + FormData 会把表单转成 JSON（文件字段直接丢失）。
		headers: { 'Content-Type': 'multipart/form-data' },
		timeout: TRANSFER_TIMEOUT,
		onUploadProgress: (e: any) => {
			if (onProgress && e.total) onProgress(Math.min(100, Math.round((e.loaded / e.total) * 100)));
		},
	});
}

/**
 * 分片上传四步：
 *   init（建任务/认领断点）→ chunk（按 offset 顺序追加）→ status（查进度）→ finish（推到目标机）
 *
 * 分片大小由后端 init 返回（4M/8M/16M 按文件大小自适应），前端不写死。
 */
export function UploadInit(payload: {
	server_id: number;
	credential_id: number;
	path: string;
	name: string;
	size: number;
	mtime?: number;
	fingerprint?: string;
	overwrite?: boolean;
}) {
	return request({ url: apiPrefix + 'upload/init/', method: 'post', data: payload, timeout: CONNECT_TIMEOUT });
}

export function UploadChunk(form: FormData) {
	return request({
		url: apiPrefix + 'upload/chunk/',
		method: 'post',
		data: form,
		headers: { 'Content-Type': 'multipart/form-data' },
		timeout: CHUNK_TIMEOUT,
	});
}

export function UploadStatus(uploadId: string) {
	return request({
		url: apiPrefix + 'upload/status/',
		method: 'get',
		params: { upload_id: uploadId },
		timeout: CONNECT_TIMEOUT,
	});
}

export function UploadFinish(uploadId: string) {
	return request({
		url: apiPrefix + 'upload/finish/',
		method: 'post',
		data: { upload_id: uploadId },
		// finish 是「堡垒机 → 目标机」那一跳，几 G 的文件可能几分钟；不设超时
		timeout: TRANSFER_TIMEOUT,
	});
}

export function Mkdir(payload: { server_id: number; credential_id: number; path: string }) {
	return request({ url: apiPrefix + 'mkdir/', method: 'post', data: payload, timeout: CONNECT_TIMEOUT });
}

export function Rename(payload: { server_id: number; credential_id: number; path: string; new_name: string }) {
	return request({ url: apiPrefix + 'rename/', method: 'post', data: payload, timeout: CONNECT_TIMEOUT });
}

export function Remove(payload: { server_id: number; credential_id: number; path: string }) {
	return request({ url: apiPrefix + 'delete/', method: 'post', data: payload, timeout: CONNECT_TIMEOUT });
}

/** 从 Content-Disposition 里取名（后端用 filename*=UTF-8'' 编码，中文不乱码） */
function filenameFromDisposition(header?: string): string {
	if (!header) return '';
	const star = /filename\*=UTF-8''([^;]+)/i.exec(header);
	if (star) {
		try {
			return decodeURIComponent(star[1]);
		} catch (e) {
			return star[1];
		}
	}
	const plain = /filename="?([^";]+)"?/i.exec(header);
	return plain ? plain[1] : '';
}

/**
 * 下载并触发浏览器保存。
 *
 * 后端正常时返回二进制流，出错时返回 JSON（code=4000）——
 * 在 responseType:'blob' 下 JSON 也被包成 Blob，必须读出来判断，
 * 否则用户只会得到一个 0 字节的失败文件（这个坑巡检导出已经踩过一次）。
 */
export async function Download(params: { server_id: number; credential_id: number; path: string }): Promise<void> {
	const res: any = await request({
		url: apiPrefix + 'download/',
		method: 'get',
		params,
		responseType: 'blob',
		timeout: TRANSFER_TIMEOUT,
	});

	const blob: Blob = res?.data instanceof Blob ? res.data : new Blob([res?.data]);
	if (blob.type && blob.type.indexOf('application/json') >= 0) {
		const text = await blob.text();
		let msg = '下载失败';
		try {
			msg = JSON.parse(text)?.msg || msg;
		} catch (e) {
			/* 保持默认提示 */
		}
		throw new Error(msg);
	}

	const name = filenameFromDisposition(res?.headers?.['content-disposition']) || 'download';
	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = name;
	link.style.display = 'none';
	document.body.appendChild(link);
	link.click();
	document.body.removeChild(link);
	// 释放要延后：立即 revoke 在部分浏览器上会让下载中断
	setTimeout(() => URL.revokeObjectURL(url), 3000);
}
