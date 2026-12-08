export async function register() {
  if (process.env.NEXT_RUNTIME === 'nodejs') {
    if (process.env.NEXT_PHASE === 'phase-production-build' || process.env.VERCEL === '1' ||
        process.env.DATASET_SYNC_ENABLED === '0' || !process.env.DATABASE_URL ||
        !process.env.DATA_SERVICE_URL) return;

    const { startDatasetSyncScheduler } = await import('./lib/dataset-sync-scheduler');
    startDatasetSyncScheduler();
  }
}
