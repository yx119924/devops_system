import { request } from '/@/utils/service';

/** 取 iframe 地址：免密可用走 sso，不可用自动降级为直连目标页 */
export function GetLobsterFrame(path: string) {
  return request({ url: '/lobster/sso-token/', method: 'get', params: { path } });
}

/** 配置自检：是否开了免密、密钥是否配了（不回传密钥原文） */
export function DiagnoseLobster() {
  return request({ url: '/lobster/diagnose/', method: 'get' });
}
