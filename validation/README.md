# Human audit

```bash
python -m heardbench.validate sample
```

writes `audit_sample.csv`: up to 50 residual turns and 50 rule-graded turns from real-model runs. Two people fill
the `human_*` columns with YES or NO, then

```bash
python -m heardbench.validate score
```

prints agreement and Cohen's kappa per question. If the residual bucket is above 5% of episodes, extend the
lexicon in `heardbench/terms.py` rather than relying on the judge.
