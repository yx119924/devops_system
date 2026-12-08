<template>
	<div class="file-transfer">
		<!-- ==================== 左：资产 ==================== -->
		<aside class="asset-pane">
			<div class="pane-head">
				<span class="pane-title">资产</span>
				<el-button link :icon="Refresh" :loading="serversLoading" @click="loadServers" />
			</div>
			<el-input v-model="keyword" size="small" placeholder="搜索主机名 / IP / 机房" clearable class="asset-search" />
			<div class="asset-list" v-loading="serversLoading">
				<div
					v-for="s in filteredServers"
					:key="s.id"
					class="asset-item"
					:class="{ active: activeServer && activeServer.id === s.id }"
					@click="selectServer(s)"
				>
					<div class="asset-name" :title="s.hostname">{{ s.hostname }}</div>
					<div class="asset-meta">{{ s.ip }}:{{ s.ssh_port }}<span v-if="s.idc"> · {{ s.idc }}</span></div>
				</div>
				<el-empty v-if="!serversLoading && !filteredServers.length" description="没有可操作的服务器" :image-size="56" />
			</div>
		</aside>

		<!-- ==================== 右：远端文件 ==================== -->
		<section class="file-pane">
			<div class="file-head">
				<div class="head-left">
					<template v-if="activeServer">
						<span class="server-title">{{ activeServer.hostname }}</span>
						<span class="server-ip">{{ activeServer.ip }}:{{ activeServer.ssh_port }}</span>
						<el-tag v-if="activeServer.environment" size="small" effect="plain">{{ activeServer.environment }}</el-tag>
					</template>
					<span v-else class="server-title muted">请选择左侧服务器</span>
				</div>
				<div class="head-right">
					<el-select
						v-model="credentialId"
						size="small"
						placeholder="选择凭据"
						style="width: 260px"
						:disabled="!credentials.length"
						@change="reconnect"
					>
						<el-option v-for="c in credentials" :key="c.id" :label="`${c.name}（${c.username}）`" :value="c.id" />
					</el-select>
				</div>
			</div>

			<div class="file-toolbar">
				<el-button-group>
					<el-button size="small" :disabled="!connected || !parent" @click="open(parent)">上级</el-button>
					<el-button size="small" :disabled="!connected" :loading="loading" @click="refresh">刷新</el-button>
				</el-button-group>
				<el-button size="small" :disabled="!connected" @click="goHome">家目录</el-button>
				<el-divider direction="vertical" />
				<el-button size="small" :disabled="!connected" :icon="FolderAdd" @click="doMkdir">新建文件夹</el-button>
				<el-upload action="#" :show-file-list="false" :http-request="doUpload" multiple :disabled="!connected">
					<el-button size="small" type="primary" :icon="Upload" :disabled="!connected" :loading="uploading">
						{{ uploading && uploadPercent > 0 && uploadPercent < 100 ? `上传中 ${uploadPercent}%` : '上传' }}
					</el-button>
				</el-upload>
				<span class="toolbar-tip" v-if="connected">双击文件夹进入，双击文件下载</span>
			</div>

			<el-breadcrumb v-if="connected" class="breadcrumb" separator="/">
				<el-breadcrumb-item v-for="(seg, i) in breadcrumbs" :key="i">
					<a class="crumb" @click="open(seg.path)">{{ seg.label }}</a>
				</el-breadcrumb-item>
			</el-breadcrumb>

			<div class="table-wrap">
				<el-table
					v-loading="loading"
					:data="entries"
					size="small"
					height="100%"
					row-key="path"
					:empty-text="connected ? '目录为空' : '选择左侧服务器后自动连接'"
					@row-dblclick="onRowDblclick"
				>
					<el-table-column label="名称" min-width="300" show-overflow-tooltip>
						<template #default="{ row }">
							<span class="entry-name" :class="{ dir: row.is_dir }" @click="row.is_dir && open(row.path)">
								<el-icon><Folder v-if="row.is_dir" /><Document v-else /></el-icon>
								<span>{{ row.name }}</span>
							</span>
						</template>
					</el-table-column>
					<el-table-column label="大小" width="110" align="right">
						<template #default="{ row }">{{ row.is_dir ? '—' : humanSize(row.size) }}</template>
					</el-table-column>
					<el-table-column prop="mtime" label="修改时间" width="168" />
					<el-table-column prop="mode" label="权限" width="116" />
					<el-table-column label="操作" width="196" fixed="right">
						<template #default="{ row }">
							<el-button link type="primary" size="small" :disabled="row.is_dir" @click="doDownload(row)">下载</el-button>
							<el-button link type="primary" size="small" @click="doRename(row)">重命名</el-button>
							<el-button link type="danger" size="small" @click="doDelete(row)">删除</el-button>
						</template>
					</el-table-column>
				</el-table>
			</div>

			<div class="file-foot">
				<span v-if="connected && currentCredential">登录账号：{{ currentCredential.username }}（{{ currentCredential.name }}）</span>
				<span v-else>—</span>
				<span>共 {{ entries.length }} 项</span>
			</div>
		</section>
	</div>
