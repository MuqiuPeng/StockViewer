/**
 * Scheduled Dataset Update API
 * POST /api/cron/update-datasets
 *
 * For a scheduler outside the app. The app schedules its own daily update
 * (lib/dataset-scheduler.ts), so nothing needs to call this; it stays for
 * triggering a run from a script or another host. Authenticated with
 * CRON_SECRET; see the guard below.
 */

import { timingSafeEqual } from 'crypto';
import { NextResponse } from 'next/server';
import { prisma } from '@stockviewer/db';
import { updateDatasets } from '@/lib/dataset-updater';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 300; // 5 minutes max for cron jobs

// Verify cron secret to prevent unauthorized access
const CRON_SECRET = process.env.CRON_SECRET;

/**
 * Whether the caller presented the cron secret.
 *
 * Fails closed on an unset secret. The previous `CRON_SECRET && ...` shape
 * skipped the check entirely when the variable was missing, so forgetting to
 * configure it opened the endpoint rather than closing it — the opposite of
 * what forgetting should do. Constant-time for the same reason as log ingest:
 * this endpoint mutates datasets and the secret is worth guessing.
 */
function cronAuthorized(request: Request): boolean {
  if (!CRON_SECRET) return false;
  const presented = request.headers.get('authorization') ?? '';
  const expected = `Bearer ${CRON_SECRET}`;
  return (
    Buffer.byteLength(presented) === Buffer.byteLength(expected) &&
    timingSafeEqual(Buffer.from(presented), Buffer.from(expected))
  );
}

export async function POST(request: Request) {
  if (!cronAuthorized(request)) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }

  try {
    const run = await updateDatasets({ trigger: 'cron' });
    const { items, ...summary } = run;
    console.log('Scheduled update completed:', summary);
    return NextResponse.json({
      success: true,
      message: 'Scheduled update completed',
      results: {
        ...summary,
        errors: items.filter((i) => !i.ok).map((i) => `${i.symbol}: ${i.error}`),
      },
    });
  } catch (error) {
    console.error('Scheduled update failed:', error);
    return NextResponse.json(
      {
        error: 'Update failed',
        message: error instanceof Error ? error.message : 'Unknown error',
      },
      { status: 500 }
    );
  }
}

// GET endpoint for manual triggering / status check
export async function GET(request: Request) {
  if (!cronAuthorized(request)) {
    return NextResponse.json(
      { error: 'Unauthorized' },
      { status: 401 }
    );
  }

  // Return stats about datasets
  const stats = await prisma.stock.groupBy({
    by: ['dataSource'],
    _count: { id: true },
    where: { dataSource: { not: 'custom_upload' } },
  });

  const oldestUpdate = await prisma.stock.findFirst({
    where: { dataSource: { not: 'custom_upload' } },
    orderBy: { lastUpdate: 'asc' },
    select: { symbol: true, lastUpdate: true },
  });

  return NextResponse.json({
    success: true,
    stats: stats.map(s => ({ dataSource: s.dataSource, count: s._count.id })),
    oldestUpdate: oldestUpdate
      ? { symbol: oldestUpdate.symbol, lastUpdate: oldestUpdate.lastUpdate }
      : null,
  });
}
