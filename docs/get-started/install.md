---
title: Install
description: Install OpenAssist with Docker: requirements, three commands, and what to know on Linux.
---

# Install

OpenAssist runs on your own machine with Docker. It is a pre-release, walked on a clean Linux VM and not tried on
Windows or macOS.

## You need

- Docker with Compose 2.20+, `git` and `python3`
- 4 GiB of Docker memory (6 is comfortable)
- 4 GiB of free disk (10 is comfortable, plus any local model)
- port 8080 free

## Install

```sh
git clone https://github.com/selfhosted-agents/openassist.git && cd openassist
./install.sh
./install.sh doctor
```

Open <http://127.0.0.1:8080>, make the account, add a model in Settings.

## On Linux

- **Docker Engine:** `./install.sh` writes the socket's group to `.env`. By hand:
  `echo "OPENASSIST_DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env`.
- **Ollama:** give its service `OLLAMA_HOST=<host address install.sh printed>:11434` (the CLI needs it too; every
  container here can then reach it, the network cannot) and `OLLAMA_CONTEXT_LENGTH=32768`.

## Stop, back up, update

!!! danger "Never add `-v` to `docker compose down`"

    `docker compose down` stops it. With `-v` it deletes the vault and its only key.

- Back up: `OPENASSIST_PROJECT=openassist make backup < passphrase.txt` saves the vault and your notes, encrypted.
  A restore has not been tried live.
- Update: `git pull && ./install.sh`.

## Next

- [Start here](../manual/start-here.md): what the product is and its screens.
- [Operating](../operating.md): backup, upgrade and recovery, day to day.
- [Security](../security.md): what a fooled model can and cannot reach.
