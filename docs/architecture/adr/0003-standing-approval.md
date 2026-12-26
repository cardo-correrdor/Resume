# 0003: Standing approval for digests

Status: accepted

## Context

An external message is an irreversible action. Rule 11 requires an approval for each one. A run starts by cron, so no person is there to approve a message.

## Decision

The operator asked for a message on Gmail and on Telegram after each run. This request is the approval for each message that obeys these conditions:

- The recipient is the Gmail address or the Telegram chat in `.env`.
- The message is a digest, an alert about a failure, or a test message.

The code enforces the first condition. `Notifier` has no parameter for a recipient.

The program does not apply for jobs and does not write to companies. Such a function needs a new ADR and an approval for each message.

## Consequences

- The log contains the actor, the action, the channel, and the time of each message.
- The option `--dry-run` prints the digest and sends nothing.
