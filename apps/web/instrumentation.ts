/**
 * Runs once when the server starts.
 *
 * Starts the daily dataset update (lib/dataset-scheduler.ts). Imported only
 * on the Node runtime: the scheduler uses Prisma, which the edge bundle that
 * middleware is compiled into cannot load.
 */
export async function register() {
  if (process.env.NEXT_RUNTIME !== 'nodejs') return;
  if (process.env.NEXT_PHASE === 'phase-production-build') return;
  const { startDatasetScheduler } = await import('./lib/dataset-scheduler');
  startDatasetScheduler();
}
