# Interfaces of MonetDB

How programs can talk to MonetDB, and which of these ways the portal uses. Checked for MonetDB Dec2025 (11.55).

**MonetDB has no web API.** There is no REST, no JSON over HTTP, and no metrics address for tools such as Prometheus. Almost everything goes through SQL. That is why the portal has a [backend of its own](architecture.md).

## 1. For programs that send SQL

All drivers use MonetDB's own network protocol, MAPI, on port 50000 by default. The daemon `monetdbd` passes each connection to the right database.

| For | Use | In the portal |
|---|---|---|
| Java, and tools such as DBeaver | JDBC | |
| Excel, Power BI and other BI tools | ODBC | |
| Python | `pymonetdb` | Yes, for all SQL |
| Node.js, PHP, Perl, Ruby, R, Go, C# .NET | A driver for each language | |
| C | The Mapi library, the lowest level | |
| Command line | `mclient` for queries, `msqldump` for exports | `mclient`, only in the installation scripts |

MonetDB has a [list of all drivers](https://www.monetdb.org/documentation/user-guide/client-interfaces/libraries-drivers/). There is also an embedded version, which runs the database inside a program, without a server.

## 2. For monitoring and managing one database

This is SQL too: system tables, functions and procedures. Most of it needs administrator rights to see or change the work of others.

| To | Use | In the portal |
|---|---|---|
| See queries that run, or ran a moment ago | `sys.queue('ALL')` | Sessions and Queries, Query History |
| Pause, resume or stop a query | `sys.pause`, `sys.resume`, `sys.stop` | Sessions and Queries |
| See connections | `sys.sessions` | Sessions and Queries |
| Limit time, memory or threads of a session | `sys.setquerytimeout`, `sys.setsessiontimeout`, `sys.setmemorylimit`, `sys.setworkerlimit` | Shown, not changed |
| Keep a log of queries | `sys.querylog_enable`, `sys.querylog_history` | Query History |
| See sizes of tables and columns | `sys.storage` | Storage |
| Update statistics and clean up texts | `ANALYZE`, `sys.vacuum` | Maintenance |
| Manage users, roles and rights | `CREATE USER`, `GRANT` and so on, `sys.users`, `sys.privileges` | Database Users |
| See settings and versions | `sys.environment` | About |
| Turn on detailed logging | `logging.setcomplevel`, `logging.compinfo` | Server Log |
| Make a snapshot from SQL | `sys.hot_snapshot` | Not used |

## 3. For managing the whole server

| Way | What it can do | In the portal |
|---|---|---|
| The `monetdb` command | Create, start, stop, lock, kill and delete databases, change their settings, and make or restore snapshots | Databases |
| The `monetdbd` command | Settings of the whole server, such as the port and the snapshot folder | Shown in Settings |
| The server log, a text file | Starts, stops and errors | Server Log |

`monetdb` talks to `monetdbd` over a local socket. The accounts in the group `monetdb` can use it. It can also work over the network with a passphrase. This is off by default, and the portal does not need it. Leave it off if you can: whoever has the passphrase can delete databases.

## 4. For adding code and data from elsewhere

- **Functions of your own** in SQL, C, Python or R run inside the server. Python and R must be turned on for the database, and only administrators can create functions in C, Python or R.
- **Remote tables** (`CREATE REMOTE TABLE`) read a table of another MonetDB database, on the same or another server.
- **Files:** `COPY INTO` loads and writes text files such as CSV.
- **Other databases:** there is a loader for ODBC sources.

## The portal's own web API

The pages of the portal get their data from its backend as JSON, under `/api/`. This is made only for the portal's own pages:

- It needs a signed-in user, with a cookie. There are no access keys for other programs.
- It accepts changes only from the portal's own pages.
- It can change with every version, without notice.

So do not build on it. A read-only API with access keys, for example for Grafana, is possible but not planned.
