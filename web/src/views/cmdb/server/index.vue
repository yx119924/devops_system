<template>
	<fs-page>
		<div v-if="canBatch" class="batch-bar">
			<el-button type="primary" :disabled="!selected.size || loadingIds" @click="mode = 'append'">批量授权</el-button>
			<el-button type="danger" plain :disabled="!selected.size || loadingIds" @click="mode = 'revoke'">批量取消授权</el-button>
			<span>已选 {{ selected.size }} / {{ total }} 台</span>
			<el-button link type="primary" :loading="loadingIds" :disabled="!total || allFiltered" @click="selectAll">选择全部筛选结果（{{ total }} 台）</el-button>
			<el-button v-if="selected.size" link @click="clearSelection">清空选择</el-button>
		</div>
		<batch-grant v-if="mode" :mode="mode" :ids="Array.from(selected)" :filters="filters" :all-filtered="allFiltered"
			@close="mode = ''" @saved="clearSelection(); onGrantSaved()" />
		<fs-crud ref="crudRef" v-bind="crudBinding">
			<template #actionbar-right v-if="canImport">
				<importExcel api="/cmdb/server/">批量导入</importExcel>
			</template>
		</fs-crud>
		<webSsh v-model="sshVisible" :server="sshServer" />
		<serverGrant v-model="grantVisible" :server="grantServer" @saved="onGrantSaved" />
	</fs-page>
</template>

<script lang="ts">
import { ElCheckbox, ElMessage } from 'element-plus';
import BatchGrant from './BatchGrant.vue';
import { BatchServerIds } from './api';
import { h, onMounted, getCurrentInstance, defineComponent, ref } from 'vue';
import { useFs } from '@fast-crud/fast-crud';
import { BtnPermissionStore } from '/@/stores/btnPermission';
import { createCrudOptions } from './crud';
import importExcel from '/@/components/importExcel/index.vue';
import webSsh from './webSsh/index.vue';
import serverGrant from './serverGrant/index.vue';

export default defineComponent({
	name: "cmdbServer",
	components: { BatchGrant, importExcel, webSsh, serverGrant },
	setup() {
		const instance = getCurrentInstance();
		// 批量导入按钮与后端 /import_data/ 的 server:Create 权限对齐，无权限时不显示
		const btnStore = BtnPermissionStore();
		const canImport = (btnStore.data || []).includes('server:Create');

		const sshVisible = ref(false);
		const sshServer = ref<any>(null);
		const grantVisible = ref(false);
		const grantServer = ref<any>(null);

		const canBatch = (btnStore.data || []).includes('serverGrant:Update');
		const selected = ref(new Set<number>());
		const pageIds = ref<number[]>([]);
		const total = ref(0);
		const filters = ref<Record<string, any>>({});
		const mode = ref<'' | 'append' | 'revoke'>('');
		const loadingIds = ref(false);
		const allFiltered = ref(false);
		let version = 0;
		const clearSelection = () => {
			version++;
			selected.value.clear();
			allFiltered.value = false;
		};
		const selectAll = async () => {
			const current = ++version;
			loadingIds.value = true;
			try {
				const res: any = await BatchServerIds(filters.value);
				if (version !== current) return;
				if (res.code !== 2000) throw new Error(res.msg);
				const ids = new Set<number>(res.data.ids);
				if (ids.size !== total.value || pageIds.value.some(id => !ids.has(id))) throw new Error('筛选结果已变化，请刷新列表');
				selected.value = ids;
				allFiltered.value = true;
			} catch (e: any) {
				ElMessage.error(e?.message || '选择失败，请刷新后重试');
			} finally { loadingIds.value = false; }
		};
		const context: any = {
			canBatch,
			setPage: (query: any, res: any) => {
				const { page, limit, ordering, ...rest } = query;
				const next = Object.fromEntries(Object.entries(rest).filter(([, v]) => v != null && v !== ''));
				if (JSON.stringify(next) !== JSON.stringify(filters.value)) clearSelection();
				filters.value = next;
				pageIds.value = res.data.map((s: any) => s.id);
				total.value = Number(res.total);
			},
			renderSelect: (row?: any) => {
				const ids = row ? [row.id] : pageIds.value;
				const count = ids.filter(id => selected.value.has(id)).length;
				return h(ElCheckbox, {
					'aria-label': row ? `选择 ${row.hostname}` : '选择当前页', disabled: loadingIds.value || !ids.length,
					modelValue: !!count && count === ids.length, indeterminate: count > 0 && count < ids.length,
					onChange: (checked: any) => {
						allFiltered.value = false;
						for (const id of ids) checked ? selected.value.add(id) : selected.value.delete(id);
					},
				});
			},
			componentName: instance?.type.name,
			openSsh: (row: any) => {
				sshServer.value = row;
				sshVisible.value = true;
			},
			openGrant: (row: any) => {
				grantServer.value = row;
				grantVisible.value = true;
			},
		};
		const { crudBinding, crudRef, crudExpose } = useFs({ createCrudOptions, context });
		onMounted(() => {
			crudExpose.doRefresh();
		});
		// 授权变更后刷新列表，让「授权范围」列立刻反映最新状态
		const onGrantSaved = () => {
			crudExpose.doRefresh();
		};
		return { canBatch, selected, total, filters, mode, loadingIds, allFiltered, selectAll, clearSelection, crudBinding, crudRef, sshVisible, sshServer, grantVisible, grantServer, canImport, onGrantSaved };
	}
});
</script>

<style scoped>
.batch-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 16px;
  background: var(--el-bg-color);
  border-bottom: 1px solid var(--el-border-color-lighter);
  font-size: 14px;
}
.batch-bar .el-button { margin: 0; }
:deep(.fs-crud) {
  position: relative;
}
:deep(.fs-crud-actionbar) {
  position: absolute;
  top: 16px /* 与搜索行自带按钮对齐：它们距 .fs-crud 顶部 16px（行内垂直居中）；原 10px 会高 6px */;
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
