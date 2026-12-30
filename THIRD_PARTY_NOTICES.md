# Third-party software

The copyright notice and the evaluation permission in [LICENSE](LICENSE) cover only the original material of this project, not third-party material. This repository contains no third-party code. The screenshot `docs/images/n8n.png` shows the user interface of n8n, which belongs to its publisher. Docker downloads the software below from its publishers when you build and start the demo, and each item keeps its own license.

## Container images

| Image | License | Use |
|---|---|---|
| [n8n](https://github.com/n8n-io/n8n) | [Sustainable Use License](https://docs.n8n.io/privacy-and-security/sustainable-use-license); some parts have the n8n Enterprise License | Runs the workflow. The image is used unmodified |
| [Python](https://hub.docker.com/_/python) 3.12 on Alpine Linux | [PSF License](https://docs.python.org/3/license.html); the Alpine packages in the image have their own licenses, for example MIT for musl, GPL-2.0 for BusyBox and GPL-3.0 for readline | Base of the service image |

n8n is source-available, not open source in the usual sense. Its license allows internal business use and non-commercial or personal use, and limits offering n8n to others. Read it before you use n8n for anything beyond this demonstration. This project is not connected with or endorsed by n8n.

## Python packages in the service image

The exact versions are in [service/requirements.txt](service/requirements.txt). A test compares this list with that file.

| Package | License |
|---|---|
| annotated-doc | MIT |
| annotated-types | MIT |
| anyio | MIT |
| certifi | MPL-2.0 |
| click | BSD-3-Clause |
| fastapi | MIT |
| h11 | MIT |
| httpcore | BSD-3-Clause |
| httpx | BSD-3-Clause |
| idna | BSD-3-Clause |
| Jinja2 | BSD-3-Clause |
| MarkupSafe | BSD-3-Clause |
| opentelemetry-api | Apache-2.0 |
| pydantic | MIT |
| pydantic_core | MIT |
| python-multipart | Apache-2.0 |
| starlette | BSD-3-Clause |
| typing_extensions | PSF-2.0 |
| typing-inspection | MIT |
| uvicorn | BSD-3-Clause |

The tests also use [pytest](https://github.com/pytest-dev/pytest) (MIT). It is not part of the image. The automatic checks in `.github` download [Trivy](https://github.com/aquasecurity/trivy) and [pip-audit](https://github.com/pypa/pip-audit) (both Apache-2.0) and [Gitleaks](https://github.com/gitleaks/gitleaks) (MIT) when they run.

The license texts are included in each package, inside the built image under `/usr/local/lib/python3.12/site-packages`. Anyone who distributes the built images, and not only this source code, must follow the terms of all the software in them.
