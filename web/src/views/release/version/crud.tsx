import * as api from './api';
import { dict, compute, UserPageQuery, AddReq, DelReq, EditReq, CreateCrudOptionsProps, CreateCrudOptionsRet } from '@fast-crud/fast-crud';
import { BtnPermissionStore } from '/@/stores/btnPermission';

export const createCrudOptions = function ({ crudExpose, context }: CreateCrudOptionsProps): CreateCrudOptionsRet {
	const pageRequest = async (query: UserPageQuery) => await api.GetList(query);
	const editRequest = async ({ form, row }: EditReq) => {
		form.id = row.id;
		return await api.UpdateObj(form);
	};
	const delRequest = async ({ row }: DelReq) => await api.DelObj(row.id);
	const addRequest = async ({ form }: AddReq) => await api.AddObj(form);

	const btnStore = BtnPermissionStore();
	const hasAuth = (code: string) => (btnStore.data || []).includes(code);

	return {
		crudOptions: {
			request: { pageRequest, addRequest, editRequest, delRequest },
			actionbar: {
				buttons: {
					add: { show: hasAuth('versionRecord:Create'), text: '登记版本' },
				},
			},
			rowHandle: {
				fixed: 'right',
				// ★ 四个按钮（查看/编辑/删除/明细）默认一行放得下。
				//   原来 200px 只能放两个，第二个掉到下一行，看着像"按钮乱了"。
				width: 250,
				buttons: {
					items: {
						type: 'primary',
						text: '明细',
						size: 'small',
						show: compute(() => hasAuth('versionRecord:ItemSearch')),
						click: (ctx: any) => context?.openItems?.(ctx.row),
					},
					edit: { show: compute(() => hasAuth('versionRecord:Update')) },
					remove: { show: compute(() => hasAuth('versionRecord:Delete')) },
				},
			},
			columns: {
				_index: {
					title: '序号',
					form: { show: false },
					column: {
						align: 'center',
						width: '60px',
						columnSetDisabled: true,
						formatter: (ctx: any) => {
							const index = ctx.index ?? 1;
							const pagination = crudExpose!.crudBinding.value.pagination;
							return ((pagination!.currentPage ?? 1) - 1) * pagination!.pageSize + index + 1;
						},
					},
				},
				version_no: {
					title: '版本号',
					type: 'input',
					search: { show: true, component: { placeholder: '如 v2.3.0.0' } },
					form: {
						rules: [{ required: true, message: '请填写版本号' }],
						component: { placeholder: '如 v2.3.0.0（全局唯一）' },
					},
					// ★ 必须给固定 width，不能只给 minWidth：
					//   表格里只要还有一列是"弹性"的，它就会吃掉全部剩余宽度，
					//   于是版本号这种只有十来个字符的列被撑得很宽，右侧操作栏却被挤窄。
					//   固定成与「发布时间」同宽（165），两列才对得上。
					column: { width: 165 },
				},
				release_date: {
					title: '发布时间',
					type: 'datetime',
					form: {
						rules: [{ required: true, message: '请选择发布时间' }],
						component: { placeholder: '选择发布时间' },
					},
					column: { width: 165 },
				},
				operator: {
					title: '发布人',
					type: 'input',
					search: { show: true, component: { placeholder: '请输入发布人' } },
					form: { component: { placeholder: '发布负责人' } },
					column: { width: 110 },
				},
				item_total: {
					title: '服务数',
					form: { show: false },
					column: { width: 90, align: 'center' },
				},
				item_changed: {
					title: '本版变更',
					form: { show: false },
					column: { width: 100, align: 'center' },
				},
				status: {
					title: '状态',
					type: 'dict-select',
					search: { show: true },
					dict: dict({
						data: [
							{ value: 'released', label: '已发布', color: 'success' },
							{ value: 'rolled_back', label: '已回滚', color: 'warning' },
						],
					}),
					form: { value: 'released' },
					column: { width: 100, align: 'center' },
				},
				note: {
					title: '备注',
					type: 'textarea',
					form: { component: { placeholder: '发布说明、需求单号等' } },
					column: { show: false },
				},
				create_datetime: {
					title: '登记时间',
					type: 'datetime',
					form: { show: false },
					// 同样改成固定宽：留一个 minWidth 列，它就会把剩余空间全吃掉
					column: { width: 165 },
				},
			},
		},
	};
};
