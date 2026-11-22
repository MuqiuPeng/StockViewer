/**
 * Updating datasets on demand, and the state of the daily schedule.
 *
 * GET  /api/datasets/update - when the schedule next runs, any run in progress,
 *                             and how the last run went
 * POST /api/datasets/update - update datasets in the caller's collection now
 *      body: { stockIds?: string[] } - omitted: every dataset in the collection
 *
 * The daily schedule (lib/dataset-scheduler.ts) only runs while the server is
 * up, and only once a day; this is how a user gets today's bars without
 * waiting, or retries after a failure. A run already in progress is waited
 * for, not duplicated (lib/dataset-updater.ts).
 */
import { NextResponse } from 'next/server';
import { prisma } from '@stockviewer/db';
import { LogSource } from '@prisma/client';
import { getApiStorage } from '@/lib/api-auth';
import { logger } from '@/lib/logger';
import { updateDatasets, updaterStatus } from '@/lib/dataset-updater';
import { schedulerInfo } from '@/lib/dataset-scheduler';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 300;

export async function GET() {
  const authResult = await getApiStorage();
  if (!authResult.success) return authResult.response;

  const { running, lastRun } = updaterStatus();
  return NextResponse.json({
    schedule: schedulerInfo(),
    running,
    // Per-dataset detail of a run that may have covered other users'
    // collections stays server-side; the counts are enough to show here.
    lastRun: lastRun
      ? (({ items: _items, ...summary }) => summary)(lastRun)
      : null,
  });
}

export async function POST(request: Request) {
  const authResult = await getApiStorage();
  if (!authResult.success) return authResult.response;
  const { userId } = authResult;

  let requested: string[] | undefined;
  try {
    const body = await request.json().catch(() => ({}));
    if (Array.isArray(body?.stockIds)) {
      requested = body.stockIds.filter((x: unknown): x is string => typeof x === 'string');
    }
  } catch {
    // no body: update the whole collection
  }

  // Only datasets in the caller's own collection.
  const owned = await prisma.userStock.findMany({
    where: {
      userId,
      stock: { dataSource: { not: 'custom_upload' } },
      ...(requested ? { stockId: { in: requested } } : {}),
    },
    select: { stockId: true },
  });
  const stockIds = owned.map((u) => u.stockId);
  if (stockIds.length === 0) {
    return NextResponse.json(
      { error: 'Nothing to update', message: 'No updatable datasets in your collection were selected.' },
      { status: 400 }
    );
  }

  try {
    const run = await updateDatasets({ trigger: 'manual', stockIds, pauseMs: 200 });
    logger.info(
      LogSource.API,
      'manual_dataset_update',
      `${run.total} checked: ${run.updated} updated, ${run.reimported} re-imported, ` +
        `${run.skipped} current, ${run.failed} failed`,
      { userId }
    );
    return NextResponse.json({ success: true, run });
  } catch (error) {
    logger.error(LogSource.API, 'manual_dataset_update', 'Manual dataset update failed', {
      userId,
      error,
    });
    return NextResponse.json(
      { error: 'Update failed', message: error instanceof Error ? error.message : 'Unknown error' },
      { status: 500 }
    );
  }
}
