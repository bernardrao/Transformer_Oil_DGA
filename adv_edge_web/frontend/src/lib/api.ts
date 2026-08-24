/* api.ts — ★所有取数的唯一出口★（边缘高级版）
 *
 * 与 center_web 的差别只有作用域：中心是 company（多租户接缝），
 * 边缘是 device（本机挂的那几台）。两条红线完全一样：
 *
 * 1. ★每个请求都带作用域★ 后端不认识的 device 直接 400，不是"那就不过滤"。
 *    不过滤在单台盒子上看起来完全正常（就一台嘛），等一个盒子挂三台，
 *    页面会把三台的数据混着显示，而且不报错。
 *
 * 2. ★后端出错必须显形，绝不静默停在旧数据上★
 *    数据库不可用后端返 503。空数据和"查不到"在界面上长得一样，含义天差地别。
 */
import { reactive } from 'vue';
import type { Devices } from './types.gen';

export class ApiError extends Error {}

/** 全局作用域。★不要在页面里另存一份 device★ */
export const scope = reactive({ device: '', devices: [] as Devices });

async function raw<T>(path: string, params?: Record<string, unknown>): Promise<T> {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {}))
    if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const url = path + (p.toString() ? '?' + p : '');
  let r: Response;
  try {
    r = await fetch(url);
  } catch (e) {
    throw new ApiError(`网络不可达：${(e as Error).message}`);
  }
  const body = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new ApiError(body.detail ? `${body.error}（${body.detail}）` : body.error);
  return body as T;
}

/** 带设备作用域的取数 —— 页面一律用这个 */
export function api<T>(path: string, params: Record<string, unknown> = {}): Promise<T> {
  return raw<T>(path, { ...params, device: scope.device });
}

/** 不带作用域，★只有 /api/devices 与 /api/health 能用★ */
export const apiNoScope = raw;

/** 启动时确定作用域：没有设备就没有任何页面能取数，所以这一步必须先成功 */
export async function initScope(): Promise<void> {
  scope.devices = await raw<Devices>('/api/devices');
  if (!scope.devices.length) throw new ApiError('本机环里没有任何设备数据');
  if (!scope.device) scope.device = scope.devices[0].device_id;
}
