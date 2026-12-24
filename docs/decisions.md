# Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-12-23 | Portal history is stored in its own MonetDB database | One technology and one way to back up |
| 2026-12-24 | MonetDB is installed from Ubuntu packages, not Docker | The backend needs system readings and logs |
| 2026-12-24 | The backend runs on the MonetDB server | MonetDB stays closed to the network and remote control stays off |
| 2026-12-24 | Several people use the portal, in two roles: Admin (DBA) and Viewer (DevOps) | DevOps needs to look, only DBAs may act |
| 2026-12-24 | Query history is kept for 90 days by default, and an Admin can change this in the portal | Query texts can hold personal or business data |
| 2026-12-24 | Sign-in and roles are built before any action button and before network access | Until then anyone who reaches the portal can use it |

## Still open

- May Viewers see query texts?
- Which licence?
- Where are snapshots copied to, away from the data disk?
