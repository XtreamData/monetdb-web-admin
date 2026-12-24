# Architecture

Every client enters MonetDB through one daemon, `monetdbd`, which passes it to the right database. Each database is its own server process (`mserver5`) with its own files. MonetDB has no web API, so the portal has a backend of its own.

```mermaid
flowchart LR
  apps["Applications and BI tools<br>JDBC, ODBC, Python"]
  cli["mclient, msqldump"]
  browser["Portal in the browser"]
  subgraph server["Linux server"]
    backend["Portal backend"]
    helper["Helper with limited rights<br>(planned)"]
    daemon["monetdbd<br>port 50000"]
    a["mserver5<br>your databases"]
    w["mserver5<br>webadmin: portal history"]
    fa[("Files")]
    fw[("Files")]
    os["Operating system<br>CPU, memory, disk"]
    log["MonetDB log and<br>daemon settings"]
  end
  apps -->|SQL| daemon
  cli -->|SQL| daemon
  browser -->|HTTPS| backend
  backend -->|SQL| daemon
  backend -->|"monetdb command"| daemon
  backend --> os
  backend -.-> helper
  helper -.-> log
  daemon --> a
  daemon --> w
  a <--> fa
  w <--> fw
```

The helper is planned.

## Sign-in and roles

- Passwords are stored as scrypt hashes. New people get a temporary password that they must change.
- After 5 wrong passwords for one name, or 20 from one address, sign-in waits 10 minutes.
- A session ends after 2 hours without use, or after 12 hours. Restarting the portal signs everyone out.
- The backend looks up the role on every request, so a change works at once. A test tries every action as a Viewer.
- Sign-ins, refused actions and changes go to the audit log. If MonetDB is down, entries wait in memory.
- The portal refuses to open to the network without HTTPS, and answers only to its own names.

## How readings are kept

1. Every 15 seconds the backend reads the host (`/proc`) and `monetdb status -l`.
2. Once a minute it writes the readings to `webadmin` in one transaction, because MonetDB prefers a few large writes.
3. If MonetDB is down, readings wait in memory for up to a day. They are lost if the backend stops in that time.

The tables are in [`sql`](../sql). `manage.py migrate` applies new files in order. Times are UTC. Passwords are never stored there.

## Things to know about MonetDB

- **Maintenance mode:** new databases start in it, and then only the administrator can sign in.
- **Rights:** seeing other users' queries and sessions needs administrator rights.
- **Query log:** Dec2025 no longer keeps it on disk.
- **Snapshots:** there is no scheduler.
- **Log file:** only the `monetdb` user can read it.
- **Several machines:** possible with remote, merge and replica tables, but you place the data yourself. The history tables already carry a server ID.
