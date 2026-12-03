<template>
	<fs-page>
		<fs-crud ref="crudRef" v-bind="crudBinding" />
		<ItemDialog ref="itemDialogRef" @changed="onItemsChanged" />
	</fs-page>
</template>

<script lang="ts">
import { onMounted, getCurrentInstance, defineComponent, ref, nextTick } from 'vue';
import { useFs } from '@fast-crud/fast-crud';
import { createCrudOptions } from './crud';
import ItemDialog from './ItemDialog.vue';

// ★ 进页面时的默认筛选：只看「校内 / 云总控」这一组。
//   不设的话，列表会把校内、校外、A 客户、B 客户的记录混在一起，几十条就分不清了。
//   想看别的环境，改筛选条件（或点重置看全部）即可。
const DEFAULT_FILTER = { environment: '校内', lab: '云总控' };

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

		onMounted(async () => {
			// ★ 必须等一帧：crud 的搜索表单在首次渲染后才存在，
			//   在 onMounted 里立刻 setSearchFormData 会拿不到表单实例。
			await nextTick();
			try {
				crudExpose.setSearchFormData({ form: DEFAULT_FILTER });
			} catch (e) {
				// 设不上也不影响使用，只是默认显示全部 —— 不要因为这里失败白屏
			}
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
