# AI Content Workflow

A local demonstration of an AI content process with human approval. It turns a short brief into a checked script, a scene list and subtitles for a video of 30 to 60 seconds. **n8n** controls the steps, and a **Python service** enforces the rules and provides the approval pages.

The AI is simulated, and all content is fictional. The demo needs no API key or account, and it has no access to the internet while it runs.

![A script with its scenes on the left, and the reviewer decision and quality checks on the right](docs/images/review.png)

## What it shows

- **Checked input.** Incomplete, contradictory or repeated briefs do not start a run.
- **Untrusted AI output.** Broken answers are rejected and tried again, with a fixed limit.
- **Quality checks.** Six rules, for example that every fact is used and that no number was invented.
- **Human decisions.** A reviewer approves, rejects, edits or asks for a revision.
- **Approval for one exact version.** Any later change to the text needs a new approval.
- **Traceable runs.** Every step, problem and decision appears in the activity list.
- **Recovery.** A decision made while n8n is stopped is delivered when n8n is back.

## Start it

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose, about 1.5 GB of free memory and 3 GB of disk space.

```
docker compose up -d --build --wait
```

The first start downloads the images and prepares n8n. After the download this takes about two minutes, or longer on a slow disk. Then open <http://localhost:8088>.

To approve content, sign in as the reviewer with the code from this command:

```
docker compose exec service python -m app.reviewer_code
```

| To do this | Use this |
|---|---|
| Stop the demo and keep its data | `docker compose --profile editor stop` |
| Remove the demo and all its data | `docker compose --profile editor down -v` |
| Use another port | Set `WEB_PORT`, for example in a `.env` file |

## Try it

1. Choose **New brief**, pick a sample and start the workflow. The script is ready after a few seconds.
2. Sign in as the reviewer and request a revision such as "make it shorter and more playful".
3. Approve the new version and download the package.
4. Edit the text afterwards. The package becomes outdated and the new version needs its own approval.
5. Send a brief with a **simulated problem** to see retries, failed checks and a stopped run.

| A version with an invented number cannot be approved | A run that stopped after three attempts |
|---|---|
| ![Review page with a failed quality check and a disabled approve button](docs/images/blocked.png) | ![Run marked as needing attention, with each attempt in the activity list](docs/images/stopped.png) |

![A completed run after one revision, with the package ready to download](docs/images/completed.png)

## How it is built

```mermaid
flowchart LR
    person([You in the browser])
    subgraph entrance["Published on 127.0.0.1 only"]
        web["Web gateway<br/>port 8088"]
        editor["Editor gateway, optional<br/>port 5688"]
    end
    subgraph inside["Internal Docker network, no internet"]
        pages["Web pages and<br/>approval interface"]
        api["Workflow API: rules,<br/>checks, packages"]
        mock["Mock AI"]
        n8n["n8n<br/>orchestration"]
        db[("SQLite and<br/>package files")]
    end
    person --> web --> pages
    person -.-> editor -.-> n8n
    pages -- "new brief, decision made" --> n8n
    n8n -- "each step" --> api
    n8n -- "prompts" --> mock
    pages --- db
    api --- db
```

The service has two ports. The gateway publishes only the web pages, so the workflow API and the mock AI cannot be reached from your computer.

```mermaid
flowchart TD
    A[New brief] --> B{Valid and new?}
    B -- no --> X[Explain the problem or open the existing run]
    B -- yes --> C[Mock AI writes outline, script and scenes]
    C --> D{Expected JSON?}
    D -- "no, up to 3 attempts" --> C
    D -- "attempts used up" --> F[Stop and report]
    D -- yes --> E{Quality checks passed?}
    E -- "no, up to 2 rewrites" --> C
    E -- "yes, or rewrites used up" --> G[/Wait for the reviewer/]
    G -- revise --> C
    G -- edit --> E
    G -- reject --> R[Rejected]
    G -- approve --> H{Still the approved version?}
    H -- no --> E
    H -- yes --> P[Build the package]
    P -. "text edited later" .-> E
```

![The workflow in the n8n editor](docs/images/n8n.png)

To look at the workflow in n8n yourself, start the optional editor and open <http://localhost:5688>. n8n asks you to create a local owner account.

```
docker compose --profile editor up -d --wait
```

[docs/WORKFLOW.md](docs/WORKFLOW.md) describes the states, the retry rules, the mock AI and the limitations.

**Technology:** n8n 3.7, Python 3.12, FastAPI, Jinja2, SQLite, Docker Compose, pytest. The pages use plain HTML and CSS with one small script.

| Folder | Content |
|---|---|
| `workflows/` | The two n8n workflows and the script that loads them |
| `service/` | Rules, state, mock AI, package builder and web pages |
| `tests/` | Quick tests, and end-to-end tests in `tests/e2e/` |

## Tests

```
python -m venv .venv
.venv/Scripts/activate        # On Linux and macOS: source .venv/bin/activate
pip install -r tests/requirements.txt
pytest                        # Quick tests, without Docker
pytest tests/e2e              # Complete demo in Docker, takes several minutes
```

The end-to-end tests start a separate copy of the demo from nothing on ports 8089 and 5689. They cover each scenario above, forged approvals, an n8n restart and blocked network access from every container. They remove their own containers, image and data at the end.

The workflow in `.github/workflows/checks.yml` runs all tests, a secret scan and vulnerability checks on GitHub.

## Limitations

- The mock AI shows how the process handles an AI. It says nothing about the quality of a real model, and no real model has been connected.
- The checks find invented numbers, not every invented claim. The human review remains necessary.
- The demo is made for one person on one computer. It uses HTTP and one shared reviewer code.
- It makes text files only, without audio, images or video, and it publishes nothing.

See [SECURITY.md](SECURITY.md) for the protections and their limits.

## Background

This is an independent portfolio demonstration, inspired by an earlier private AI automation project by Tony Bajjali. It was written from the beginning for this purpose and contains no code, data or workflow from that project. It makes no statement about which features the earlier project had.

It was developed under the direction of Tony Bajjali with substantial AI assistance (Claude by Anthropic), including code, tests and documentation.

## License

Copyright (c) 2026 Tony Bajjali. All rights reserved. You may download this project and run it unmodified on your own computer to evaluate it. Any other use needs written permission. The exact terms are in [LICENSE](LICENSE). n8n and the other third-party software have their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
