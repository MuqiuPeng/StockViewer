/**
 * Keeping a stored dataset in step with its data service.
 *
 * Two rules hold everything here together:
 *
 * 1. A dataset is bound to one provider. Its whole series comes from that
 *    provider; switching provider replaces the series rather than splicing
 *    another provider's bars onto it. Providers differ in adjustment method
 *    (Tencent's qfq subtracts dividends and goes negative on heavy payers;
 *    TongdaXin's scales) and in volume units, so a spliced series is wrong in
 *    a way no chart makes obvious.
 *
 * 2. An incremental update re-reads the last couple of weeks it already holds
 *    and compares closes before appending. Forward-adjusted prices are
 *    relative to the latest bar, so a dividend rewrites the whole history
 *    before it; appending across one splices two adjustment bases. When the
 *    overlap disagrees, the series is re-imported in full. The last stored bar
 *    is left out of the comparison: it may have been stored mid-session.
 *
 * Re-importing is cheap to repeat: the data service keeps each provider's
 * series on disk and only asks the upstream for bars it does not hold.
 */
import { prisma } from '@stockviewer/db';
import { Prisma } from '@prisma/client';
import { fetchStockDataFromService } from '@/lib/data-service-client';

type FetchResult = Awaited<ReturnType<typeof fetchStockDataFromService>>;
type Bar = NonNullable<FetchResult['data']>[number];

const OVERLAP_DAYS = 15;
const REL_TOL = 1e-4;

export interface SyncTarget {
  id: string;
  symbol: string;
  dataSource: string;
  provider: string | null;
  firstDate: Date | null;
  lastDate: Date | null;
}

export type SyncOutcome =
  | {
      ok: true;
      mode: 'full' | 'incremental' | 'up-to-date';
      newRecords: number;
      updatedRecords: number;
      rowCount: number;
      provider: string | null;
      servedBy: string | null;
      stockName?: string;
      // Why an incremental update became a full re-import.
      reason?: string;
    }
  | { ok: false; error: string; errorCode?: string };

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function compactDay(d: Date): string {
  return isoDay(d).replace(/-/g, '');
}

function priceRow(stockId: string, r: Bar) {
  return {
    stockId,
    date: new Date(r.date),
    open: new Prisma.Decimal(r.open || 0),
    high: new Prisma.Decimal(r.high || 0),
    low: new Prisma.Decimal(r.low || 0),
    close: new Prisma.Decimal(r.close || 0),
    volume: BigInt(Math.round(r.volume || 0)),
    turnover: r.turnover != null ? new Prisma.Decimal(r.turnover) : null,
    amplitude: r.amplitude != null ? new Prisma.Decimal(r.amplitude) : null,
    changePct: r.change_pct != null ? new Prisma.Decimal(r.change_pct) : null,
    changeAmount: r.change_amount != null ? new Prisma.Decimal(r.change_amount) : null,
    turnoverRate: r.turnover_rate != null ? new Prisma.Decimal(r.turnover_rate) : null,
  };
}

/** Fetch a series from the data service, pinned to `provider` when given. */
export function fetchSeries(
  symbol: string,
  dataSource: string,
  provider: string | null,
  startDate?: string,
  endDate?: string
): Promise<FetchResult> {
  return fetchStockDataFromService(symbol, dataSource, startDate, endDate, provider);
}

/**
 * Replace a dataset's stored series with `result`, atomically: readers see
 * the old series or the new one, never an empty dataset in between.
 */
export async function writeFullSeries(
  stockId: string,
  result: FetchResult,
  boundProvider: string | null,
  name?: string
): Promise<number> {
  const records = result.data || [];
  await prisma.$transaction(
    async (tx) => {
      await tx.stockPrice.deleteMany({ where: { stockId } });
      // Computed indicators belong to the old bars; they are recomputed lazily.
      await tx.stockIndicator.deleteMany({ where: { stockId } });
      for (let i = 0; i < records.length; i += 1000) {
        await tx.stockPrice.createMany({
          data: records.slice(i, i + 1000).map((r) => priceRow(stockId, r)),
        });
      }
      await tx.stock.update({
        where: { id: stockId },
        data: {
          ...(name ? { name } : {}),
          provider: boundProvider,
          firstDate: result.firstDate ? new Date(result.firstDate) : null,
          lastDate: result.lastDate ? new Date(result.lastDate) : null,
          rowCount: records.length,
          lastUpdate: new Date(),
        },
      });
    },
    { timeout: 120_000, maxWait: 10_000 }
  );
  return records.length;
}

/** Re-import a dataset's whole history from `provider` (null: routing order). */
export async function syncFull(
  stock: Pick<SyncTarget, 'id' | 'symbol' | 'dataSource'>,
  provider: string | null
): Promise<SyncOutcome> {
  const result = await fetchSeries(stock.symbol, stock.dataSource, provider);
  if (!result.success) {
    return { ok: false, error: result.error || 'Failed to fetch data', errorCode: result.errorCode };
  }
  if (!result.data || result.data.length === 0) {
    return { ok: false, error: 'Data source returned no data for this symbol', errorCode: 'NO_DATA' };
  }
  const bound = provider ?? result.provider ?? null;
  const rowCount = await writeFullSeries(stock.id, result, bound);
  return {
    ok: true,
    mode: 'full',
    newRecords: rowCount,
    updatedRecords: 0,
    rowCount,
    provider: bound,
    servedBy: result.provider ?? null,
    stockName: result.stockName,
  };
}

