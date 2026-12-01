/**
 * 龙虾系统（研测运协同平台）· 菜单映射
 *
 * ★ 以后加菜单 / 改目标页，只改这个文件，不用去动菜单表里的 link_url。
 * ★ `target` 是对方系统的 hash 路由（即浏览器地址里的 #/layout/xxx 那一段）。
 *   对方原始写法是 `layout/xxx`（不带前导斜杠），这里统一补成 `/layout/xxx`，
 *   与后端 build_frame_url 的拼接口径保持一致。
 *
 * ★★ 对方系统地址**不在前端保存**：完整 URL 由后端 /lobster/sso-token/ 拼好返回，
 *    唯一配置源是 `.env` 的 LOBSTER_BASE_URL。这样换地址只改一处，不会出现
 *    「前端还指着旧地址」这种前后端各存一份、改一处漏一处的问题。
 */

/** 一级目录的路由地址，与菜单表里的 web_path 对应 */
export const LOBSTER_MENU_ROOT = '/lobster';

export interface LobsterPage {
  /** 侧边栏显示名（与菜单表 name 保持一致，便于对照） */
  title: string;
  /** 对方系统的 hash 路由，形如 /layout/lobsterInstanceStats */
  target: string;
}

/**
 * 目前只接 4 个页面（2026-11-30 需求确认，路径由对方提供）。
 * 原规划的「龙虾日志 / 龙虾管理 / 龙虾用户管理」已移除；
 * 要加回来时，这里加一行 + register_lobster.py 里加一条菜单即可。
 */
export const LOBSTER_PAGES: Record<string, LobsterPage> = {
  '/lobster/env-stat': { title: '龙虾环境统计', target: '/layout/lobsterInstanceStats' },
  '/lobster/lingjing': { title: '灵境造物登录统计', target: '/layout/lingjingLoginStats' },
  '/lobster/service': { title: '服务状态监控', target: '/layout/serviceStatusMonitor' },
  '/lobster/panorama': { title: '全景监控', target: '/layout/panoramaMonitor' },
};

/** 按当前路由查配置；容忍尾部斜杠，查不到返回 null（调用方要处理） */
export function resolveLobsterPage(routePath?: string): LobsterPage | null {
  const key = (routePath || '').replace(/\/+$/, '');
  if (!key) return null;
  return LOBSTER_PAGES[key] || null;
}
