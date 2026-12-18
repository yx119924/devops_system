<template>
	<el-dialog :model-value="true" :title="`${revoke ? '批量取消授权' : '批量追加授权'} · ${ids.length} 台服务器`"
		width="min(740px, 95vw)" top="6vh" append-to-body :close-on-click-modal="false" :show-close="!busy"
		:close-on-press-escape="!busy" @close="emit('close')">
		<el-alert :closable="false" :type="revoke ? 'warning' : 'info'" show-icon
			:title="revoke ? '只收回下列对象的直接授权。用户通过其他角色等途径获得的权限仍可能有效。' : '仅新增或升级授权。已有可操作权限不会降级，其他对象的授权保持原样。'" />
		<el-table :data="rows" border max-height="280" style="margin-top: 16px" v-loading="loading">
			<el-table-column label="对象类型" width="120">
				<template #default="{row}">
					<el-select v-model="row.kind" :disabled="locked" @change="row.id = undefined">
						<el-option value="role" label="角色" /><el-option value="user" label="用户" />
					</el-select>
				</template>
			</el-table-column>
			<el-table-column label="授权对象" min-width="180">
				<template #default="{row}">
					<el-select v-model="row.id" filterable :disabled="locked" placeholder="搜索并选择">
						<el-option v-for="item in (row.kind === 'role' ? options.roles : options.users)" :key="item.id" :value="item.id"
							:label="row.kind === 'role' ? item.name : `${item.name || item.username} (${item.username})`" />
					</el-select>
				</template>
			</el-table-column>
			<el-table-column v-if="!revoke" label="授权级别" width="140">
				<template #default="{row}">
					<el-select v-model="row.level" :disabled="locked">
						<el-option value="read" label="只读" /><el-option value="write" label="可操作" />
					</el-select>
				</template>
			</el-table-column>
			<el-table-column v-if="!preview" width="76" label="操作">
				<template #default="{ $index }"><el-button link type="danger" :disabled="busy || rows.length === 1" @click="rows.splice($index, 1)">移除</el-button></template>
			</el-table-column>
		</el-table>
		<el-button v-if="!preview" text type="primary" :disabled="busy || rows.length >= 100" @click="rows.push(newRow())">+ 添加一行</el-button>
		<div v-else class="summary">
			<strong>授权预览（{{ ids.length }} 台）</strong>
			<p>新增 {{ preview.added }} 条　升级 {{ preview.upgraded }} 条　收回 {{ preview.removed }} 条　跳过 {{ preview.skipped }} 条</p>
			<el-table :data="preview.servers.slice((page - 1) * 10, page * 10)" size="small" max-height="190" stripe>
				<el-table-column prop="hostname" label="主机名" /><el-table-column prop="ip" label="主管理 IP" />
			</el-table>
			<el-pagination small v-model:current-page="page" :total="ids.length" :page-size="10" layout="prev, pager, next, jumper" hide-on-single-page />
		</div>
		<template #footer>
			<el-button :disabled="busy" @click="emit('close')">取消</el-button>
			<el-button v-if="preview" :disabled="busy" @click="preview = null">返回修改</el-button>
			<el-button :type="revoke ? 'danger' : 'primary'" :loading="busy" :disabled="loading || (preview && !changed)" @click="submit">
				{{ !preview ? '预览授权' : !changed ? '无需变更' : revoke ? '确认收回' : '确认授权' }}
			</el-button>
		</template>
	</el-dialog>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { BatchGrant, GetGrantOptions } from './api';

const props = defineProps<{ ids: number[]; filters: Record<string, any>; mode: 'append' | 'revoke'; allFiltered: boolean }>();
const emit = defineEmits(['close', 'saved']);
const revoke = props.mode === 'revoke';
const newRow = () => ({ kind: 'role', id: undefined as number | undefined, level: 'read' });
const rows = ref([newRow()]);
const options = ref<{ roles: any[]; users: any[] }>({ roles: [], users: [] });
const busy = ref(false);
const loading = ref(true);
const page = ref(1);
const preview = ref<any>(null);
const locked = computed(() => busy.value || !!preview.value);
const changed = computed(() => preview.value && preview.value.added + preview.value.upgraded + preview.value.removed);

onMounted(async () => {
	try {
		const res: any = await GetGrantOptions();
		if (res.code !== 2000) throw new Error(res.msg);
		options.value = res.data;
	} catch (e: any) {
		ElMessage.error(e?.message || '获取授权对象失败');
		emit('close');
	} finally { loading.value = false; }
});

async function submit() {
	if (busy.value) return;
	if (rows.value.some(r => !r.id)) return ElMessage.warning('请选全授权对象');
	if (new Set(rows.value.map(r => `${r.kind}:${r.id}`)).size !== rows.value.length) return ElMessage.warning('同一对象只能选择一次');
	const apply = !!preview.value;
	busy.value = true;
	try {
		const res: any = await BatchGrant(props.filters, {
			phase: apply ? 'apply' : 'preview', mode: props.mode, servers: props.ids, all_filtered: props.allFiltered,
			targets: rows.value.map(({kind, id, level}) => revoke ? {kind, id} : {kind, id, level}), proof: preview.value?.proof,
		});
		if (res.code !== 2000) throw new Error(res.msg);
		if (!apply) {
			page.value = 1;
			preview.value = res.data;
			return;
		}
		const {added, upgraded, removed, skipped} = res.data;
		ElMessage.success(`已处理 ${props.ids.length} 台：新增 ${added}，升级 ${upgraded}，收回 ${removed}，跳过 ${skipped}`);
		emit('close');
		emit('saved');
	} catch (e: any) {
		preview.value = null;
		ElMessage.error(e?.message || '操作失败，请刷新列表并重新预览');
	} finally { busy.value = false; }
}
</script>
<style scoped>
.summary { margin-top: 16px; }
.summary p { margin: 8px 0; }
.summary .el-pagination { margin-top: 10px; justify-content: flex-end; }
</style>
