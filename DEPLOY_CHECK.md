# GitHub upload checklist (read before uploading)

GitHub's web "upload files" box drops hidden folders (`.streamlit`, `.github`) and flattens sub-folders.
That is why `config.toml`, `bhavcopy.yml`, `test_*.py`, `data` files and the `.xlsx` files appeared at the repo root.
Streamlit reads the theme only from `.streamlit/config.toml`, and GitHub Actions runs only `.github/workflows/*.yml`.

Correct places:
- `.streamlit/config.toml`   (theme, font size, table header colour)
- `.github/workflows/bhavcopy.yml`
- `tests/*.py`, `tests/data/*.xlsx`
- `data/*.csv`, `data/*.md`, `data/last_run.json`
- `deploy/daily.yml.example`

Easiest way: use GitHub Desktop / `git push` of the whole folder, or on GitHub use Add file > Create new file and type
`.streamlit/config.toml` as the name, then paste the file. Delete the root copies: config.toml, bhavcopy.yml, conftest.py,
daily.yml.example, download, fortnightly_*.csv/md, fpi_*.xlsx, last_*.txt/json, long_stats.csv, signals_log.csv, st_stub.py, test_*.py.
