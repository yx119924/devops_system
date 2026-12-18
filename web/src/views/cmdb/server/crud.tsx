import * as api from './api';
import { dict, UserPageQuery, AddReq, DelReq, EditReq, CreateCrudOptionsProps, CreateCrudOptionsRet, compute } from '@fast-crud/fast-crud';
import { BtnPermissionStore } from '/@/stores/btnPermission';

export const createCrudOptions = function ({ crudExpose, context }: CreateCrudOptionsProps): CreateCrudOptionsRet {
  const pageRequest = async (query: UserPageQuery) => {
    const result: any = await api.GetList(query);
    if (result.code === 2000) context.setPage(query, result);
    return result;
  };
  const editRequest = async ({ form, row }: EditReq) => { form.id = row.id; return await api.UpdateObj(form); };
  const delRequest = async ({ row }: DelReq) => await api.DelObj(row.id);
  const addRequest = async ({ form }: AddReq) => await api.AddObj(form);

  const btnStore = BtnPermissionStore();
  const hasAuth = (code: string) => (btnStore.data || []).includes(code);
  // 资产运营者（运维/管理员）对全部服务器都有可操作权限，无需再显示"我的权限"列
  const isAssetAdmin = hasAuth('server:Create') || hasAuth('server:Update') || hasAuth('server:Delete');

  return {
    crudOptions: {
      request: { pageRequest, addRequest, editRequest, delRequest },
      actionbar: { buttons: { add: { show: hasAuth('server:Create') } } },
      rowHandle: {
        buttons: {
          edit: { show: compute(() => hasAuth('server:Update')) },
          remove: { show: compute(() => hasAuth('server:Delete')) },
          ssh: {
            text: '终端',
            iconRight: 'Monitor',
            type: 'text',
            // 只有 write 级别才给入口：只读授权的机器不该出现可点的按钮，
            // 让用户点完再吃 403 是糟糕的体验。my_level 字段缺失时按"可操作"处理，
            // 避免后端未升级时按钮全部消失（列表本身已被裁到可见范围）。
            show: ({ row }: any) => row.my_level !== 'read' && row.my_level !== '',
            click: ({ row }: any) => {
              context.openSsh(row);
            },
          },
          grant: {
            text: '资产授权',
            iconRight: 'Key',
            type: 'text',
            show: compute(() => hasAuth('serverGrant:Update')),
            click: ({ row }: any) => {
              context.openGrant(row);
            },
          },
        },
      },
      columns: {
        batchSelection: {
          title: '选择', form: { show: false }, search: { show: false },
          column: {
            show: context.canBatch, width: 52, align: 'center', fixed: 'left', columnSetDisabled: true,
            renderHeader: () => context.renderSelect(),
            cellRender: ({ row }: any) => context.renderSelect(row),
          },
        },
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
        hostname: {
          title: '主机名',
          type: 'input',
          search: { show: true, component: { placeholder: '请输入主机名' } },
          form: { rules: [{ required: true, message: '请输入主机名' }], component: { placeholder: '请输入主机名' } },
          column: { minWidth: 130 },
        },
        ip: {
          title: '主管理IP',
          type: 'input',
          search: { show: true, component: { placeholder: '请输入管理IP' } },
          form: { rules: [{ required: true, message: '请输入主管理IP' }], component: { placeholder: '如 192.168.1.10' } },
          column: { minWidth: 130 },
        },
        extra_ips: {
          title: '其他内网IP',
          type: 'input',
          form: { component: { placeholder: '多网卡其他内网IP，逗号分隔' } },
          column: { minWidth: 150, show: false },
        },
        idc: {
          title: '机房',
          type: 'dict-select',
          // 搜索用 idc=<id> 精确过滤，后端 filter_fields 已含 idc，无需改后端
          search: { show: true, component: { placeholder: '请选择机房', clearable: true } },
          dict: dict({
            url: '/cmdb/idc/all/',
            value: 'id',
            label: 'name',
          }),
          column: { minWidth: 100, formatter: ({ row }: any) => row.idc_name },
          form: { component: { placeholder: '请选择机房', clearable: true } },
        },
        environment: {
          search: { show: true, component: { clearable: true } },
          title: '环境',
          type: 'dict-select',
          dict: dict({
            url: '/cmdb/environment/all/',
            value: 'id',
            label: 'name',
          }),
          column: { minWidth: 90, formatter: ({ row }: any) => row.environment_name },
          form: { component: { placeholder: '请选择环境', clearable: true } },
        },
        business_line: {
          search: { show: true, component: { clearable: true } },
          title: '业务线',
          type: 'dict-select',
          dict: dict({
            url: '/cmdb/business_line/all/',
            value: 'id',
            label: 'name',
          }),
          column: { minWidth: 100, formatter: ({ row }: any) => row.business_line_name },
          form: { component: { placeholder: '请选择业务线', clearable: true } },
        },
        deploy_content: {
          title: '部署内容',
          type: 'input',
          search: { show: true },
          form: { component: { placeholder: '如 nginx / mysql' } },
          column: { minWidth: 130 },
        },
        os: {
          title: '操作系统',
          type: 'input',
          form: { component: { placeholder: '如 CentOS 7.9 / Ubuntu 24.04' } },
          column: { minWidth: 150, show: false },
        },
        cpu: {
          title: 'CPU核数',
          type: 'number',
          column: { width: 90, align: 'center', show: false },
          form: { component: { min: 0 } },
        },
        memory: {
          title: '内存(GB)',
          type: 'number',
          column: { width: 90, align: 'center', show: false },
          form: { component: { min: 0 } },
        },
        disk: {
          title: '磁盘',
          type: 'input',
          form: { component: { placeholder: '如 100G SSD' } },
          column: { minWidth: 110, show: false },
        },
        ssh_port: {
          title: 'SSH端口',
          type: 'number',
          column: { width: 90, align: 'center', show: false },
          form: { value: 22, component: { min: 1, max: 65535 } },
        },
        serial_number: {
          title: '设备序列号',
          type: 'input',
          form: { component: { placeholder: '设备序列号' } },
          column: { minWidth: 130, show: false },
        },
        purchase_date: {
          title: '采购日期',
          type: 'date',
          form: { component: { valueFormat: 'YYYY-MM-DD' } },
          column: { minWidth: 120, show: false },
        },
        warranty_expiry: {
          title: '维保到期',
          type: 'date',
          form: { component: { valueFormat: 'YYYY-MM-DD' } },
          column: { minWidth: 120, show: false },
        },
        status: {
          title: '状态',
          type: 'dict-select',
          search: { show: true },
          dict: dict({
            data: [
              { value: 'online', label: '在线', color: 'success' },
              { value: 'offline', label: '离线', color: 'info' },
              { value: 'maintenance', label: '维护中', color: 'warning' },
              { value: 'offline_shelf', label: '已下架', color: 'danger' },
            ],
          }),
          column: { width: 90, align: 'center' },
          form: { value: 'online' },
        },
        my_level: {
          title: '我的权限',
          type: 'dict-select',
          dict: dict({
            data: [
              { value: 'write', label: '可操作', color: 'success' },
              { value: 'read', label: '只读', color: 'info' },
              { value: '', label: '无', color: 'danger' },
            ],
          }),
          form: { show: false },
          column: { width: 100, align: 'center', show: !isAssetAdmin },
        },
        grants_summary: {
          title: '授权范围',
          type: 'text',
          form: { show: false },
          column: {
            minWidth: 200,
            showOverflowTooltip: true,
            formatter: ({ row }: any) => {
              const g: any = row.grants_summary || {};
              const parts: string[] = [];
              (g.roles || []).forEach((n: string) => parts.push('角色 ' + n));
              (g.users || []).forEach((n: string) => parts.push('用户 ' + n));
              if (!parts.length) return '仅运维 / 管理员';
              return parts.join('、') + (g.has_write ? '（含可操作）' : '（只读）');
            },
          },
        },
        tags: {
          title: '标签',
          type: 'input',
          form: { component: { placeholder: '标签，逗号分隔' } },
          column: { minWidth: 120, show: false },
        },
        description: {
          title: '描述',
          type: 'textarea',
          form: { component: { placeholder: '请输入描述' } },
          column: { show: false },
        },
        create_datetime: {
          title: '创建时间',
          type: 'datetime',
          form: { show: false },
          column: { minWidth: 160 },
        },
      },
    },
  };
};
