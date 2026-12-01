import { request } from '/@/utils/service';

/** 取「跳转到对方系统并自动登录」的地址（点菜单 → 新标签打开） */
export function GetLobsterJump(redirect = '') {
  return request({ url: '/lobster/jump/', method: 'get', params: redirect ? { redirect } : {} });
}

/** 配置自检：地址/登录页/密钥是否配好（不回传密钥原文） */
export function DiagnoseLobster() {
  return request({ url: '/lobster/diagnose/', method: 'get' });
}
