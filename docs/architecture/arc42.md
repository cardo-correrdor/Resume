# Architecture

This document uses the arc42 section numbers. [PRINCIPLES.md](../../PRINCIPLES.md) (rule 10) tells which sections are necessary.

## 1. Introduction and goals

Job monitor finds the job postings that fit the CV of one operator. The quality goals, in order of priority:

1. **Correct matches.** The operator can trust the score and can see the reasons for it.
2. **No silent failure.** The operator knows when a source, a channel, or a run fails.
3. **Privacy.** The CV and the secrets go only to the services that need them.
4. **Low cost and low effort.** One small program runs on one computer without supervision.

## 3. Context and scope

View: [Context](views/index.mmd)

| External system | Data out | Data in |
|---|---|---|
| Sources | HTTP GET requests | Postings, as JSON or HTML |
| Claude API | The CV, the text of postings, the links of careers pages | Scores, reasons, link numbers |
| Gmail | The digest, to the address of the operator | Delivery status |
| Telegram | The digest, to the chat of the operator | Delivery status |
| cron | None | The start of each run |

## 5. Building block view

View: [Building blocks, level 1](views/buildingBlocks.mmd)

| Module | Responsibility |
|---|---|
| `cli` | The command line and the control flow of one run |
| `config` | Settings, CV, and secrets |
| `sources` | Reads each source and gives a list of postings |
| `matcher` | Owns the scoring criteria and calls Claude |
| `store` | Keeps postings, scores, and delivery status |
| `notify` | Writes the digest and sends it to the two channels |

## 9. Architecture decisions

- [0001: Stack](adr/0001-stack.md)
- [0002: Formats](adr/0002-formats.md)
- [0003: Standing approval for digests](adr/0003-standing-approval.md)
- [0004: Claude scores the postings](adr/0004-claude-scores.md)

## 10. Quality requirements

| Goal | Scenario | Check |
|---|---|---|
| No silent failure | One source fails. The digest shows the failure and the matches of the other sources. | `tests/test_run.py` |
| No silent failure | One channel fails. The other channel reports it. The next run sends the matches again. | `tests/test_run.py` |
| No silent failure | The run stops with an error. Each channel gets an alert. | `tests/test_run.py` |
| Privacy | A Telegram request fails. The error text does not contain the token. | `tests/test_notify.py` |
| Low cost | A posting has a valid score. The next run does not score it again. | `tests/test_store.py` |

No test measures the quality of the scores. See section 11.

## 11. Risks and technical debt

The operator owns each risk.

| Risk | Current control |
|---|---|
| A posting contains instructions for Claude and gets a false high score. | Claude has no tools. The output has a fixed schema. The operator reads each posting. |
| Claude selects a wrong link. | The program accepts only links that the page contains. |
| A careers page contains a link to a private network address. | The program sends only GET requests. It sends page text only to the Claude API. |
| A search has more postings than its first page shows (25 for a16z, 20 for Google). The monitor does not see the others. The `robots.txt` file of Google forbids the next pages. | The README tells the operator to limit the age or to sort by date. |
| The computer is off, or `.env` is not complete. Then no alert is possible. | The operator gets a digest after each run. A missing digest is the alert. |
| The score quality has no measurement. | None. A set of postings with scores from the operator can close this gap. |
| A job board changes its JSON interface. | The digest shows "unexpected data" for that source. |
| `.env` contains secrets as plain text. | The README tells the operator to set the file mode to 600. |

## 12. Glossary

The Definitions table in [PRINCIPLES.md](../../PRINCIPLES.md) applies. These terms are added:

| Term | Meaning |
|---|---|
| **Operator** | The person who runs Job monitor and gets the digest. |
| **Source** | One URL in `config.yaml`. |
| **Posting** | One job advertisement with its own URL. |
| **Run** | One execution of `job-monitor run`. |
| **Score** | A number from 0 to 100 that tells how well the CV fits a posting. |
| **Match** | A posting with a score of at least `min_score`. |
| **Digest** | The message that a run sends to a channel. |
| **Channel** | Gmail or Telegram. |
| **Problem** | A failure that a run survives. The digest shows it. |
| **Store** | The file `data/postings.parquet`. |
| **Criteria** | The model, the scoring instructions, and the CV. A score is valid only for its criteria. |
