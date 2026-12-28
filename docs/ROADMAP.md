# Roadmap

Made from the [milestones on GitHub](https://github.com/XtreamData/monetdb-web-admin/milestones) by `scripts/update_roadmap.py`. Change it there, not here.

| Milestone | Done | |
|---|---|---|
| 1. Foundation | 5 of 5 | `██████████` |
| 2. Sign-in and roles | 8 of 8 | `██████████` |
| 3. Queries and sessions | 6 of 6 | `██████████` |
| 4. Databases and configuration | 4 of 4 | `██████████` |
| 5. Storage and table maintenance | 2 of 2 | `██████████` |
| 6. Alerts and logs | 5 of 5 | `██████████` |
| 7. Version 1.0 | 2 of 4 | `█████░░░░░` |
| 8. Snapshots | 0 of 4 | `░░░░░░░░░░` |
| 9. Later | 0 of 1 | `░░░░░░░░░░` |

## 1. Foundation

MonetDB, the history database and a first read-only portal running on real readings.

- [x] Mock-up of all screens ([#1](https://github.com/XtreamData/monetdb-web-admin/issues/1))
- [x] Install MonetDB with its own data and snapshot folders ([#2](https://github.com/XtreamData/monetdb-web-admin/issues/2))
- [x] History database, schema version 1 ([#3](https://github.com/XtreamData/monetdb-web-admin/issues/3))
- [x] Read-only portal: Overview, System resources, Databases ([#4](https://github.com/XtreamData/monetdb-web-admin/issues/4))
- [x] Repository, roadmap and documentation ([#5](https://github.com/XtreamData/monetdb-web-admin/issues/5))

## 2. Sign-in and roles

People sign in with their own account. Two roles: Admin (DBA) and Viewer (DevOps).

- [x] Sign in with a personal account ([#6](https://github.com/XtreamData/monetdb-web-admin/issues/6))
- [x] Two roles: Admin and Viewer ([#7](https://github.com/XtreamData/monetdb-web-admin/issues/7))
- [x] Manage users ([#8](https://github.com/XtreamData/monetdb-web-admin/issues/8))
- [x] Audit log ([#9](https://github.com/XtreamData/monetdb-web-admin/issues/9))
- [x] Portal settings, with the query history period ([#10](https://github.com/XtreamData/monetdb-web-admin/issues/10))
- [x] HTTPS and access from the network ([#11](https://github.com/XtreamData/monetdb-web-admin/issues/11))
- [x] Run the tests on every change ([#12](https://github.com/XtreamData/monetdb-web-admin/issues/12))
- [x] Deploy from this repository ([#13](https://github.com/XtreamData/monetdb-web-admin/issues/13))

## 3. Queries and sessions

See what runs, act on it, and look back.

- [x] Monitoring login with administrator rights ([#14](https://github.com/XtreamData/monetdb-web-admin/issues/14))
- [x] Live queries and sessions ([#15](https://github.com/XtreamData/monetdb-web-admin/issues/15))
- [x] Pause, resume and stop a query ([#16](https://github.com/XtreamData/monetdb-web-admin/issues/16))
- [x] Collect query history ([#17](https://github.com/XtreamData/monetdb-web-admin/issues/17))
- [x] Remove query history after the chosen period ([#18](https://github.com/XtreamData/monetdb-web-admin/issues/18))
- [x] Decide: may Viewers see query texts? ([#19](https://github.com/XtreamData/monetdb-web-admin/issues/19))

## 4. Databases and configuration

Manage databases and settings without the command line.

- [x] Start, stop, maintenance mode and kill ([#20](https://github.com/XtreamData/monetdb-web-admin/issues/20))
- [x] Create and delete databases ([#21](https://github.com/XtreamData/monetdb-web-admin/issues/21))
- [x] Settings per database ([#22](https://github.com/XtreamData/monetdb-web-admin/issues/22))
- [x] Settings for the whole server ([#23](https://github.com/XtreamData/monetdb-web-admin/issues/23))

## 5. Storage and table maintenance

Know where space goes, and keep tables in good shape.

- [x] Table and column sizes ([#24](https://github.com/XtreamData/monetdb-web-admin/issues/24))
- [x] Update statistics and vacuum ([#25](https://github.com/XtreamData/monetdb-web-admin/issues/25))

## 6. Alerts and logs

Hear about problems early and find the cause.

- [x] Alert rules ([#29](https://github.com/XtreamData/monetdb-web-admin/issues/29))
- [x] Send alerts ([#30](https://github.com/XtreamData/monetdb-web-admin/issues/30))
- [x] Server log ([#31](https://github.com/XtreamData/monetdb-web-admin/issues/31))
- [x] Trace levels ([#32](https://github.com/XtreamData/monetdb-web-admin/issues/32))
- [x] Database users, roles and rights ([#38](https://github.com/XtreamData/monetdb-web-admin/issues/38))

## 7. Version 1.0

Ready for others to install and use.

- [x] Installation guide and upgrade path ([#33](https://github.com/XtreamData/monetdb-web-admin/issues/33))
- [ ] Security review ([#35](https://github.com/XtreamData/monetdb-web-admin/issues/35))
- [x] Decide: licence ([#36](https://github.com/XtreamData/monetdb-web-admin/issues/36))
- [ ] Docker image to try the portal ([#39](https://github.com/XtreamData/monetdb-web-admin/issues/39))

## 8. Snapshots

Take, schedule, copy and restore snapshots. Comes after the other milestones, decided by the owner.

- [ ] Take, restore and remove snapshots ([#26](https://github.com/XtreamData/monetdb-web-admin/issues/26))
- [ ] Snapshot schedule and how many to keep ([#27](https://github.com/XtreamData/monetdb-web-admin/issues/27))
- [ ] Copy snapshots to another disk or machine ([#28](https://github.com/XtreamData/monetdb-web-admin/issues/28))
- [ ] Choose the snapshot folder in Settings ([#37](https://github.com/XtreamData/monetdb-web-admin/issues/37))

## 9. Later

After version 1.0.

- [ ] Several MonetDB servers ([#34](https://github.com/XtreamData/monetdb-web-admin/issues/34))
