# Security policy

## Scope

This demonstration is for **local evaluation only**, by one person on one computer. Do not use it in production, on a server, or on a shared or public network. The supported Python version is 3.12. Only the latest version of this project is maintained.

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
- The base images are pinned by digest, so newer versions arrive only when the pins are changed. When the service image is built, it also installs the current Alpine updates, so two builds can differ slightly.

## The optional n8n editor and other workflows

The editor is off by default. It starts only with `--profile editor`, and it adds risks:

- **It opens n8n to your computer.** Its login page, webhooks and internal interface are then reachable on `127.0.0.1` for every local program, and pages in your browser can try to send requests to them. The first visitor creates the owner account.
- **Other workflows can do much more.** They can contain program code, and they can call the workflow API of the service, which has no login. Do not import or run workflows that you do not trust.
- **The assessments below no longer apply.** They cover only the two workflows of this project. Another workflow can use the vulnerable functions, for example by reading HTML.
- **Do not enter real credentials.** The demo does not need any.

Stop the editor when you have finished: `docker compose --profile editor stop editor`.

## Vulnerability check of 30 December 2026

| Image | Version | Digest |
|---|---|---|
| n8n | 3.7.6 | `sha256:159f0a34add1ebc16dfc788997f2c2d7efafc505527ce735564245520df7d7b4` |
| Base of the service image | Python 3.12.16 on Alpine Linux 3.25.1 | `sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc` |

Every finding is counted once, even if it affects several packages. Both images were checked for linux/amd64.

| Image and scanner | Critical | High | Medium | Low | Not rated | Total |
|---|---|---|---|---|---|---|
| Service image, Trivy 0.77.0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Service image, Docker Scout 1.28.0 | 0 | 0 | 0 | 0 | 0 | 0 |
| n8n image, Trivy 0.77.0 | 0 | 5 | 11 | 4 | 0 | 20 |
| n8n image, Docker Scout 1.28.0 | 0 | 4 | 9 | 3 | 4 | 20 |
| **n8n image, both combined without duplicates** | **0** | **5** | **11** | **4** | **4** | **24** |

Both scanners report 16 of the 24 findings. Only Trivy reports the four in BusyBox, and only Docker Scout reports the four without a rating. pip-audit 2.10.1 found no known vulnerabilities in the 20 Python packages of the service.

**The n8n findings are not solved.** They are in software inside the official n8n image, so they need a new n8n release. Version 3.7.7 was released on the same day. It contains fixed versions for five of the findings: the four in BusyBox, including the high CVE-2026-124747, and CVE-2026-154431. The other four high findings remain in it. This project has not been tested with 3.7.7 yet, so it still uses 3.7.6. We do not replace packages inside the image, because that would create an untested variant of n8n.

### High findings in n8n

| Identifier | Package | Fixed in | Assessment for the two workflows of this project |
|---|---|---|---|
| CVE-2026-124747 | BusyBox 1.38.0-r9 | 1.38.0-r12 | Memory error in `wget` when it resumes an FTP download. Nothing in the demo starts `wget`, and n8n has no route to the internet |
| CVE-2026-127109 | promzard 3.0.1 | No fix | Runs JavaScript from prepared property names. It belongs to npm and is used by `npm init`. Nothing in the demo starts npm |
| CVE-2026-133245 | parse5 7.3.0 | 8.1.1 | Prepared HTML can block the program. No step reads HTML |
| CVE-2026-145164 | domutils 2.8.0 and 3.2.2 | 4.1.0 | Prepared HTML or XML can use up the memory. No step reads HTML or XML |
| CVE-2026-145165 | domutils 2.8.0 and 3.2.2 | 4.1.0 | Prepared HTML or XML can take very long to process. No step reads HTML or XML |

**This assessment is not proof that the vulnerabilities cannot be exploited.** We compared the public descriptions with the steps of the two workflows and did not analyze n8n itself. The isolation described above limits the possible damage, but it does not remove the risk.

### Other findings in n8n

| Identifier | Severity | Package | Fixed in | Assessment |
|---|---|---|---|---|
| CVE-2026-38753 | Medium | BusyBox 1.38.0-r9 | 1.38.0-r10 | Needs a prepared `awk` script. The demo does not use `awk` |
| CVE-2026-38755 | Medium | BusyBox 1.38.0-r9 | 1.38.0-r13 | Needs a prepared shell script. The shell runs only the start script of this project |
| CVE-2026-137058 | Medium | cron-parser 4.9.0 | 5.10.1 | Needs a prepared time schedule. The workflows have none |
| CVE-2026-137201 | Medium | semver 7.7.3 | 7.8.6 | Needs a prepared version range. Users cannot enter one |
| CVE-2026-144684 | Medium | postcss-selector-parser 7.1.6 | 7.1.8 | Belongs to npm. Nothing in the demo starts npm |
| CVE-2026-145158, CVE-2026-145166, CVE-2026-145167 | Medium | domutils 2.8.0 and 3.2.2 | 4.1.0 | No step reads HTML or XML |
| CVE-2026-145168 | Medium | domutils 3.2.2 | 4.1.0 | No step reads HTML or XML |
| CVE-2026-162009 | Medium | tar 8.1.6 | 8.1.9 | Needs a prepared archive. The workflows unpack none |
| CVE-2026-162207 | Medium | minimatch 11.0.12 | 11.0.25 | Needs a prepared file pattern. Users cannot enter one |
| CVE-2025-60876 | Low | BusyBox 1.38.0-r9 | 1.38.0-r11 | Concerns `wget`. Nothing in the demo starts it |
| CVE-2026-101915 | Low | @grpc/grpc-js 1.14.5 | 1.14.6 | Concerns gRPC servers. The workflows do not use gRPC |
| CVE-2026-154431 | Low | hono 4.13.24 | 4.13.26 | Only for programs on AWS Lambda |
| CVE-2026-161970 | Low | tar 8.1.6 | 8.2.1 | Concerns creating archives with Windows paths. The workflows create none |
| RUSTSEC-2026-0386 | Not rated | tokio 1.53.1 | 1.53.3 | In the drawing module `@napi-rs/canvas`. The workflows do not process images |
| RUSTSEC-2026-0649, RUSTSEC-2026-0650 | Not rated | serde_json 1.0.151 | 1.0.157 | In the same drawing module |
| RUSTSEC-2026-0659 | Not rated | serde_json 1.0.151 | 1.0.156 | In the same drawing module |

A scan shows only what is known on that day. The automatic checks scan again every week and after every change, so their results can be newer than these tables.
