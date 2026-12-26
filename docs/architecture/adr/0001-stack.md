# 0001: Stack

Status: accepted

## Requirements

- The operator asked for Python, uv, polars, a YAML configuration, a Markdown CV, and a start by cron.
- One operator uses the program on one computer.
- The store must keep the scores and the delivery status between runs.

## Options for the store

| Option | Advantage | Disadvantage |
|---|---|---|
| Parquet file with polars | No additional component. Easy to analyze. | Each change writes the full file. |
| SQLite | Changes one row. Has transactions. | A second data tool next to polars. |
| PostgreSQL | Many users at the same time. | A server to operate. |

## Measurement

`benchmarks/store_benchmark.py` fills the store with 50,000 generated postings. The result on the development container:

| Step | Result |
|---|---|
| Add all postings | 243 ms |
| Record one score | 12 ms |
| Open the file | 8 ms |
| File size | 0.5 MB |
| Peak memory of the process | 245 MB |

The generated text repeats, so a real file is larger.

## Decision

Use one Parquet file with polars. One write of the full file takes much less time than one Claude request. The program writes a temporary file and renames it. A lock file prevents two runs at the same time.

The dependencies are:

| Library | Purpose |
|---|---|
| `polars` | The store |
| `anthropic` | The Claude API |
| `httpx2` | HTTP requests. The `anthropic` library already needs it. |
| `beautifulsoup4` | HTML |
| `pydantic` | Checks the configuration and the output of Claude. The `anthropic` library already needs it. |
| `pyyaml` | The configuration file |

The Python standard library sends the email and makes the lock.

## Consequences

- Each run copies the store to `postings.backup.parquet` before it changes the store.
- The backup is on the same disk. If the disk fails, the program scores and sends open postings again. This is acceptable.
