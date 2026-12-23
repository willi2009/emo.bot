import asyncio,time
from aiohttp.test_utils import TestClient,TestServer
from main import application,digest
from database import Store,OWNER
from bot import build,GUILD,allowed
from types import SimpleNamespace as N

async def run():
    db=Store(":memory:")
    assert db.account(OWNER,"owner")["active"]
    assert len(build(db).tree.get_commands(guild=GUILD))==10
    assert not allowed(N(user=N(id=2),guild=N(owner_id=1),guild_id=GUILD.id))
    uid=123456789012345678
    db.change(OWNER,"issue",uid,3)
    expiry=db.get(uid)["expiry"]
    db.change(OWNER,"extend",uid,2)
    assert db.get(uid)["expiry"]==expiry+172800
    db.change(OWNER,"ban",uid)
    assert not db.account(uid,"x")["active"]
    db.change(OWNER,"unban",uid)
    app=application(db,"https://example.org","test","1234")
    async with TestClient(TestServer(app)) as c:
        assert (await c.get("/health")).status==200
        assert (await c.get("/discord/start",allow_redirects=False)).status==302
        assert (await c.get("/discord/callback?state=fake")).status==403
        headers={"Authorization":"Bearer test"}
        assert (await c.post("/v2/login",headers=headers)).status==401
        with db.db:db.db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest("test"),str(uid),"demo",int(time.time())+60))
        r=await c.post("/v2/account",headers=headers)
        assert (await r.json())["active"]
        db.change(OWNER,"revoke",uid)
        assert (await c.post("/v2/account",headers=headers)).status==401
        assert (await c.post("/v2/logout",headers=headers)).status==204
    print("PASS")
if __name__=="__main__":asyncio.run(run())
