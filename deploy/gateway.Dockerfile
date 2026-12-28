# The MCP/egress gateway (DESIGN C8, M1).
#
# Every tool call the agent makes is authorised in this process, so the image is as
# small as a thing can be: a statically linked Go binary on `scratch`. No shell, no
# package manager, no libc — nothing for a compromised tool call to pivot into, and
# nothing with a CVE feed to chase. The binary health-checks itself (`-healthcheck`)
# precisely because there is no curl in here to do it.
#
# The gateway and the edge use the standard library and ONE pinned third-party module, the shell parser
# `mvdan.cc/sh/v3` (BSD-3-Clause; config/vendors.json). `go mod download` fetches exactly the version and hashes
# go.mod and go.sum name, and the build then runs with the module cache and no further network.

# Pinned by digest (rt-32): a moved tag cannot change what this builds. The digest is the tag's
# multi-arch index, read with `docker buildx imagetools inspect`; a bump is a reviewed PR.
# Keep the tag golang:1.26.10-alpine at or above the `go` line of gateway/go.mod: the image sets GOTOOLCHAIN=local, so an
# older image fails the build instead of fetching the toolchain.
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
WORKDIR /src/gateway
COPY gateway/go.mod gateway/go.sum ./
RUN go mod download
# THE WHOLE TREE, not `gateway/*.go`. The gateway became `cmd/gateway` plus six `internal/`
# packages, and a glob that reaches one directory deep would have copied only go.mod and
# then failed at `go build` — the good version of this, since the alternative shape (a
# COPY that silently succeeds with a subset) builds an image enforcing a policy engine
# missing half its rules.
COPY gateway/ ./
# CGO off => a truly static binary, which is what makes `scratch` viable. The build target
# is the one main package; `./...` cannot be given an `-o` file once the module has more
# than one package in it.
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/gateway ./cmd/gateway && \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/edge ./cmd/edge

FROM scratch
COPY --from=build /out/gateway /app/gateway
# The edge, the second binary: the one process that touches the open web (compose runs it as its own service).
COPY --from=build /out/edge /app/edge

# THE ROOT CERTIFICATES, because the fetch arm is this process's job. `scratch` has no
# /etc/ssl, and Go's crypto/x509 finds no system pool there — so every HTTPS fetch the
# gateway performs fails `x509: certificate signed by unknown authority`, which reads
# exactly like a policy refusal and is not one. Copied from the build stage's alpine,
# which is where `ca-certificates` already is.
COPY --from=build /etc/ssl/cert.pem /etc/ssl/cert.pem

# THE POLICY, because the gateway refuses to start without it and this image had no copy.
# `LoadPolicy` is fatal on a missing base file, and the base defaults to
# ./config/policy.json — which resolves inside the image and does not exist. It worked
# until now only because compose bind-mounted ./config over it, and R6 retires bind
# mounts: a named `policy` volume holds the runtime-writable OVERLAY, never the base
# rails, which ship with the binary that enforces them and are read-only by construction.
COPY config/policy.json /app/config/policy.json
# THE CONNECTOR MANIFESTS BESIDE IT: `LoadPolicy` reads `connectors/` next to the policy file, and the
# shipped `scopes` name a connector that must load with a read host, so a policy without them does not
# start (tests/deploy/test_gateway_image_policy.py lays the image out from these COPY lines and loads it).
COPY config/connectors /app/config/connectors

# NO DIRECTORY AT ANY VOLUME'S MOUNT POINT (/data /memory /policy /audit): Docker copies an
# image's directory onto an EMPTY named volume each time a container is created, which would
# undo the owner `volume-init-*` gave it (`deploy/uids.table`). Docker makes the mount point.

WORKDIR /app

# THE THREE THE LEAVES READ, pinned rather than defaulted. `paths.DataDir()` falls back to
# a RELATIVE ./data, which inside this image resolves against /app and does not exist — so
# the gateway would compute its effective policy over a base with no overlay while core
# merges base+overlay, and the two would disagree about what is enforced forever, with
# nothing failing. Compose restates these; they are here so the image is correct alone.
ENV OPENASSIST_DATA_DIR=/data \
    OPENASSIST_MEMORY_DIR=/memory \
    OPENASSIST_POLICY_PATH=/app/config/policy.json \
    OPENASSIST_POLICY_OVERLAY=/policy/policy-overlay.json \
    OPENASSIST_AUDIT_DIR=/audit
# Non-root default. There is no /etc/passwd in scratch, so this is a bare uid — which is all
# the kernel needs. Compose runs it as the sentinel's own uid (`deploy/uids.table`).
USER 65532:65532
EXPOSE 8788
ENTRYPOINT ["/app/gateway"]
