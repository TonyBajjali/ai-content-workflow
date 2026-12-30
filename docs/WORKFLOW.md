# How the workflow works

## Who does what

n8n decides **which step comes next**. The Python service decides **what is allowed** and stores all state in SQLite. Each step in n8n calls the service, receives an outcome such as `retry` or `review`, and follows the matching branch.

This split has a practical reason: a workflow step can run twice, arrive late or be triggered by hand. The service checks the current status inside a database transaction every time, so such a call is refused and cannot skip a step.

## States of a run

```mermaid
stateDiagram-v2
    [*] --> generating: Valid brief
    generating --> checking: Script and scenes complete
    generating --> failed: Retries used up
    checking --> generating: AI text failed the checks
    checking --> awaiting_review: Ready for a person
    awaiting_review --> generating: Revision requested
    awaiting_review --> checking: Text edited
    awaiting_review --> rejected: Rejected
    awaiting_review --> approved: Approved
    approved --> completed: Package made
    approved --> checking: Text changed after approval
    completed --> checking: Text changed after approval
    rejected --> [*]
    completed --> [*]
    failed --> [*]
```

An unexpected error in n8n also moves an open run to `failed`. A second small workflow, `report-errors.json`, reports it to the service.

## Step by step

1. **Brief.** The web page sends the brief to an n8n webhook. The service validates it: 3 to 8 facts, known audience and tone, no banned terms, and facts short enough for the target length.
2. **Duplicates.** The service compares a fingerprint of the brief that ignores spacing and upper or lower case. A brief with an open or completed run leads back to that run. After a rejection or failure it can be sent again.
3. **Writing.** One loop runs three times, for the outline, the script and the scene list. Each answer must be valid JSON of the expected shape. Otherwise the same stage is tried again after 2 seconds, up to 3 attempts in total. If the attempts run out, the run stops. If an earlier version exists, that version goes back to the reviewer instead.
4. **Quality checks.** Six rules run on the assembled version: length, every fact used, no invented numbers, no banned terms, one scene for each paragraph, and matching scene times. AI text that fails is rewritten automatically, at most twice. After that a person decides.
5. **Review.** n8n pauses at a Wait step. The reviewer can approve, reject, edit the text or request a revision with a comment, at most three times. A version that failed a check cannot be approved.
6. **Package.** The service builds the files only if the latest version is the approved one and its fingerprint still matches.

## Approval belongs to one version

Each version has a number and a SHA-256 fingerprint of its title, text and scenes. The review form sends both back. If the text changed while the page was open, the decision is refused and the reviewer is asked to look again.

Editing after approval creates a new version, marks existing packages as outdated and starts a new review. Old packages can still be downloaded, with that label.

## If something stops

- **n8n is not running.** New briefs are refused with a clear message. Decisions are saved together with a delivery entry, and the service repeats the delivery until n8n answers. After 60 tries it marks the run as failed.
- **n8n is starting.** Docker reports n8n as healthy only when its database works and the webhook of the content workflow is registered. `docker compose up --wait` waits for this.
- **A call from n8n to the service fails.** n8n repeats it, up to 3 tries.
- **n8n restarts.** Runs that wait for a reviewer stay in the n8n database and continue. A run that was in the middle of a step may be lost in n8n. The service closes it as failed after 5 minutes without progress, and the brief can be sent again.
- **The resume call is forged.** The Wait step only wakes up. It then asks the service what the reviewer decided, and goes back to waiting if there is no decision.

## Changing the workflow

The files in `workflows/` are the source. After you change one, run `docker compose restart n8n`, and the start script loads it again. Changes made in the n8n editor stay in the Docker volume and are replaced at the next load, so export them to the file if you want to keep them.

## The mock AI

No language model is used. `service/app/mock_ai.py` is a small program that answers like a model API: it returns a text that should contain JSON. It arranges the facts of the brief with prepared openings, closings and filler sentences. The same request always gives the same answer.

For a revision it recognises only the words *short*, *warm*, *neutral* and *playful* (so *shorter* works too). Any other comment is recorded, and the next version uses different prepared sentences.

The form can simulate these problems:

| Option | What happens |
|---|---|
| AI returns broken output once | The answer is cut off, and the second attempt succeeds |
| AI always returns broken output | The run stops after 3 attempts |
| AI is unavailable once | Error 503, and the second attempt succeeds |
| AI invents a number once | A quality check fails, and an automatic rewrite passes |
| AI always invents a number | Two rewrites fail, and the reviewer must edit or reject the text |

To use a real model, you would replace the *Mock AI: generate* step in n8n and give n8n controlled network access. The validation, retry and review steps are written so that they do not depend on the mock, but they have not been tested with a real model.

## Files in a package

| File | Content |
|---|---|
| `script.md` | Script to read |
| `scenes.json` | Scenes with times and picture descriptions |
| `subtitles.srt` | Timed subtitles |
| `preview.html` | Page to look through the scenes, without scripts |
| `manifest.json` | Version, approval time and a SHA-256 checksum for each file |

## Known limitations

- The quality checks find invented **numbers**, not other invented claims. That is one reason why a person approves every version.
- Whether a fact is used is taken from the references in the AI output. The check does not compare the meaning of the sentences.
- Times are estimates based on 2.5 spoken words per second. The demo makes no audio, images or video.
- An edit can change the title and the text of each paragraph, but not add or remove paragraphs.
- There is one reviewer role and no user accounts.
- SQLite and a single service process suit a local demo, not many users at once.
