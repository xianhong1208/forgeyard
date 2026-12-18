"""Backups, restore and the upgrade pre-check (1.7.2, issue #195).

- archive.py: the archive's format (`.fybak`): a tar, sealed in chunks with a data key that recipients hold;
- keys.py: the backup passphrase's key, kept sealed with the secret key so schedules run unattended;
- make.py: what goes into an archive, and making one;
- runs.py: the schedule (daily, keep 7), backups from the console, the `backup_runs` rows;
- restore.py: `forgeyard restore` and `restore --check`;
- state.py: what a start refuses (a CA the database names that is missing), and the first start after a restore;
- upgrade.py: `forgeyard check-upgrade`;
- cli.py: the commands.
"""
