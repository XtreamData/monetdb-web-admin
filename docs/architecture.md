# Architecture

Every client enters MonetDB through one daemon, `monetdbd`, which passes it to the right database. Each database is its own server process (`mserver5`) with its own files. MonetDB has no web API, so the portal has a backend of its own.

```mermaid
flowchart LR
  apps["Applications and BI tools<br>JDBC, ODBC, Python"]
  cli["mclient, msqldump"]
  browser["Portal in the browser"]
  subgraph server["Linux server"]
    backend["Portal backend<br>account: webadmin"]
    helper["Helper, fixed list of actions<br>account: webadmin-helper"]
    daemon["monetdbd<br>port 50000"]
    a["mserver5<br>your databases"]
    w["mserver5<br>webadmin: portal history"]
    fa[("Files")]
    fw[("Files")]
    os["Operating system<br>CPU, memory, disk"]
  end
  apps -->|SQL| daemon
  cli -->|SQL| daemon
  browser -->|HTTPS| backend
  backend -->|"SQL, own history only"| daemon
  backend --> os
  backend -->|"see queries, stop a query"| helper
  helper -->|"administrator login"| daemon
  daemon --> a
  daemon --> w
  a <--> fa
  w <--> fw
```

## The safety net

The portal must see and stop other people's queries, but must never read or change the data in their tables. MonetDB cannot give a login the first without the second: its `sysadmin` role allows everything, and it has no read-only transactions. So the powerful login is kept away from the portal.

1. **A separate helper holds the login.** The portal can ask it for a few things only: database status, the list of queries and sessions, to pause, resume or stop one query, and to use MonetDB's own log of finished queries (turn on, read, empty, turn off). It can start and stop a database, turn its maintenance mode on and off, and change six of its settings, but never of `webadmin`. It can also create a database, kill one, and delete one after it made a snapshot. It reads the settings of the MonetDB server, without the passphrase, and cannot change them. It also reads the names, types, row counts and sizes of tables and columns, but not what is in them. It also reads error messages from MonetDB's server log, for the databases whose queries are collected. It manages the users, roles, schemas and rights of a database. It turns detailed logging on and off. It reads the version and a few limits of a database, and counts its tables, for the page About. It accepts no SQL.
2. **Separate Linux accounts.** The portal runs as `webadmin`, the helper as `webadmin-helper`. The portal cannot read the helper's password, change any program code, or use the `monetdb` command. Nobody can sign in with these accounts.
3. **A test guards the list.** [`tests/test_helper.py`](../tests/test_helper.py) fails if the helper gets a new action or statement. That needs a decision first.
4. **Passwords in query texts are hidden** before they leave the helper. The queries of the portal's own database are never shown. This looks for words such as "password" and cannot recognise every secret.

What it does not cover:

