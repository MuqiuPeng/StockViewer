import { NextResponse } from 'next/server';
import { prisma } from '@/lib/prisma';
import { runDatasetSync } from '@/lib/dataset-sync';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 300;

function authorized(request: Request) {
  const secret = process.env.CRON_SECRET;
  return Boolean(secret && request.headers.get('authorization') === `Bearer ${secret}`);
}

async function triggerSync(request: Request, trigger: string) {
  if (!authorized(request)) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }
  try {
    const result = await runDatasetSync(trigger);
    return NextResponse.json({
      success: true,
      message: result.busy ? 'Dataset sync already running' : 'Scheduled update completed',
      ...result,
    });
  } catch (error) {
    console.error('[dataset-sync] Run failed:', error);
    return NextResponse.json({ error: 'Update failed' }, { status: 500 });
  }
}

export async function POST(request: Request) {
  return triggerSync(request, 'cron');
}

export async function GET(request: Request) {
  // Vercel fires scheduled requests as GET; the normal GET remains a status check.
  if (request.headers.get('user-agent') === 'vercel-cron/1.0') {
    return triggerSync(request, 'vercel-cron');
  }
  if (process.env.CRON_SECRET && !authorized(request)) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }
  const where = { dataSource: { not: 'custom_upload' } };
  const [stats, oldestUpdate] = await Promise.all([
    prisma.stock.groupBy({ by: ['dataSource'], _count: { id: true }, where }),
    prisma.stock.findFirst({
      where, orderBy: { lastUpdate: 'asc' }, select: { symbol: true, lastUpdate: true },
    }),
  ]);
  return NextResponse.json({
    success: true,
    stats: stats.map(stat => ({ dataSource: stat.dataSource, count: stat._count.id })),
    oldestUpdate,
  });
}
