/* theme.ts — 四主题切换（OpenBridge 6.1：day / dusk / night / bright）
 *
 * 主题写在 <html data-theme="...">，色值全在 theme.css。
 * ★night 是夜航模式★：纯黑底 + 琥珀前景，为保护暗适应视力，
 * 该模式下不得出现亮蓝/亮白 —— 这是安全要求，不是审美偏好。
 */
export const THEMES = [
  { id: 'day',    label: '白天' },
  { id: 'bright', label: '强光' },
  { id: 'dusk',   label: '黄昏' },
  { id: 'night',  label: '夜航' },
] as const;

export type ThemeId = (typeof THEMES)[number]['id'];

const KEY = 'adv-edge-web-theme';
const DARK: ThemeId[] = ['dusk', 'night'];

export function applyTheme(id: ThemeId) {
  const el = document.documentElement;
  el.setAttribute('data-theme', id);
  // Element Plus 的组件样式按 html.dark 分支，深色主题要把它打开，
  // 否则输入框/下拉这类组件仍按浅色渲染。
  el.classList.toggle('dark', DARK.includes(id));
  localStorage.setItem(KEY, id);
}

export function currentTheme(): ThemeId {
  const saved = localStorage.getItem(KEY) as ThemeId | null;
  return saved && THEMES.some((t) => t.id === saved) ? saved : 'day';
}
