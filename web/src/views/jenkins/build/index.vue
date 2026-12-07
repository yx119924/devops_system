<template>
	<fs-page>
		<el-alert
			class="trace-tip"
			type="info"
			:closable="false"
			show-icon
			title="Jenkins 页面只会显示共用账号（Started by user jenkins）；谁点的构建只记录在这里。台账保留 90 天。"
		/>
		<fs-crud ref="crudRef" v-bind="crudBinding" />

		<el-drawer v-model="drawerVisible" :title="drawerTitle" size="640px" destroy-on-close>
			<div v-if="detail" class="detail">
				<el-descriptions :column="2" border size="small">
					<el-descriptions-item label="Job" :span="2">{{ detail.job_full_path }}</el-descriptions-item>
					<el-descriptions-item label="触发人">{{ detail.trigger_user_name || '—' }}</el-descriptions-item>
					<el-descriptions-item label="来源">{{ sourceLabel(detail.trigger_source) }}</el-descriptions-item>
					<el-descriptions-item label="触发时间">{{ detail.create_datetime || '—' }}</el-descriptions-item>
					<el-descriptions-item label="触发 IP">{{ detail.trigger_ip || '—' }}</el-descriptions-item>
					<el-descriptions-item label="状态">
						<el-tag :type="statusTag(detail.status).type" size="small">{{ statusTag(detail.status).label }}</el-tag>
					</el-descriptions-item>
					<el-descriptions-item label="构建号">
						{{ detail.build_number ? '#' + detail.build_number : '—' }}
					</el-descriptions-item>
					<el-descriptions-item label="耗时">{{ formatDuration(detail.duration_ms) }}</el-descriptions-item>
					<el-descriptions-item label="开始时间">{{ detail.started_at || '—' }}</el-descriptions-item>
					<el-descriptions-item label="结束时间">{{ detail.finished_at || '—' }}</el-descriptions-item>
					<el-descriptions-item label="最后回填" :span="2">{{ detail.last_sync_at || '—' }}</el-descriptions-item>
					<el-descriptions-item v-if="detail.description" label="备注" :span="2">
						<span class="remark">{{ detail.description }}</span>
					</el-descriptions-item>
				</el-descriptions>

				<div class="block-title">构建参数</div>
				<pre class="code">{{ prettyParams }}</pre>

				<div class="drawer-actions">
					<el-button size="small" :loading="syncing" @click="refreshOne">刷新本条</el-button>
					<el-button size="small" type="primary" :disabled="!detail.job_url" @click="openJenkins">
						到 Jenkins
					</el-button>
				</div>
			</div>
		</el-drawer>
	</fs-page>
</template>

<script lang="ts">
import { onMounted, onBeforeUnmount, getCurrentInstance, defineComponent, ref, computed } from 'vue';
import { useFs } from '@fast-crud/fast-crud';
import { ElMessage } from 'element-plus';
import { createCrudOptions, formatDuration } from './crud';
import * as api from './api';

const STATUS_TAG: Record<string, { label: string; type: any }> = {
	pending: { label: '排队中', type: 'info' },
	running: { label: '构建中', type: 'primary' },
	success: { label: '成功', type: 'success' },
	failure: { label: '失败', type: 'danger' },
	aborted: { label: '已中止', type: 'info' },
	unstable: { label: '不稳定', type: 'warning' },
	not_built: { label: '未构建', type: 'info' },
	unknown: { label: '待核对', type: 'warning' },
};

