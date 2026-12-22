import axios from 'axios';
import { getBaseURL } from './baseUrl';
import { readLoginSession, Session, type LoginSession } from './storage';

let expiryTimer: number | undefined;
let activityTimer: number | undefined;
let lastAttempt = 0;
let inFlight = false;

function leave(session: LoginSession) {
	if (readLoginSession()?.access !== session.access) return;
	Session.clear();
	window.location.reload();
}

// 定时器只负责退出。休眠恢复、其他标签页续期后重新核对共享的截止时间。
function checkExpiry() {
	window.clearTimeout(expiryTimer);
	const session = readLoginSession();
	if (!session) return;
	const remaining = session.expiresAt - Date.now();
	if (remaining <= 0) return leave(session);
	expiryTimer = window.setTimeout(checkExpiry, remaining);
}

export function saveLoginSession({ access, refresh }: { access: string; refresh?: string }) {
	// 用服务端签发的相对时长调度 UI，真正的到期判定始终由后端执行。
	if (refresh) {
		try {
			const payload = refresh.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
			const { exp, iat, session_end } = JSON.parse(atob(payload));
			if (Number.isFinite(session_end) && exp > iat && exp <= session_end) {
				const session: LoginSession = {
					access, refresh, expiresAt: Date.now() + (exp - iat) * 1000, finalWindow: exp === session_end,
				};
				Session.set('token', JSON.stringify(session));
				checkExpiry();
				return;
			}
		} catch {
			// 兼容分批发布时尚未支持会话上限的旧后端。
		}
	}
	Session.set('token', access);
}

async function renew(session: LoginSession) {
	if (inFlight || readLoginSession()?.access !== session.access) return;
	if (Date.now() >= session.expiresAt) return leave(session);
	lastAttempt = Date.now();
	inFlight = true;
	try {
		// 刷新接口返回原始令牌对，绕过业务拦截器，避免递归与重放业务请求。
		const { data } = await axios.post(getBaseURL('/token/refresh/'), { refresh: session.refresh }, { timeout: 10000 });
		if (readLoginSession()?.access !== session.access) return;
		if (data?.code === 401) return leave(session);
		if (data?.access && data?.refresh) saveLoginSession(data);
	} catch (error) {
		// 临时断网或服务异常不清理有效凭证，下一次操作可再次尝试。
		if (axios.isAxiosError(error) && error.response?.status === 401) leave(session);
	} finally {
		inFlight = false;
	}
}

function onActivity(event: Event) {
	if (!event.isTrusted || document.hidden) return;
	const session = readLoginSession();
	if (!session) return;
	const now = Date.now();
	if (now >= session.expiresAt) return leave(session);
	if (session.finalWindow) return;
	// 连续输入每分钟最多续一次，停手后合并最后一组事件；长时间休眠不补发。
	window.clearTimeout(activityTimer);
	if (now - lastAttempt >= 60000 || session.expiresAt - now < 30000) {
		void renew(session);
	} else {
		activityTimer = window.setTimeout(() => {
			if (Date.now() - now < 5000) void renew(session);
		}, 1500);
	}
}

export function installLoginSession() {
	for (const name of ['pointerdown', 'keydown', 'wheel', 'touchstart']) {
		window.addEventListener(name, onActivity, { capture: true, passive: true });
	}
	window.addEventListener('storage', (event) => {
		if (event.key !== 'token' && event.key !== null) return;
		if (!Session.get('token')) {
			window.sessionStorage.clear();
			window.location.reload();
		} else {
			checkExpiry();
		}
	});
	window.addEventListener('pageshow', checkExpiry);
	document.addEventListener('visibilitychange', checkExpiry);
	checkExpiry();
}
