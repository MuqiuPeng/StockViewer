/**
 * GET /api/fx/context?pair=AUD/CNY
 *
 * Drivers, the event calendar, official releases and weekly briefs, as
 * computed by the data service. Shared market data, not per-user.
 */

import { NextResponse } from 'next/server';
import { requireAuth } from '@/lib/api-auth';
import { dataService } from '@/lib/data-service-client';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const STATUS: Record<string, number> = {
  INVALID_PAIR: 400,
  DB_UNAVAILABLE: 503,
  NETWORK_ERROR: 502,
};

export async function GET(request: Request) {
  const denied = await requireAuth();
  if (denied) return denied;

  const pair = new URL(request.url).searchParams.get('pair') || 'AUD/CNY';
  const result = await dataService.getFxContext(pair);

  if (!result.success || !result.data) {
    const code = result.error?.code || 'UNKNOWN_ERROR';
    return NextResponse.json(
      { error: code, message: result.error?.message || 'Failed to load FX context' },
      { status: STATUS[code] ?? 500 },
    );
  }
  return NextResponse.json({ success: true, data: result.data });
}
