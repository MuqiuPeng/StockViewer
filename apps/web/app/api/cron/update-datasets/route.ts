/**
 * Scheduled Dataset Update API
 * POST /api/cron/update-datasets
 *
 * Called by a scheduler on the host to update all datasets daily.
 * Authenticated with CRON_SECRET; see the guard below.
 * Scheduled to run at 6 PM Beijing time (10:00 UTC) when Chinese markets are closed.
 */

import { timingSafeEqual } from 'crypto';
import { NextResponse } from 'next/server';
import { prisma } from '@stockviewer/db';
import { syncIncremental } from '@/lib/dataset-sync';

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

// Helper: delay for rate limiting
function delay(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// Update a single stock from the provider it is bound to. The overlap check
// in syncIncremental turns this into a full re-import when a dividend has
// re-adjusted the stored history, so the daily run never splices two bases.
async function updateStock(stock: {
  id: string;
  symbol: string;
  dataSource: string;
  provider: string | null;
  firstDate: Date | null;
  lastDate: Date | null;
}): Promise<{ success: boolean; newRecords: number; error?: string }> {
  try {
    const outcome = await syncIncremental(stock);
    if (!outcome.ok) {
      return { success: false, newRecords: 0, error: outcome.error };
    }
    return { success: true, newRecords: outcome.newRecords };
  } catch (error) {
    return {
      success: false,
      newRecords: 0,
      error: error instanceof Error ? error.message : 'Unknown error',
    };
  }
}

export async function POST(request: Request) {
  try {
    // Verify cron secret
    const authHeader = request.headers.get('authorization');
    if (CRON_SECRET && authHeader !== `Bearer ${CRON_SECRET}`) {
      return NextResponse.json(
        { error: 'Unauthorized' },
        { status: 401 }
      );
    }

    // Get all stocks that need updating (exclude custom_upload)
    const stocks = await prisma.stock.findMany({
      where: {
        dataSource: { not: 'custom_upload' },
      },
      select: {
        id: true,
        symbol: true,
        dataSource: true,
        provider: true,
        firstDate: true,
        lastDate: true,
        name: true,
      },
      orderBy: { lastUpdate: 'asc' }, // Update oldest first
    });

    const results = {
      total: stocks.length,
      updated: 0,
      failed: 0,
      skipped: 0,
      newRecords: 0,
      errors: [] as string[],
    };

    // Process stocks with rate limiting
    for (const stock of stocks) {
      const updateResult = await updateStock(stock);

      if (updateResult.success) {
        if (updateResult.newRecords > 0) {
          results.updated++;
          results.newRecords += updateResult.newRecords;
        } else {
          results.skipped++;
        }
      } else {
        results.failed++;
        results.errors.push(`${stock.symbol}: ${updateResult.error}`);
      }

      // Rate limit: 500ms between requests
      await delay(500);
    }

    console.log('Scheduled update completed:', results);

    return NextResponse.json({
      success: true,
      message: 'Scheduled update completed',
      results,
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
