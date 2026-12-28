# MonetDB Web Admin

A web portal to monitor and manage [MonetDB](https://www.monetdb.org) databases: queries, sessions, system resources, storage, backups and settings.

**Status: prototype.** It is not a finished product and comes without any warranty. People can sign in from any browser on your network and look at the server and its databases. The portal cannot read or change the data in your tables, see [the safety net](docs/architecture.md#the-safety-net). More detailed logging for a limited time comes next.

![Overview screen with sample data](docs/images/portal-overview.png)

## What works now

- **Overview:** what needs attention, the state of each database, and CPU, I/O wait, memory and disk over 1 hour, 24 hours or 7 days
- **Alerts:** long queries, little disk space, a disk that fills up quickly, full memory and crashed databases. An Admin sets the limits, and can have alerts sent by email
- **Server Log:** what MonetDB itself writes, with filters, for Admins
- **Sessions and Queries:** what runs and who is connected. Admins can pause, resume and stop a query
- **Query History:** ended queries with their session, client and error message, and how many queries, sessions and failures there were over time, all with the same filters. An Admin turns it on and chooses how long to keep it, 90 days by default
- **Databases:** state, starts, crashes and memory of each database. Admins can start and stop a database, turn maintenance mode on and off, and change its settings, such as the memory limit. They can also create a database, kill one that does not stop, and delete one after a snapshot was made
- **Storage:** the largest tables, their columns, and how they grow. Measured once a day
- **Maintenance:** Admins can update statistics and clean up texts, for one table or a whole database, now or on a schedule
- **MonetDB Server:** Admins can see the settings of the whole server, with a warning for risky ones

- **Sign-in with two roles:** Admin (DBA) can look and act, Viewer (DevOps) can only look
- **Database Users:** Admins can manage the users, roles, schemas and rights of a database, also for tables that are made later
- **Portal users, audit log and settings,** for Admins
- **Detailed Logging:** Admins can turn on MonetDB's own detailed logging in one database, for one hour at most
- **About:** versions and details of the portal, MonetDB, the server and each database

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
sudo bash scripts/deploy.sh
```

It installs the portal in `/opt/monetdb-web-admin`, sets up HTTPS, asks you to create the first Admin, starts the portal and shows its addresses. Port 8443 must be reachable from your network. MonetDB itself stays closed to the network.

**4. Trust the certificate.** The portal signs its own certificate, so browsers warn about it until they trust it. Copy `/etc/monetdb-webadmin/tls/ca.crt` from the server and add it to the trusted root certificates of each computer. It can only vouch for this portal's names, not for other websites.

On Windows, double-click the file, then choose *Install Certificate*, *Current User*, *Place all certificates in the following store* and *Trusted Root Certification Authorities*. Firefox may need it added in its own settings.

**5. Turn on queries and sessions** for each database you want to see. It asks for MonetDB's administrator password once and does not keep it.

```bash
sudo bash /opt/monetdb-web-admin/scripts/enable_monitoring.sh testdb
```

## Update, go back, help

| To | Run on the server |
|---|---|
| Update to the newest version, and renew the certificate if it ends within 30 days | `sudo bash /opt/monetdb-web-admin/scripts/deploy.sh` |
| Go back to an older version, from 0.3.0 on | `sudo bash /opt/monetdb-web-admin/scripts/deploy.sh 0.11.0`. Return to the newest one with the same command without a number |
| See all versions | `sudo bash /opt/monetdb-web-admin/scripts/deploy.sh list` |
| Set a new password for someone who is locked out | `cd /opt/monetdb-web-admin/app && sudo -u webadmin ../venv/bin/python manage.py reset-password NAME`, then `sudo systemctl restart monetdb-webadmin` |
| Set the password of the mail server | `sudo bash scripts/mail_password.sh` |
| Read the portal's messages | `sudo journalctl -u monetdb-webadmin -u monetdb-webadmin-helper` |

Names, port and folders are in `/etc/monetdb-webadmin/settings.env`. Run `deploy.sh` after a change.

## What is where

| Folder | Contents |
|---|---|
| `app/` | The portal: backend in Python, screens in plain JavaScript |
| `helper/` | The only part with administrator rights in MonetDB, limited to a fixed list of actions |
| `sql/` | Tables of the history database |
| `scripts/` | Installation and project scripts |
| `deploy/` | Service definitions |
| `tests/` | `load_test.py` runs many queries in `testdb`, to try the screens. Tests: `python -m unittest discover tests` (packages in `requirements-dev.txt`) |
| `design/` | Source of the screen mock-up |
| `docs/` | [Architecture](docs/architecture.md), [decisions](docs/decisions.md), [screens](docs/screens.md) and [roadmap](docs/ROADMAP.md) |

## Licence

[Mozilla Public License 2.0](LICENSE), the same as MonetDB. This project is not part of or endorsed by the MonetDB Foundation. The MonetDB name and logo belong to MonetDB and are not covered by this licence.
