import { request } from '/@/utils/service';

/** 取「跳转到 KVM 管理系统并自动登录」的地址（点菜单 → 新标签打开） */
export function GetKvmJump(refresh = false) {
  return request({ url: '/kvm/jump/', method: 'get', params: refresh ? { refresh: 1 } : {} });
}

/** 配置自检：地址 / 账号 / 密码是否配好（不回传密码原文） */
export function DiagnoseKvm() {
  return request({ url: '/kvm/diagnose/', method: 'get' });
}
