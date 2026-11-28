/**
 * Staged currency conversion: how much to convert this month.
 *
 * The plan spreads a total evenly over a number of months, then leans on
 * where the rate sits in its one-year range: more in a month when the rate is
 * in the favourable end, less at the other end. It does not predict anything;
 * it only makes the timing of fixed-size conversions slightly less arbitrary,
 * and its upside is bounded by how far the rate actually moves.
 *
 * Which end is favourable depends on the direction. For AUD/CNY, someone
 * converting yuan into dollars wants a low rate (dollars are cheap); someone
 * converting dollars into yuan wants a high one.
 */

export type FxDirection = 'buy_base' | 'sell_base';
export type FxTier = 'favourable' | 'neutral' | 'adverse';

export interface FxPlanInput {
  direction: FxDirection;
  totalAmount: number;
  startDate: string; // YYYY-MM-DD
  months: number;
  lowPct: number;
  highPct: number;
  favourableMult: number;
  adverseMult: number;
}

export interface FxPlanAdvice {
  tier: FxTier;
  multiplier: number;
  /** Month of the plan `today` falls in, 0-based; -1 before the start. */
  monthIndex: number;
  /** True once the plan's last month has passed. */
  finished: boolean;
  monthsLeft: number;
  baseMonthly: number;
  suggested: number;
}

export const DEFAULT_PLAN: FxPlanInput = {
  direction: 'buy_base',
  totalAmount: 100000,
  startDate: new Date().toISOString().slice(0, 10),
  months: 6,
  lowPct: 20,
  highPct: 80,
  favourableMult: 2,
  adverseMult: 0.5,
};

export function tierFor(percentile: number, plan: Pick<FxPlanInput, 'direction' | 'lowPct' | 'highPct'>): FxTier {
  const low = percentile <= plan.lowPct;
  const high = percentile >= plan.highPct;
  if (!low && !high) return 'neutral';
  const rateIsLow = low;
  // Buying the base currency: a low rate means it is cheap.
  const favourable = plan.direction === 'buy_base' ? rateIsLow : !rateIsLow;
  return favourable ? 'favourable' : 'adverse';
}

function monthsBetween(start: Date, today: Date): number {
  const months = (today.getFullYear() - start.getFullYear()) * 12 + (today.getMonth() - start.getMonth());
  // Not a full month yet if today's day-of-month is before the start's.
  return today.getDate() < start.getDate() ? months - 1 : months;
}

export function adviseMonth(plan: FxPlanInput, percentile: number, today: Date = new Date()): FxPlanAdvice {
  const start = new Date(`${plan.startDate}T00:00:00`);
  const elapsed = today < start ? -1 : monthsBetween(start, today);
  const finished = elapsed >= plan.months;
  const monthIndex = finished ? plan.months - 1 : elapsed;
  const monthsLeft = elapsed < 0 ? plan.months : Math.max(plan.months - elapsed, 0);

  const tier = tierFor(percentile, plan);
  const multiplier =
    tier === 'favourable' ? plan.favourableMult : tier === 'adverse' ? plan.adverseMult : 1;
  const baseMonthly = plan.months > 0 ? plan.totalAmount / plan.months : 0;

  return {
    tier,
    multiplier,
    monthIndex,
    finished,
    monthsLeft,
    baseMonthly,
    suggested: finished || elapsed < 0 ? 0 : baseMonthly * multiplier,
  };
}

/** Problems with a plan as entered, in Chinese for the form; empty when valid. */
export function validatePlan(p: Partial<FxPlanInput>): string[] {
  const errors: string[] = [];
  if (p.direction !== 'buy_base' && p.direction !== 'sell_base') errors.push('方向无效');
  if (!(typeof p.totalAmount === 'number' && p.totalAmount > 0 && p.totalAmount < 1e12)) errors.push('总金额需大于 0');
  if (!(typeof p.months === 'number' && Number.isInteger(p.months) && p.months >= 1 && p.months <= 120)) {
    errors.push('月数需为 1–120 的整数');
  }
  if (!(typeof p.startDate === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(p.startDate) && !isNaN(Date.parse(p.startDate)))) {
    errors.push('开始日期无效');
  }
  const pctOk = (v: unknown) => typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 99;
  if (!pctOk(p.lowPct) || !pctOk(p.highPct) || (p.lowPct as number) >= (p.highPct as number)) {
    errors.push('低位/高位分位需为 1–99，且低位小于高位');
  }
  const multOk = (v: unknown) => typeof v === 'number' && v >= 0 && v <= 5;
  if (!multOk(p.favourableMult) || !multOk(p.adverseMult)) errors.push('倍数需在 0–5 之间');
  return errors;
}
