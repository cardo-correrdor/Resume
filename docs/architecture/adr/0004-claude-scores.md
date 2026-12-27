# 0004: Claude scores the postings

Status: accepted. No measurement of the score quality exists yet.

## Options

| Option | Advantage | Disadvantage |
|---|---|---|
| Keyword comparison | Free. Private. | Cannot judge seniority or equivalent skills. |
| Local embedding model | Free per posting. Private. | Gives a similarity without reasons. Adds a large dependency. |
| Claude API | Judges requirements and gives reasons. | Costs money. The CV leaves the computer. |

## Decision

Use the Claude API. The operator needs reasons to trust a score (quality goal 1). The scoring instructions are quality-critical, so they are in `matcher.py` in this repository.

- The score measures only the scope of a role: responsibilities, skills, domain, and seniority. The operator decided that location, visa, and work permit do not change the score.
- The default model is `claude-opus-5-6`. The operator can change it in `config.yaml`.
- The output has a fixed schema. The program refuses each output that does not agree with the schema.
- Another Claude model answers if a safety filter declines a posting (`fallbacks`).
- The title filters run before Claude and reduce the cost.

## Consequences

- The default model requires an organization that permits data retention for 30 days.
- The score quality needs a measurement. Compare the scores with the judgment of the operator for approximately 20 postings.
