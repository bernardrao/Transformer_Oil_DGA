/* api.ts — ★所有取数的唯一出口★
 *
 * 两条红线由这一层保证，页面里不该再出现裸 fetch：
 *
 * 1. ★每个请求都带 company 作用域★
 *    后端没有作用域直接 400（不是"默认不过滤"）。日后加鉴权时只要把
 *    company 改成从会话取，所有页面一行都不用动；反过来等有了鉴权再逐页补，必漏。
 *
 * 2. ★后端出错必须显形，绝不静默停在旧数据上★
 *    ClickHouse 挂了后端返 503。空数据和"查不到"在界面上长得一样，含义却天差地别。
 */
import { reactive } from 'vue';
import type { Companies } from './types.gen';

export class ApiError extends Error {}

/** 全局作用域。★不要在页面里另存一份 company★ */
export const scope = reactive({ company: '', companies: [] as Companies });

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

/** 带公司作用域的取数 —— 页面一律用这个 */
export function api<T>(path: string, params: Record<string, unknown> = {}): Promise<T> {
  return raw<T>(path, { ...params, company: scope.company });
}

/** 不带作用域，★只有 /api/companies 与 /api/health 能用★ */
export const apiNoScope = raw;

/** 启动时确定作用域：没有公司就没有任何页面能取数，所以这一步必须先成功 */
export async function initScope(): Promise<void> {
  scope.companies = await raw<Companies>('/api/companies');
  if (!scope.companies.length) throw new ApiError('中心库里没有任何公司数据');
  if (!scope.company) scope.company = scope.companies[0].company_id;
}