/**
 * Bring a dataset up to date from its bound provider, re-importing in full
 * when the overlap shows the stored history no longer matches.
 */
export async function syncIncremental(stock: SyncTarget): Promise<SyncOutcome> {
  if (!stock.lastDate) {
    return syncFull(stock, stock.provider);
  }

  const since = new Date(stock.lastDate);
  since.setUTCDate(since.getUTCDate() - OVERLAP_DAYS);

  const result = await fetchSeries(stock.symbol, stock.dataSource, stock.provider, compactDay(since));
  if (!result.success) {
    if (result.errorCode === 'NO_DATA') {
      // Nothing in two weeks either side of the last bar: a long suspension.
      await prisma.stock.update({ where: { id: stock.id }, data: { lastUpdate: new Date() } });
      const rowCount = await prisma.stockPrice.count({ where: { stockId: stock.id } });
      return {
        ok: true, mode: 'up-to-date', newRecords: 0, updatedRecords: 0, rowCount,
        provider: stock.provider, servedBy: null,
      };
    }
    return { ok: false, error: result.error || 'Failed to fetch data', errorCode: result.errorCode };
  }

  // Whatever the provider holds is taken as all the history there is — no
  // other provider fills in before it. But if it has since gained older bars
  // (the TongdaXin machine downloaded more history), take them: re-import.
  if (result.availableFrom && stock.firstDate && result.availableFrom < isoDay(stock.firstDate)) {
    const full = await syncFull(stock, stock.provider);
    return full.ok
      ? { ...full, reason: `older history became available from ${result.availableFrom}` }
      : full;
  }

  const fresh = result.data || [];
  const freshByDay = new Map(fresh.map((r) => [r.date, r]));
  const lastDay = isoDay(stock.lastDate);

  const held = await prisma.stockPrice.findMany({
    where: { stockId: stock.id, date: { gte: since, lt: stock.lastDate } },
    select: { date: true, close: true },
  });
  const mismatch = held.find((h) => {
    const f = freshByDay.get(isoDay(h.date));
    if (!f) return true; // the provider no longer has a bar we hold
    const a = Number(h.close);
    const b = f.close;
    return Math.abs(a - b) > Math.max(1e-9, REL_TOL * Math.abs(b));
  });
  if (mismatch) {
    const full = await syncFull(stock, stock.provider);
    return full.ok
      ? { ...full, reason: `stored prices no longer match from ${isoDay(mismatch.date)} (re-adjusted upstream)` }
      : full;
  }

  // Overlap agrees: rewrite the last stored bar (it may have been mid-session)
  // and append everything after it.
  let updatedRecords = 0;
  const lastBar = freshByDay.get(lastDay);
  if (lastBar) {
    const stored = await prisma.stockPrice.findFirst({
      where: { stockId: stock.id, date: stock.lastDate },
      select: { close: true, high: true, low: true, volume: true },
    });
    const changed =
      !stored ||
      Number(stored.close) !== lastBar.close ||
      Number(stored.high) !== lastBar.high ||
      Number(stored.low) !== lastBar.low ||
      Number(stored.volume) !== Math.round(lastBar.volume || 0);
    if (changed) {
      const { stockId: _s, date: _d, ...values } = priceRow(stock.id, lastBar);
      const res = await prisma.stockPrice.updateMany({
        where: { stockId: stock.id, date: stock.lastDate },
        data: values,
      });
      updatedRecords = res.count;
    }
  }
  const newer = fresh.filter((r) => r.date > lastDay);
  if (newer.length > 0) {
    await prisma.stockPrice.createMany({
      data: newer.map((r) => priceRow(stock.id, r)),
      skipDuplicates: true,
    });
  }
  if (newer.length > 0 || updatedRecords > 0) {
    await prisma.stockIndicator.deleteMany({ where: { stockId: stock.id } });
  }

  const rowCount = await prisma.stockPrice.count({ where: { stockId: stock.id } });
  // A dataset from before provider binding takes the provider that just
  // answered: its overlap agreed, so the series is consistent with it.
  const bound = stock.provider ?? result.provider ?? null;
  await prisma.stock.update({
    where: { id: stock.id },
    data: {
      provider: bound,
      lastDate: newer.length > 0 ? new Date(newer[newer.length - 1].date) : undefined,
      rowCount,
      lastUpdate: new Date(),
    },
  });

  return {
    ok: true,
    mode: newer.length > 0 || updatedRecords > 0 ? 'incremental' : 'up-to-date',
    newRecords: newer.length,
    updatedRecords,
    rowCount,
    provider: bound,
    servedBy: result.provider ?? null,
  };
}
