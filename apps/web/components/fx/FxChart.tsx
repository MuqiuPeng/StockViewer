'use client';

import { useEffect, useMemo, useRef } from 'react';
import { ColorType, LineStyle, createChart, type IChartApi, type Time } from 'lightweight-charts';

export type FxRange = '1y' | '3y' | '5y' | 'all';

interface Props {
  dates: string[];
  rates: number[];
  /** One-year 20th/80th percentile levels, drawn as the zone boundaries. */
  band?: { low: number; high: number; lowPct: number; highPct: number };
  range: FxRange;
  dark: boolean;
  /** Size of the chart box; it fills it (autoSize). */
  className?: string;
}

const MA_STYLES = [
  { n: 20, color: '#f59e0b', label: 'MA20' },
  { n: 60, color: '#8b5cf6', label: 'MA60' },
  { n: 250, color: '#10b981', label: 'MA250' },
];

function rollingMean(values: number[], n: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= n) sum -= values[i - n];
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}

function rangeStart(lastDate: string, range: FxRange): string | null {
  if (range === 'all') return null;
  const years = range === '1y' ? 1 : range === '3y' ? 3 : 5;
  const d = new Date(`${lastDate}T00:00:00Z`);
  d.setUTCFullYear(d.getUTCFullYear() - years);
  return d.toISOString().slice(0, 10);
}

export default function FxChart({ dates, rates, band, range, dark, className = 'w-full h-[380px]' }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  const mas = useMemo(() => MA_STYLES.map((s) => ({ ...s, values: rollingMean(rates, s.n) })), [rates]);

  useEffect(() => {
    if (!containerRef.current || dates.length === 0) return;

    const text = dark ? '#d1d5db' : '#374151';
    const grid = dark ? '#1f2937' : '#f3f4f6';
    const chart = createChart(containerRef.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: dark ? '#111827' : '#ffffff' }, textColor: text },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      rightPriceScale: { borderColor: grid },
      timeScale: { borderColor: grid },
      localization: { priceFormatter: (p: number) => p.toFixed(4) },
    });
    chartRef.current = chart;

    const main = chart.addLineSeries({ color: dark ? '#60a5fa' : '#2563eb', lineWidth: 2, title: '中间价' });
    main.setData(dates.map((d, i) => ({ time: d as Time, value: rates[i] })));

    for (const ma of mas) {
      const s = chart.addLineSeries({
        color: ma.color,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: ma.label,
      });
      s.setData(
        dates.flatMap((d, i) => (ma.values[i] == null ? [] : [{ time: d as Time, value: ma.values[i] as number }])),
      );
    }

    if (band) {
      main.createPriceLine({
        price: band.low, color: '#16a34a', lineWidth: 1, lineStyle: LineStyle.Dashed,
        axisLabelVisible: true, title: `1年 ${band.lowPct}% 分位`,
      });
      main.createPriceLine({
        price: band.high, color: '#dc2626', lineWidth: 1, lineStyle: LineStyle.Dashed,
        axisLabelVisible: true, title: `1年 ${band.highPct}% 分位`,
      });
    }

    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [dates, rates, mas, band, dark]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || dates.length === 0) return;
    const from = rangeStart(dates[dates.length - 1], range);
    if (from === null) {
      chart.timeScale().fitContent();
    } else {
      chart.timeScale().setVisibleRange({ from: from as Time, to: dates[dates.length - 1] as Time });
    }
  }, [range, dates, dark, band]);

  return <div ref={containerRef} className={className} />;
}
