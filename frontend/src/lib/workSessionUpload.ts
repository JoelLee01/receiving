/** Decide whether a new upload starts a fresh work session or stays on the current one. */

export type WorkSessionCounts = {
  orders: number;
  pdfs: number;
  pipelines: number;
};

export function shouldStartNewWorkSession(input: {
  uploadingOrder: boolean;
  uploadingJanggi: boolean;
  counts: WorkSessionCounts;
}): boolean {
  const hasOrder = input.counts.orders > 0;
  const hasJanggi = input.counts.pdfs > 0;
  const waitingForPair = hasOrder !== hasJanggi;

  if (waitingForPair) {
    // Open job: keep the first file until both order and janggi are present.
    // Another order workbook while still waiting for janggi is a new job.
    if (input.uploadingOrder && !input.uploadingJanggi && hasOrder && !hasJanggi) {
      return true;
    }
    return false;
  }

  // Empty desk or a completed previous job. The caller skips the disk wipe
  // when storage has no session files.
  return true;
}
