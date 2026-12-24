# MonetDB Web Admin

A web portal to monitor and manage [MonetDB](https://www.monetdb.org) databases: queries, sessions, system resources, storage, backups and settings.

**Status: early development.** The first read-only screens work. There is no sign-in yet, so the portal answers only on the server it runs on.

![Overview screen with sample data](docs/images/portal-overview.png)

## What works now

- **Overview:** what needs attention, key figures and the state of each database
- **System resources:** CPU, I/O wait, memory and disk over 1 hour, 24 hours or 7 days
- **Databases:** state, starts, crashes, process, threads and memory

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
sudo apt install python3-venv
python3 -m venv venv
venv/bin/pip install -r app/requirements.txt
mkdir -p ~/.config/systemd/user
cp deploy/monetdb-webadmin.service ~/.config/systemd/user/
echo 'WEBADMIN_DBFARM=/mnt/data/monetdb/monetdb5/dbfarm' >> ~/.config/monetdb-webadmin/settings.env
echo 'WEBADMIN_DATA_DIR=/mnt/data' >> ~/.config/monetdb-webadmin/settings.env
systemctl --user daemon-reload
systemctl --user enable --now monetdb-webadmin
sudo loginctl enable-linger "$USER"
```

**4. Open it** from your own computer through SSH, then go to <http://localhost:8090>:

```bash
ssh -L 8090:localhost:8090 you@your-server
```

## What is where

| Folder | Contents |
|---|---|
| `app/` | The portal: backend in Python, screens in plain JavaScript |
| `sql/` | Tables of the history database |
| `scripts/` | Installation and project scripts |
| `deploy/` | Service definition |
| `tests/` | Tests: `python -m unittest discover tests` |
| `design/` | Source of the screen mock-up |
| `docs/` | [Architecture](docs/architecture.md), [decisions](docs/decisions.md), [screens](docs/screens.md) and [roadmap](docs/ROADMAP.md) |

## Licence

Not decided yet, see [the open question](https://github.com/XtreamData/monetdb-web-admin/issues?q=label%3Aquestion). This project is not part of or endorsed by the MonetDB Foundation.
