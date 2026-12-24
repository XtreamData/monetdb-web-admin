# Screens

The mock-up shows where the portal is heading. All figures in it are sample data. Its source is in [`design/mockup`](../design/mockup).

| Screen | Reads | Actions (Admin only) | Milestone |
|---|---|---|---|
| Overview | All sources below | None | 1, first version works |
| Queries and sessions | `sys.queue('ALL')`, `sys.sessions` | `sys.pause`, `sys.resume`, `sys.stop` | 3, works |
| Alerts | Readings, active queries | Change the rules | 6, works in the portal |
| Query history | `sys.querylog_catalog`, `sys.querylog_calls`, stored in `webadmin` | `sys.querylog_enable`, `sys.querylog_disable` | 3, works |
| System resources | Host readings | Alert thresholds | 1, first version works |
| Databases | `monetdb status -l` | `monetdb create`, `start`, `stop`, `kill`, `lock`, `release`, `destroy` | 1 (reading works), 4 |
| Storage and statistics | `sys.tablestorage`, `sys.storage`, `sys.statistics`, `sys.deltas` | `sys.analyze`, `sys.vacuum` | 5 |
| Backups | `monetdb snapshot list` | `monetdb snapshot create`, `restore`, `destroy` | 5 |
| Configuration | `monetdb get all`, `monetdbd get all` | `monetdb set`, `monetdbd set` | 4 |
| Logs and tracing | MonetDB log, `logging.compinfo` | `logging.setcomplevel`, `logging.resetlayerlevel` | 6 |

Added in milestone 2, not in the mock-up: sign-in, users, audit log and portal settings.

## Working now

![Alerts](images/portal-alerts.png)
![Queries and sessions](images/portal-queries.png)
![Query history](images/portal-history.png)
![System resources](images/portal-resources.png)
![Databases](images/portal-databases.png)
![Sign-in](images/portal-signin.png)
![Users](images/portal-users.png)
![Audit log](images/portal-audit.png)
![Settings](images/portal-settings.png)

## Mock-up

![Overview](images/mockup/1-overview.png)
![Queries and sessions](images/mockup/2-queries-and-sessions.png)
![System resources](images/mockup/3-system-resources.png)
![Databases](images/mockup/4-databases.png)
![Storage and statistics](images/mockup/5-storage-and-statistics.png)
![Backups](images/mockup/6-backups.png)
![Configuration](images/mockup/7-configuration.png)
![Logs and tracing](images/mockup/8-logs-and-tracing.png)
