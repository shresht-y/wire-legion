# wire-legion-config

Your private Wire Legion state. Keep this repo private: it holds task specs, run records and reports.

- `projects.toml`: the repos the legion may work on (`legion onboard <owner/repo>` adds one)
- `labels.toml`: the labels `legion onboard` puts on every repo
- `caps.toml`: overrides for the default caps
- `machines/<hostname>.toml`: per-host paths and backend
- `tasks/<project>-<issue>/`: spec, progress, iteration log and report for each task
  (`live.json` exists only while a loop runs on this host; `.gitignore` keeps it out of git)
- `runs/`, `reports/`: run records and daily reports
- `PAUSE`: present while the legion is paused (`legion pause` / `legion resume`)
