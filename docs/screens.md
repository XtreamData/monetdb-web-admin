# Screens

The mock-up shows where the portal is heading. All figures in it are sample data. Its source is in [`design/mockup`](../design/mockup).

| Screen | Reads | Actions (Admin only) | Milestone |
|---|---|---|---|
| Overview | Host readings, alerts, `monetdb status -l` | None | 1, works. Includes System resources |
| Sessions and Queries | `sys.queue('ALL')`, `sys.sessions` | `sys.pause`, `sys.resume`, `sys.stop` | 3, works |
| Alerts | Readings, active queries | Change the rules, send by email | 6, works |
| Query History | `sys.querylog_catalog`, `sys.querylog_calls`, `sys.queue('ALL')`, `sys.sessions`, stored in `webadmin` | None. Turned on and off in Settings | 3, works |
| Databases | `monetdb status -l` | `monetdb create`, `start`, `stop`, `kill`, `lock`, `release`, `set`, `inherit`, `destroy` | 4. Works, also with `snapshot create` before `destroy` |
| Storage | `sys.storage`, `sys.deltas` | Measure now | 5, works |
| Maintenance | `sys.storage`, results stored in `webadmin` | `sys.analyze`, `sys.vacuum`, and their schedule | 5, works |
| Backups | `monetdb snapshot list` | `monetdb snapshot create`, `restore`, `destroy` | 8 |
| Configuration | `monetdb get all`, `monetdbd get all` | `monetdb set`, `monetdbd set` | 4 |
| Server Log | MonetDB's server log | None | 6, works |
| Database Users | `sys.users`, `sys.auths`, `sys.user_role`, `sys.privileges`, `sys.schemas`, names of tables and functions | `CREATE`, `ALTER` and `DROP USER`, `CREATE` and `DROP ROLE` and `SCHEMA`, `GRANT`, `REVOKE` | 6, works |
| About | `sys.environment`, counts of tables and users, `mserver5 --version`, the operating system | None | Works |
| Detailed Logging | `logging.compinfo` | `logging.setcomplevel`, `logging.resetcomplevel` | 6, works |

Added in milestone 2, not in the mock-up: sign-in, portal users, audit log and portal settings.

## Working now

![Overview](images/portal-overview.png)
![Alerts](images/portal-alerts.png)
![Queries and sessions](images/portal-queries.png)
![Query history](images/portal-history.png)
![Databases](images/portal-databases.png)
![Storage](images/portal-storage.png)
![Maintenance](images/portal-maintenance.png)

![Settings of a database](images/portal-database-settings.png)
![Create a database](images/portal-database-create.png)
![Delete a database](images/portal-database-delete.png)
![Sign-in](images/portal-signin.png)
![Portal users](images/portal-users.png)
![Database users](images/portal-database-users.png)
![Audit log](images/portal-audit.png)
![Server log](images/portal-serverlog.png)
![Detailed logging](images/portal-detailed-logging.png)
![Settings](images/portal-settings.png)
![About](images/portal-about.png)

## Mock-up

![Overview](images/mockup/1-overview.png)
![Queries and sessions](images/mockup/2-queries-and-sessions.png)
![System resources](images/mockup/3-system-resources.png)
![Databases](images/mockup/4-databases.png)
![Storage and statistics](images/mockup/5-storage-and-statistics.png)
![Backups](images/mockup/6-backups.png)
![Configuration](images/mockup/7-configuration.png)
![Logs and tracing](images/mockup/8-logs-and-tracing.png)
