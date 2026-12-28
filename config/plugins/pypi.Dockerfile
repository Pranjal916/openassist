# THE PYPI TEMPLATE: these bytes are the whole Dockerfile of every pypi image the rooms broker builds, whatever was asked
# (`core/rooms/app/images.py`, held by `tests/rooms/test_build.py`). Nothing is spliced into it. The base arrives as a build
# argument from `bases.json` (a digest-pinned `python:3.13-slim`), and the closure is the `lock` file beside this one in the build
# context: `uv pip compile --generate-hashes` wrote it in a room that reaches the registry's hosts alone, and the broker has
# checked that it names nothing else.
#
# THE CLOSURE IS A FUNCTION OF THE LOCK AND THE BASE. `--require-hashes` refuses any file whose sha256 the lock does not list,
# `--only-binary :all:` runs no sdist build (so no package code runs at build time), `--no-deps` lets pip add nothing the lock
# does not name, and `--no-compile` writes no bytecode (a .pyc embeds its source's mtime, and a room's root is read-only).
#
# ONE STAGE: a second stage leaves the first behind as an untagged image on the engine, a copy of the closure that no tag names.
# No ENTRYPOINT, CMD or USER: the broker names the command and the uid. The closure is at /mcp, on PYTHONPATH, and the lock it
# was installed from stays at /lock.
ARG BASE
FROM ${BASE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/mcp
COPY lock /lock
RUN pip install --no-cache-dir --no-compile --disable-pip-version-check --root-user-action=ignore --only-binary :all: --require-hashes --no-deps --target /mcp -r /lock
# No setuid or setgid file anywhere in the image (a room runs under no_new_privileges; the image offers it nothing to try).
RUN find / -xdev \( -perm -4000 -o -perm -2000 \) -exec chmod ug-s {} +
