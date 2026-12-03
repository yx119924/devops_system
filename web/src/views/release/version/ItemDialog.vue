<template>
	<el-dialog
		v-model="visible"
		:title="title"
		width="1080px"
		top="6vh"
		destroy-on-close
		@closed="onClosed"
	>
		<div class="rv-toolbar">
			<el-button v-if="hasAuth('versionRecord:CopyItems')" size="small" @click="openCopy">
				从其他版本复制
			</el-button>
			<el-button v-if="hasAuth('versionRecord:ItemCreate')" size="small" type="primary" @click="openAdd">
				添加服务
			</el-button>
			<div class="rv-stat">
				共 <b>{{ items.length }}</b> 个服务，本版变更 <b>{{ changedCount }}</b> 个
			</div>
		</div>

		<el-table v-loading="loading" :data="items" size="small" border max-height="460">
			<el-table-column type="index" label="#" width="50" align="center" />
			<el-table-column prop="service_name" label="服务名" width="130" />
			<el-table-column prop="image" label="镜像" min-width="300" show-overflow-tooltip />
			<el-table-column prop="sql_version" label="SQL 版本" width="130" />
			<el-table-column prop="config_version" label="配置版本" width="120" />
			<el-table-column label="本次变更" width="95" align="center">
				<template #default="{ row }">
					<el-tag :type="row.is_changed ? 'success' : 'info'" size="small">
						{{ row.is_changed ? '是' : '否' }}
					</el-tag>
				</template>
			</el-table-column>
			<el-table-column v-if="canEdit || canDelete" label="操作" width="130" align="center">
				<template #default="{ row }">
					<el-button v-if="canEdit" link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
					<el-button v-if="canDelete" link type="danger" size="small" @click="remove(row)">删除</el-button>
				</template>
			</el-table-column>
			<template #empty>
				<div class="rv-empty">
					{{
						hasAuth('versionRecord:CopyItems')
							? '还没有明细。点「从其他版本复制」把上一版整套带过来，再改本次要升的那几个服务。'
							: '该版本暂无明细记录。'
					}}
				</div>
			</template>
		</el-table>

		<!-- 新增 / 编辑 -->
		<el-dialog
			v-model="editVisible"
			:title="editForm.id ? '编辑服务' : '添加服务'"
			width="560px"
			append-to-body
		>
			<el-form :model="editForm" label-width="92px">
				<el-form-item label="服务名" required>
					<el-select
						v-model="editForm.service_name"
						filterable
						allow-create
						default-first-option
						placeholder="选择或直接输入新的服务名"
						style="width: 100%"
					>
						<el-option
							v-for="opt in serviceOptions"
							:key="opt.value"
							:label="opt.label"
							:value="opt.value"
						/>
					</el-select>
					<div class="rv-hint">候选来自历史记录；第一次用的服务直接输入即可，之后会自动出现在下拉里。</div>
				</el-form-item>
				<el-form-item label="镜像" required>
					<el-input v-model="editForm.image" placeholder="xxxx/release/auth:v2.3.0.0_2026120300" />
				</el-form-item>
				<el-form-item label="SQL 版本">
					<el-input v-model="editForm.sql_version" placeholder="v2.3.0.0；未升级则填上一版的值" />
				</el-form-item>
				<el-form-item label="配置版本">
					<el-input v-model="editForm.config_version" placeholder="可留空" />
				</el-form-item>
				<el-form-item label="本次变更">
					<el-switch v-model="editForm.is_changed" />
					<span class="rv-hint">关掉表示本版未升级，沿用上一版的镜像与 SQL</span>
				</el-form-item>
			</el-form>
			<template #footer>
				<el-button @click="editVisible = false">取消</el-button>
				<el-button type="primary" :loading="saving" @click="save">保存</el-button>
			</template>
		</el-dialog>

		<!-- 从其他版本复制 -->
		<el-dialog v-model="copyVisible" title="从其他版本复制" width="520px" append-to-body>
			<el-alert
				type="info"
				:closable="false"
				show-icon
				title="复制出来的行一律标记为「未变更」；你改哪几个，哪几个才算本次变更。"
			/>
			<el-select
				v-model="copyFromId"
				filterable
				placeholder="选择源版本（按 版本号 · 环境 / 实验室 区分）"
				style="width: 100%; margin-top: 16px"
			>
				<el-option
					v-for="v in versionOptions"
					:key="v.id"
					:label="versionLabel(v)"
					:value="v.id"
				/>
			</el-select>
			<template #footer>
				<el-button @click="copyVisible = false">取消</el-button>
				<el-button type="primary" :loading="copying" :disabled="!copyFromId" @click="doCopy">
					复制
				</el-button>
			</template>
		</el-dialog>
	</el-dialog>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import { BtnPermissionStore } from '/@/stores/btnPermission';
import * as api from './api';

// ★ 明细弹窗是**独立于列表页**的组件，权限必须自己再判一遍。
//   列表页的 hasAuth 定义在 crud.tsx 里，作用不到这个弹窗 —— 2026-12-03
//   就是这么漏的：开发账号在列表页看不到「编辑/删除」，但点开明细照样有，
//   而且点了能改。**权限判断跟着组件走，不跟着页面走。**
const btnStore = BtnPermissionStore();
const hasAuth = (code: string) => (btnStore.data || []).includes(code);
const canEdit = computed(() => hasAuth('versionRecord:ItemUpdate'));
const canDelete = computed(() => hasAuth('versionRecord:ItemDelete'));

