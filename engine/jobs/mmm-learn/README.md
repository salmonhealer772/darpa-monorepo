# mmm-learn

Fits the PyMC-Marketing model (adstock `l_max=LMAX_DAYS` = 14, logistic saturation, `SEASONALITY_FOURIER_MODES` = 2 yearly Fourier modes) on ~3 years of spend-vs-margin, anchors it to the direct-attribution table, and saves the model + `model_artifacts`. Runs BI-WEEKLY (every 2 weeks).

## Entry point
`main.py` — resolves `engine/src` on `sys.path` and calls `learn.main()`; a failed fit is a non-zero exit code.

## Shared code it imports
`engine/src/` — `learn.py` (the run), `features.py` (X/y), `module.py` (`build_mmm`, `add_attribution_calibration`, `diagnose_channel_identifiability`), `guardrails.py`.

## Build
The image needs `engine/` as the build context (it holds both `src/` and `requirements.txt`):

```bash
cd engine
docker build -f jobs/mmm-learn/Dockerfile -t darpa-mmm-learn .
```

## Test
```bash
python -m pytest engine/tests/test_learn.py -q              # offline, no sampling
python -m pytest engine/tests/test_learn_offline_fit.py -q  # real MMM, MAP sampler (skips without pymc-marketing)
```

## Design / architecture
See `engine/architecture/learn-SDD.md` — the full SDD for this job.

## Status
Built 2026-11-30. Verified offline against pymc-marketing 1.5.0 with synthetic data of known coefficients — see `engine/tests/FINDINGS-learn.md`.
