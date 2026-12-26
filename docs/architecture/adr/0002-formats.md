# 0002: Formats

Status: accepted

## Decision

- **Posting ID:** the first 16 hexadecimal characters of the SHA-256 hash of the canonical URL. The canonical URL has no fragment, no tracking parameters, and sorted query parameters.
- **Criteria ID:** the same type of hash of the model, the scoring instructions, and the CV. A new criteria ID makes the earlier scores invalid.
- **Shard key:** none. One operator does not need shards.
- **Time:** UTC with microseconds.
- **Interface of a source:** `fetch_postings` returns a list of `Posting` objects or raises `SourceError`. A new job board needs one URL rule and one parser function.

## Reason

Each source has a URL for each posting, but not each source has an ID. A hash has a fixed length and does not need a counter.

## Consequences

- If a company publishes a posting again with a new URL, the monitor sees a new posting.
- The store does not contain the text of a posting. The program reads the text again when it needs a new score.
