FROM python:3.12.11-slim-bookworm@sha256:c00fc7b44d844b6da22861ec24af43968a5200eac4ec607b4725d585165d6b49

ENV LANG=C.UTF-8
WORKDIR /tests

COPY test.sh test_outputs.py cases.json /tests/
COPY gold/ /tests/gold/
RUN chmod 0700 /tests /tests/test.sh
