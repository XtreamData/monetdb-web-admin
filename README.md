# MonetDB Web Admin

A web portal to monitor and manage [MonetDB](https://www.monetdb.org) databases: queries, sessions, system resources, storage, backups and settings.

**Status: early development.** People can sign in from any browser on your network and look at the server and its databases. Managing databases comes next.

![Overview screen with sample data](docs/images/portal-overview.png)

## What works now

- **Overview:** what needs attention, key figures and the state of each database
- **System resources:** CPU, I/O wait, memory and disk over 1 hour, 24 hours or 7 days
- **Databases:** state, starts, crashes, process, threads and memory

- **Sign-in with two roles:** Admin (DBA) can look and act, Viewer (DevOps) can only look
- **Users, audit log and settings,** for Admins

What comes next is in the [roadmap](docs/ROADMAP.md).

## Install

Tested with MonetDB Dec2025 (11.55) on Ubuntu 24.04.

**1. MonetDB** (skip this if you have it). Data and snapshots go on a separately mounted disk, `/mnt/data` by default.

```bash
git clone https://github.com/XtreamData/monetdb-web-admin ~/monetdb-web-admin
cd ~/monetdb-web-admin
sudo bash scripts/install_monetdb.sh
```

**2. The databases.** This creates `webadmin` for the portal's history and `testdb` to practise on. You choose the administrator password.

```bash
bash scripts/create_databases.sh
```

**3. The portal**

```bash
bash scripts/deploy.sh
```

It sets up HTTPS, asks you to create the first Admin, starts the portal and shows its addresses. Port 8443 must be reachable from your network. MonetDB itself stays closed to the network.

**4. Trust the certificate.** The portal signs its own certificate, so browsers warn about it until they trust it. Copy `~/.config/monetdb-webadmin/tls/ca.crt` from the server and add it to the trusted root certificates of each computer. It can only vouch for this portal's names, not for other websites.

On Windows, double-click the file, then choose *Install Certificate*, *Current User*, *Place all certificates in the following store* and *Trusted Root Certification Authorities*. Firefox may need it added in its own settings.

## Update, go back, help

| To | Run on the server |
|---|---|
| Update to the newest version, and renew the certificate if it ends within 30 days | `bash scripts/deploy.sh` |
| Go back to an older version | `bash scripts/deploy.sh VERSION` |
| Set a new password for someone who is locked out | `cd app && ../venv/bin/python manage.py reset-password NAME`, then `systemctl --user restart monetdb-webadmin` |
| Read the portal's messages | `journalctl --user -u monetdb-webadmin` |

Names, port and folders are in `~/.config/monetdb-webadmin/settings.env`. Run `deploy.sh` after a change.

## What is where

| Folder | Contents |
|---|---|
| `app/` | The portal: backend in Python, screens in plain JavaScript |
| `sql/` | Tables of the history database |
| `scripts/` | Installation and project scripts |
| `deploy/` | Service definition |
| `tests/` | Tests: `python -m unittest discover tests` (packages in `requirements-dev.txt`) |
| `design/` | Source of the screen mock-up |
| `docs/` | [Architecture](docs/architecture.md), [decisions](docs/decisions.md), [screens](docs/screens.md) and [roadmap](docs/ROADMAP.md) |

## Licence

[Mozilla Public License 2.0](LICENSE), the same as MonetDB. This project is not part of or endorsed by the MonetDB Foundation.
