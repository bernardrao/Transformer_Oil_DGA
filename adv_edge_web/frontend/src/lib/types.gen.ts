/* types.gen.ts — ★自动生成，不要手改★
 *
 * 由 adv_edge_web/contract.py 生成：python3 adv_edge_web/gen_types.py
 * 字段名的唯一真源在契约里；改后端字段 → 改 contract.py → 重新生成 →
 * 前端编译不过 = 提醒你改前端。手写类型防不住前后端契约漂移。
 */

export interface Health {
  devices: number;
  latest_ts: string | null;
  seq: number | null;
}

export interface DevicesItem {
  device_id: string;
  company_id: string | null;
  station_id: string | null;
  transformer_id: string | null;
  protocol: string | null;
  nameplate: {
    configured: boolean;
    model: string | null;
    capacity_kva: string | null;
    manufacturer: string | null;
    made_on: string | null;
    commissioned_on: string | null;
    voltage_kv: string | null;
    oil_mass_kg: string | null;
    oil_density_kg_per_l: string | null;
  };
}
export type Devices = DevicesItem[];

export interface HomeFields {
  field: string;
  present: boolean;
  severity: string;
  why: string;
}
export interface Home {
  device: string;
  transformer_id: string;
  ts: string | null;
  current: unknown;
  event_warn: number;
  event_alarm: number;
  open_reviews: number;
  diagnosis: unknown;
  bars: unknown;
  nameplate_gap: {
    ok: boolean;
    configured: boolean;
    fields: HomeFields[];
  };
  co_over_co2: {
    value: number | null;
    co: number | null;
    co2: number | null;
    level: number;
    quality: boolean;
    has_limit: boolean;
    warn: number | null;
    alarm: number | null;
    danger: number | null;
    trip: number | null;
    op: string | null;
  };
  tdcg: {
    value: number | null;
    level: number;
    quality: boolean;
    has_limit: boolean;
    parts: unknown;
    warn: number | null;
    alarm: number | null;
    danger: number | null;
    trip: number | null;
    op: string | null;
  };
  mask_check: {
    agrees: boolean;
    reason: string | null;
  };
}

export interface Gas {
  device: string;
  current: unknown;
  bars: unknown;
  trend: {
    hours: number;
    bucket_sec: number;
    rows: unknown;
  };
}

export interface Core {
  device: string;
  current: unknown;
  bars: unknown;
  trend: {
    hours: number;
    bucket_sec: number;
    rows: unknown;
  };
}

export interface Oil {
  device: string;
  current: unknown;
  bars: unknown;
  trend: {
    hours: number;
    bucket_sec: number;
    rows: unknown;
  };
}

export interface Diag {
  device: string;
  reading_ts: string | null;
  ratios: {
    available: boolean;
    reason: string;
    r1: number | null;
    r2: number | null;
    r3: number | null;
    code: string | null;
    name: string | null;
  };
  rates: {
    available: boolean;
    reason: string;
    daily: unknown;
    monthly: unknown;
    relative_monthly: unknown;
    absolute_gas: unknown;
  };
  latest_diagnosis: unknown;
  open_reviews: unknown;
}

export interface Pd {
  available: boolean;
  subsystem: string;
  reason: string;
  rows: unknown;
  layout: unknown;
}

export interface Vib {
  available: boolean;
  subsystem: string;
  reason: string;
  rows: unknown;
  layout: unknown;
}

export interface Load {
  available: boolean;
  subsystem: string;
  reason: string;
  rows: unknown;
  reserved_columns: unknown;
}

export interface System {
  devices: unknown;
  ring_head_seq: number | null;
  upload_cursor: unknown;
  meta: unknown;
}
