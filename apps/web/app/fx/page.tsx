'use client';

/**
 * /fx — AUD/CNY on one screen.
 *
 * A row of headline numbers, then the chart on the left and a single tabbed
 * panel on the right holding everything else, grouped by what it answers:
 * 周报 (the week in brief), 震荡 (where the rate stands in its range),
 * 驱动 (what moves it), 日历 (what is coming), 计划 (how much to convert),
 * 提醒 (what has fired). On a desktop the page fills the viewport and does not
 * scroll; the tab panel scrolls on its own if a view overflows.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTheme } from '@/components/ThemeProvider';
import type { FxRange } from '@/components/fx/FxChart';
import { AlertsView, BriefView, CalendarView, DriversView, JudgmentView } from '@/components/fx/FxContextPanels';
import FxPlanView, { TIER_STYLE, money } from '@/components/fx/FxPlanView';
import type { FxContext, FxSummary } from '@/lib/data-service-client';
import { DEFAULT_PLAN, adviseMonth, validatePlan, type FxPlanInput } from '@/lib/fx-plan';

const FxChart = dynamic(() => import('@/components/fx/FxChart'), { ssr: false });

const PAIR = 'AUD/CNY';
const RANGE_LABELS: Record<FxRange, string> = { '1y': '1 年', '3y': '3 年', '5y': '5 年', all: '全部' };
const REGIME_SHORT: Record<string, string> = {
  trend_down: '单边下跌', trend_up: '单边上涨', range: '来回震荡', transition: '方向不明', unknown: '—',
};
const POSITION_SHORT: Record<string, string> = { oversold: '超卖', overbought: '超买', neutral: '位置中性' };

type Tab = 'brief' | 'judgment' | 'drivers' | 'calendar' | 'plan' | 'alerts';
const TABS: { key: Tab; label: string }[] = [
  { key: 'brief', label: '周报' },
  { key: 'judgment', label: '震荡' },
  { key: 'drivers', label: '驱动' },
  { key: 'calendar', label: '日历' },
  { key: 'plan', label: '计划' },
  { key: 'alerts', label: '提醒' },
];
const TAB_KEY = 'fx.tab';

const card = 'bg-white dark:bg-gray-800 rounded-lg shadow';
const fmt = (v: number | null | undefined, digits = 4) => (v == null || isNaN(v) ? '—' : v.toFixed(digits));
const pct = (v: number | null | undefined, digits = 2) =>
  v == null || isNaN(v) ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`;

function Tile({ label, children, onClick }: { label: string; children: React.ReactNode; onClick?: () => void }) {
  const body = (
    <>
      <div className="text-xs text-gray-500 dark:text-gray-400 truncate">{label}</div>
      {children}
    </>
  );
  return onClick ? (
    <button onClick={onClick} className={`${card} px-3 py-2 text-left hover:ring-1 hover:ring-blue-400`}>{body}</button>
  ) : (
    <div className={`${card} px-3 py-2`}>{body}</div>
  );
}

function PercentileBar({ value, low, high }: { value: number; low: number; high: number }) {
  return (
    <div className="relative h-1.5 rounded bg-gray-200 dark:bg-gray-700 mt-1.5">
      <div className="absolute inset-y-0 left-0 bg-green-300/70 dark:bg-green-700/70 rounded-l" style={{ width: `${low}%` }} />
      <div className="absolute inset-y-0 right-0 bg-red-300/70 dark:bg-red-700/70 rounded-r" style={{ width: `${100 - high}%` }} />
      <div
        className="absolute -top-1 h-3.5 w-1 rounded bg-blue-600 dark:bg-blue-400"
        style={{ left: `calc(${Math.min(Math.max(value, 0), 100)}% - 2px)` }}
      />
    </div>
  );
}

export default function FxPage() {
  const { theme } = useTheme();
  const [summary, setSummary] = useState<FxSummary | null>(null);
  const [context, setContext] = useState<FxContext | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  const [range, setRange] = useState<FxRange>('1y');
  const [tab, setTabState] = useState<Tab>('brief');

  const [plan, setPlan] = useState<FxPlanInput>(DEFAULT_PLAN);
  const [planSaved, setPlanSaved] = useState(false);
  const [planStatus, setPlanStatus] = useState<string | null>(null);

  const setTab = (t: Tab) => {
    setTabState(t);
    try {
      localStorage.setItem(TAB_KEY, t);
    } catch {
      /* private mode or blocked storage: the tab just is not remembered */
    }
  };

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch(`/api/fx/summary?pair=${encodeURIComponent(PAIR)}`);
      const body = await res.json();
      if (!res.ok) throw new Error(body.message || body.error || `HTTP ${res.status}`);
      setSummary(body.data);
      // Context is secondary: if it fails, the rate and the chart still show.
      fetch(`/api/fx/context?pair=${encodeURIComponent(PAIR)}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((b) => setContext(b?.data ?? null))
        .catch(() => setContext(null));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(TAB_KEY) as Tab | null;
      if (saved && TABS.some((t) => t.key === saved)) setTabState(saved);
    } catch {
      /* ignore */
    }
    load();
    fetch('/api/fx/plan')
      .then((r) => r.json())
      .then((b) => {
        if (b.plan) {
          setPlan({ ...DEFAULT_PLAN, ...b.plan });
          setPlanSaved(true);
        }
      })
      .catch(() => undefined);
  }, [load]);

  const refresh = async () => {
    setRefreshing(true);
    setRefreshNote(null);
    try {
      const res = await fetch(`/api/fx/refresh?pair=${encodeURIComponent(PAIR)}`, { method: 'POST' });
      const body = await res.json();
      if (!res.ok) throw new Error(body.message || body.error);
      const d = body.data;
      const parts = [`新增 ${d.inserted} 条`];
      if (d.new_alerts.length) parts.push(`${d.new_alerts.length} 条新提醒`);
      if (d.errors.length) parts.push(`${d.errors.length} 个数据源失败`);
      setRefreshNote(parts.join('，'));
      await load();
    } catch (e) {
      setRefreshNote(`更新失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefreshing(false);
    }
  };

  const savePlan = async () => {
    const errors = validatePlan(plan);
    if (errors.length) {
      setPlanStatus(errors.join('；'));
      return;
    }
    setPlanStatus('保存中…');
    const res = await fetch('/api/fx/plan', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(plan),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      setPlanSaved(true);
      setPlanStatus('已保存');
    } else {
      setPlanStatus(body.message || '保存失败');
    }
  };

  const stats = summary?.stats;
  const y1 = stats?.windows?.['1y'];

  const band = useMemo(() => {
    if (!summary?.series || !y1) return undefined;
    // The plan's thresholds, located on the last year of fixings.
    const lastYear = summary.series.rates.slice(-y1.days).slice().sort((a, b) => a - b);
    const q = (p: number) => {
      const pos = (p / 100) * (lastYear.length - 1);
      const lo = Math.floor(pos);
      const hi = Math.ceil(pos);
      return lastYear[lo] + (lastYear[hi] - lastYear[lo]) * (pos - lo);
    };
    return { low: q(plan.lowPct), high: q(plan.highPct), lowPct: plan.lowPct, highPct: plan.highPct };
  }, [summary, y1, plan.lowPct, plan.highPct]);

  const advice = y1 ? adviseMonth(plan, y1.percentile) : null;
  const boardRate = summary?.bank ? (plan.direction === 'buy_base' ? summary.bank.spot_sell : summary.bank.spot_buy) : null;
  const converted =
    advice && boardRate ? (plan.direction === 'buy_base' ? advice.suggested / boardRate : advice.suggested * boardRate) : null;
  const fromCur = plan.direction === 'buy_base' ? '人民币' : '澳元';
  const osc = context?.oscillation ?? null;
  const ready = summary && stats && !stats.empty && y1;

  const waiting = <div className="text-sm text-gray-500 dark:text-gray-400">加载中…</div>;

  return (
    <div className="min-h-screen lg:h-screen flex flex-col bg-gray-50 dark:bg-gray-900 pt-14">
      <div className="w-full max-w-7xl mx-auto px-4 py-3 flex-1 min-h-0 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-baseline gap-3 min-w-0">
            <h1 className="text-xl font-bold dark:text-white shrink-0">澳元/人民币</h1>
            <span className="text-xs text-gray-500 dark:text-gray-400 truncate">
              CFETS 中间价（工作日北京时间 9:15）· 中国银行牌价 · 历史统计与公开信息，不构成投资建议
            </span>
          </div>
          <div className="flex items-center gap-2">
            {refreshNote && <span className="text-xs text-gray-600 dark:text-gray-300">{refreshNote}</span>}
            <button
              onClick={refresh}
              disabled={refreshing}
              className="px-3 py-1 rounded bg-blue-600 text-white text-sm hover:bg-blue-700 disabled:opacity-50"
            >
              {refreshing ? '更新中…' : '立即更新'}
            </button>
          </div>
        </div>

        {loading && waiting}
        {error && (
          <div className="p-3 rounded bg-red-50 text-red-800 dark:bg-red-900/40 dark:text-red-200 text-sm">无法加载汇率：{error}</div>
        )}
        {summary && stats?.empty && (
          <div className="p-3 rounded bg-yellow-50 text-yellow-800 dark:bg-yellow-900/40 dark:text-yellow-200 text-sm">
            还没有数据。点“立即更新”回填历史（首次约 60 次请求，可能需要几分钟；中途被限流的话再点一次会从断点继续）。
          </div>
        )}

        {ready && (
          <>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <Tile label={`中间价 · ${stats.last_date}`}>
                <div className="text-xl font-semibold dark:text-white">{fmt(stats.last)}</div>
                <div className="text-xs text-gray-600 dark:text-gray-300">日 {pct(stats.changes?.['1d'])} · 周 {pct(stats.changes?.['5d'])}</div>
              </Tile>
              <Tile label="近 1 年分位（越低澳元越便宜）">
                <div className="flex items-baseline gap-2">
                  <span className="text-xl font-semibold dark:text-white">{y1.percentile.toFixed(0)}%</span>
                  <span className="text-xs text-gray-500 dark:text-gray-400">3 年 {stats.windows?.['3y']?.percentile.toFixed(0)}%</span>
                </div>
                <PercentileBar value={y1.percentile} low={plan.lowPct} high={plan.highPct} />
              </Tile>
              <Tile label="震荡判断" onClick={() => setTab('judgment')}>
                <div className="text-xl font-semibold dark:text-white">{osc ? REGIME_SHORT[osc.regime.label] : '—'}</div>
                <div className="text-xs text-gray-600 dark:text-gray-300 truncate">
                  {osc
                    ? `${POSITION_SHORT[osc.position.label]}${osc.position.label !== 'neutral' ? ` ${osc.position.votes}/4` : ''} · 破位${osc.break_risk.label === 'elevated' ? '风险升高' : '未触发'}`
                    : '加载中'}
                </div>
              </Tile>
              <Tile label="中行现汇 卖 / 买">
                {summary.bank ? (
                  <>
                    <div className="text-xl font-semibold dark:text-white">
                      {fmt(summary.bank.spot_sell)}
                      <span className="text-sm font-normal text-gray-500 dark:text-gray-400"> / {fmt(summary.bank.spot_buy)}</span>
                    </div>
                    <div className="text-xs text-gray-600 dark:text-gray-300">价差 {fmt(summary.bank.spread_pct, 2)}%</div>
                  </>
                ) : (
                  <div className="text-sm text-gray-500 dark:text-gray-400">暂无牌价</div>
                )}
              </Tile>
              <Tile label="本月换汇" onClick={() => setTab('plan')}>
                {advice ? (
                  <>
                    <div className="flex items-center gap-1.5">
                      <span className={`px-1.5 py-0.5 text-xs rounded ${TIER_STYLE[advice.tier].cls}`}>{TIER_STYLE[advice.tier].short}</span>
                      <span className="text-sm font-semibold dark:text-white">×{advice.multiplier}</span>
                    </div>
                    <div className="text-xs text-gray-600 dark:text-gray-300 truncate">
                      {!planSaved
                        ? '未设置计划，点此设置'
                        : advice.finished || advice.monthIndex < 0
                          ? '不在计划期内'
                          : `建议 ${money(advice.suggested)} ${fromCur}`}
                    </div>
                  </>
                ) : (
                  <div className="text-sm text-gray-500 dark:text-gray-400">—</div>
                )}
              </Tile>
            </div>

            <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-5 gap-3">
              <div className={`${card} lg:col-span-3 p-3 flex flex-col min-h-0`}>
                <div className="flex items-center justify-between mb-2 gap-2">
                  <div className="text-xs text-gray-600 dark:text-gray-300 truncate">
                    中间价 · <span style={{ color: '#f59e0b' }}>MA20</span> · <span style={{ color: '#8b5cf6' }}>MA60</span> ·{' '}
                    <span style={{ color: '#10b981' }}>MA250</span> · 虚线：1 年 {plan.lowPct}% / {plan.highPct}% 分位
                  </div>
                  <div className="flex gap-1 shrink-0">
                    {(Object.keys(RANGE_LABELS) as FxRange[]).map((r) => (
                      <button
                        key={r}
                        onClick={() => setRange(r)}
                        className={`px-2 py-0.5 text-xs rounded ${
                          range === r
                            ? 'bg-blue-600 text-white'
                            : 'bg-gray-100 text-gray-700 hover:bg-gray-200 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600'
                        }`}
                      >
                        {RANGE_LABELS[r]}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex-1 min-h-[300px]">
                  {summary.series && (
                    <FxChart
                      dates={summary.series.dates}
                      rates={summary.series.rates}
                      band={band}
                      range={range}
                      dark={theme === 'dark'}
                      className="w-full h-full"
                    />
                  )}
                </div>
              </div>

              <div className={`${card} lg:col-span-2 flex flex-col min-h-0`}>
                <div className="flex border-b border-gray-200 dark:border-gray-700 px-2 shrink-0" role="tablist">
                  {TABS.map((t) => (
                    <button
                      key={t.key}
                      role="tab"
                      aria-selected={tab === t.key}
                      onClick={() => setTab(t.key)}
                      className={`px-3 py-2 text-sm -mb-px border-b-2 ${
                        tab === t.key
                          ? 'border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300'
                          : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
                      }`}
                    >
                      {t.label}
                      {t.key === 'alerts' && summary.alerts.length > 0 && (
                        <span className="ml-1 text-[10px] text-gray-400">{summary.alerts.length}</span>
                      )}
                    </button>
                  ))}
                </div>
                <div className="flex-1 min-h-0 overflow-y-auto p-3" role="tabpanel">
                  {tab === 'brief' && (context ? <BriefView reports={context.reports} /> : waiting)}
                  {tab === 'judgment' && (context ? <JudgmentView osc={osc} stats={stats} /> : waiting)}
                  {tab === 'drivers' && (context ? <DriversView drivers={context.drivers} /> : waiting)}
                  {tab === 'calendar' &&
                    (context ? (
                      <CalendarView
                        upcoming={context.events.next_21d}
                        past={context.events.past_7d}
                        nextRba={context.events.next_rba}
                        headlines={context.headlines}
                      />
                    ) : (
                      waiting
                    ))}
                  {tab === 'plan' && (
                    <FxPlanView
                      plan={plan}
                      onChange={(p) => {
                        setPlan(p);
                        setPlanStatus(null);
                      }}
                      onSave={savePlan}
                      saved={planSaved}
                      status={planStatus}
                      advice={advice}
                      percentile={y1.percentile}
                      converted={converted}
                    />
                  )}
                  {tab === 'alerts' && <AlertsView alerts={summary.alerts} thresholds={summary.thresholds} />}
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
