import { runDatasetSync } from './dataset-sync';

const state = globalThis as typeof globalThis & { stockViewerDatasetSyncTimer?: NodeJS.Timeout };
const beijingClock = new Intl.DateTimeFormat('en', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', hourCycle: 'h23',
});

export function startDatasetSyncScheduler() {
  if (state.stockViewerDatasetSyncTimer) return;

  let startupPending = true;
  let checking = false;
  let completedSlot = '';

  async function tick() {
    if (checking) return;
    const parts = Object.fromEntries(beijingClock.formatToParts(new Date()).map(part => [part.type, part.value]));
    const hour = Number(parts.hour);
    const slot = hour >= 18 && hour <= 20 ? `${parts.year}-${parts.month}-${parts.day} ${parts.hour}` : '';
    if (!startupPending && (!slot || completedSlot === slot)) return;

    checking = true;
    try {
      const result = await runDatasetSync(startupPending ? 'startup' : `scheduled ${slot}:00 Asia/Shanghai`);
      if (!result.busy) {
        startupPending = false;
        if (slot) completedSlot = slot;
      }
    } catch (error) {
      console.error('[dataset-sync] Run failed:', error);
    } finally {
      checking = false;
    }
  }

  state.stockViewerDatasetSyncTimer = setInterval(() => void tick(), 60_000);
  state.stockViewerDatasetSyncTimer.unref();
  void tick();
}