- Stopping a query undoes changes that the query has not committed. That is what stopping is for.
- Someone with root on the server can do anything, with or without the portal.
- Deleting a database removes its data by nature. It has its own safeguards, see [deleting a database](#deleting-a-database). Restoring, planned for milestone 8, needs its own decision.
- An Admin can make a database user, choose its password, and give it rights, up to `sysadmin`. The portal still cannot read a table, but whoever signs in to MonetDB as that user can. So an Admin of the portal must be someone you trust with the data. Every change of a user or a right is in the audit log.

## Query history

- An Admin turns it on per database, in Settings. It is off at first. A minimum duration keeps fast queries out, and failed and stopped queries are always kept.
- Every second the helper looks at MonetDB's list of recent queries and the sessions they belong to. Every 5 seconds it reads MonetDB's query log. Once a minute the portal stores the new queries in `webadmin`. The helper turns the log on again every time, because MonetDB forgets it when a database restarts.
- The helper's own queries use the plan `minimal_pipe`, which has no logging step, so they are not written to MonetDB's log. They cannot be kept out of its list of recent queries, but the portal does not show them.
- **Session:** the log does not hold it, but the list of recent queries does, under the same query number. That list is short, so on a very busy database (roughly 60 to 120 queries per second) the session of some fast queries is unknown. MonetDB uses session numbers again, so the portal counts a session number and its sign-in time together.
- **Client:** MonetDB sees the address itself. Host and application are what the client says about itself, so they can be empty or wrong. All three are unknown for sessions shorter than about a second. MonetDB keeps them only while a session is open.
- **Ended:** MonetDB does not log some statements, such as `CREATE`, `ALTER`, `DROP` and `SET`. They come from the list of recent queries. Whether they succeeded is not known, and their duration is in whole seconds.
- **Failed or stopped:** MonetDB notes the text of a query when it starts, and its times only when it ends well. A query that has ended, with a text but without times, was stopped if MonetDB marked it so, and has failed otherwise. Its duration is rounded to seconds.
- **After a start of the helper:** queries that had ended just before are not judged, because the log may have been off or left out fast queries. A failed query of that moment can be missing.
- **Error message:** comes from MonetDB's server log. The helper asks MonetDB where that is, and follows it. The log has whole seconds and a name per connection, but no session or query number. When a session fails without others failing at that moment, the helper learns its name and recognises it from then on. If several messages are possible, the portal shows them all as "One of these".
- **A message can hold a value from your data,** such as text that is not a number. Everyone who can sign in can read it.
- **Not counted as failed:** queries MonetDB refuses before they start, such as a typing mistake or a missing table. It keeps no record of them.
- The helper empties MonetDB's log after 2,000 rows, because it grows without limit. If you use this log yourself, leave history off for that database.
- Queries that finish while the log is emptied, or just before a database stops, can be missing. At most 5,000 a minute are kept per database: first what failed or was stopped, then the slowest.
- Older queries and alerts are removed once a day, after the period in Settings. The audit log keeps the text of queries that an Admin paused, resumed or stopped.
- MonetDB keeps query texts in lower case, so that is how they are shown.
- Query texts can hold business data. Everyone who can sign in can read them.

## Alerts

- Five rules are checked once a minute: a long query, little free disk space, a disk that fills up quickly, full memory and a crashed database.
- An alert is raised once and ends by itself. It stays open if the portal cannot check it, and goes on after a restart.

### Email

- An Admin enters the mail server, the addresses and what to send in Settings. **Send Test Email** uses what is on the screen, also before it is saved.
- One email when an alert starts and one when it is over. Everything new in the same minute goes in one email. An alert that is over before its email could be sent is left out.
- **The password** is in `/etc/monetdb-webadmin/mail`, which only the account `webadmin` can read. `scripts/mail_password.sh` writes it, together with the name of the mail server. The portal gives the password to that server only, so nobody can get it by entering another server in Settings.
- STARTTLS and TLS check the certificate of the mail server.
- **If sending fails,** the portal tries again after 1, 2, 4 minutes and so on, up to an hour, and Overview shows the problem. After a day it gives up. What waits is only in memory, so a restart of the portal loses it.
- Sending runs beside the readings, so a slow mail server does not hold them up.
- If the server itself is down, the portal is down too and cannot send anything. For that you need a check from another machine.

## Server log

- The helper reads the file backwards, from the newest line, and gives at most about 100 entries at a time. It keeps nothing and never writes.
- Lines that belong together are one entry: MonetDB writes most errors twice, and a starting database writes a dozen lines. The same message within 10 minutes is counted. The original lines are under each entry, at most 12 of them.
- **Routine lines** are left out unless an Admin asks for everything. The portal itself causes most of them, by reading the state every 15 seconds.
- A line with a word such as "password" is cut off at its first quoted value. This cannot recognise every secret.
- Only the current file is read, not older ones that `logrotate` has put away.
- They never act by themselves. An Admin decides whether to stop a query.
- MonetDB's memory limit does not cover temporary files. One heavy query can write tens of GB to the data disk, which is why the rule for fast growth exists.

## Sign-in and roles

- Passwords are stored as scrypt hashes. New people get a temporary password that they must change.
- After 5 wrong passwords for one name, or 20 from one address, sign-in waits 10 minutes.
- A session ends after 2 hours without use, or after 12 hours. Restarting the portal signs everyone out.
- The backend looks up the role on every request, so a change works at once. A test tries every action as a Viewer.
- Sign-ins, refused actions and changes go to the audit log. If MonetDB is down, entries wait in memory.
- The portal refuses to open to the network without HTTPS, and answers only to its own names.

## How readings are kept

1. Every 15 seconds the backend reads the host (`/proc`) and the state of the databases, through the helper.
2. Once a minute it writes the readings to `webadmin` in one transaction, because MonetDB prefers a few large writes.
3. If MonetDB is down, readings wait in memory for up to a day. They are lost if the backend stops in that time.

The tables are in [`sql`](../sql). `manage.py migrate` applies new files in order. Times are UTC. Passwords are never stored there.

## Users, roles and rights of a database

Only Admins see the page Database Users. An Admin chooses a database first, because in MonetDB every database has its own users, roles and rights. Never `webadmin`.

**How MonetDB works here**

- **A right belongs to a user or a role.** Rights on tables: Read (`SELECT`), Insert, Update, Delete, Truncate. On functions and procedures: Execute. There is no right for a whole schema.
- **Only one role counts at a time:** the default role at sign-in, or another one after `SET ROLE`. A user's own rights count too. A role cannot have a role.
- **The owner of a schema,** a user or a role, can create, alter and drop everything in it. There is no separate right for that, and the owner cannot be changed later.
- **`sysadmin` is an administrator role.** The portal asks before it gives it.

**How the portal does it**

- **The statements are a fixed list** in [`helper/access.py`](../helper/access.py). Names of users, roles, schemas and tables cannot be sent as values in these statements. So the helper looks them up in the database first, and puts them in quotes. New names can have only small letters, digits and `_`.
- **One save is one transaction.** The helper changes only what differs, and checks the result before it commits.
- **"Also for tables made later"** is something MonetDB does not have. The portal keeps the tick in `standing_rights`, with the numbers of the tables that were there already. Once a minute it looks for others and gives them the same rights. Such a change is in the audit log with the user Schedule. The numbers of the user and the schema count too, so someone new with an old name gets nothing.
- **Setting a new password needs the password of `monetdb`.** MonetDB lets only that user set the password of someone else, and the role `sysadmin` is not enough. The Admin types it, the helper signs in once with it, and nobody keeps it.
- **Passwords go to MonetDB as a hash,** and are in no log.
- **Only an empty schema can be deleted,** so this can never delete data. A user's own empty schema goes together with the user.
- **Protected:** `monetdb`, `.snapshot`, `webadmin_helper`, `portal`, the roles `public` and `sysadmin`, and MonetDB's own schemas.

**Never delete the login `webadmin_helper`.** `DROP USER` in MonetDB also deletes every user that this user created, and all users made in the portal are created by `webadmin_helper`. Before the portal deletes a user, it shows who would go too. Roles and rights belong to the role `sysadmin`, so they do not depend on one login.

## Detailed logging

On the page Server Log, an Admin can turn on MonetDB's own detailed logging in one database, for 5, 15, 30 or 60 minutes. MonetDB writes the lines to `mdbtrace.log` in the folder of the database, not to the server log. The portal and the helper cannot open that folder. [`scripts/trace_file.sh`](../scripts/trace_file.sh) shows or empties the file on the server.

| Choice | Parts of MonetDB |
|---|---|
| Slow queries | `ALGO`, `ACCELERATOR`, level debug |
| Saving changes | `WAL`, `TM`, level info |
| Files and memory | `IO`, `HEAP`, level debug |
| Loading data | `MAL_SERVER`, level debug |

- **It always ends.** The helper looks every 5 seconds, and turns it off after the chosen time, when less than 10% of the data disk is free, or when 5 GB more of it is used. If the helper restarts, the portal finds in `detailed_logging` what was on, and turns it off within a minute. If MonetDB restarts, it is off by itself.
- **Not offered:** `SQL_EXECUTION` writes whole statements, also with passwords. `LOADER` writes ODBC passwords and data.

## Things to know about MonetDB

- **Maintenance mode:** new databases start in it, and then only the administrator can sign in.
- **Rights:** seeing other users' queries and sessions needs administrator rights.
- **Query log:** Dec2025 no longer keeps it on disk.
- **Snapshots:** there is no scheduler.
- **Log file:** only the `monetdb` user can read it.
- **Several machines:** possible with remote, merge and replica tables, but you place the data yourself. The history tables already carry a server ID.

## Starting, stopping and maintenance mode

- The helper runs `monetdb start`, `stop`, `lock` or `release` for one database. The backend allows this only to an Admin, and writes it to the audit log.
- **Stop:** MonetDB asks the database to end and waits 60 seconds (setting `exittimeout`), then forces it. Data that was committed is safe, and is recovered at the next start.
- **A stopped database starts again as soon as someone connects,** unless it is in maintenance mode. The helper itself never connects to a stopped database.
- **Kill** ends the database at once (`monetdb kill`). It is only for when Stop does not work. What was not committed is lost, and MonetDB counts it as a crash.
- **Maintenance mode** blocks new sign-ins, except of MonetDB's own administrator (`monetdb`). Whoever is connected stays connected. If the helper has no connection yet, queries and sessions of that database cannot be shown.
- **Before maintenance mode ends,** the helper tries to sign in with the password that every new database has. If that works, maintenance mode stays on. The database must run for this check.

## Creating a database

The Admin chooses the name and the password of the new database's own administrator (`monetdb`), and can set a memory limit and the number of connections.

1. The helper runs `monetdb create`. MonetDB puts the new database in maintenance mode.
2. It saves the settings and starts the database.
3. It signs in with the first password that every MonetDB database has, replaces it, and signs in again with the new one.
4. If the Admin left that choice on, it adds its own login `webadmin_helper` with the role `sysadmin`, the same as `scripts/enable_monitoring.sh` does.

- **The password is not kept.** It goes through the portal and the helper once, over HTTPS and a local socket. MonetDB gets it as a hash, so it is in no query list, log or list of processes.
- **The helper signs in as `monetdb` only while it creates the database.** Afterwards it cannot, because it does not know the password any more.
- **If a step fails,** the database is stopped and stays in maintenance mode. The portal does not delete it as long as it has the first password, so someone does that on the server.

## Deleting a database

An Admin can delete a database that is stopped, after typing its name. Never `webadmin`. The helper then does this:

1. Turn maintenance mode on, set the database to read-only and start it.
2. End maintenance mode, take a snapshot, and turn maintenance mode on again. MonetDB cannot take a snapshot during maintenance mode. For that time others can sign in, but nobody can change anything that would then be missing from the snapshot.
3. Check that MonetDB lists a new snapshot that is not empty.
4. Stop the database and delete it.

- **If a step before the last one fails,** nothing is deleted, and the database gets its old settings and state back.
- **The snapshot** is in MonetDB's snapshot folder. It holds the data, users and passwords, but not the settings. Those are in the audit log. Restore it on the server with `monetdb snapshot restore NAME@1`, and set the settings again. The portal does not try to restore it as a check.
- **It can take hours for a large database.** It goes on when the browser is closed. Do not run `scripts/deploy.sh` meanwhile: that stops it, and can leave the database read-only.
- **Query history** of the database stays until its normal period is over.

## Sizes of tables

- **Once a day,** from 2 o'clock at night (server time), the backend asks the helper for the size of every table. A database that the portal has not measured before is measured at once.
- **The sizes come from `sys.storage`,** MonetDB's own administration. MonetDB looks at a small sample of each text column to find its average length. The helper does not pass that on.
- **Not measured:** `webadmin`, MonetDB's own tables, and databases that do not run. The portal does not start a database for this. It measures as soon as the database runs again.
- **Rows** are without deleted ones. MonetDB only marks a deleted row and uses its place again later, and `sys.storage` still counts it. So the helper also reads `sys.deltas`, and the page shows deleted rows next to it. Measurements before version 0.15.1 count them as rows.
- **Values** are the columns, **texts** the strings that belong to them, and **indexes** everything MonetDB made to search faster, also for keys.
- **The sizes of tables** are kept for a year in `table_sizes`. For one table, the page shows everything `sys.storage` tells about its columns and keys. That is read when someone asks for it, and is not kept.

## Table maintenance

- **Update statistics** (`sys.analyze`) reads a table completely. MonetDB finds out whether its columns are sorted and unique, and their lowest and highest values, to choose better plans.
- **Clean up texts** (`sys.vacuum`) writes the text columns again, without texts that are no longer used. It helps after many texts were changed. It does not free the space of deleted rows whose places are not used again yet, and does nothing for numbers.
- **One table at a time,** for the whole server. The backend asks the helper for one table, waits until it is done, stores the result in `maintenance_runs`, and goes on with the next. An Admin can stop it after the current table. It goes on when the browser is closed, but not when the portal restarts.
- **The names of a schema and table** go to MonetDB as values, never as a part of the statement. The helper first checks that the table exists and is not one of MonetDB's own.
- **Disk space:** before cleaning up a table, the backend checks that there is room for a copy of its text columns, and 1 GB more.
- **A table that someone is changing** cannot be cleaned up at that moment. MonetDB refuses it and nothing changes.
- **The schedule** is in `jobs`, in the time of the server. If the database does not run at that time, that turn is skipped. If both actions are due, cleaning up comes first.

## Settings of a database

An Admin can change six settings: memory limit, connections, worker threads, threads for `COPY INTO`, idle timeout and read-only. A Viewer can see them. The list and the lowest and highest values are in `helper/helper.py`.

- **MonetDB takes new settings only while a database is stopped,** and uses them from the next start. So for a running database the helper turns maintenance mode on, stops it, saves the settings, starts it and ends maintenance mode. The portal shows the old and new values and who is connected, and asks first.
- **If the database does not start with the new settings,** the helper puts the old ones back and starts it again.
- **If someone else changed a setting meanwhile,** nothing is changed.
- **The other settings can be seen but not changed.** Some let queries run program code (`embedpy3`, `embedr`, `embedc`, `loadmodules`), and others can stop a database from working.