const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const copying = ref(false);
const version = ref<any>(null);
const items = ref<any[]>([]);
const serviceOptions = ref<any[]>([]);
const versionOptions = ref<any[]>([]);

const editVisible = ref(false);
const editForm = ref<any>({});
const copyVisible = ref(false);
const copyFromId = ref<number | null>(null);

const emit = defineEmits(['changed']);

const title = computed(() => `版本明细 · ${version.value?.version_no || ''}`);
const changedCount = computed(() => items.value.filter((i) => i.is_changed).length);

async function open(row: any) {
	version.value = row;
	items.value = [];
	visible.value = true;
	await Promise.all([loadItems(), loadServiceOptions()]);
}

async function loadItems() {
	if (!version.value) return;
	loading.value = true;
	try {
		items.value = await api.GetItems(version.value.id);
	} finally {
		loading.value = false;
	}
}

async function loadServiceOptions() {
	try {
		serviceOptions.value = await api.GetServiceOptions();
	} catch {
		serviceOptions.value = [];
	}
}

function openAdd() {
	if (!hasAuth('versionRecord:ItemCreate')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	editForm.value = {
		service_name: '',
		image: '',
		sql_version: '',
		config_version: '',
		is_changed: true,
	};
	editVisible.value = true;
}

function openEdit(row: any) {
	if (!hasAuth('versionRecord:ItemUpdate')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	editForm.value = { ...row };
	editVisible.value = true;
}

async function save() {
	const f = editForm.value;
	// ★ 双保险：按钮已按权限隐藏，这里再挡一次。
	//   隐藏按钮只是 UI，不能当成权限；保存动作本身必须自己判。
	if (!hasAuth(f.id ? 'versionRecord:ItemUpdate' : 'versionRecord:ItemCreate')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	if (!f.service_name) {
		ElMessage.warning('请填写服务名');
		return;
	}
	if (!f.image) {
		ElMessage.warning('请填写镜像地址');
		return;
	}
	saving.value = true;
	try {
		const payload = { ...f, version: version.value.id };
		if (f.id) {
			await api.UpdateItem(payload);
		} else {
			await api.AddItem(payload);
		}
		editVisible.value = false;
		await loadItems();
		emit('changed');
		ElMessage.success('已保存');
	} finally {
		saving.value = false;
	}
}

async function remove(row: any) {
	if (!hasAuth('versionRecord:ItemDelete')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	try {
		await ElMessageBox.confirm(`确定删除服务「${row.service_name}」？`, '删除确认', {
			type: 'warning',
		});
	} catch {
		return; // 用户取消
	}
	await api.DelItem(row.id);
	await loadItems();
	emit('changed');
	ElMessage.success('已删除');
}

/**
 * 复制源的下拉文案。
 * ★ 同一个版本号会对应多个「环境 / 实验室」—— v2.3.5.0 可能同时存在
 *   校内-云总控、校外-A客户、校内-中心… 只显示版本号根本分不清复制的是哪一条。
 *   三段都带上；环境/实验室为空时写「未填」，避免两条空 label 看起来一模一样。
 */
function versionLabel(v: any) {
	const env = v.environment || '未填环境';
	const lab = v.lab || '未填实验室';
	return `${v.version_no} · ${env} / ${lab}`;
}

async function openCopy() {
	if (!hasAuth('versionRecord:CopyItems')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	copyFromId.value = null;
	copyVisible.value = true;
	try {
		const rows = await api.GetVersionOptions();
		versionOptions.value = rows.filter((v: any) => v.id !== version.value?.id);
	} catch {
		versionOptions.value = [];
	}
}

async function doCopy() {
	if (!hasAuth('versionRecord:CopyItems')) {
		ElMessage.warning('没有操作权限');
		return;
	}
	if (!copyFromId.value) return;
	copying.value = true;
	try {
		const res: any = await api.CopyItems(version.value.id, copyFromId.value);
		copyVisible.value = false;
		await loadItems();
		emit('changed');
		ElMessage.success(res?.msg || '已复制');
	} finally {
		copying.value = false;
	}
}

function onClosed() {
	version.value = null;
	items.value = [];
	editVisible.value = false;
	copyVisible.value = false;
}

defineExpose({ open });
</script>

<style scoped>
.rv-toolbar {
	display: flex;
	align-items: center;
	gap: 8px;
	margin-bottom: 12px;
}
.rv-stat {
	margin-left: auto;
	font-size: 13px;
	color: var(--el-text-color-secondary);
}
.rv-stat b {
	color: var(--el-color-primary);
	font-weight: 500;
}
.rv-hint {
	margin-top: 4px;
	font-size: 12px;
	color: var(--el-text-color-secondary);
	line-height: 1.5;
}
.rv-empty {
	padding: 28px 16px;
	color: var(--el-text-color-secondary);
	font-size: 13px;
}
</style>
