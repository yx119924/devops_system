<template>
	<fs-page>
		<fs-crud ref="crudRef" v-bind="crudBinding" />
		<ItemDialog ref="itemDialogRef" @changed="onItemsChanged" />
	</fs-page>
</template>

<script lang="ts">
import { onMounted, getCurrentInstance, defineComponent, ref } from 'vue';
import { useFs } from '@fast-crud/fast-crud';
import { createCrudOptions } from './crud';
import ItemDialog from './ItemDialog.vue';

export default defineComponent({
	name: 'releaseVersion',
	components: { ItemDialog },
	setup() {
		const instance = getCurrentInstance();
		const itemDialogRef = ref();

		// ★ 把"打开明细"塞进 context 传给 crud.tsx：
		//   fast-crud 的行按钮 click 拿不到 setup 里的 ref，只能走 context。
		//   这比再造一个全局 store 轻，也不会出现"两个页面共享弹窗状态"的串台。
		const context: any = {
			componentName: instance?.type.name,
			openItems: (row: any) => itemDialogRef.value?.open(row),
		};

		const { crudBinding, crudRef, crudExpose } = useFs({ createCrudOptions, context });

		// 明细改动后刷新列表（服务数 / 变更数会变）
		const onItemsChanged = () => crudExpose.doRefresh();

		onMounted(() => {
			crudExpose.doRefresh();
		});

		return { crudBinding, crudRef, itemDialogRef, onItemsChanged };
	},
});
</script>

<style scoped>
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
