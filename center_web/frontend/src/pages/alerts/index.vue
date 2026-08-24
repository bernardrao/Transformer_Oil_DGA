<script setup lang="ts">
/* 报警事件（SOE）—— 后端见 center_web/api/alerts.py
 *
 * 中心侧**不存事件**，靠相邻行掩码 diff 还原 SET/CLEAR。
 *
 * ★这是本模块唯一随历史增长的查询★
 * 后端已从"扫全表"修成"按时间窗扫"，但仍与台数成正比。所以：
 *   不下钻到单台时，时间窗上限只有 72 小时；下钻单台才允许 30 天。
 * 触发线（台数×单台日行数×窗口小时/24 > 约 1000 万行）见 center_web/README.md。
 *
 * ★被后端收窄时界面必须说实话★
 * 用户选"近 7 天"、实际只查了 3 天，而界面仍写着 7 天 —— 这个谎恰好谎在
 * SOE 这条漏报兜底链路上。所以回填后端返回的 hours，并显式提示。
 */
import { ref, reactive, onMounted } from 'vue';
import { api, ApiError } from '../../lib/api';
import { bits, eventText, eventType } from '../../lib/display';
import type { Alerts, AlertsRows } from '../../lib/types.gen';

const HOURS = [
  { v: 1, label: '近 1 小时' },
  { v: 24, label: '近 24 小时' },
  { v: 72, label: '近 3 天' },
  { v: 168, label: '近 7 天（需填变压器编号）' },
  { v: 720, label: '近 30 天（需填变压器编号）' },
];

const al = ref<Alerts>({ hours: 24, limit: 100, offset: 0, rows: [] });
const err = ref('');
const clamped = ref(false);
const f = reactive({ hours: 24, transformer: '' });

const asRow = (r: unknown) => r as AlertsRows;   // el-table 插槽 row 无类型，见总览页注释

async function load(offset = 0) {
  const asked = f.hours;
  try {
    al.value = await api<Alerts>('/api/alerts', {
      hours: asked, limit: al.value.limit, offset: Math.max(0, offset),
      transformer: f.transformer,
    });
    clamped.value = al.value.hours < asked;
    f.hours = al.value.hours;        // ★回填实际生效的窗口，不保留用户选的那个★
    err.value = '';
  } catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}

onMounted(() => load(0));
</script>

<template>
  <div class="page-h">
    <h1>报警事件</h1>
    <div class="dim sub">装置级报警的置位/回落（SOE）· 由相邻行掩码 diff 还原</div>
  </div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" style="margin-bottom: 14px" />

  <!-- ★收窄必须说出来★ -->
  <el-alert v-if="clamped" type="warning" show-icon :closable="false" style="margin-bottom: 14px"
            data-testid="clamped"
            :title="`不下钻到单台时最多只查 72 小时（这是唯一随台数增长的查询），已自动收窄为 ${al.hours} 小时。要查更长时间请填写变压器编号。`" />

  <el-card shadow="never">
    <template #header>
      <div class="hdr">
        <span>事件流</span>
        <div class="filters">
          <el-select v-model="f.hours" size="small" style="width: 200px" @change="load(0)">
            <el-option v-for="h in HOURS" :key="h.v" :value="h.v" :label="h.label" />
          </el-select>
          <el-input v-model="f.transformer" size="small" style="width: 150px"
                    placeholder="变压器编号" clearable @keyup.enter="load(0)" @clear="load(0)" />
        </div>
      </div>
    </template>

    <el-table :data="al.rows" size="small" max-height="60vh" data-testid="alert-rows">
      <el-table-column label="时刻" width="220">
        <template #default="{ row }"><span class="mono dim">{{ asRow(row).ts }}</span></template>
      </el-table-column>
      <el-table-column prop="station_id" label="站点" width="110" />
      <el-table-column prop="transformer_id" label="变压器" width="110" />
      <el-table-column label="变化" width="110">
        <template #default="{ row }">
          <el-tag :type="eventType(asRow(row))" size="small" effect="dark" disable-transitions>
            {{ eventText(asRow(row)) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="当前 注意位" min-width="180">
        <template #default="{ row }">
          <span class="c-yellow">{{ bits(asRow(row).event_warn) }}</span></template>
      </el-table-column>
      <el-table-column label="当前 告警位" min-width="180">
        <template #default="{ row }">
          <span class="c-red">{{ bits(asRow(row).event_alarm) }}</span></template>
      </el-table-column>
    </el-table>

    <!-- ★"这段时间没有事件"必须明说，不能只留 el-table 的默认"暂无数据"★
         2026-08-13 加了复位保持（去抖）之后，**没有事件才是常态** ——
         健康的机群一天没有报警跳变是完全正常的。而 el-table 的默认空态与
         "接口挂了"在屏幕上长得一样（错误横幅在上面另算），值班员分不出
         "这段时间真没事" 和 "这页坏了"。所以这里把两件事分开说，
         并且★把去抖规则写在脸上★：不写的话，一个刚被去抖压掉的抖动会让人
         以为系统漏了事件。 -->
    <div v-if="!err && !al.rows.length" class="empty dim" data-testid="alert-empty">
      近 {{ al.hours }} 小时内没有报警状态变化。<br>
      <span class="hint">事件流已做复位保持：置位当拍即报，复位要连续 5 拍都正常才算 ——
        贴着阈值来回摆的量不会在这里刷屏，但★任何一次进入报警都不会被延迟或吞掉★。</span>
    </div>

    <div class="pager">
      <span class="dim">每页 {{ al.limit }} 条 · 窗口 {{ al.hours }} 小时</span>
      <el-button size="small" :disabled="al.offset <= 0" @click="load(al.offset - al.limit)">上一页</el-button>
      <el-button size="small" :disabled="al.rows.length < al.limit"
                 @click="load(al.offset + al.limit)">下一页</el-button>
    </div>
  </el-card>
</template>

<style scoped>
.page-h { margin-bottom: 18px }
.page-h h1 { margin: 0; font-size: 22px; font-weight: 600; letter-spacing: .5px }
.page-h .sub { font-size: 12px; margin-top: 4px }
.hdr { display: flex; align-items: center }
.filters { margin-left: auto; display: flex; gap: 8px; align-items: center }
.pager { display: flex; justify-content: flex-end; align-items: center; gap: 10px;
         padding-top: 10px; font-size: 12px }
.c-red { color: var(--red) } .c-yellow { color: var(--yellow) }
.empty { padding: 22px 4px 6px; font-size: 13px; line-height: 1.8; text-align: center }
.empty .hint { font-size: 12px }
</style>
