# Meaning-candidate development check

`PASS_MARK.md` is the sealed-set pass mark. It was committed before tuning.

Development data lives in `dev/` and is built by `build_dev.py`. `compare_dev.py` compares models and gating rules on that development set only.

Score a sealed folder with:

```bash
python benchmarks/meaning_candidates/score_sealed.py /path/to/sealed \
  --main /path/to/main-checkout \
  --branch /path/to/this-branch \
  --out /tmp/sealed-score.json
```

The sealed folder contains `collections/<name>/**/*.md` and `questions.jsonl`. An unanswerable question counts as returning a result when `retrieve(..., limit=5)` returns a non-empty list.
