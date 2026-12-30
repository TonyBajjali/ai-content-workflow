# Security policy

## Scope

This is a demonstration for one person on one computer. It is not made to run on a server or on a shared network. Only the latest version is maintained.

## Reporting a problem

Please report vulnerabilities privately through **Security → Report a vulnerability** on the GitHub page of this repository. Do not open a public issue for them, and do not include real personal data or credentials in a report.

## What protects the demo

- **No secrets needed.** There are no API keys, accounts or `.env` files. The reviewer code is generated on the first start and stays in a Docker volume.
- **Local only.** The published ports are bound to `127.0.0.1`.
- **No outbound access.** n8n and the service are on an internal Docker network with no route to the internet. The two gateways need a normal network to publish a port, so their packets are limited to one hop.
- **Restricted containers.** All run as a normal user, without Linux capabilities and without gaining privileges. The Docker socket is not mounted. The only host folder in a container is `workflows`, read-only.
- **Approval is checked in the service, not in n8n.** A decision needs a reviewer session, a CSRF token, the version number and the SHA-256 fingerprint of that version. Calling the n8n resume address directly approves nothing.
- **AI output is untrusted.** It must be JSON of an exact shape, and pages escape it.
- **Limited n8n.** Steps that run commands or read files are disabled, as are community packages, telemetry, and the AI agent and MCP modules.

## Known limits

- The connection is HTTP without encryption, which is acceptable only because it stays on your computer.
- There is one reviewer code for everybody, so the demo cannot tell two reviewers apart.
- Containers on the internal network trust each other. The workflow API has no login of its own.
- Anyone who controls Docker on your computer controls the demo and can read its data.
- When you start the optional n8n editor, the first visitor on your computer creates its owner account. Start it only while you need it.
- The base images are pinned by digest, so newer versions arrive only when the pins are changed. When the service image is built, it also installs the current Alpine updates, so two builds can differ slightly.

## Dependency check of 30 December 2026

| Part | Docker Scout 1.28.0 | Trivy 0.77.0 |
|---|---|---|
| Service image: Python 3.12 on Alpine Linux 3.25.1 | No findings | No findings |
| n8n 3.7.6 image, the stable release on that day | 4 high, 7 medium, 1 low, 4 unrated | 5 high, 9 medium, 2 low |

pip-audit 2.10.1 found no known vulnerabilities in the 20 Python packages of the service.

**The n8n findings are not solved.** Together the scanners report 20 different ones, 5 of them high and none critical. They are in software that is part of the official n8n image, so only a new n8n release can remove them. The high ones are CVE-2026-124747 (BusyBox), CVE-2026-127109 (promzard), CVE-2026-133245 (parse5), CVE-2026-145164 and CVE-2026-145165 (domutils).

We found no way to trigger them through the demo, because its workflows do not use the affected functions. That is an assessment, not a proof, and it does not cover other workflows that you create in the editor. The isolation above limits the possible damage, but it does not remove the risk.

A scan shows only what is known on that day. The automatic checks repeat it every week. Look for newer images before you use this project for anything else.
