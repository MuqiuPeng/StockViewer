/**
 * Add dataset API
 * POST /api/add-dataset - Add stock to user's collection
 *
 * Datasets live in a shared pool, one per (symbol, dataSource), each bound to
 * the data-service provider its series came from (Stock.provider). Removing a
 * dataset only unlinks it from a collection; the series stays in the pool.
 *
 * What a request does:
 * - Not in the pool (or holding no bars): import the whole series.
 * - In the pool, and the request names a different provider, or the dataset
 *   predates provider binding and the request names any (including "auto"):
 *   re-import the whole series from it. A series is never topped up from a
 *   provider other than the one it came from.
 * - fullRefresh: re-import the whole series from its provider.
 * - forceUpdate: incremental update, which falls back to a full re-import if
 *   the stored history no longer matches upstream (see lib/dataset-sync.ts).
 * - Otherwise: just add the pooled dataset to the user's collection.
 *
 * Re-imports are cheap to repeat: the data service keeps each provider's
 * series and only asks the upstream for bars it does not hold.
 */

import { NextResponse } from 'next/server';
import { prisma } from '@stockviewer/db';
import { getApiStorage } from '@/lib/api-auth';
import { LogSource } from '@prisma/client';
import { logger } from '@/lib/logger';
import { fetchSeries, syncIncremental, writeFullSeries, type SyncOutcome } from '@/lib/dataset-sync';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// Supported data sources (canonical IDs from lib/data-sources.ts)
const SUPPORTED_DATA_SOURCES = [
  'cn.stock',
  'cn.stock.b',
  'cn.stock.cdr',
  'hk.stock',
  'us.stock',
  'cn.index',
  'hk.index',
  'us.index',
  'global.index',
  'cn.etf',
  'cn.lof',
  'cn.futures',
  'global.futures',
];

function stockSummary(stock: {
  id: string;
  symbol: string;
  name: string;
  dataSource: string;
  provider: string | null;
  rowCount: number;
}) {
  return {
    id: stock.id,
    symbol: stock.symbol,
    name: stock.name,
    dataSource: stock.dataSource,
    provider: stock.provider,
    rowCount: stock.rowCount,
  };
}