</template>

<script lang="ts">
import { computed, defineComponent, onMounted, ref } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import { Document, Folder, FolderAdd, Refresh, Upload } from '@element-plus/icons-vue';
import * as api from './api';

interface AssetServer {
	id: number;
	hostname: string;
	ip: string;
	ssh_port: number;
	idc?: string;
	environment?: string;
	os?: string;
}

interface RemoteEntry {
	name: string;
	path: string;
	is_dir: boolean;
	size: number;
	mtime: string;
	mode: string;
}

export default defineComponent({
	name: 'cmdbTransfer',
	setup() {
		// ---------- 资产 ----------
		const servers = ref<AssetServer[]>([]);
		const serversLoading = ref(false);
		const keyword = ref('');
		const activeServer = ref<AssetServer | null>(null);

		// ---------- 凭据 ----------
		const credentials = ref<any[]>([]);
		const credentialId = ref<number | null>(null);

		// ---------- 远端目录 ----------
		const connected = ref(false);
		const loading = ref(false);
		const path = ref('');
		const parent = ref('');
		const home = ref('');
		const entries = ref<RemoteEntry[]>([]);

		// ---------- 上传 ----------
		const uploading = ref(false);
		const uploadPercent = ref(0);

		const filteredServers = computed(() => {
			const kw = keyword.value.trim().toLowerCase();
			if (!kw) return servers.value;
			return servers.value.filter((s) =>
				[s.hostname, s.ip, s.idc || '', s.environment || ''].join(' ').toLowerCase().includes(kw)
			);
		});

		const currentCredential = computed(() => credentials.value.find((c) => c.id === credentialId.value) || null);

		const breadcrumbs = computed(() => {
			const segs = path.value.split('/').filter(Boolean);
			const list = [{ label: '/', path: '/' }];
			let acc = '';
			segs.forEach((s) => {
				acc += '/' + s;
				list.push({ label: s, path: acc });
			});
			return list;
		});

		const humanSize = (size: number) => {
			if (!size) return '0 B';
			const units = ['B', 'KB', 'MB', 'GB', 'TB'];
			let v = size;
			let i = 0;
			while (v >= 1024 && i < units.length - 1) {
				v /= 1024;
				i += 1;
			}
			return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
		};

		// ---------- 加载 ----------
		const loadServers = async () => {
			serversLoading.value = true;
			try {
				const res: any = await api.GetServers();
				servers.value = res?.data || [];
				// 首次进入自动选中第一台，省一次点击
				if (!activeServer.value && servers.value.length) {
					await selectServer(servers.value[0]);
				}
			} catch (e) {
				/* 全局拦截器已提示 */
			} finally {
				serversLoading.value = false;
			}
		};

		const selectServer = async (s: AssetServer) => {
			if (activeServer.value && activeServer.value.id === s.id) return;
			activeServer.value = s;
			connected.value = false;
			entries.value = [];
			path.value = '';
			parent.value = '';
			home.value = '';
			credentials.value = [];
			credentialId.value = null;
			await loadCredentials();
			if (credentialId.value) await open('');
		};

		const loadCredentials = async () => {
			if (!activeServer.value) return;
			try {
				const res: any = await api.GetCredentials(activeServer.value.id);
				credentials.value = res?.data || [];
				if (credentials.value.length) {
					credentialId.value = credentials.value[0].id;
				} else {
					ElMessage.warning('该服务器没有可用凭据，请联系运维在「凭据管理」中配置');
				}
			} catch (e) {
				/* 全局拦截器已提示 */
			}
		};

		/** 打开目录；path 为空表示进家目录 */
		const open = async (target?: string) => {
			if (!activeServer.value || !credentialId.value) return;
			loading.value = true;
			try {
				const res: any = await api.ListDir({
					server_id: activeServer.value.id,
					credential_id: credentialId.value,
					path: target || '',
				});
				if (res.code !== 2000) return; // 拦截器已弹提示
				path.value = res.data.path;
				parent.value = res.data.parent;
				home.value = res.data.home;
				entries.value = res.data.entries || [];
				connected.value = true;
			} catch (e) {
				connected.value = false;
			} finally {
				loading.value = false;
			}
		};

		const refresh = () => open(path.value);
		const goHome = () => open(home.value || '');
		const reconnect = () => open(path.value || '');

		const onRowDblclick = (row: RemoteEntry) => {
			if (row.is_dir) open(row.path);
			else doDownload(row);
		};

		// ---------- 上传 ----------
		/**
		 * 多选文件时 el-upload 会**并发**调 http-request —— 每个文件各开一条 SFTP
		 * 连接。浏览器一次选 20 个文件就是 20 条 SSH 会话，目标机 sshd 的
		 * MaxSessions/MaxStartups 很容易被打满。这里串成队列，一次只传一个。
		 */
		let uploadQueue: Promise<any> = Promise.resolve();

		const doUpload = (option: any) => {
			uploadQueue = uploadQueue.then(() => uploadOne(option)).catch(() => undefined);
			return uploadQueue;
		};

		/** ≤64M 走单请求（已验证的路径）；更大的走分片，绕开 nginx 100M 与整包解析 */
		const SINGLE_LIMIT = 64 * 1024 * 1024;

		const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

		const uploadOne = async (option: any) => {
			if (!activeServer.value || !credentialId.value) return;
			const file: File = option.file;
			const target = path.value;

			uploading.value = true;
			uploadPercent.value = 0;
			try {
				if (file.size > SINGLE_LIMIT) {
					await chunkedUpload(file, target);
				} else {
					await singleShotUpload(file, target);
				}
			} catch (e: any) {
				// 用户点了取消（ElMessageBox 以字符串 'cancel' reject）
				if (e !== 'cancel' && e !== 'close' && e?.message) {
					ElMessage.error(e.message);
				}
			} finally {
				uploading.value = false;
				uploadPercent.value = 0;
			}
		};

		/** 小文件：一次请求传完（后端 /upload/） */
		const singleShotUpload = async (file: File, target: string) => {
			const buildForm = (overwrite: boolean) => {
				const form = new FormData();
				form.append('server_id', String(activeServer.value!.id));
				form.append('credential_id', String(credentialId.value));
				form.append('path', target);
				if (overwrite) form.append('overwrite', '1');
				form.append('file', file, file.name);
				return form;
			};

			let res: any;
			try {
				res = await api.UploadFile(buildForm(false), (p) => (uploadPercent.value = p));
			} catch (e: any) {
				// 同名文件：后端用 ErrorResponse 返回，data.exists=true
				if (!e?.data?.exists) throw e;
				await ElMessageBox.confirm(`「${file.name}」已存在，是否覆盖？`, '覆盖确认', {
					type: 'warning',
					confirmButtonText: '覆盖',
					cancelButtonText: '取消',
				});
				uploadPercent.value = 0;
				res = await api.UploadFile(buildForm(true), (p) => (uploadPercent.value = p));
			}
			if (res?.code === 2000) {
				ElMessage.success(`已上传「${file.name}」`);
				await refresh();
			}
		};

		/**
		 * 大文件：init → 分片 → finish。
		 *
		 * 断点续传的"续"靠**指纹认领**：浏览器不允许页面自己读本地文件，
		 * 所以刷新后必须重新选同一个文件，用「文件名 + 大小 + 修改时间」让后端
		 * 认出这是同一个任务（4M/8M/16M 分片大小由后端 init 返回）。
		 */
		const chunkedUpload = async (file: File, target: string) => {
			const basePayload: any = {
				server_id: activeServer.value!.id,
				credential_id: credentialId.value,
				path: target,
				name: file.name,
				size: file.size,
				mtime: file.lastModified,
				fingerprint: `${file.name}|${file.size}|${file.lastModified}`,
			};

			let init: any;
			try {
				init = await api.UploadInit(basePayload);
			} catch (e: any) {
				// 同名文件：确认后再 init（先问再传，避免传完几个 G 才发现要覆盖）
				if (!e?.data?.exists) throw e;
				await ElMessageBox.confirm(
					`目标目录已存在「${file.name}」（${humanSize(file.size)}），是否覆盖？`,
					'覆盖确认',
					{ type: 'warning', confirmButtonText: '覆盖', cancelButtonText: '取消' }
				);
				init = await api.UploadInit({ ...basePayload, overwrite: true });
			}

			const uploadId: string = init.data.upload_id;
			const chunkSize: number = init.data.chunk_size || 4 * 1024 * 1024;
			let offset: number = init.data.received || 0;
			if (offset > 0) {
				uploadPercent.value = Math.round((offset / file.size) * 100);
				ElMessage.info(`检测到未完成的上传，从 ${uploadPercent.value}% 继续`);
			}

			while (offset < file.size) {
				const end = Math.min(offset + chunkSize, file.size);
				let next = offset;
				let lastError: any = null;

				for (let attempt = 0; attempt < 3; attempt += 1) {
					try {
						const form = new FormData();
						form.append('upload_id', uploadId);
						form.append('offset', String(offset));
						form.append('chunk', file.slice(offset, end), 'chunk');
						const res: any = await api.UploadChunk(form);
						next = res.data.received;
						lastError = null;
						break;
					} catch (e: any) {
						lastError = e;
						// 服务端回传了它的真实字节数：以它为准对齐，本片不算失败
						if (e?.data?.received != null) {
							next = e.data.received;
							lastError = null;
							break;
						}
						if (attempt < 2) await sleep(1000 * Math.pow(2, attempt));
					}
				}

				if (lastError) throw lastError;
				if (next === offset) throw new Error('分片没有前进，已停止上传（请刷新后重试）');
				offset = next;
				// 最后一片传完还要 finish 推送，进度先停在 99%，别让用户以为已经落盘
				uploadPercent.value = Math.min(99, Math.round((offset / file.size) * 100));
			}

			const fin: any = await api.UploadFinish(uploadId);
			if (fin?.code === 2000) {
				ElMessage.success(`已上传「${file.name}」（${humanSize(file.size)}）`);
				await refresh();
			}
		};

		// ---------- 下载 ----------
		const doDownload = async (row: RemoteEntry) => {
			if (!activeServer.value || !credentialId.value || row.is_dir) return;
			try {
				await api.Download({
					server_id: activeServer.value.id,
					credential_id: credentialId.value,
					path: row.path,
				});
			} catch (e: any) {
				ElMessage.error(e?.message || '下载失败');
			}
		};

		// ---------- 新建目录 ----------
		const doMkdir = async () => {
			if (!activeServer.value || !credentialId.value) return;
			try {
				const { value } = await ElMessageBox.prompt('请输入文件夹名称', '新建文件夹', {
					inputPattern: /^[^/\\]+$/,
					inputErrorMessage: '名称不能为空，也不能包含 / 或 \\',
					confirmButtonText: '创建',
					cancelButtonText: '取消',
				});
				const name = (value || '').trim();
				if (!name) return;
				const target = path.value === '/' ? '/' + name : path.value + '/' + name;
				const res: any = await api.Mkdir({
					server_id: activeServer.value.id,
					credential_id: credentialId.value,
					path: target,
				});
				if (res.code === 2000) {
					ElMessage.success('目录已创建');
					await refresh();
				}
			} catch (e: any) {
				if (e !== 'cancel' && e !== 'close') {
					/* 全局拦截器已提示 */
				}
			}
		};

		// ---------- 重命名 ----------
		const doRename = async (row: RemoteEntry) => {
			if (!activeServer.value || !credentialId.value) return;
			try {
				const { value } = await ElMessageBox.prompt('请输入新名称', `重命名「${row.name}」`, {
					inputValue: row.name,
					inputPattern: /^[^/\\]+$/,
					inputErrorMessage: '名称不能为空，也不能包含 / 或 \\',
					confirmButtonText: '确定',
					cancelButtonText: '取消',
				});
				const name = (value || '').trim();
				if (!name || name === row.name) return;
				const res: any = await api.Rename({
					server_id: activeServer.value!.id,
					credential_id: credentialId.value,
					path: row.path,
					new_name: name,
				});
				if (res.code === 2000) {
					ElMessage.success('重命名成功');
					await refresh();
				}
			} catch (e: any) {
				if (e !== 'cancel' && e !== 'close') {
					/* 全局拦截器已提示 */
				}
			}
		};

		// ---------- 删除 ----------
		const doDelete = async (row: RemoteEntry) => {
			if (!activeServer.value || !credentialId.value) return;
			try {
				await ElMessageBox.confirm(
					row.is_dir
						? `确定删除空目录「${row.name}」？目录非空时不会被删除。`
						: `确定删除文件「${row.name}」？删除后无法恢复。`,
					'删除确认',
					{ type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
				);
			} catch (e) {
				return; // 取消
			}
			try {
				const res: any = await api.Remove({
					server_id: activeServer.value.id,
					credential_id: credentialId.value,
					path: row.path,
				});
				if (res.code === 2000) {
					ElMessage.success('删除成功');
					await refresh();
				}
			} catch (e) {
				/* 全局拦截器已提示 */
			}
		};

		onMounted(loadServers);

		return {
			// 资产
			servers,
			serversLoading,
			keyword,
			filteredServers,
			activeServer,
			loadServers,
			selectServer,
			// 凭据
			credentials,
			credentialId,
			currentCredential,
			reconnect,
			// 目录
			connected,
			loading,
			path,
			parent,
			home,
			entries,
			breadcrumbs,
			open,
			refresh,
			goHome,
			onRowDblclick,
			humanSize,
			// 上传
			uploading,
			uploadPercent,
			doUpload,
			// 文件操作
			doDownload,
			doMkdir,
			doRename,
			doDelete,
			// 图标
			Folder,
			Document,
			Refresh,
			Upload,
			FolderAdd,
		};
	},
});
</script>

<style scoped lang="scss">
.file-transfer {
	display: flex;
	gap: 12px;
	height: calc(100vh - 140px);
	min-height: 520px;
	padding: 12px;
	box-sizing: border-box;
	background: var(--el-bg-color-page, #f5f7fa);
}

/* ---------- 左：资产 ---------- */
.asset-pane {
	display: flex;
	flex-direction: column;
	width: 258px;
	flex-shrink: 0;
	background: #fff;
	border-radius: 4px;
	box-shadow: 0 1px 4px rgb(0 0 0 / 6%);
	padding: 10px;
	box-sizing: border-box;
}
.pane-head {
	display: flex;
	align-items: center;
	justify-content: space-between;
	margin-bottom: 8px;
}
.pane-title {
	font-size: 14px;
	font-weight: 600;
	color: #303133;
}
.asset-search {
	margin-bottom: 8px;
}
.asset-list {
	flex: 1;
	overflow-y: auto;
	margin: 0 -4px;
	padding: 0 4px;
}
.asset-item {
	padding: 8px 10px;
	border-radius: 4px;
	cursor: pointer;
	transition: background 0.15s;
	&:hover {
		background: #f2f6fc;
	}
	&.active {
		background: #ecf5ff;
		.asset-name {
			color: var(--el-color-primary, #409eff);
			font-weight: 600;
		}
	}
}
.asset-name {
	font-size: 13px;
	color: #303133;
	overflow: hidden;
	text-overflow: ellipsis;
	white-space: nowrap;
}
.asset-meta {
	margin-top: 2px;
	font-size: 12px;
	color: #909399;
	overflow: hidden;
	text-overflow: ellipsis;
	white-space: nowrap;
}

/* ---------- 右：文件 ---------- */
.file-pane {
	flex: 1;
	min-width: 0;
	display: flex;
	flex-direction: column;
	background: #fff;
	border-radius: 4px;
	box-shadow: 0 1px 4px rgb(0 0 0 / 6%);
	padding: 10px 12px;
	box-sizing: border-box;
}
.file-head {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	padding-bottom: 8px;
	border-bottom: 1px solid #ebeef5;
}
.head-left {
	display: flex;
	align-items: center;
	gap: 10px;
	min-width: 0;
}
.server-title {
	font-size: 15px;
	font-weight: 600;
	color: #303133;
	&.muted {
		font-weight: 400;
		color: #909399;
	}
}
.server-ip {
	font-size: 12px;
	color: #909399;
}
.file-toolbar {
	display: flex;
	align-items: center;
	gap: 8px;
	padding: 10px 0;
	flex-wrap: wrap;
}
.toolbar-tip {
	font-size: 12px;
	color: #c0c4cc;
}
.breadcrumb {
	padding-bottom: 8px;
	font-size: 13px;
}
.crumb {
	cursor: pointer;
	color: var(--el-color-primary, #409eff);
	&:hover {
		text-decoration: underline;
	}
}
.table-wrap {
	flex: 1;
	min-height: 0;
}
.entry-name {
	display: inline-flex;
	align-items: center;
	gap: 6px;
	cursor: default;
	&.dir {
		cursor: pointer;
		color: #303133;
		&:hover {
			color: var(--el-color-primary, #409eff);
		}
	}
}
.file-foot {
	display: flex;
	align-items: center;
	justify-content: space-between;
	padding-top: 8px;
	font-size: 12px;
	color: #909399;
	border-top: 1px solid #ebeef5;
}
</style>
