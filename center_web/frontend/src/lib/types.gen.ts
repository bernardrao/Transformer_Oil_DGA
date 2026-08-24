/* types.gen.ts — ★自动生成，不要手改★
 *
 * 由 center_web/contract.py 生成：python3 center_web/gen_types.py
 * 字段名的唯一真源在契约里；改后端字段 → 改 contract.py → 重新生成 →
 * 前端编译不过 = 提醒你改前端。手写类型防不住前后端契约漂移。
 */

export interface Health {
  transformers: number;
  latest_ts: string | null;
}

export interface CompaniesItem {
  company_id: string;
  total: number;
  alarm: number;
}
export type Companies = CompaniesItem[];

export interface Overview {
  total: number;
  alarm: number;
  warn_only: number;
  normal: number;
  open_reviews: number;
  latest_ts: string | null;
}

export interface StationsItem {
  company_id: string;
  station_id: string;
  total: number;
  alarm: number;
  warn_only: number;
  latest_ts: string | null;
}
export type Stations = StationsItem[];

export interface TransformersRows {
  company_id: string;
  station_id: string;
  transformer_id: string;
  event_warn: number;
  event_alarm: number;
  h2: number | null;
  ch4: number | null;
  c2h6: number | null;
  c2h4: number | null;
  c2h2: number | null;
  oil_temp: number | null;
  oil_level: number | null;
  micro_water: number | null;
  gas_content: number | null;
  core_current: number | null;
  clamp_current: number | null;
  oil_temp_top: number | null;
  oil_temp_bottom: number | null;
  winding_temp: number | null;
  ambient_temp: number | null;
  ambient_humidity: number | null;
  load_current_a: number | null;
  load_current_b: number | null;
  load_current_c: number | null;
  load_active_power: number | null;
  load_rate: number | null;
  ts: string;
}
export interface Transformers {
  total: number;
  limit: number;
  offset: number;
  rows: TransformersRows[];
}

export interface TransformerDetail {
  company_id: string;
  station_id: string;
  transformer_id: string;
  decision: string | null;
  open_reviews: unknown;
  note: unknown;
  review_note: unknown;
  current: unknown;
  diagnosis: unknown;
}

export interface HistoryItem {
  event_warn: number;
  event_alarm: number;
  h2: number | null;
  ch4: number | null;
  c2h6: number | null;
  c2h4: number | null;
  c2h2: number | null;
  oil_temp: number | null;
  oil_level: number | null;
  micro_water: number | null;
  gas_content: number | null;
  core_current: number | null;
  clamp_current: number | null;
  oil_temp_top: number | null;
  oil_temp_bottom: number | null;
  winding_temp: number | null;
  ambient_temp: number | null;
  ambient_humidity: number | null;
  load_current_a: number | null;
  load_current_b: number | null;
  load_current_c: number | null;
  load_active_power: number | null;
  load_rate: number | null;
  ts: string;
}
export type History = HistoryItem[];

export interface AlertsRows {
  company_id: string;
  station_id: string;
  transformer_id: string;
  event_warn: number;
  event_alarm: number;
  prev_warn: number;
  prev_alarm: number;
  ts: string;
}
export interface Alerts {
  hours: number;
  limit: number;
  offset: number;
  rows: AlertsRows[];
}

export interface ReviewsRows {
  company_id: string;
  station_id: string;
  transformer_id: string;
  item_id: string;
  status: string;
  last_event_ts: string;
  diagnosis_id: number | null;
  last_edge_id: number;
  last_ingest_ts: string;
}
export interface Reviews {
  total: number;
  limit: number;
  offset: number;
  rows: ReviewsRows[];
}
