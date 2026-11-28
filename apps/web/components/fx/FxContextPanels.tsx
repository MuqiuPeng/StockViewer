'use client';

/**
 * Tab contents for the /fx page.
 *
 * The page fits on one screen: a chart on the left and one tab panel on the
 * right, so each view here renders content only — no card, no heading of its
 * own — and is written to fit the panel's height without scrolling in the
 * usual case. The panel scrolls if a view still overflows.
 */

import { useState } from 'react';
import Markdown, { splitSections } from '@/components/fx/Markdown';
import type {
  FxAlertItem,
  FxDriverSnapshot,
  FxEventItem,
  FxHeadlineItem,
  FxOscillation,
  FxReportItem,
  FxStats,
} from '@/lib/data-service-client';

const COUNTRY: Record<string, string> = { AUD: '澳', USD: '美', CNY: '中' };
const IMPACT: Record<string, string> = {
  High: 'bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200',
  Medium: 'bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-200',
  Low: 'bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300',
};
const IMPACT_LABEL: Record<string, string> = { High: '高', Medium: '中', Low: '低', Holiday: '假日' };
const SOURCE_LABEL: Record<string, string> = {
  'rba-media': '澳联储公告',
  'rba-speeches': '澳联储讲话',
  'rba-smp': '澳联储货币政策声明',
  'fed-monetary': '美联储',
};

const muted = 'text-gray-500 dark:text-gray-400';
const box = 'rounded border border-gray-100 dark:border-gray-700 p-2.5';
const f = (v: number | null | undefined, d = 2) => (v == null || isNaN(v) ? '—' : v.toFixed(d));
const signed = (v: number | null | undefined, d = 2, unit = '%') =>
  v == null || isNaN(v) ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(d)}${unit}`;

export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { key: T; label: string }[];
  value: T;
  onChange: (k: T) => void;
}) {
  return (
    <div className="inline-flex rounded bg-gray-100 dark:bg-gray-700 p-0.5 text-xs">
      {options.map((o) => (
        <button
          key={o.key}
          onClick={() => onChange(o.key)}
          className={`px-2 py-0.5 rounded ${
            value === o.key ? 'bg-white dark:bg-gray-900 shadow-sm dark:text-white' : 'text-gray-600 dark:text-gray-300'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Sparkline({ points }: { points: [string, number][] }) {
  if (points.length < 2) return null;
  const vals = points.map((p) => p[1]);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;
  const w = 100;
  const h = 24;
  const d = vals
    .map((v, i) => `${i === 0 ? 'M' : 'L'}${((i / (vals.length - 1)) * w).toFixed(1)},${(h - ((v - min) / span) * h).toFixed(1)}`)
    .join(' ');
  const up = vals[vals.length - 1] >= vals[0];
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-20 h-6 shrink-0" preserveAspectRatio="none" aria-hidden>
      <path d={d} fill="none" strokeWidth={1.5} className={up ? 'stroke-emerald-500' : 'stroke-rose-500'} />
    </svg>
  );
}

function Meter({ value, lowMark, highMark }: { value: number; lowMark?: number; highMark?: number }) {
  const v = Math.min(Math.max(value, 0), 100);
  return (
    <div className="relative h-1.5 rounded bg-gray-200 dark:bg-gray-700 my-1">
      {lowMark != null && <div className="absolute inset-y-0 left-0 bg-green-300/70 dark:bg-green-700/70 rounded-l" style={{ width: `${lowMark}%` }} />}
      {highMark != null && <div className="absolute inset-y-0 right-0 bg-red-300/70 dark:bg-red-700/70 rounded-r" style={{ width: `${100 - highMark}%` }} />}
      <div className="absolute -top-1 h-3.5 w-1 rounded bg-blue-600 dark:bg-blue-400" style={{ left: `calc(${v}% - 2px)` }} />
    </div>
  );
}

function Row({ label, value, hit }: { label: string; value: string; hit?: boolean }) {
  return (
    <div className="flex justify-between gap-2 text-xs leading-5">
      <span className={muted}>{label}</span>
      <span className={hit ? 'font-semibold text-amber-700 dark:text-amber-300' : 'dark:text-gray-200'}>{value}</span>
    </div>
  );
}

