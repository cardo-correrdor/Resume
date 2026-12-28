# Job monitor

Job monitor reads job postings from the URLs in `config.yaml`. It uses Claude to compare each new posting with your CV in `cv.md`. After each run, it sends the best matches to your Gmail address and your Telegram chat.

Each channel gets one digest per run, also when there are no new matches. If no digest arrives, the run failed. Each channel gets each match one time.

The development rules are in [PRINCIPLES.md](PRINCIPLES.md). The architecture is in [docs/architecture/arc42.md](docs/architecture/arc42.md).

## Private data

This repository is public. Git ignores `config.yaml`, `cv.md`, `.env`, and `data/`. Do not add them to a commit.

Each run sends the text of `cv.md` and the text of the postings to the Claude API.

## Setup

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Install the project and create your files:

   ```sh
   uv sync --frozen
   cp config.example.yaml config.yaml
   cp cv.example.md cv.md
   cp .env.example .env
   chmod 600 .env
   ```

3. Write your URLs in `config.yaml` and your CV in `cv.md`. Add your target roles to the CV, because they change the score. The score ignores location, visa, and work permit.
4. Create an API key in the [Claude Console](https://platform.claude.com/settings/keys). Write it in `.env` as `ANTHROPIC_API_KEY`.
5. Turn on 2-Step Verification for your Google account. Then create an [app password](https://myaccount.google.com/apppasswords).
6. Write your address and the app password in `.env`.
7. In Telegram, send `/newbot` to [@BotFather](https://t.me/BotFather). Write the token in `.env`.
8. Send one message to your new bot, because a bot cannot start a chat.
9. Open `https://api.telegram.org/bot<TOKEN>/getUpdates`. Write the value of `message.chat.id` in `.env` as `TELEGRAM_CHAT_ID`.
10. Send a test message to both channels:

    ```sh
    uv run --env-file .env job-monitor test-notify
    ```

11. Do a run that prints the digest and sends nothing. This run uses the Claude API and saves the scores:

    ```sh
    uv run --env-file .env job-monitor run --dry-run
    ```

## Schedule

Run `crontab -e` and add this line. Replace both paths. Run `which uv` to find the path of `uv`.

```cron
0 7 * * 1-5  cd /path/to/Resume && /path/to/uv run --frozen --env-file .env job-monitor run >> job-monitor.log 2>&1
```

This example starts a run at 07:00 from Monday to Friday. The computer must be on at that time.

## Supported URLs

| URL | Method |
|---|---|
| Front page of a Greenhouse, Lever, or Ashby board | The public JSON interface. No Claude call is necessary to read the list. |
| Search on [jobs.a16z.com](https://jobs.a16z.com/jobs) or role page on [ycombinator.com](https://www.ycombinator.com/jobs/role/all) | The monitor reads the list and the company names from the HTML. |
| Search on [Google Careers](https://www.google.com/about/careers/applications/jobs/results) | The public XML feed of all open postings. The monitor ignores search words in the URL, so use the title filters. |
| Careers page or search result page | The monitor finds links to Greenhouse, Lever, and Ashby postings. If there are none, Claude selects the job links. |
| Page of one posting | The page itself |

A search on jobs.a16z.com shows at most 25 postings. Write one source for each word, and limit the age so that fewer than 25 postings remain. This example finds titles with "risk" from the last 14 days:

```text
https://jobs.a16z.com/jobs?titlePrefix=risk&postedSince=P14D
```

These limits apply to HTML pages:

- The monitor does not run JavaScript. If a page needs it, the digest shows a problem for that source.
- The monitor reads only the first page of a list. Use a URL that already contains your search filters.
- Some sites, for example LinkedIn and Indeed, usually block automated access. Use the careers page of the company.

If a careers page does not work, open one of its postings. The link frequently leads to a Greenhouse, Lever, or Ashby board that you can use.

## Cost

Each posting causes one Claude request. The estimate is 0.02 to 0.03 USD per posting with the default model. This value is not measured. The log shows the token counts of each request.

These settings reduce the cost: `title_include`, `title_exclude`, `max_scored_per_run`, and `model`. A change of `cv.md` or `model` causes a new score for each open posting that was not sent.

## Operation

| Task | Command |
|---|---|
| Deploy the newest version | `git pull && uv sync --frozen` |
| Go back to an earlier version | `git checkout <commit> && uv sync --frozen` |
| Read the log | `tail -n 50 job-monitor.log` |
| Restore the store | `cp data/postings.backup.parquet data/postings.parquet` |

CAUTION: The restore command replaces the current store. The monitor can score and send the matches of the last run again.

## Development

```sh
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
npx --yes likec4@1.62.0 validate docs/architecture/model
npx --yes likec4@1.62.0 gen mermaid -o docs/architecture/views docs/architecture/model
```
