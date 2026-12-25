"""Start clean on localhost: remove requests, approvals and logs; keep settings.

Run by `scripts\\dev.ps1 reset` with the agents' Python, from the agents folder (so its .env paths apply).
Removes
  * Agentic Development Platform: requests and emails in Triage, decisions, run log, instructions, pause flags
    (agentic_development_platform/api/data/factory*.db)
  * inbox-agent: items she read and pushed, all drafts (pending and decided)
  * analyst-agent: requests, plans, hand-offs, local tickets, glossary terms that were not approved
Keeps
  * settings saved from Agentic Development Platform > Settings (config_overrides) and every .env
  * Microsoft sign-ins (token caches), prompts, approved glossary terms
  * the "already read" markers, so emails, Teams messages and meetings already read are not pushed again
    (pass --forget-seen to clear those too: everything inside the lookback windows is then picked up again)
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path


def clear(db: Path, statements: list[str]) -> None:
    if not db.exists():
        print(f"  {db}: not found, skipped")
        return
    con = sqlite3.connect(db)
    try:
        existing = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for sql in statements:
            table = sql.split("FROM", 1)[1].split()[0]
            if table in existing:
                n = con.execute(sql).rowcount
                print(f"  {db.name}: {sql.split(' WHERE')[0].replace('DELETE FROM ', 'cleared ')} ({n} rows)")
        con.commit()
    finally:
        con.close()


def empty_folder(folder: Path) -> None:
    if folder.exists():
        n = sum(1 for _ in folder.iterdir())
        shutil.rmtree(folder)
        folder.mkdir(parents=True, exist_ok=True)
        print(f"  {folder}: removed {n} files")


def main() -> None:
    factory_data = Path(sys.argv[1])
    forget_seen = "--forget-seen" in sys.argv

    from analyst_agent.config import AnaSettings
    from inbox_agent.config import Settings

    iris, ana = Settings(), AnaSettings()
    if iris.store_backend != "sqlite" or ana.store_backend != "sqlite":
        sys.exit("STORE_BACKEND is not sqlite: this reset is for localhost only. Nothing was changed.")

    print("Agentic Development Platform")
    for db in sorted(factory_data.glob("factory*.db")):
        db.unlink()
        print(f"  {db}: deleted (recreated empty on next start)")

    print("inbox-agent")
    clear(iris.sqlite_path, ["DELETE FROM drafts", "DELETE FROM items"] + (["DELETE FROM processed"] if forget_seen else []))

    print("analyst-agent")
    clear(ana.ana_sqlite_path, ["DELETE FROM requests", "DELETE FROM handoffs", "DELETE FROM glossary WHERE status != 'approved'"]
          + (["DELETE FROM seen"] if forget_seen else []))
    empty_folder(ana.ana_plans_dir)
    empty_folder(ana.ana_local_workitems_dir)
    print("Done. Settings, sign-ins and approved glossary terms were kept.")


if __name__ == "__main__":
    main()