// ---------------------------------------------------------------- 周报

export function BriefView({ reports }: { reports: FxReportItem[] }) {
  const [tab, setTab] = useState(0);
  const latest = reports[0];
  if (!latest?.body) {
    return <div className={`text-sm ${muted}`}>还没有简报。每周日 18:00 自动生成。</div>;
  }
  const parts = splitSections(latest.body);
  const active = parts.sections[Math.min(tab, parts.sections.length - 1)];
  return (
    <div className="space-y-2">
      <div className={`flex justify-between text-xs ${muted}`}>
        <span className="font-medium text-gray-800 dark:text-gray-100">{latest.title}</span>
        <span>{latest.week_start} 当周 · {new Date(latest.updated_at).toLocaleDateString('zh-CN')} 更新</span>
      </div>
      {parts.sections.length === 0 ? (
        <Markdown source={latest.body} />
      ) : (
        <>
          {parts.lead && (
            <div className="font-medium">
              <Markdown source={parts.lead} />
            </div>
          )}
          <Segmented
            options={parts.sections.map((s, i) => ({ key: String(i), label: s.title }))}
            value={String(parts.sections.indexOf(active))}
            onChange={(k) => setTab(Number(k))}
          />
          <Markdown source={active.body} />
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 震荡

const REGIME: Record<FxOscillation['regime']['label'], string> = {
  trend_down: '单边下跌',
  trend_up: '单边上涨',
  range: '来回震荡',
  transition: '方向不明',
  unknown: '历史不足',
};
const POSITION: Record<FxOscillation['position']['label'], string> = { oversold: '超卖', overbought: '超买', neutral: '中性' };
const PBOC: Record<FxOscillation['pboc']['label'], string> = {
  resisting_strength: '压制人民币升值（支撑）',
  resisting_weakness: '托住人民币（压制）',
  neutral: '中性',
  unknown: '数据不足',
};
const WINDOW_LABEL: Record<string, string> = { '1y': '1 年', '3y': '3 年', '5y': '5 年', all: '全部' };

export function JudgmentView({ osc, stats }: { osc: FxOscillation | null; stats: FxStats }) {
  return (
    <div className="space-y-3">
      {osc && (
        <>
          <p className="text-sm dark:text-gray-200">{osc.reading}</p>
          <div className="grid grid-cols-2 gap-2">
            <div className={box}>
              <div className="text-xs font-medium dark:text-gray-100 mb-0.5">状态：{REGIME[osc.regime.label]}</div>
              <Row label="效率比（分位）" value={`${f(osc.regime.er60)}（${f(osc.regime.er60_rank, 0)}%）`} hit={(osc.regime.er60_rank ?? 0) >= 80} />
              <Row label="方差比 / 带宽分位" value={`${f(osc.regime.vr_1y)} / ${f(osc.regime.bandwidth_rank, 0)}%`} />
            </div>
            <div className={box}>
              <div className="text-xs font-medium dark:text-gray-100 mb-0.5">位置：{POSITION[osc.position.label]}（{osc.position.votes}/4）</div>
              <Row label="RSI / %B" value={`${f(osc.position.rsi14, 0)} / ${f(osc.position.pct_b)}`}
                hit={(osc.position.rsi14 ?? 50) < 30 || (osc.position.pct_b ?? 0.5) < 0} />
              <Row label="z 值 / 区间位置" value={`${f(osc.position.z60)} / ${f(osc.position.range_pos_1y, 0)}%`}
                hit={Math.abs(osc.position.z60 ?? 0) > 2 || (osc.position.range_pos_1y ?? 50) < 10} />
            </div>
            <div className={box}>
              <div className="text-xs font-medium dark:text-gray-100 mb-0.5">
                破位风险：{osc.break_risk.label === 'elevated' ? `${osc.break_risk.triggered} 项触发` : '未触发'}
              </div>
              {osc.break_risk.checks.map((c) => (
                <Row key={c.name} label={c.name} value={c.value} hit={c.triggered} />
              ))}
            </div>
            <div className={box}>
              <div className="text-xs font-medium dark:text-gray-100 mb-0.5">人民银行：{PBOC[osc.pboc.label]}</div>
              <Row label="中间价偏离（20 日）" value={signed(osc.pboc.bias_20d)} />
              {osc.pboc.rank != null && (
                <>
                  <Meter value={osc.pboc.rank} />
                  <div className={`text-[11px] ${muted}`}>{osc.pboc.since?.slice(0, 4)} 年以来 {f(osc.pboc.rank, 0)}% 分位</div>
                </>
              )}
            </div>
          </div>
        </>
      )}
      <table className="w-full text-xs">
        <thead>
          <tr className={`text-left ${muted}`}>
            <th className="font-normal py-0.5">历史区间</th>
            <th className="font-normal">分位</th>
            <th className="font-normal">最低</th>
            <th className="font-normal">最高</th>
          </tr>
        </thead>
        <tbody className="dark:text-gray-200">
          {(['1y', '3y', '5y', 'all'] as const).map((k) => {
            const w = stats.windows?.[k];
            if (!w) return null;
            return (
              <tr key={k} className="border-t border-gray-100 dark:border-gray-700">
                <td className="py-0.5">{WINDOW_LABEL[k]}{k === 'all' ? `（${stats.first_date?.slice(0, 4)} 起）` : ''}</td>
                <td className="font-medium">{w.percentile.toFixed(0)}%</td>
                <td>{w.min.toFixed(4)} <span className="text-gray-400">{w.min_date.slice(0, 7)}</span></td>
                <td>{w.max.toFixed(4)} <span className="text-gray-400">{w.max_date.slice(0, 7)}</span></td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {osc && (
        <details className={`text-xs ${muted}`}>
          <summary className="cursor-pointer">这些指标可靠吗</summary>
          <ul className="list-disc pl-5 mt-1 space-y-0.5">
            <li>位置：{osc.reliability.position}</li>
            <li>状态：{osc.reliability.regime}</li>
            <li>破位：{osc.reliability.break_risk}</li>
            {stats.horizon && (
              <li>历史上任意 3 个月，80% 的情况变动在 {signed(stats.horizon.p10, 1)} 到 {signed(stats.horizon.p90, 1)} 之间</li>
            )}
          </ul>
        </details>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 驱动

function driverValue(d: FxDriverSnapshot) {
  if (d.value == null) return '—';
  if (d.unit === '%') return `${d.value.toFixed(2)}%`;
  if (d.unit === '') return d.value.toFixed(4);
  return `${d.value.toLocaleString('zh-CN', { maximumFractionDigits: 1 })}`;
}

export function DriversView({ drivers }: { drivers: FxDriverSnapshot[] }) {
  return (
    <div className="space-y-2">
      <p className={`text-xs ${muted}`}>澳元/人民币的波动几乎全部来自澳元/美元这条腿；利率类变化单位为百分点（pp）。</p>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {drivers.map((d) => (
          <div key={d.series} className={`${box} flex items-center gap-2`} title={d.aud_effect}>
            <div className="min-w-0 flex-1">
              <div className={`text-xs truncate ${muted}`}>{d.name}{d.unit && d.unit !== '%' ? `（${d.unit}）` : ''}</div>
              {d.empty ? (
                <div className="text-xs text-gray-400">暂无数据</div>
              ) : (
                <>
                  <div className="text-sm font-semibold dark:text-white">{driverValue(d)}</div>
                  <div className="text-[11px] dark:text-gray-300">
                    周 {signed(d.change_1w, 2, d.change_kind === 'pp' ? 'pp' : '%')} · 月 {signed(d.change_1m, 2, d.change_kind === 'pp' ? 'pp' : '%')}
                  </div>
                </>
              )}
            </div>
            {d.recent && <Sparkline points={d.recent} />}
          </div>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 日历

type CalendarMode = 'next' | 'past' | 'news';

export function CalendarView({
  upcoming,
  past,
  nextRba,
  headlines,
}: {
  upcoming: FxEventItem[];
  past: FxEventItem[];
  nextRba: { at: string } | null;
  headlines: FxHeadlineItem[];
}) {
  const [mode, setMode] = useState<CalendarMode>('next');
  const rbaAt = nextRba ? new Date(nextRba.at) : null;
  const rbaDays = rbaAt ? Math.ceil((rbaAt.getTime() - Date.now()) / 86400000) : null;
  const events = mode === 'next' ? upcoming : past;
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <Segmented
          options={[
            { key: 'next', label: `未来 3 周（${upcoming.length}）` },
            { key: 'past', label: '过去 7 天' },
            { key: 'news', label: `官方动态（${headlines.length}）` },
          ]}
          value={mode}
          onChange={setMode}
        />
        {rbaAt && (
          <span className={`text-xs ${muted}`}>
            澳联储议息 {rbaAt.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })}（{rbaDays} 天后）
          </span>
        )}
      </div>
      {mode === 'news' ? (
        headlines.length === 0 ? (
          <div className={`text-sm ${muted}`}>最近 3 周没有新的公告。</div>
        ) : (
          <ul className="divide-y divide-gray-100 dark:divide-gray-700 text-sm">
            {headlines.map((h) => (
              <li key={h.url} className="py-1.5">
                <div className={`text-[11px] ${muted}`}>
                  {SOURCE_LABEL[h.source] ?? h.source} · {new Date(h.published_at).toLocaleDateString('zh-CN')}
                </div>
                <a href={h.url} target="_blank" rel="noopener noreferrer" className="text-blue-700 dark:text-blue-400 hover:underline line-clamp-1">
                  {h.title}
                </a>
              </li>
            ))}
          </ul>
        )
      ) : events.length === 0 ? (
        <div className={`text-sm ${muted}`}>没有记录到事件。经济日历每天更新一次，只覆盖当周。</div>
      ) : (
        <ul className="divide-y divide-gray-100 dark:divide-gray-700 text-sm">
          {events.map((e) => {
            const at = new Date(e.at);
            return (
              <li key={`${e.source}-${e.country}-${e.title}-${e.at}`} className="py-1.5 flex items-center gap-2 dark:text-gray-200">
                <span className={`w-24 shrink-0 text-xs ${muted}`}>
                  {at.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric', weekday: 'short' })}{' '}
                  {at.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
                </span>
                <span className={`w-4 text-xs ${muted}`}>{COUNTRY[e.country] ?? e.country}</span>
                <span className="flex-1 truncate" title={e.title}>
                  {e.title}
                  {e.forecast && <span className={`text-xs ${muted}`}> · 预期 {e.forecast}</span>}
                </span>
                <span className={`px-1.5 text-[11px] rounded ${IMPACT[e.impact] ?? IMPACT.Low}`}>{IMPACT_LABEL[e.impact] ?? e.impact}</span>
              </li>
            );
          })}
        </ul>
      )}
      <p className="text-[11px] text-gray-400">时间为本机时区。议息日期来自澳联储官网，其余来自 Forex Factory 经济日历。</p>
    </div>
  );
}

// ---------------------------------------------------------------- 提醒

export function AlertsView({ alerts, thresholds }: { alerts: FxAlertItem[]; thresholds: { low_pct: number; high_pct: number } }) {
  return (
    <div className="space-y-2">
      {alerts.length === 0 ? (
        <div className={`text-sm ${muted}`}>还没有触发过提醒。</div>
      ) : (
        <ul className="divide-y divide-gray-100 dark:divide-gray-700 text-sm">
          {alerts.map((a) => (
            <li key={`${a.date}-${a.kind}`} className="py-1.5 flex gap-3 dark:text-gray-200">
              <span className={`w-24 shrink-0 text-xs ${muted}`}>{a.date}</span>
              <span>{a.message}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-[11px] text-gray-400">
        规则：单日波动超过 2σ、创近 1 年新高/新低、进入近 1 年低位区（≤{thresholds.low_pct}%）或高位区（≥{thresholds.high_pct}%）、20 日均线穿越 60 日均线。
        每日任务只在规则触发或出错时通知。
      </p>
    </div>
  );
}
