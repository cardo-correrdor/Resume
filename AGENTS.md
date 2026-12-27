# Instructions for coding agents

- Read [PRINCIPLES.md](PRINCIPLES.md) before you change this project. Obey its rules.
- Write all documentation to rule 9 of `PRINCIPLES.md`.
- Read [docs/architecture/arc42.md](docs/architecture/arc42.md) before a significant change.
- Do not commit `config.yaml`, `cv.md`, `.env`, or `data/`. This repository is public.
- Do not run `job-monitor run` or `job-monitor test-notify` without a request from the operator. They send external messages.
- Use polars for tables. Do not add pandas.
- Pin each new dependency to an exact version. Record the reason in an ADR.
- Do not add `Co-Authored-By` or `Claude-Session` lines to commit messages or pull requests.
- Run the commands in the "Development" section of `README.md` before each commit.
- If you change the architecture model, generate the views again in the same commit.
