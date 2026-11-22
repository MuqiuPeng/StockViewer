/**
 * The daily dataset update, run inside the web server.
 *
 * Due once each weekday after the A-share close, at DATASET_UPDATE_TIME
 * (default 18:00) China time. Nothing outside this process has to call it.
 * The two schedulers before it, a cron daemon in the Docker image and then
 * Vercel Cron, each went away with the deployment it belonged to, and for
 * three months nothing updated at all.
 *
 * It does not fire at an instant. Every ten minutes it looks for datasets
 * last updated before the most recent slot, so a server that was stopped or
 * asleep at 18:00 catches up when it next runs, and a dataset whose update
 * failed is tried again, at most hourly, so a dead upstream is not hammered.
 *
 * Set DATASET_SCHEDULER=off to disable it, e.g. on a second instance against
 * the same database.
 */
import { prisma } from '@stockviewer/db';
import { LogSource } from '@prisma/client';
import { logger } from '@/lib/logger';
import { updateDatasets } from '@/lib/dataset-updater';

const CHINA_OFFSET_MS = 8 * 3600_000; // UTC+8 all year: no daylight saving
const DAY_MS = 86_400_000;
const TICK_MS = 10 * 60_000;
const FIRST_TICK_MS = 60_000; // let the data service finish starting
const RETRY_AFTER_MS = 60 * 60_000;

interface SchedulerState {
  timer: ReturnType<typeof setInterval> | null;
  startedAt: string | null;
  ticking: boolean;
  attempted: Map<string, number>;
}

const g = globalThis as unknown as { __stockviewerDatasetScheduler?: SchedulerState };

function state(): SchedulerState {
  if (!g.__stockviewerDatasetScheduler) {
    g.__stockviewerDatasetScheduler = { timer: null, startedAt: null, ticking: false, attempted: new Map() };
  }
  return g.__stockviewerDatasetScheduler;
}

/** The configured time of day, China time. */
export function slotTime(): { hour: number; minute: number; label: string } {
  const m = /^(\d{1,2}):(\d{2})$/.exec(process.env.DATASET_UPDATE_TIME?.trim() || '');
  const hour = m ? Number(m[1]) : 18;
  const minute = m ? Number(m[2]) : 0;
  if (hour > 23 || minute > 59) return { hour: 18, minute: 0, label: '18:00' };
  return { hour, minute, label: `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}` };
}

function isWeekend(chinaDay: Date): boolean {
  const d = chinaDay.getUTCDay();
  return d === 0 || d === 6;
}

/**
 * Today's slot in China wall-clock time, encoded as if it were UTC: the
 * getUTC* fields read as China local time, which keeps the weekday and date
 * arithmetic free of the host's own timezone.
 */
function todaysSlot(now: Date): { slot: Date; chinaNow: Date } {
  const chinaNow = new Date(now.getTime() + CHINA_OFFSET_MS);
  const { hour, minute } = slotTime();
  const slot = new Date(Date.UTC(
    chinaNow.getUTCFullYear(), chinaNow.getUTCMonth(), chinaNow.getUTCDate(), hour, minute
  ));
  return { slot, chinaNow };
}

/** The most recent weekday slot at or before `now`. */
export function latestSlot(now: Date = new Date()): Date {
  let { slot, chinaNow } = todaysSlot(now);
  while (slot > chinaNow || isWeekend(slot)) slot = new Date(slot.getTime() - DAY_MS);
  return new Date(slot.getTime() - CHINA_OFFSET_MS);
}

/** The next weekday slot after `now`. */
export function nextSlot(now: Date = new Date()): Date {
  let { slot, chinaNow } = todaysSlot(now);
  while (slot <= chinaNow || isWeekend(slot)) slot = new Date(slot.getTime() + DAY_MS);
  return new Date(slot.getTime() - CHINA_OFFSET_MS);
}

export function schedulerInfo(): {
  enabled: boolean;
  time: string;
  timezone: string;
  next: string | null;
} {
  const s = state();
  return {
    enabled: s.timer !== null,
    time: slotTime().label,
    timezone: 'Asia/Shanghai',
    next: s.timer !== null ? nextSlot().toISOString() : null,
  };
}

async function tick(): Promise<void> {
  const s = state();
  if (s.ticking) return;
  s.ticking = true;
  try {
    const now = Date.now();
    const slot = latestSlot(new Date(now));
    const stale = await prisma.stock.findMany({
      where: {
        dataSource: { not: 'custom_upload' },
        userStocks: { some: {} },
        OR: [{ lastUpdate: null }, { lastUpdate: { lt: slot } }],
      },
      select: { id: true },
    });
    const due = stale
      .map((x) => x.id)
      .filter((id) => now - (s.attempted.get(id) ?? 0) >= RETRY_AFTER_MS);
    if (due.length === 0) return;
    due.forEach((id) => s.attempted.set(id, now));

    const run = await updateDatasets({ trigger: 'schedule', stockIds: due });
    // Only failures need another attempt; a success moved lastUpdate past the slot.
    for (const item of run.items) if (item.ok) s.attempted.delete(item.id);

    const summary =
      `${run.total} checked: ${run.updated} updated (+${run.newRecords} bars), ` +
      `${run.reimported} re-imported, ${run.skipped} current, ${run.failed} failed`;
    const failures = run.items.filter((i) => !i.ok).map((i) => `${i.symbol}: ${i.error}`);
    if (run.failed > 0) {
      logger.warn(LogSource.API, 'scheduled_dataset_update', summary, { metadata: { failures } });
    } else {
      logger.info(LogSource.API, 'scheduled_dataset_update', summary);
    }
    console.log(`[dataset-scheduler] ${summary}`);
  } catch (error) {
    console.error('[dataset-scheduler] tick failed:', error);
  } finally {
    s.ticking = false;
  }
}

/** Start the schedule. Idempotent: a re-registered hook replaces the timer. */
export function startDatasetScheduler(): void {
  if (process.env.DATASET_SCHEDULER?.toLowerCase() === 'off') {
    console.log('[dataset-scheduler] disabled by DATASET_SCHEDULER=off');
    return;
  }
  if (process.env.NEXT_PUBLIC_STORAGE_MODE !== 'database' || !process.env.DATABASE_URL) {
    return; // no shared dataset pool to update
  }
  const s = state();
  if (s.timer) clearInterval(s.timer);
  s.timer = setInterval(() => void tick(), TICK_MS);
  s.timer.unref?.();
  setTimeout(() => void tick(), FIRST_TICK_MS).unref?.();
  s.startedAt = new Date().toISOString();
  console.log(
    `[dataset-scheduler] weekdays ${slotTime().label} China time; next ${nextSlot().toISOString()}`
  );
}
