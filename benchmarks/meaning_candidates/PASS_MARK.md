# Pass mark for the optional meaning-based candidate mode

Fixed before tuning. Do not change these criteria after seeing results.

On the sealed set, new mode versus main, top 5 results:

1. Finds the right note for at least 50% of the reworded questions that main misses.
2. On questions the notes don't answer, the share returning any result is no more than 5 percentage points above main's.
3. Loses no more than 1% of ordinary questions that main gets right.
4. SciFact nDCG@10 and R@5 on the test split are no more than 0.01 below main under the same protocol.
5. Query p95 at 10,000 chunks is under 150 ms on CPU, model already loaded, with the CPU stated.

All five must hold.
