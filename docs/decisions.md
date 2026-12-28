# Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-12-23 | Portal history is stored in its own MonetDB database | One technology and one way to back up |
| 2026-12-24 | MonetDB is installed from Ubuntu packages, not Docker | The backend needs system readings and logs |
| 2026-12-24 | The backend runs on the MonetDB server | MonetDB stays closed to the network and remote control stays off |
| 2026-12-24 | Several people use the portal, in two roles: Admin (DBA) and Viewer (DevOps) | DevOps needs to look, only DBAs may act |
| 2026-12-24 | Query history is kept for 90 days by default, and an Admin can change this in the portal | Query texts can hold personal or business data |
| 2026-12-24 | Sign-in and roles are built before any action button and before network access | Until then anyone who reaches the portal can use it |
| 2026-12-24 | Viewers may see query texts | Decided by the owner |
| 2026-12-24 | The licence is MPL 2.0 | The same as MonetDB |
| 2026-12-24 | The portal is reached from any browser on the network over HTTPS, not through SSH | More people use it |
| 2026-12-24 | The portal signs its own certificate, limited to its own names | A public certificate needs a public domain name |
| 2026-12-24 | Users are kept in memory as well as in `webadmin` | People can still sign in when MonetDB is down, which is when they need the portal |
| 2026-12-24 | The portal sees all queries and sessions, but can never read or change business data | A separate helper holds the administrator login, see [the safety net](architecture.md#the-safety-net) |
| 2026-12-24 | No changing of other sessions' limits, and no ending of sessions | MonetDB allows this only for the `monetdb` account, whose password the portal must not hold |
| 2026-12-24 | The helper may use MonetDB's query log: turn it on and off, read it and empty it | Needed for query history. It holds query texts and times, no table data |
| 2026-12-25 | Query history shows the session, the result, and numbers over time that follow the filters. Collecting is a setting | Decided by the owner |
| 2026-12-25 | The numbers in Query history are bars, not lines | Decided by the owner |
| 2026-12-25 | System resources is part of Overview | Decided by the owner |
| 2026-12-25 | The helper reads the query log every 5 seconds, with the statements it already had | MonetDB soon forgets which session ran a query, and never says that one failed |
| 2026-12-25 | The helper may read error messages from MonetDB's server log, only of databases whose queries are collected. Viewers see them too | Decided by the owner. MonetDB keeps the reason of a failure nowhere else. A message can hold a value from the data |
| 2026-12-25 | Query history shows the client's address, host and application, also to Viewers | Decided by the owner. They can point to a person, and are removed with the query |
| 2026-12-25 | The helper looks at recent queries and sessions every second, and stays out of MonetDB's query log | Decided by the owner. A look takes about 2 milliseconds, and short sessions are seen |
| 2026-12-25 | Statements that MonetDB does not log are in Query history as "Ended" | Decided by the owner. Otherwise CREATE and DROP would be missing |
| 2026-12-25 | The helper may start and stop databases, and turn maintenance mode on and off. Admins only, never for `webadmin` | Decided by the owner. The portal shows who is connected and asks first |
| 2026-12-25 | Page names use title case. The panel shows, in this order: Overview, Sessions and Queries, Query History, Alerts, Databases, Users, Audit Log, Settings | Decided by the owner |
| 2026-12-25 | The helper may read the settings of a database, and change six of them: memory limit, connections, worker threads, threads for `COPY INTO`, idle timeout and read-only. Admins only, never for `webadmin` | Decided by the owner. MonetDB needs a restart for this, so the portal shows who is connected and asks first. Settings that let queries run program code are left out |
| 2026-12-25 | The helper may create databases. Admins only. A new database starts in maintenance mode, and the Admin chooses its administrator password, which the portal does not keep | Decided by the owner |
| 2026-12-25 | Maintenance mode ends only if MonetDB's well-known first password no longer works | Otherwise anyone could become administrator of a new database |
| 2026-12-25 | The helper may kill a database, and delete one that is stopped. Admins only, never `webadmin`. Deleting needs the name typed, and a new snapshot, which the helper makes itself | Decided by the owner |
| 2026-12-25 | The database is read-only while the last snapshot is made | MonetDB cannot make one in maintenance mode, and a change after it would be lost |
| 2026-12-25 | The sign-in page shows the version, also to people who are not signed in | Decided by the owner |
| 2026-12-25 | The helper may read the settings of the MonetDB server, for Admins only. It cannot change them, and never passes on the passphrase | Decided by the owner. Only the `monetdb` account can change them |
| 2026-12-25 | The portal and its helper are system services, not containers | They need MonetDB's control socket, its server log, the readings of the host, and two separate Linux accounts. In a container each of these needs an opening to the host |
| 2026-12-26 | The portal uses the MonetDB logo and its colours, `#000044` and `#0066FF`. The logo file is in this repository, in a version for dark backgrounds with white in place of the dark blue | Decided by the owner |
| 2026-12-26 | The sign-in page and the left panel are `#000026`, darker than the logo's `#000044` | Decided by the owner. On a large area the logo's colour looks brighter than in the logo |
| 2026-12-26 | The sign-in page has the logo and the form in one panel, on a background of small dots, and a button to show the password | Decided by the owner |
| 2026-12-26 | The left panel stays in place and is 226 pixels wide. Only the content scrolls, except on a phone | Decided by the owner |
| 2026-12-26 | The helper may read the names, types, row counts and sizes of tables and columns. Viewers see them too. Only an Admin can start a measurement | Decided by the owner. Viewers already see the same names in queries |
| 2026-12-26 | Sizes of tables are measured once a day and kept for a year. The page Storage comes after Databases in the panel | Decided by the owner |
| 2026-12-26 | For a chosen table, the page Storage shows every field of `sys.storage` | Decided by the owner |
| 2026-12-26 | The helper may update the statistics of a table (`sys.analyze`), and clean up its texts (`sys.vacuum`). Admins only, never for `webadmin` or MonetDB's own tables. Viewers see the schedule and the results | Decided by the owner. Neither changes what is in a table |
| 2026-12-26 | The page Maintenance comes after Storage in the panel. Its results are kept for a year, and schedules are off until an Admin turns them on | Decided by the owner |
| 2026-12-26 | Alerts are sent by email only, for now. An Admin enters the mail server in Settings | Decided by the owner |
| 2026-12-26 | The mail password is set on the server with `scripts/mail_password.sh`, together with the mail server it belongs to | Decided by the owner. It never passes through a browser or the database, and the portal cannot be made to send it to another server |
| 2026-12-26 | Emails never hold the text of a query | It can hold business data, and an email leaves the server |
| 2026-12-26 | The helper may read the whole MonetDB server log. Admins only, on the page Server Log | Decided by the owner. The log can hold more than errors |
| 2026-12-26 | Cleaning up skips tables with compressed columns | MonetDB refuses this for one column, but does not check it for a whole table |
| 2026-12-28 | The helper may manage the users, roles, schemas and rights of a database. Admins only, never for `webadmin` | Decided by the owner. The Admin chooses one database first, because every database has its own |
| 2026-12-28 | The portal gives rights on new tables and functions by itself, where an Admin ticked this. Each time is in the audit log | Decided by the owner. MonetDB has no rights for a whole schema or for tables made later |
| 2026-12-28 | Admins may create schemas and delete empty ones. A user's own empty schema goes with the user | Decided by the owner. No data can be lost this way |
| 2026-12-28 | Admins may give `sysadmin` to a database user, after an extra question | Decided by the owner |
| 2026-12-28 | A new password for a database user also needs the password of `monetdb`, which the portal does not keep | MonetDB lets only that user set the password of someone else |
| 2026-12-28 | Users folds out in the panel into Portal and Database. The pages are Portal Users and Database Users | Decided by the owner |
| 2026-12-28 | The selected item in the panel is `#14194D` with a thin blue line, and not bold. The sign-in page has dark grey waves in place of the dots | Decided by the owner. The bright blue was too strong |
| 2026-12-28 | A page About is the last one in the panel, also for Viewers. It says that this is a prototype, links to this repository, and shows versions and details of MonetDB, the server and each database. For this the helper reads a few values of `sys.environment` and counts tables, without names | Asked by the owner |
| 2026-12-28 | The helper may turn MonetDB's detailed logging on and off. Admins only, and always with a time limit | Decided by the owner |
| 2026-12-28 | Detailed logging: one database at a time, at most one hour, and it ends by itself. Never the parts of MonetDB that write whole statements or passwords | They would put passwords in a file |
| 2026-12-28 | The file with the detailed logging is read on the server with a script, not in the portal | Decided by the owner. It is in the folder of the database, beside the data. A small service as `monetdb` could read it later, together with #37 |
| 2026-12-28 | Several MonetDB servers in one portal comes after version 1.0. The alert for missed snapshots comes with the snapshot schedule | Decided by the owner, so that version 1.0 does not wait for them |
| 2026-12-28 | GitHub follows the installation guide on a new, empty server with a real MonetDB, for every change of the portal. It also updates version 0.17.1, goes back, and removes the portal | A mistake in a test that needs a real MonetDB stopped an installation. This finds it before a release |
| 2026-12-28 | The portal hides all IP addresses and paths of files, for Admins too. It keeps the real values in its database, for example in the audit log | Decided by the owner. One place does it, `app/mask.py`, for every answer, so no page can forget it |
| 2026-12-25 | Snapshot features come after all other milestones, as milestone 8 | Decided by the owner |
| 2026-12-24 | Alerts for long queries and disk space come before managing databases | One heavy query filled the disk and slowed the whole server |

## Still open

- Where are snapshots copied to, away from the data disk?
