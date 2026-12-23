import json, secrets, sqlite3, time
from pathlib import Path
from datetime import datetime, timezone

FOREVER = 253402300800
OWNER = 922032473754451999

def utc(t):
    if t == FOREVER:
        return "9999-12-31T23:59:59.9999999+00:00"
    return datetime.fromtimestamp(t, timezone.utc).isoformat() if t else None

class Store:
    def __init__(self, path):
        self.path = Path(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS licenses(
          uid TEXT PRIMARY KEY, code TEXT NOT NULL, expiry INTEGER NOT NULL, banned INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS audit(actor TEXT,action TEXT,uid TEXT,ts INTEGER);
        CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,uid TEXT,name TEXT,expiry INTEGER);
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO licenses VALUES(?,?,?,0)",(str(OWNER),self.key(),FOREVER))

    def backup(self, keep=14):
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / f"emo-{datetime.now(timezone.utc):%Y%m%d}.db"
        if not target.exists():
            tmp = target.with_suffix(".tmp")
            copy = sqlite3.connect(tmp)
            try: self.db.backup(copy)
            finally: copy.close()
            tmp.replace(target)
        for old in sorted(folder.glob("emo-*.db"))[:-keep]: old.unlink()
        return target

    def key(self):
        return "EV-"+secrets.token_hex(12).upper()

    def get(self,uid):
        return self.db.execute("SELECT * FROM licenses WHERE uid=?",(str(uid),)).fetchone()

    def account(self,uid,name):
        row=self.get(uid)
        active=bool(row and not row['banned'] and row['expiry']>time.time())
        return dict(discordId=str(uid),name=name,active=active,key=row['code'] if active else '',
                    until=utc(row['expiry']) if active else None)

    def change(self,actor,action,uid,days=0):
        uid=str(uid)
        if int(uid)==OWNER:
            raise ValueError("Лицензия владельца защищена.")
        now=int(time.time())
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row=self.get(uid)
            expiry=row['expiry'] if row else 0
            banned=row['banned'] if row else 0
            key=row['code'] if row and expiry>now else self.key()
            if action in ('issue','extend','lifetime'):
                if banned: raise ValueError("Сначала снимите блокировку.")
                if action=='extend' and expiry<=now: raise ValueError("Нет активной лицензии.")
                if expiry==FOREVER: raise ValueError("Уже действует бессрочная лицензия.")
                if action=='lifetime': expiry=FOREVER
                elif 1<=days<=3650: expiry=max(now,expiry)+days*86400
                else: raise ValueError("Укажите 1–3650 дней.")
            elif action=='revoke': expiry=0
            elif action=='ban': banned=1
            elif action=='unban': banned=0
            else: raise ValueError("Неизвестная операция.")
            if action in ('revoke','ban'):
                self.db.execute("DELETE FROM sessions WHERE uid=?",(uid,))
            self.db.execute("INSERT OR REPLACE INTO licenses VALUES(?,?,?,?)",(uid,key,expiry,banned))
            self.db.execute("INSERT INTO audit VALUES(?,?,?,?)",(str(actor),action,uid,now))

    def migrate(self,folder):
        with self.db:
            for path in Path(folder).glob('*.json'):
                if not path.stem.isdigit(): continue
                r=json.loads(path.read_text(encoding="utf-8-sig"))
                uid=str(r['DiscordId'])
                if uid!=path.stem: raise ValueError("Invalid ID")
                t=r['Until']
                expiry=FOREVER if t.startswith('9999-12-31') else int(datetime.fromisoformat(t).timestamp())
                if int(uid)==OWNER:
                    self.db.execute("UPDATE licenses SET code=? WHERE uid=?",(r['Key'],uid))
                else:
                    self.db.execute("INSERT OR IGNORE INTO licenses VALUES(?,?,?,0)",(uid,r['Key'],0 if r['Revoked'] else expiry))

def import_windows(target, folder):
    if not (Path(folder) / f"{OWNER}.json").is_file():
        raise SystemExit("Не найдена запись владельца. Проверьте путь к папке лицензий.")
    store = Store(target)
    try:
        store.migrate(folder)
        return store.get(OWNER)["code"]
    finally:
        store.db.close()  # переносит WAL в основной файл

if __name__=="__main__":
    import sys
    import_windows(sys.argv[1], sys.argv[2])
    print("Импорт выполнен:", sys.argv[1])
