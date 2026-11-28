/**
 * POST /api/fx/refresh?pair=AUD/CNY
 *
 * Asks the data service to fetch missing fixings and the current bank board.
 * The scheduled job (`python -m app.fx.daily`) does the same without the web
 * app; this is the button on the page.
 */

import { NextResponse } from 'next/server';
import { requireAuth } from '@/lib/api-auth';
import { dataService } from '@/lib/data-service-client';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 180; // a first-run backfill is about sixty upstream requests

export async function POST(request: Request) {
  const denied = await requireAuth();
  if (denied) return denied;

  const pair = new URL(request.url).searchParams.get('pair') || 'AUD/CNY';
  const result = await dataService.refreshFx(pair);

  if (!result.success || !result.data) {
    const code = result.error?.code || 'UNKNOWN_ERROR';
    const status = code === 'INVALID_PAIR' ? 400 : code === 'DB_UNAVAILABLE' ? 503 : 502;
    return NextResponse.json(
      { error: code, message: result.error?.message || 'Refresh failed' },
      { status },
    );
  }
  return NextResponse.json({ success: true, data: result.data });
}
