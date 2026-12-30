FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN adduser -D -H -u 10001 app && install -d -o app -g app /data
WORKDIR /srv
COPY requirements.txt .
# Installs the security updates of Alpine and exactly the listed packages. "pip check" stops the build
# if the list is incomplete. The demo does not need pip afterwards, so the installed copy and the packed
# copy in "ensurepip" are removed.
RUN apk upgrade --no-cache \
    && pip install --no-cache-dir --only-binary :all: --no-deps -r requirements.txt \
    && pip check \
    && pip uninstall -y pip \
    && rm -r /usr/local/lib/python3.12/ensurepip
COPY app app
USER app
CMD ["python", "-m", "app.main"]