export default defineComponent({
	name: 'jenkinsBuildRecord',
	setup() {
		const instance = getCurrentInstance();
		const drawerVisible = ref(false);
		const detail = ref<any>(null);
		const syncing = ref(false);

		const context: any = {
			componentName: instance?.type.name,
			openDetail: (row: any) => {
				detail.value = row;
				drawerVisible.value = true;
			},
		};
		const { crudBinding, crudRef, crudExpose } = useFs({ createCrudOptions, context });

		// ── 结果回填 ────────────────────────────────────────────────────────
		// ★ 刻意不做后端定时任务（celery 镜像有坑，且 90 天清理已经用惰性策略）：
		//   只在有人打开本页面时回填，30 秒一轮，标签页隐藏时跳过 —— 不占那 4 个 worker 槽。
		let timer: any = null;

		const reloadDetail = async () => {
			if (!detail.value?.id) return;
			const fresh: any = await api.GetObj(detail.value.id);
			if (fresh.code === 2000) detail.value = fresh.data;
		};

		const syncNow = async () => {
			try {
				const res: any = await api.Sync();
				if (res.code === 2000 && res.data?.updated > 0) {
					crudExpose.doRefresh();
					if (drawerVisible.value) await reloadDetail();
				}
			} catch (e) {
				// 轮询失败静默：网络抖动不该每 30 秒弹一次红条
			}
		};

		const refreshOne = async () => {
			if (!detail.value?.id) return;
			syncing.value = true;
			try {
				const res: any = await api.Sync([detail.value.id]);
				await reloadDetail();
				crudExpose.doRefresh();
				ElMessage.success(res.msg || '已刷新');
			} catch (e: any) {
				ElMessage.error(e?.message || '刷新失败');
			} finally {
				syncing.value = false;
			}
		};

		onMounted(() => {
			crudExpose.doRefresh();
			syncNow();
			timer = setInterval(() => {
				if (!document.hidden) syncNow();
			}, 30000);
		});

		onBeforeUnmount(() => {
			if (timer) {
				clearInterval(timer);
				timer = null;
			}
		});

		// ── 展示辅助 ────────────────────────────────────────────────────────
		const sourceLabel = (v: string) => ({ page: '构建发布页', pipeline: '流水线' } as any)[v] || v || '—';
		const statusTag = (v: string) => STATUS_TAG[v] || { label: v || '—', type: 'info' };
		const prettyParams = computed(() => {
			const p = detail.value?.parameters;
			if (!p || !Object.keys(p).length) return '（本次构建没有填参数）';
			return JSON.stringify(p, null, 2);
		});
		const openJenkins = () => {
			if (detail.value?.job_url) window.open(detail.value.job_url, '_blank');
		};
		const drawerTitle = computed(() =>
			detail.value ? `构建记录 #${detail.value.build_number || '—'}` : '构建记录'
		);

		return {
			crudBinding,
			crudRef,
			drawerVisible,
			detail,
			syncing,
			refreshOne,
			sourceLabel,
			statusTag,
			prettyParams,
			openJenkins,
			drawerTitle,
			formatDuration,
		};
	},
});
</script>

<style scoped>
.trace-tip {
	margin-bottom: 12px;
}
.detail .block-title {
	margin: 18px 0 8px;
	font-size: 13px;
	font-weight: 600;
	color: var(--el-text-color-primary);
}
.detail .code {
	background: var(--el-fill-color-light);
	border: 1px solid var(--el-border-color-lighter);
	border-radius: 4px;
	padding: 10px 12px;
	font-size: 12px;
	line-height: 1.6;
	max-height: 260px;
	overflow: auto;
	white-space: pre-wrap;
	word-break: break-all;
	margin: 0;
}
.detail .remark {
	color: var(--el-text-color-regular);
	font-size: 12px;
}
.drawer-actions {
	margin-top: 18px;
	display: flex;
	gap: 8px;
}
/* 方案 A 布局：actionbar 浮到搜索栏右侧（本页无新增按钮，与全站一致） */
:deep(.fs-crud) {
	position: relative;
}
:deep(.fs-crud-actionbar) {
	position: absolute;
	top: 16px;
	right: 20px;
	z-index: 10;
	margin: 0;
	display: flex;
	justify-content: flex-end;
}
:deep(.fs-actionbar-buttons) {
	gap: 6px;
	flex-wrap: nowrap;
}
:deep(.fs-crud-search),
:deep(.fs-search-column) {
	padding-right: 200px;
}
</style>
