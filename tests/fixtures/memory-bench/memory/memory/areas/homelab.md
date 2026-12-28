---
title: Homelab
question: What runs in Mara's homelab and how is it kept up?
aliases: [nas, server, network, backups, router]
as_of: 2026-11-08
volatility: fast
---
What is currently true about homelab.

## Claims
- ~~The NAS is a Synology DS220 with two 4 terabyte drives — [own] curation, from memory/2025-03-15.md, 2025-03-15~~ superseded 2026-05-30 (replaced by a newer claim)
- ~~The router was an Asus RT-AX86U — [own] curation, from memory/2025-03-15.md, 2025-03-15~~ superseded 2026-09-20 (replaced by a newer claim)
- ~~The offsite backup went to Google Drive — [own] curation, from memory/2025-03-15.md, 2025-03-15~~ superseded 2026-05-30 (replaced by a newer claim)
- The VPN was OpenVPN with a static key — [own] curation, from memory/2025-03-15.md, 2025-03-15
- ~~The old NAS password is written on the sticky note in the study — [own] curation, from memory/2025-03-15.md, 2025-03-15~~ superseded 2026-05-30 (forgotten by the owner)
- The Tailscale subscription renews in February — [own] curation, from memory/2026-01-04.md, 2026-01-04
- Only Mara and Theo have admin access to the Proxmox host — [own] curation, from memory/2026-01-10.md, 2026-01-10
- The Raspberry Pi in the garage reads the temperature sensors — [own] curation, from memory/2026-01-18.md, 2026-01-18
- The router is a Ubiquiti Dream Machine in the hall cupboard — [own] curation, from memory/2026-02-03.md, 2026-02-03
- The spare 4 terabyte drive is in the desk drawer — [own] curation, from memory/2026-02-03.md, 2026-02-03
- The media VLAN is 10.0.30.0 slash 24 and blocked from the internet — [own] curation, from memory/2026-02-03.md, 2026-02-03
- The Proxmox host runs 12 containers and 2 virtual machines — [own] curation, from memory/2026-02-04.md, 2026-02-04
- The UPS battery needs replacing before January — [own] curation, from memory/2026-02-04.md, 2026-02-04
- The study also holds the server rack and the UPS — [own] curation, from memory/2026-02-25.md, 2026-02-25
- Domain and hosting for the homelab cost 9 dollars a month — [own] curation, from memory/2026-03-05.md, 2026-03-05
- The UPS keeps the NAS alive for about 25 minutes — [own] curation, from memory/2026-03-18.md, 2026-03-18
- Spare parts for the rack are kept in the grey crate in the study — [own] curation, from memory/2026-04-23.md, 2026-04-23
- The Grafana dashboard for the server rack is on port 3000 — [own] curation, from memory/2026-05-22.md, 2026-05-22
- The wireless network for guests is called vault-guest — [own] curation, from memory/2026-05-23.md, 2026-05-23
- The NAS is a Synology DS923+ with four 8 terabyte drives — [own] curation, from memory/2026-05-30.md, 2026-05-30
- The offsite backup goes to a Backblaze bucket every Sunday night — [own] curation, from memory/2026-05-30.md, 2026-05-30
- ~~The test VM named scratch-04 can be deleted — [own] curation, from memory/2026-05-30.md, 2026-05-30~~ superseded 2026-08-19 (forgotten by the owner)
- ~~The camera over the garage uses the default admin login — [own] curation, from memory/2026-05-30.md, 2026-05-30~~ superseded 2026-08-19 (forgotten by the owner)
- The NAS firmware was updated to the spring release — [own] curation, from memory/2026-05-30.md, 2026-05-30
- The Raspberry Pi in the garage was set up with the sensor board — [own] curation, from memory/2026-05-30.md, 2026-05-30
- Theo helped Mara set up the Proxmox host over a weekend — [own] curation, from memory/2026-05-30.md, 2026-05-30
- Home Assistant runs in a container and controls the lights and heating — [own] curation, from memory/2026-06-02.md, 2026-06-02
- Backups run every night at 02:30 to the NAS — [own] curation, from memory/2026-06-03.md, 2026-06-03
- The server packages were last updated on the 2nd of November — [own] curation, from memory/2026-06-16.md, 2026-06-16
- The NAS shares its media folders on the VLAN called media — [own] curation, from memory/2026-06-16.md, 2026-06-16
- The domain name renews each November at 14 dollars — [own] curation, from memory/2026-06-19.md, 2026-06-19
- The offsite backup subscription is billed to the joint account — [own] curation, from memory/2026-06-24.md, 2026-06-24
- The switch in the study is a 16 port gigabit unit — [own] curation, from memory/2026-07-06.md, 2026-07-06
- The Plex server lives on the NAS and streams to the living room TV — [own] curation, from memory/2026-07-09.md, 2026-07-09
- The server rack costs about 22 dollars a month in electricity — [own] curation, from memory/2026-07-11.md, 2026-07-11
- The Pi-hole blocklist is updated every Saturday — [own] curation, from memory/2026-07-12.md, 2026-07-12
- The NAS is a Synology DS923+ named vault — [own] curation, from memory/2026-07-23.md, 2026-07-23
- The nightly NAS snapshot is kept for 14 days — [own] curation, from memory/2026-08-01.md, 2026-08-01
- The Plex Pass licence expires in August 2027 — [own] curation, from memory/2026-08-15.md, 2026-08-15
- The NAS has 11 terabytes of storage left — [own] curation, from memory/2026-08-17.md, 2026-08-17
- The Uptime Kuma dashboard listens on port 3001 — [own] curation, from memory/2026-08-25.md, 2026-08-25
- The firewall rule for SSH is limited to the VPN subnet — [own] curation, from memory/2026-08-26.md, 2026-08-26
- The router is now a Ubiquiti Dream Machine — [own] curation, from memory/2026-09-20.md, 2026-09-20
- The VPN is WireGuard and the key rotates every 90 days — [own] curation, from memory/2026-09-20.md, 2026-09-20
- The Raspberry Pi in the garage was reflashed with the new sensor image — [own] curation, from memory/2026-10-19.md, 2026-10-19
- The NAS firmware was updated and the volume was scrubbed — [own] curation, from memory/2026-11-03.md, 2026-11-03
