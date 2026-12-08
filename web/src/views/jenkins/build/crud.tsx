import * as api from './api';
import { dict, CreateCrudOptionsProps, CreateCrudOptionsRet } from '@fast-crud/fast-crud';
import { computed } from 'vue';
import { BtnPermissionStore } from '/@/stores/btnPermission';

/** 参数对象压成一行摘要：`BRANCH=main  TAG=v1.2.3` */
export function paramSummary(params: any) {
	if (!params || typeof params !== 'object') return '—';
	const keys = Object.keys(params);
	if (!keys.length) return '—';
	return keys.map((k) => `${k}=${params[k]}`).join('  ');
}

/** 毫秒 → 人读耗时 */
export function formatDuration(ms: number | null | undefined) {
	if (ms === null || ms === undefined || (ms as any) === '') return '—';
	const n = Number(ms);
	if (!Number.isFinite(n) || n <= 0) return '—';
	const s = Math.round(n / 1000);
	if (s < 60) return `${s} 秒`;
	const m = Math.floor(s / 60);
	const rest = s % 60;
	return rest ? `${m} 分 ${rest} 秒` : `${m} 分`;
}

export const createCrudOptions = function ({ crudExpose, context }: CreateCrudOptionsProps): CreateCrudOptionsRet {
	const pageRequest = async (query: any) => await api.GetList(query);

	// 按钮级权限：与后端 MenuButton 同源
	const btnStore = BtnPermissionStore();
	const hasAuth = (code: string) => (btnStore.data || []).includes(code);

	// ★★ 必须是 ComputedRef，不能写成 `show: (ctx) => ...`。
	//   fast-crud 的 `show` 只认 boolean / ComputedRef —— 传函数对象会被当作 truthy，
	//   结果按钮**永远显示**，权限形同虚设（2026-12-08 实测：开发账号仍看到「到 Jenkins」）。
	//   项目里既有的写法一律是 `show: compute(() => ...)` / `computed(() => ...)`。
	const canSeeJenkins = computed(() => hasAuth('buildRecord:Jenkins'));

	return {
		crudOptions: {
			request: { pageRequest },
			// 台账只读：记录只能由「触发构建」产生，所以页面上不提供新增/编辑/删除入口。
			// 后端三个写方法也显式返回错误（见 views/build_record.py）。
			actionbar: { buttons: { add: { show: false } } },
			rowHandle: {
				fixed: 'right',
				width: 170,
				buttons: {
					view: {
						text: '详情',
						type: 'primary',
						size: 'small',
						click: (ctx: any) => context?.openDetail?.(ctx.row),
					},
					jenkins: {
						text: '到 Jenkins',
						type: 'text',
						size: 'small',
						// ★ 只给管理员/运维。注意这**不是安全边界**：Jenkins 允许匿名访问，
						//   隐藏按钮只是减少误点，知道地址的人仍可直接打开 Jenkins 首页。
						show: canSeeJenkins,
						click: (ctx: any) => {
							// show 拿不到行数据，所以 job_url 的存在性在这里兜底
							if (ctx.row?.job_url) window.open(ctx.row.job_url, '_blank');
						},
					},
					edit: { show: false },
					remove: { show: false },
				},
			},
			columns: {
				_index: {
					title: '序号',
					form: { show: false },
					column: {
						align: 'center',
						width: '70px',
						columnSetDisabled: true,
						formatter: (context: any) => {
							const index = context.index ?? 1;
							const pagination = crudExpose!.crudBinding.value.pagination;
							return ((pagination!.currentPage ?? 1) - 1) * pagination!.pageSize + index + 1;
						},
					},
				},
				create_datetime: {
					title: '触发时间',
					type: 'datetime',
					form: { show: false },
					column: { width: 165 },
				},
				job_full_path: {
					title: 'Job',
					type: 'input',
					// 后端 search_fields 里做 icontains（搜 "backend" 能命中 "开发环境/中心/backend"）
					search: { show: true, component: { placeholder: 'Job 路径关键字' } },
					form: { show: false },
					column: { minWidth: 230, showOverflowTooltip: true },
				},
				trigger_user_name: {
					title: '触发人',
					type: 'input',
					search: { show: true, component: { placeholder: '姓名 / 账号' } },
					form: { show: false },
					column: {
						width: 110,
						formatter: ({ row }: any) => row.trigger_user_name || '—',
					},
				},
				trigger_source: {
					title: '来源',
					type: 'dict-select',
					search: { show: true },
					dict: dict({
						data: [
							{ value: 'page', label: '构建发布页' },
							{ value: 'pipeline', label: '流水线' },
						],
					}),
					form: { show: false },
					column: { width: 110, align: 'center' },
				},
				status: {
					title: '状态',
					type: 'dict-select',
					search: { show: true },
					dict: dict({
						data: [
							{ value: 'pending', label: '排队中', color: 'info' },
							{ value: 'running', label: '构建中', color: 'primary' },
							{ value: 'success', label: '成功', color: 'success' },
							{ value: 'failure', label: '失败', color: 'danger' },
							{ value: 'aborted', label: '已中止', color: 'info' },
							{ value: 'unstable', label: '不稳定', color: 'warning' },
							{ value: 'not_built', label: '未构建', color: 'info' },
							// 「待核对」不是失败：队列被 Jenkins 清理、且同时段有多条构建时，
							// 平台拒绝猜归属，留给人工点进 Jenkins 确认。
							{ value: 'unknown', label: '待核对', color: 'warning' },
						],
					}),
					form: { show: false },
					column: { width: 95, align: 'center' },
				},
				parameters: {
					title: '构建参数',
					type: 'text',
					form: { show: false },
					column: {
						minWidth: 200,
						showOverflowTooltip: true,
						formatter: ({ row }: any) => paramSummary(row.parameters),
					},
				},
				build_number: {
					title: '构建号',
					type: 'text',
					form: { show: false },
					column: {
						width: 85,
						align: 'center',
						formatter: ({ row }: any) => (row.build_number ? `#${row.build_number}` : '—'),
					},
				},
				duration_ms: {
					title: '耗时',
					type: 'text',
					form: { show: false },
					column: {
						width: 95,
						align: 'center',
						formatter: ({ row }: any) => formatDuration(row.duration_ms),
					},
				},
			},
		},
	};
};
