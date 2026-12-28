# Installation guide

From an empty server to a working portal, in about 20 minutes. Commands that begin with `sudo` ask for your own password on the server.

Every release is tried on a new, empty server that follows these steps with a real MonetDB. See [Installation](https://github.com/XtreamData/monetdb-web-admin/actions/workflows/install.yml) for the latest result.

## Before you begin

| You need | Why |
|---|---|
| Ubuntu 24.04 with `sudo` | The scripts are tested there. Other systems are not supported yet |
| 4 GB of memory or more, 2 processor cores | MonetDB itself uses what it gets |
| A disk with room for your data | MonetDB often needs as much again for temporary files |
| Access to the internet from the server | For MonetDB, the portal and its Python packages |
| `git`, `curl` and `wget` | `sudo apt-get install -y git curl wget` |

The portal must run on the same server as MonetDB. In the examples the server is called `db01`.

## 1. Install MonetDB

*Do you have MonetDB already? Go to [Use a MonetDB that is there already](#use-a-monetdb-that-is-there-already).*

```bash
git clone https://github.com/XtreamData/monetdb-web-admin ~/monetdb-web-admin
cd ~/monetdb-web-admin
```

Then choose one:

| Your data goes | Run |
|---|---|
| On a disk of its own, mounted at `/mnt/data` | `sudo bash scripts/install_monetdb.sh` |
| On a disk of its own, mounted somewhere else | `sudo DATA_MOUNT=/srv BASE=/srv/monetdb bash scripts/install_monetdb.sh` |
| On the only disk of the server | `sudo DATA_MOUNT=/ BASE=/srv/monetdb bash scripts/install_monetdb.sh` |

This installs MonetDB from its own packages, starts it now and at every boot, and keeps it closed to the network.

## 2. Create the databases

```bash
bash scripts/create_databases.sh
```

It asks for a new password for MonetDB's administrator, the user `monetdb`. Keep this password safe: nobody can read it back. It makes two databases:

- `webadmin` holds the history and settings of the portal.
- `testdb` is for practice. Each new version of the portal is tried there first.

## 3. Install the portal

```bash
sudo bash scripts/deploy.sh
```

It asks for the name and password of the first Admin. At the end it shows the addresses of the portal, such as `https://db01:8443`.

If the server has a firewall, open the port. With `ufw`: `sudo ufw allow 8443/tcp`.

**Another name or port?** Change `WEBADMIN_HOSTS` or `WEBADMIN_PORT` in `/etc/monetdb-webadmin/settings.env`, and run `sudo bash scripts/deploy.sh` again. People can use only the names in that list. New names also give a new certificate.

## 4. Trust the certificate

The portal signs its own certificate, so browsers warn until they trust it. Copy the file `ca.crt` to your computer:

```bash
scp you@your-server:/etc/monetdb-webadmin/tls/ca.crt .
```

- **Windows:** double-click the file, then *Install Certificate*, *Current User*, *Place all certificates in the following store*, *Trusted Root Certification Authorities*.
- **macOS:** open the file in Keychain Access, and set it to *Always Trust*.
- **Firefox:** *Settings*, *Privacy & Security*, *View Certificates*, *Authorities*, *Import*.

This certificate can only vouch for the names of the portal, not for other websites.

## 5. Turn on queries and sessions

Do this for each database that you want to see, except `webadmin`. It asks once for the password of the user `monetdb` in that database, and does not keep it.

```bash
sudo bash /opt/monetdb-web-admin/scripts/enable_monitoring.sh testdb
```

Then, in the portal, open **Settings** and turn on Query History for the same database.

## 6. Check that it works

- **Overview** shows your databases as running.
- **Sessions and Queries** shows at least the sessions of others when somebody is connected.
- **Settings** shows no warnings that you did not expect.
- **About** shows the versions.

For some activity to look at, run `sudo /opt/monetdb-web-admin/venv/bin/python /opt/monetdb-web-admin/tests/load_test.py`. It uses only `testdb`.

You can now delete the folder `~/monetdb-web-admin`. The portal lives in `/opt/monetdb-web-admin`.

## If people reach the portal from the internet

The portal is made for your own network. An Admin can make database users, and so reach all data. If you open the portal to the internet, put another check in front of it, such as a VPN or a sign-in service with a second factor. A password alone is not enough.

## Use a MonetDB that is there already

The portal needs MonetDB Dec2025 (11.55) from MonetDB's own Ubuntu packages, with the service `monetdbd` and the group `monetdb`. It does not work with MonetDB in a container.

1. Make sure that no database is called `webadmin` or `testdb`. The script stops if there is one, and changes nothing.
2. Join the group with `sudo usermod -aG monetdb $USER`, and sign in to the server again.
3. Go on with [step 2](#2-create-the-databases). Your own databases are not changed.
4. In [step 5](#5-turn-on-queries-and-sessions), give the names of your own databases too. That makes one login in each of them, `webadmin_helper`. Never delete this login, see [why](architecture.md#users-roles-and-rights-of-a-database).

## Update

| To update | Run on the server |
|---|---|
| The portal | `sudo bash /opt/monetdb-web-admin/scripts/deploy.sh` |
| MonetDB | `sudo apt-get update && sudo apt-get upgrade`, then restart each database in the portal. The page About shows which ones still run the older version |

- **The portal keeps its history.** A new version may add tables to `webadmin`. Such changes are numbered files in [`sql/`](../sql). They are applied in order, each one completely or not at all, and never twice.
- **It is tried first.** If the new version does not work in `testdb`, the installer stops, and the version that you have keeps running.
- **Go back** with the number of a version, such as `sudo bash /opt/monetdb-web-admin/scripts/deploy.sh 0.19.1`. `deploy.sh list` shows them all. An older version ignores tables that it does not know. Without a number you return to the newest one.
- **Before you update MonetDB** to a new major version, make a snapshot of each database, and copy it to another machine. MonetDB changes the files of a database when a newer version starts it, and there is no way back.

## Keep copies

To set up the portal again after a broken disk, you need:

| What | How |
|---|---|
| The database `webadmin` | `sudo -u monetdb monetdb snapshot create webadmin`. Copy the file from the snapshot folder to another machine |
| The folder `/etc/monetdb-webadmin` | It holds passwords and the key of the certificate, so keep the copy as safe as those |

Your own databases need copies too. The portal cannot make them on a schedule yet, see the [roadmap](ROADMAP.md).

## Remove the portal

Your databases stay as they are.

```bash
sudo systemctl disable --now monetdb-webadmin monetdb-webadmin-helper
sudo rm -r /etc/systemd/system/monetdb-webadmin.service /etc/systemd/system/monetdb-webadmin-helper.service /opt/monetdb-web-admin /etc/monetdb-webadmin
sudo systemctl daemon-reload
```

This also removes the portal's passwords. The databases `webadmin` and `testdb` are still there. Delete them with `monetdb` if you do not need the history.

**Leave the login `webadmin_helper` in your databases** if you made database users in the portal: MonetDB would delete those users together with it. Without the portal nobody knows its password.

## When something goes wrong

| What you see | What to do |
|---|---|
| `Stopped: line … of deploy.sh failed` | Read the lines above it. The earlier version keeps running. Run the script again after you solve the problem |
| The browser cannot find the portal | Look at `sudo systemctl status monetdb-webadmin`, the firewall, and whether you use a name from `WEBADMIN_HOSTS` |
| `Invalid host header` | The name in the address is not in `WEBADMIN_HOSTS` |
| `This request did not come from the portal` | Something between the browser and the portal changes the address. Behind a proxy, keep the `Host` header as the browser sent it, and use HTTPS |
| Monitoring is not set up for a database | Do [step 5](#5-turn-on-queries-and-sessions) for it |
| Nobody can sign in | `cd /opt/monetdb-web-admin/app && sudo -u webadmin ../venv/bin/python manage.py reset-password NAME`, then `sudo systemctl restart monetdb-webadmin` |
| Something else | `sudo journalctl -u monetdb-webadmin -u monetdb-webadmin-helper -n 100` |

After an update, the server log of MonetDB shows a few errors in `testdb`. They come from the tests of the installer, and are expected.
