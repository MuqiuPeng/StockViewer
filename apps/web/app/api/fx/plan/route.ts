/**
 * The signed-in user's staged conversion plan.
 *
 * GET /api/fx/plan  → { plan: FxPlanInput | null }
 * PUT /api/fx/plan  ← FxPlanInput (+ optional notes) → { plan }
 */

import { NextResponse } from 'next/server';
import { Prisma } from '@prisma/client';
import { prisma } from '@stockviewer/db';
import { getCurrentUserId } from '@/lib/api-auth';
import { validatePlan, type FxPlanInput } from '@/lib/fx-plan';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

type StoredPlan = Awaited<ReturnType<typeof prisma.fxPlan.findUnique>>;

function toJson(plan: NonNullable<StoredPlan>) {
  return {
    pair: plan.pair,
    direction: plan.direction as FxPlanInput['direction'],
    totalAmount: Number(plan.totalAmount),
    startDate: plan.startDate.toISOString().slice(0, 10),
    months: plan.months,
    lowPct: plan.lowPct,
    highPct: plan.highPct,
    favourableMult: Number(plan.favourableMult),
    adverseMult: Number(plan.adverseMult),
    notes: plan.notes,
    updatedAt: plan.updatedAt.toISOString(),
  };
}

function unauthorized() {
  return NextResponse.json(
    { error: 'Unauthorized', message: 'Authentication required' },
    { status: 401 },
  );
}

export async function GET() {
  const userId = await getCurrentUserId();
  if (!userId) return unauthorized();

  const plan = await prisma.fxPlan.findUnique({ where: { userId } });
  return NextResponse.json({ plan: plan ? toJson(plan) : null });
}

export async function PUT(request: Request) {
  const userId = await getCurrentUserId();
  if (!userId) return unauthorized();

  let body: Partial<FxPlanInput> & { notes?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: 'Bad Request', message: 'Invalid JSON' }, { status: 400 });
  }

  const errors = validatePlan(body);
  if (errors.length > 0) {
    return NextResponse.json({ error: 'Bad Request', message: errors.join('；') }, { status: 400 });
  }
  const p = body as FxPlanInput;
  const notes = typeof body.notes === 'string' ? body.notes.slice(0, 2000) : null;

  const data = {
    direction: p.direction,
    totalAmount: new Prisma.Decimal(p.totalAmount),
    startDate: new Date(`${p.startDate}T00:00:00Z`),
    months: p.months,
    lowPct: p.lowPct,
    highPct: p.highPct,
    favourableMult: new Prisma.Decimal(p.favourableMult),
    adverseMult: new Prisma.Decimal(p.adverseMult),
    notes,
  };

  const plan = await prisma.fxPlan.upsert({
    where: { userId },
    create: { userId, ...data },
    update: data,
  });
  return NextResponse.json({ plan: toJson(plan) });
}
