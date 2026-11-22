/**
 * Updating stored datasets from their data services, several at a time.
 *
 * Three callers share this: the daily schedule (lib/dataset-scheduler.ts), a
 * user's "Update" buttons (POST /api/datasets/update), and the CRON_SECRET
 * endpoint for a scheduler outside the app. Each dataset goes through
 * syncIncremental, which re-imports in full when the stored history no longer
 * matches upstream.
 *
 * Runs are serialised within the process. A manual run started while the
 * schedule is midway waits for it, and then finds most series already current,
 * rather than both fetching the same series at once and racing to write it.
 *
 * State lives on globalThis: in `next dev` the instrumentation hook and the
 * route handlers are separate bundles, each with its own copy of this module,
 * and they must still share one queue.
 */
import { prisma } from '@stockviewer/db';
import { syncIncremental, type SyncOutcome } from '@/lib/dataset-sync';

export type UpdateTrigger = 'schedule' | 'manual' | 'cron';

export interface DatasetUpdateItem {
  id: string;
  symbol: string;
  name: string;
  dataSource: string;
  ok: boolean;
  mode?: 'full' | 'incremental' | 'up-to-date';
  newRecords: number;
  reason?: string;
  error?: string;
}

export interface DatasetUpdateRun {
  trigger: UpdateTrigger;
  startedAt: string;
  finishedAt: string;
  total: number;
  /** Bars appended or the last bar corrected. */
  updated: number;
  /** Whole history re-imported (upstream re-adjusted, or gained older bars). */
  reimported: number;
  /** Already current. */
  skipped: number;
  failed: number;
  /** Bars appended by incremental updates; re-imports are not counted. */
  newRecords: number;
  items: DatasetUpdateItem[];
}

export interface UpdateProgress {
  trigger: UpdateTrigger;
  startedAt: string;
  done: number;
  total: number;
}

interface UpdaterState {
  queue: Promise<unknown>;
  running: UpdateProgress | null;
  lastRun: DatasetUpdateRun | null;
}

const g = globalThis as unknown as { __stockviewerDatasetUpdater?: UpdaterState };

function state(): UpdaterState {
  if (!g.__stockviewerDatasetUpdater) {
    g.__stockviewerDatasetUpdater = { queue: Promise.resolve(), running: null, lastRun: null };
  }
  return g.__stockviewerDatasetUpdater;
}

export function updaterStatus(): { running: UpdateProgress | null; lastRun: DatasetUpdateRun | null } {
  const s = state();
  return { running: s.running, lastRun: s.lastRun };
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function toItem(
  stock: { id: string; symbol: string; name: string; dataSource: string },
  outcome: SyncOutcome
): DatasetUpdateItem {
  const base = { id: stock.id, symbol: stock.symbol, name: stock.name, dataSource: stock.dataSource };
  if (!outcome.ok) {
    return { ...base, ok: false, newRecords: 0, error: outcome.error };
  }
  return {
    ...base,
    ok: true,
    mode: outcome.mode,
    newRecords: outcome.mode === 'incremental' ? outcome.newRecords : 0,
    reason: outcome.reason,
  };
}

/**
 * Update datasets from their bound providers.
 *
 * `stockIds` limits the run; omitted, every dataset someone has in a
 * collection is updated. CSV uploads have no upstream and are never included.
 */
export function updateDatasets(opts: {
  trigger: UpdateTrigger;
  stockIds?: string[];
  /** Pause between datasets, to stay well inside upstream rate limits. */
  pauseMs?: number;
}): Promise<DatasetUpdateRun> {
  const s = state();
  const run = s.queue.then(() => runNow(opts));
  s.queue = run.catch(() => undefined);
  return run;
}

async function runNow({
  trigger,
  stockIds,
  pauseMs = 500,
}: {
  trigger: UpdateTrigger;
  stockIds?: string[];
  pauseMs?: number;
}): Promise<DatasetUpdateRun> {
  const s = state();
  const startedAt = new Date().toISOString();

  const stocks = await prisma.stock.findMany({
    where: {
      dataSource: { not: 'custom_upload' },
      ...(stockIds ? { id: { in: stockIds } } : { userStocks: { some: {} } }),
    },
    select: {
      id: true,
      symbol: true,
      name: true,
      dataSource: true,
      provider: true,
      firstDate: true,
      lastDate: true,
    },
    orderBy: { lastUpdate: 'asc' }, // stalest first
  });

  const progress: UpdateProgress = { trigger, startedAt, done: 0, total: stocks.length };
  s.running = progress;
  const items: DatasetUpdateItem[] = [];
  try {
    for (const stock of stocks) {
      if (items.length > 0 && pauseMs > 0) await delay(pauseMs);
      let outcome: SyncOutcome;
      try {
        outcome = await syncIncremental(stock);
      } catch (error) {
        outcome = { ok: false, error: error instanceof Error ? error.message : 'Unknown error' };
      }
      items.push(toItem(stock, outcome));
      progress.done = items.length;
    }
  } finally {
    s.running = null;
  }

  const run: DatasetUpdateRun = {
    trigger,
    startedAt,
    finishedAt: new Date().toISOString(),
    total: items.length,
    updated: items.filter((i) => i.ok && i.mode === 'incremental').length,
    reimported: items.filter((i) => i.ok && i.mode === 'full').length,
    skipped: items.filter((i) => i.ok && i.mode === 'up-to-date').length,
    failed: items.filter((i) => !i.ok).length,
    newRecords: items.reduce((sum, i) => sum + i.newRecords, 0),
    items,
  };
  s.lastRun = run;
  return run;
}
