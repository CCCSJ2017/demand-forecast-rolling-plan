# Public data sources

## M4 Weekly

The project bundles the M4 Weekly training and test files from the public M4 competition repository.

- Source repository: https://github.com/Mcompetitions/M4-methods
- Files: `Dataset/Train/Weekly-train.csv` and `Dataset/Test/Weekly-test.csv`
- Dataset description: 359 weekly time series with a 13-step official test horizon
- Citation: M4 competition publications and the upstream repository
- Local use: forecasting benchmark only. The manufacturing scenario, BOM, inventory and cost data remain separate scenario inputs.

The default command evaluates a subset so the package remains quick to reproduce. Increase `--limit` for a wider benchmark.
