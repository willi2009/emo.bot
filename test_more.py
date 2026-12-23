import asyncio,json,os,re,tempfile,time
from pathlib import Path
from types import SimpleNamespace as N
from aiohttp.test_utils import TestClient,TestServer
import main
from database import Store,OWNER,FOREVER,import_windows
from bot import GUILD,allowed

class Resp:
    def __init__(s,d):s.d=d
    async def __aenter__(s):return s
    async def __aexit__(s,*a):pass
    async def json(s):return s.d
class Discord:
    def __init__(s,**k):pass
    async def __aenter__(s):return s
    async def __aexit__(s,*a):pass
    def post(s,*a,**k):return Resp({"access_token":"t"})
    def get(s,*a,**k):return Resp({"id":str(OWNER),"username":"hrtpain"})

async def run(root):
    src=root/"json";src.mkdir()
    def put(uid,until,revoked=False):
        (src/f"{uid}.json").write_text(json.dumps(dict(DiscordId=str(uid),Key=f"EV-{uid}",Until=until,Revoked=revoked)),encoding="utf-8-sig")
    try:import_windows(root/"no.db",src);raise AssertionError
    except SystemExit:assert not (root/"no.db").exists()
    put(OWNER,"9999-12-31T23:59:59.9999999+00:00")
    put(111111111111111111,"2035-01-02T03:04:05.1234567+00:00")
    put(222222222222222222,"2035-01-02T03:04:05+00:00",True)
    path=root/"emo.db"
    for _ in range(2):assert import_windows(path,src)==f"EV-{OWNER}"
    assert not Path(str(path)+"-wal").exists()
    db=Store(path)
    assert db.get(OWNER)["expiry"]==FOREVER
    assert db.account(111111111111111111,"a")["key"]=="EV-111111111111111111"
    assert not db.account(222222222222222222,"b")["active"]
    for action in ("revoke","ban"):
        try:db.change(OWNER,action,OWNER);raise AssertionError
        except ValueError:pass
    copy=Store(db.backup());assert copy.get(OWNER)["code"]==f"EV-{OWNER}";copy.db.close()
    who=lambda u,g=GUILD.id:N(user=N(id=u),guild=N(owner_id=5),guild_id=g)
    assert allowed(who(OWNER),True) and allowed(who(5),True)
    assert not allowed(who(7)) and not allowed(who(OWNER,1))

    main.ClientSession=Discord
    os.environ["TRUST_PROXY"]="1"
    async with TestClient(TestServer(main.application(db,"https://example.org","s","1"))) as c:
        r=await c.get("/discord/start",allow_redirects=False)
        state=r.cookies["ev_state"].value
        cb=await c.get(f"/discord/callback?state={state}&code=x",headers={"Cookie":f"ev_state={state}"})
        pin=re.search(r"\b[0-9A-F]{16}\b",await cb.text()).group()
        auth={"Authorization":"Bearer "+pin}
        session=(await (await c.post("/v2/login",headers=auth)).json())["session"]
        assert (await c.post("/v2/login",headers=auth)).status==401
        saved={"Authorization":"Bearer "+session}
        assert (await (await c.post("/v2/account",headers=saved)).json())["key"]==f"EV-{OWNER}"
        codes=[(await c.post("/v2/login",headers=auth)).status for _ in range(25)]
        assert codes[-1]==429 and (await c.get("/health")).status==200
    db.db.close()
    db=Store(path)  # имитация перезапуска
    async with TestClient(TestServer(main.application(db,"https://example.org","s","1"))) as c:
        assert (await c.post("/v2/account",headers=saved)).status==200
    db.db.close()
    print("PASS")

with tempfile.TemporaryDirectory() as d:asyncio.run(run(Path(d)))
