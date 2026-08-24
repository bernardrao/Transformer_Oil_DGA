// config.js — 配置页逻辑（对应 pages/config.html）
//
// 职责：加载完整配置、基础设置表单（MQTT/Web/Cache/Log）、设备列表表格。
// 设备编辑浮层的逻辑在 device-modal.js（对应 pages/device-modal.html）。
//
// ★本文件必须早于 device-modal.js 加载★ 共享状态 _fullCfg / _editIdx 和
// 工具函数 setVal/getVal/escHtml 都定义在这里，device-modal.js 直接用。
// 加载顺序由 index.html 装载器的 SCRIPTS 清单保证。
let _fullCfg = null;       // 当前完整配置快照
let _editIdx  = -1;        // 正在编辑的设备下标（-1=新建）

const PROTO_LABELS = {
  modbus:'Modbus TCP', iec104:'IEC 104', iec61850:'IEC 61850',
  opcua:'OPC UA', dlt645:'DL/T 645', dlt698:'DL/T 698'
};

// ── 加载 ──────────────────────────────────────────────────────────────────────
async function cfgLoad() {
  try {
    _fullCfg = await fetchJ('/api/config/full');
    cfgPopulateBasic(_fullCfg);
    cfgRenderDevTable(_fullCfg.devices || []);
  } catch(e) {
    alert('配置加载失败: ' + e.message);
  }
}

// ── 填充基础设置表单 ──────────────────────────────────────────────────────────
function cfgPopulateBasic(cfg) {
  const m = cfg.mqtt || {};
  setVal('cfg-mqtt-broker',       m.broker       ?? '');
  setVal('cfg-mqtt-port',         m.port         ?? 1883);
  setVal('cfg-mqtt-client_id',    m.client_id    ?? '');
  setVal('cfg-mqtt-username',     m.username     ?? '');
  setVal('cfg-mqtt-password',     m.password     ?? '');
  setVal('cfg-mqtt-topic_prefix', m.topic_prefix ?? '');
  setVal('cfg-mqtt-qos',          String(m.qos   ?? 1));
  setVal('cfg-mqtt-keepalive',    m.keepalive    ?? 60);
  setVal('cfg-mqtt-retain',       String(m.retain ?? false));

  const w = cfg.web || {};
  setVal('cfg-web-port',        w.port        ?? 8080);
  setVal('cfg-web-bind',        w.bind        ?? '0.0.0.0');
  setVal('cfg-web-tls_enabled', String(w.tls_enabled ?? false));
  setVal('cfg-web-tls_cert',    w.tls_cert    ?? 'cert.pem');
  setVal('cfg-web-tls_key',     w.tls_key     ?? 'key.pem');

  const c = cfg.cache || {};
  setVal('cfg-cache-enabled',        String(c.enabled         ?? true));
  setVal('cfg-cache-db_path',        c.db_path                ?? 'cache.db');
  setVal('cfg-cache-retention_hours',c.retention_hours        ?? 24);
  setVal('cfg-cache-max_rows',       c.max_rows               ?? 1000000);
  setVal('cfg-cache-history_topic',  c.history_topic          ?? '');
  setVal('cfg-cache-command_topic',  c.command_topic          ?? '');
  setVal('cfg-cache-replay_rate_ms', c.replay_rate_ms         ?? 50);
  setVal('cfg-cache-replay_chunk',   c.replay_chunk           ?? 200);

  const l = cfg.logging || {};
  setVal('cfg-log-level',        l.level        ?? 'info');
  setVal('cfg-log-file',         l.file         ?? 'collector.log');
  setVal('cfg-log-max_bytes',    l.max_bytes    ?? 10485760);
  setVal('cfg-log-backup_count', l.backup_count ?? 5);
}

// ── 保存基础设置 ──────────────────────────────────────────────────────────────
async function cfgSaveBasic() {
  if (!_fullCfg) { alert('配置未加载'); return; }
  const cfg = JSON.parse(JSON.stringify(_fullCfg));

  cfg.mqtt = {
    broker:       getVal('cfg-mqtt-broker'),
    port:         parseInt(getVal('cfg-mqtt-port')),
    client_id:    getVal('cfg-mqtt-client_id'),
    username:     getVal('cfg-mqtt-username'),
    password:     getVal('cfg-mqtt-password'),
    topic_prefix: getVal('cfg-mqtt-topic_prefix'),
    qos:          parseInt(getVal('cfg-mqtt-qos')),
    retain:       getVal('cfg-mqtt-retain') === 'true',
    keepalive:    parseInt(getVal('cfg-mqtt-keepalive')),
  };
  cfg.web = {
    port:        parseInt(getVal('cfg-web-port')),
    bind:        getVal('cfg-web-bind'),
    enabled:     true,
    tls_enabled: getVal('cfg-web-tls_enabled') === 'true',
    tls_cert:    getVal('cfg-web-tls_cert'),
    tls_key:     getVal('cfg-web-tls_key'),
  };
  cfg.cache = {
    enabled:         getVal('cfg-cache-enabled') === 'true',
    db_path:         getVal('cfg-cache-db_path'),
    retention_hours: parseInt(getVal('cfg-cache-retention_hours')),
    max_rows:        parseInt(getVal('cfg-cache-max_rows')),
    history_topic:   getVal('cfg-cache-history_topic'),
    command_topic:   getVal('cfg-cache-command_topic'),
    replay_rate_ms:  parseInt(getVal('cfg-cache-replay_rate_ms')),
    replay_chunk:    parseInt(getVal('cfg-cache-replay_chunk')),
  };
  cfg.logging = {
    level:        getVal('cfg-log-level'),
    file:         getVal('cfg-log-file'),
    max_bytes:    parseInt(getVal('cfg-log-max_bytes')),
    backup_count: parseInt(getVal('cfg-log-backup_count')),
  };
  await cfgPost(cfg);
}

