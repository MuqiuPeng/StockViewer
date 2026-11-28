'use client';

/**
 * The staged-conversion plan, as a tab on the /fx page: a compact form and
 * this month's suggestion. State lives in the page, because the header and
 * the chart's percentile lines read the same plan.
 */

import type { FxPlanAdvice, FxPlanInput, FxTier } from '@/lib/fx-plan';

export const TIER_STYLE: Record<FxTier, { label: string; short: string; cls: string }> = {
  favourable: { label: '有利区间：加码', short: '有利档', cls: 'bg-green-100 text-green-800 dark:bg-green-900/50 dark:text-green-200' },
  neutral: { label: '中性区间：按计划', short: '中性档', cls: 'bg-gray-100 text-gray-700 dark:bg-gray-700 dark:text-gray-200' },
  adverse: { label: '不利区间：减量', short: '不利档', cls: 'bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200' },
};

export const money = (v: number) => v.toLocaleString('zh-CN', { maximumFractionDigits: 0 });

const input = 'mt-0.5 w-full rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-700 dark:text-white px-2 py-1 text-sm';
const label = 'text-xs text-gray-500 dark:text-gray-400';

export default function FxPlanView({
  plan,
  onChange,
  onSave,
  saved,
  status,
  advice,
  percentile,
  converted,
}: {
  plan: FxPlanInput;
  onChange: (p: FxPlanInput) => void;
  onSave: () => void;
  saved: boolean;
  status: string | null;
  advice: FxPlanAdvice | null;
  percentile: number;
  converted: number | null;
}) {
  const fromCur = plan.direction === 'buy_base' ? '人民币' : '澳元';
  const toCur = plan.direction === 'buy_base' ? '澳元' : '人民币';
  const num = (k: keyof FxPlanInput) => (e: React.ChangeEvent<HTMLInputElement>) =>
    onChange({ ...plan, [k]: Number(e.target.value) });

  return (
    <div className="space-y-3">
      {advice && (
        <div className="p-2.5 rounded bg-gray-50 dark:bg-gray-900/60 text-sm dark:text-gray-200 space-y-1">
          <div className="flex items-center gap-2">
            <span className={`px-2 py-0.5 text-xs rounded ${TIER_STYLE[advice.tier].cls}`}>{TIER_STYLE[advice.tier].label}</span>
            <span className="text-xs text-gray-500 dark:text-gray-400">1 年分位 {percentile.toFixed(0)}%，×{advice.multiplier}</span>
          </div>
          {advice.monthIndex < 0 ? (
            <div>计划尚未开始（{plan.startDate}）。</div>
          ) : advice.finished ? (
            <div>计划期已结束。</div>
          ) : (
            <div>
              第 {advice.monthIndex + 1}/{plan.months} 个月：本月建议换{' '}
              <span className="font-semibold">{money(advice.suggested)} {fromCur}</span>
              {converted != null && <>，按中行现汇约得 {money(converted)} {toCur}</>}
              <span className="text-xs text-gray-500 dark:text-gray-400">（基准 {money(advice.baseMonthly)}）</span>
            </div>
          )}
        </div>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-3 gap-2">
        <label className="col-span-2 lg:col-span-3">
          <span className={label}>方向</span>
          <select
            value={plan.direction}
            onChange={(e) => onChange({ ...plan, direction: e.target.value as FxPlanInput['direction'] })}
            className={input}
          >
            <option value="buy_base">人民币 → 澳元（澳元越便宜越好）</option>
            <option value="sell_base">澳元 → 人民币（澳元越贵越好）</option>
          </select>
        </label>
        <label>
          <span className={label}>总金额（{fromCur}）</span>
          <input type="number" min={0} value={plan.totalAmount} onChange={num('totalAmount')} className={input} />
        </label>
        <label>
          <span className={label}>分几个月</span>
          <input type="number" min={1} max={120} value={plan.months} onChange={num('months')} className={input} />
        </label>
        <label>
          <span className={label}>开始日期</span>
          <input type="date" value={plan.startDate} onChange={(e) => onChange({ ...plan, startDate: e.target.value })} className={input} />
        </label>
        <label>
          <span className={label}>低位 / 高位分位</span>
          <div className="flex gap-1">
            <input type="number" min={1} max={99} value={plan.lowPct} onChange={num('lowPct')} className={input} />
            <input type="number" min={1} max={99} value={plan.highPct} onChange={num('highPct')} className={input} />
          </div>
        </label>
        <label>
          <span className={label}>有利 ×</span>
          <input type="number" step={0.1} min={0} max={5} value={plan.favourableMult} onChange={num('favourableMult')} className={input} />
        </label>
        <label>
          <span className={label}>不利 ×</span>
          <input type="number" step={0.1} min={0} max={5} value={plan.adverseMult} onChange={num('adverseMult')} className={input} />
        </label>
      </div>

      <div className="flex items-center gap-3">
        <button onClick={onSave} className="px-3 py-1 rounded bg-blue-600 text-white text-sm hover:bg-blue-700">
          保存计划
        </button>
        <span className="text-xs text-gray-500 dark:text-gray-400">{status ?? (saved ? '已保存' : '未保存，使用示例数值')}</span>
      </div>
      <p className="text-[11px] text-gray-400">
        按月平均分配，分位落在有利一端乘“有利 ×”，另一端乘“不利 ×”（回测平均多换 0.2%–0.4%）。计划不记录已换金额。
      </p>
    </div>
  );
}
