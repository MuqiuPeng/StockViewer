import { randomUUID } from 'node:crypto';
import { Prisma } from '@prisma/client';
import { dataService, type StockRecord } from './data-service-client';
import { prisma } from './prisma';

// A session-level lock uses its own connection so each stock can commit independently.
const { Client } = require('pg') as {
  Client: new (options: { connectionString: string; connectionTimeoutMillis: number }) => {
    connect(): Promise<void>;
    query(sql: string, values: number[]): Promise<{ rows: { locked: boolean }[] }>;
    end(): Promise<void>;
    on(event: 'error', listener: (error: Error) => void): void;
  };
};

const SOURCES: Record<string, 'stock' | 'index'> = {
  'cn.stock': 'stock',
  stock_zh_a_hist: 'stock',
  stock_zh_a_daily: 'stock',
  stock_zh_a_hist_tx: 'stock',
  'cn.index': 'index',
  index_zh_a_hist: 'index',
  stock_zh_index_daily: 'index',
  stock_zh_index_daily_tx: 'index',
  stock_zh_index_daily_em: 'index',
};

const stockFields = { id: true, symbol: true, dataSource: true, firstDate: true, lastDate: true, updatedAt: true } as const;
type SyncStock = Prisma.StockGetPayload<{ select: typeof stockFields }>;

const dateString = (date: Date) => date.toISOString().slice(0, 10);

function nextDate(date: Date): string {
  const next = new Date(date);
  next.setUTCDate(next.getUTCDate() + 1);
  return dateString(next);
}

function validateRecords(records: StockRecord[]) {
  let previous = '';
  for (const bar of records) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(bar.date) ||
        dateString(new Date(bar.date)) !== bar.date ||
        bar.date <= previous ||
        ![bar.open, bar.high, bar.low, bar.close, bar.volume].every(Number.isFinite)) {
      throw new Error('Data service returned invalid or unordered bars');
    }
    previous = bar.date;
  }
}

async function syncStock(stock: SyncStock, ensureLock: () => void) {
  const isIndex = SOURCES[stock.dataSource] === 'index';
  const request = { symbol: stock.symbol, dataSource: stock.dataSource, adjust: 'none' as const };
  const probe = await dataService.getHistory({
    ...request, startDate: stock.lastDate ? nextDate(stock.lastDate) : undefined,
  });
  if (!probe.success || !probe.data) {
    if (stock.lastDate && probe.error?.code === 'NO_DATA') return 0;
    throw new Error(probe.error?.message || 'Could not check the latest data');
  }
  const probeRecords = probe.data.records;
  if (!probeRecords.length) return 0;
  validateRecords(probeRecords);
  const latest = probeRecords[probeRecords.length - 1].date;
  if (stock.lastDate && latest <= dateString(stock.lastDate)) return 0;

  // Front adjustments can revise earlier prices. Refresh the covered history
  // without deleting older rows that are outside the provider's coverage.
  let records = probeRecords;
  if (!isIndex) {
    const snapshot = await dataService.getHistory({
      ...request, adjust: 'qfq', startDate: stock.firstDate ? dateString(stock.firstDate) : undefined,
    });
    if (!snapshot.success || !snapshot.data) {
      throw new Error(snapshot.error?.message || 'Could not fetch adjusted history');
    }
    records = snapshot.data.records;
    validateRecords(records);
    if (!records.length || records[records.length - 1].date < latest) {
      throw new Error('Adjusted history does not cover the latest bar');
    }
  }

  ensureLock();
  return prisma.$transaction(async tx => {
    await tx.$queryRaw`SELECT "id" FROM "Stock" WHERE "id" = ${stock.id} FOR UPDATE`;
    const current = await tx.stock.findUniqueOrThrow({ where: { id: stock.id }, select: { updatedAt: true } });
    if (current.updatedAt.getTime() !== stock.updatedAt.getTime()) {
      throw new Error('Dataset changed during sync; retry on the next run');
    }

    const stockId = stock.id;
    const before = await tx.stockPrice.count({ where: { stockId } });
    for (let offset = 0; offset < records.length; offset += 500) {
      const values = records.slice(offset, offset + 500).map(bar => Prisma.sql`(
        ${randomUUID()}, ${stockId}, ${bar.date}::date, ${bar.open}, ${bar.high},
        ${bar.low}, ${bar.close}, ${BigInt(Math.round(bar.volume))}, ${bar.turnover ?? null},
        ${bar.amplitude ?? null}, ${bar.change_pct ?? null}, ${bar.change_amount ?? null}, ${bar.turnover_rate ?? null}
      )`);
      await tx.$executeRaw`
        INSERT INTO "StockPrice" ("id", "stockId", "date", "open", "high", "low", "close",
          "volume", "turnover", "amplitude", "changePct", "changeAmount", "turnoverRate")
        VALUES ${Prisma.join(values)}
        ON CONFLICT ("stockId", "date") DO UPDATE SET
          "open" = EXCLUDED."open", "high" = EXCLUDED."high", "low" = EXCLUDED."low",
          "close" = EXCLUDED."close", "volume" = EXCLUDED."volume", "turnover" = EXCLUDED."turnover",
          "amplitude" = EXCLUDED."amplitude", "changePct" = EXCLUDED."changePct",
          "changeAmount" = EXCLUDED."changeAmount", "turnoverRate" = EXCLUDED."turnoverRate"
      `;
    }
    const summary = await tx.stockPrice.aggregate({ where: { stockId }, _count: true, _min: { date: true }, _max: { date: true } });
    await tx.stock.update({
      where: { id: stockId },
      data: { rowCount: summary._count, firstDate: summary._min.date, lastDate: summary._max.date, lastUpdate: new Date() },
    });
    await tx.stockIndicator.deleteMany({ where: { stockId } });
    return summary._count - before;
  }, { timeout: 60_000 });
}

let running = false;

export async function runDatasetSync(trigger: string) {
  const results = { total: 0, updated: 0, skipped: 0, failed: 0, newRecords: 0, errors: [] as string[] };
  if (running) return { busy: true, results };
  if (!process.env.DATABASE_URL) throw new Error('DATABASE_URL is required for dataset sync');

  const lock = new Client({ connectionString: process.env.DATABASE_URL, connectionTimeoutMillis: 5000 });
  let lockLost = false;
  lock.on('error', () => { lockLost = true; });
  const ensureLock = () => {
    if (lockLost) throw new Error('Dataset sync lock connection was lost');
  };
  running = true;
  try {
    await lock.connect();
    const { rows } = await lock.query('SELECT pg_try_advisory_lock($1) AS locked', [736105312]);
    if (!rows[0]?.locked) return { busy: true, results };

    const stocks = await prisma.stock.findMany({
      where: { dataSource: { in: Object.keys(SOURCES) } },
      select: stockFields,
      orderBy: { lastUpdate: 'asc' },
    });
    results.total = stocks.length;
    for (const stock of stocks) {
      ensureLock();
      try {
        const added = await syncStock(stock, ensureLock);
        if (added > 0) results.updated++;
        else results.skipped++;
        results.newRecords += added;
      } catch (error) {
        results.failed++;
        results.errors.push(`${stock.symbol} (${stock.dataSource}): ${error instanceof Error ? error.message : String(error)}`);
      }
    }
    console.info('[dataset-sync]', new Date().toISOString(), trigger, results);
    return { busy: false, results };
  } finally {
    try {
      await lock.end();
    } finally {
      running = false;
    }
  }
}