async function cfgPost(cfg) {
  try {
    const r = await fetch('/api/config/full', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(cfg)
    });
    const j = await r.json();
    if (j.ok) {
      _fullCfg = cfg;
      alert('✓ ' + j.message);
    } else {
      alert('✗ ' + j.error);
    }
  } catch(e) {
    alert('✗ 保存失败: ' + e.message);
  }
}

// ── 设备列表渲染 ──────────────────────────────────────────────────────────────
function cfgRenderDevTable(devices) {
  const tb = document.getElementById('devTableBody');
  if (!devices.length) {
    tb.innerHTML = '<tr><td colspan="7" class="dim tc">暂无设备，点击"添加设备"</td></tr>';
    return;
  }
  tb.innerHTML = devices.map((d, i) => {
    const proto = d.protocol || 'modbus';
    const ep = devEndpoint(d);
    const cnt = devPointCount(d);
    const interval = devInterval(d);
    const enBadge = d.enabled
      ? '<span class="badge badge-green">启用</span>'
      : '<span class="badge badge-yellow" style="color:var(--dim)">禁用</span>';
    return `<tr>
      <td><code>${d.id}</code></td>
      <td><span class="badge badge-blue">${PROTO_LABELS[proto]||proto}</span></td>
      <td style="font-family:var(--mono);font-size:12px">${ep}</td>
      <td style="font-family:var(--mono);font-size:12px">${cnt}</td>
      <td style="font-family:var(--mono);font-size:12px">${interval}</td>
      <td>${enBadge}</td>
      <td>
        <button class="btn btn-sm btn-default" onclick="devEdit(${i})">编辑</button>
        <button class="btn btn-sm btn-danger"  style="margin-left:4px" onclick="devDelete(${i})">删除</button>
      </td>
    </tr>`;
  }).join('');
}

function devEndpoint(d) {
  const p = d.protocol;
  if (p === 'modbus')   return (d.modbus?.host || '') + ':' + (d.modbus?.port || '');
  if (p === 'iec104')   return (d.iec104?.host || '') + ':' + (d.iec104?.port || '');
  if (p === 'iec61850') return (d.iec61850?.host || '') + ':' + (d.iec61850?.port || '');
  if (p === 'opcua')    return d.opcua?.endpoint_url || '';
  if (p === 'dlt645')   return d.dlt645?.connection_type==='tcp'
    ? (d.dlt645?.host||'') + ':' + (d.dlt645?.tcp_port||'') : (d.dlt645?.serial_port||'');
  if (p === 'dlt698')   return d.dlt698?.connection_type==='tcp'
    ? (d.dlt698?.host||'') + ':' + (d.dlt698?.tcp_port||'') : (d.dlt698?.serial_port||'');
  return '';
}

function devPointCount(d) {
  const p = d.protocol;
  if (p === 'modbus')   return (d.modbus?.points?.length   || 0) + ' 点';
  if (p === 'iec104')   return (d.iec104?.points?.length   || 0) + ' 点';
  if (p === 'iec61850') return (d.iec61850?.points?.length || 0) + ' 点';
  if (p === 'opcua')    return (d.opcua?.points?.length    || 0) + ' 点';
  if (p === 'dlt645')   return (d.dlt645?.meters?.length   || 0) + ' 表';
  if (p === 'dlt698')   return (d.dlt698?.meters?.length   || 0) + ' 表';
  return '—';
}

function devInterval(d) {
  const p = d.protocol;
  if (p === 'modbus')   return d.modbus?.poll_interval   ?? '—';
  if (p === 'iec104')   return d.iec104?.poll_interval   ?? '—';
  if (p === 'iec61850') return d.iec61850?.poll_interval ?? '—';
  if (p === 'opcua')    return d.opcua?.poll_interval    ?? '—';
  if (p === 'dlt645')   return d.dlt645?.poll_interval   ?? '—';
  if (p === 'dlt698')   return d.dlt698?.poll_interval   ?? '—';
  return '—';
}

// ── 工具函数 ─────────────────────────────────────────────────────────────────
function setVal(id, v) {
  const el = document.getElementById(id);
  if (!el) return;
  el.value = v;
}
function getVal(id) {
  const el = document.getElementById(id);
  return el ? el.value : '';
}
function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

// ── 配置 = 独立数据线 ─────────────────────────────────────────────────────────
// ★不在导航路径 fetch★ 首次进配置页（ensurePage 装好 config.js+config.html 后）由
// 这个一次性钩子异步拉一次配置，fire-and-forget（不 await）→ 不阻塞切页；表单随后填。
window.pageInits.config = function () { cfgLoad(); };
