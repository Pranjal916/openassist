"""Backup: what the owner can put in a mounted folder, and what the console checks before a restore.

`seal.py` is the sealed file (openssl-compatible, so `deploy/restore.sh` opens it), `archive.py` names and the
member rule, `backup.py`/`restore.py` backup and staging, `folder.py`/`volumes.py` the folder and volumes.
The restore itself runs with the stack down (`deploy/restore.sh`), never here."""

__all__ = ["archive", "backup", "folder", "restore", "seal", "volumes"]
