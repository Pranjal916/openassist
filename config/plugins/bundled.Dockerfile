# THE BUNDLED TEMPLATE: the pypi template's bytes, and one more line. A bundled plugin is first-party source the product ships in its own tree
# (`plugins/<name>/<package>`, read by the broker itself and sent in the build context as `src/`), so nothing of it is fetched from an index and its
# name resolves against none. Only its dependencies are: the `lock` beside this file is what `uv pip compile --generate-hashes` wrote for their pins
# in the lock room, checked to name the registry's hosts alone, and installed exactly as the pypi template installs one. The source is copied after the
# install, into the same closure at /mcp, so the closure's tree hash covers it: one edit of it is another pin. Read `pypi.Dockerfile` for the walls.
ARG BASE
FROM ${BASE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/mcp
COPY lock /lock
RUN pip install --no-cache-dir --no-compile --disable-pip-version-check --root-user-action=ignore --only-binary :all: --require-hashes --no-deps --target /mcp -r /lock
COPY src /mcp
# No setuid or setgid file anywhere in the image (a room runs under no_new_privileges; the image offers it nothing to try).
RUN find / -xdev \( -perm -4000 -o -perm -2000 \) -exec chmod ug-s {} +
