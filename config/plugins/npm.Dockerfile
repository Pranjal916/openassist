# THE NPM TEMPLATE: these bytes are the whole Dockerfile of every npm image the rooms broker builds, whatever was asked
# (`core/rooms/app/images.py`, held by `tests/rooms/test_build.py`). Nothing is spliced into it. The base arrives as a build
# argument from `bases.json` (a digest-pinned `node:24-slim`); `package.json` is made from the request's pins and
# `package-lock.json` is the lock rebuilt from what `core/rooms/domain/npmlock.py` checked, both files of the build context: the
# lock room wrote the lock in a room that reaches the registry's host alone, and the broker has checked that it names nothing else.
#
# THE CLOSURE IS A FUNCTION OF THE LOCK AND THE BASE. `npm ci` installs the lock's tree and checks every tarball against the
# lock's sha512; `--ignore-scripts` runs no package code at build time; `--no-bin-links` leaves no symlink in `node_modules`, since
# a closure's tree hash covers files and directories only. The npm cache goes in the same layer that fills it and is removed there.
#
# `NODE_USE_ENV_PROXY=1` is for the ROOM: Node's own fetch reads `HTTPS_PROXY` only when it is set, and a room has no route but
# its proxy. It stays in the image's environment.
#
# ONE STAGE: a second stage leaves the first behind as an untagged image on the engine. No ENTRYPOINT, CMD or USER: the broker
# names the command and the uid. The closure is at /mcp (its `node_modules`, with the two files it was installed from).
ARG BASE
FROM ${BASE}
ENV NODE_USE_ENV_PROXY=1
WORKDIR /mcp
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-bin-links --no-audit --no-fund --no-update-notifier --cache /tmp/npm-cache && rm -rf /tmp/npm-cache
# No setuid or setgid file anywhere in the image (a room runs under no_new_privileges; the image offers it nothing to try).
RUN find / -xdev \( -perm -4000 -o -perm -2000 \) -exec chmod ug-s {} +
