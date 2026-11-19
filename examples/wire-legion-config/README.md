# wire-legion-config

Your private Wire Legion state. Keep this repo private: it holds task specs, run records and reports.

- `projects.toml`: the repos the legion may work on
- `caps.toml`: overrides for the default caps
- `machines/<hostname>.toml`: per-host paths and backend
- `tasks/<project>-<issue>/`: spec, progress, iteration log and report for each task
- `runs/`, `reports/`: run records and daily reports
- `PAUSE`: present while the legion is paused (`legion pause` / `legion resume`)