// POST /api/add-dataset - Add stock to user's collection
export async function POST(request: Request) {
  try {
    const authResult = await getApiStorage();
    if (!authResult.success) {
      return authResult.response;
    }
    const { userId } = authResult;

    const body = await request.json();
    const { symbol, dataSource, name, startDate, endDate, forceUpdate, fullRefresh } = body;

    // Data-service provider for this dataset. Absent: keep what the dataset
    // is bound to. null / '' / 'auto': routing order, then bound to whichever
    // provider answered.
    const requestedProvider: string | null | undefined =
      body.provider === undefined
        ? undefined
        : body.provider === null || body.provider === '' || body.provider === 'auto'
          ? null
          : body.provider;
    if (
      requestedProvider !== undefined &&
      requestedProvider !== null &&
      (typeof requestedProvider !== 'string' || !/^[a-z0-9_]+$/.test(requestedProvider))
    ) {
      return NextResponse.json(
        { error: 'Invalid input', message: 'provider must be a data-service provider id, or "auto"' },
        { status: 400 }
      );
    }

    if (!symbol || typeof symbol !== 'string') {
      return NextResponse.json(
        { error: 'Invalid input', message: 'symbol is required' },
        { status: 400 }
      );
    }

    if (!dataSource || !SUPPORTED_DATA_SOURCES.includes(dataSource)) {
      return NextResponse.json(
        { error: 'Invalid input', message: `dataSource must be one of: ${SUPPORTED_DATA_SOURCES.join(', ')}` },
        { status: 400 }
      );
    }

    let stock = await prisma.stock.findUnique({
      where: { symbol_dataSource: { symbol, dataSource } },
    });
    const storedProvider = stock?.provider ?? null;

    // ── Decide what to do ───────────────────────────────────────────────
    let action: 'link' | 'full' | 'incremental';
    let target: string | null = storedProvider;
    let why = '';
    if (!stock || stock.rowCount === 0) {
      action = 'full';
      target = requestedProvider ?? storedProvider;
    } else if (requestedProvider && requestedProvider !== storedProvider) {
      action = 'full';
      target = requestedProvider;
      why = `switched data service from ${storedProvider ?? 'unrecorded'} to ${requestedProvider}`;
    } else if (requestedProvider !== undefined && storedProvider === null) {
      // From before provider binding: whatever built it, it is pulled again
      // so it is bound and carries the history the current services hold.
      action = 'full';
      target = null;
      why = 'dataset had no recorded data service';
    } else if (fullRefresh) {
      action = 'full';
      target = storedProvider;
    } else if (forceUpdate) {
      action = 'incremental';
    } else {
      action = 'link';
    }

    // ── Already pooled, nothing to fetch ────────────────────────────────
    if (action === 'link' && stock) {
      const linked = await prisma.userStock.findUnique({
        where: { userId_stockId: { userId, stockId: stock.id } },
      });
      if (!linked) {
        await prisma.userStock.create({ data: { userId, stockId: stock.id } });
      }
      return NextResponse.json({
        success: true,
        message: linked
          ? 'Stock already in your collection'
          : 'Added existing stock to your collection',
        stock: stockSummary(stock),
      });
    }

    // ── Fetch and store ─────────────────────────────────────────────────
    let outcome: SyncOutcome;
    if (action === 'incremental' && stock) {
      outcome = await syncIncremental(stock);
    } else {
      const result = await fetchSeries(symbol, dataSource, target, startDate, endDate);
      if (!result.success) {
        return NextResponse.json(
          { error: 'Failed to fetch data', message: result.error },
          { status: 500 }
        );
      }
      if (!result.data || result.data.length === 0) {
        return NextResponse.json(
          { error: 'No data returned', message: 'Data source returned no data for this symbol' },
          { status: 400 }
        );
      }

      // user-provided > API-fetched > existing real name > symbol
      const existingRealName = stock?.name && stock.name !== symbol ? stock.name : null;
      const finalName = name || result.stockName || existingRealName || symbol;
      const bound = target ?? result.provider ?? null;

      if (!stock) {
        stock = await prisma.stock.create({
          data: { symbol, name: finalName, dataSource, provider: bound, rowCount: 0 },
        });
      }
      const rowCount = await writeFullSeries(stock.id, result, bound, finalName);
      outcome = {
        ok: true,
        mode: 'full',
        newRecords: rowCount,
        updatedRecords: 0,
        rowCount,
        provider: bound,
        servedBy: result.provider ?? null,
        reason: why || undefined,
      };
    }

    if (!outcome.ok) {
      return NextResponse.json(
        { error: 'Failed to fetch data', message: outcome.error },
        { status: 500 }
      );
    }

    await prisma.userStock.upsert({
      where: { userId_stockId: { userId, stockId: stock!.id } },
      create: { userId, stockId: stock!.id },
      update: {},
    });
    const saved = await prisma.stock.findUniqueOrThrow({ where: { id: stock!.id } });

    let message: string;
    if (outcome.mode === 'up-to-date') {
      message = 'Data is already up to date';
    } else if (outcome.mode === 'incremental') {
      const parts = [];
      if (outcome.newRecords > 0) parts.push(`${outcome.newRecords} new`);
      if (outcome.updatedRecords > 0) parts.push(`${outcome.updatedRecords} updated`);
      message = `Incremental update: ${parts.join(', ')} records`;
    } else {
      message = `Imported ${outcome.rowCount} records`;
      if (outcome.reason) message += ` — ${outcome.reason}`;
    }

    logger.info(LogSource.API, 'add_dataset', message, {
      userId,
      metadata: {
        symbol, dataSource, action, mode: outcome.mode,
        provider: outcome.provider, servedBy: outcome.servedBy, rowCount: outcome.rowCount,
      },
    });

    return NextResponse.json({
      success: true,
      message,
      stock: stockSummary(saved),
      // The provider that actually answered this time.
      servedBy: outcome.servedBy,
      updateDetails:
        outcome.mode === 'incremental'
          ? { newRecords: outcome.newRecords, updatedRecords: outcome.updatedRecords }
          : undefined,
    });
  } catch (error) {
    logger.error(LogSource.API, 'add_dataset', error instanceof Error ? error.message : 'Unknown error', { error });
    console.error('Error adding dataset:', error);
    return NextResponse.json(
      { error: 'Failed to add dataset', message: error instanceof Error ? error.message : 'Unknown error' },
      { status: 500 }
    );
  }
}
