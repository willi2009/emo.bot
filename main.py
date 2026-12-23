import asyncio,os,time,secrets,hashlib
from urllib.parse import urlencode
from aiohttp import web,ClientSession,ClientTimeout,ClientError
from database import Store
from bot import build

def digest(s):return hashlib.sha256(s.encode()).hexdigest()

async def answer(response,step):
    if response.status>=400:
        # Ответ Discord об ошибке не содержит секрет, код входа или токен
        print(f"OAuth {step}: HTTP {response.status} {(await response.text())[:300]}",flush=True)
        raise ValueError(step)
    return await response.json()

def application(db,origin,secret,client_id):
    redirect=origin.rstrip("/")+"/discord/callback"
    states,codes,hits={},{},{}
    trust=os.getenv("TRUST_PROXY")=="1"
    @web.middleware
    async def limit(request,handler):
        path=request.path
        if path!="/health":
            now=time.time()
            ip=request.remote
            if trust: ip=request.headers.get("X-Forwarded-For",ip).split(",")[-1].strip()
            group="account" if path in ("/v2/account","/v2/logout") else "auth"
            top=(120 if group=="account" else 20)*(1 if trust else 30)
            if len(hits)>5000:
                for k,v in list(hits.items()):
                    if v[0]<=now: hits.pop(k)
            slot=hits.get((ip,group))
            if not slot or slot[0]<=now: slot=hits[(ip,group)]=[now+60,0]
            slot[1]+=1
            if slot[1]>top: raise web.HTTPTooManyRequests(headers={"Retry-After":"60"})
        return await handler(request)
    @web.middleware
    async def headers(request,handler):
        response=await handler(request)
        response.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})
        return response
    app=web.Application(middlewares=[headers,limit],client_max_size=1024)
    routes=web.RouteTableDef()
    @routes.get("/health")
    async def health(r):return web.json_response({"ok":True})
    @routes.get("/discord/start")
    async def start(r):
        now=time.time()
        for store in states,codes:
            for k,v in list(store.items()):
                if v[0]<=now:store.pop(k)
        if len(states)>=2000:raise web.HTTPTooManyRequests()
        state=secrets.token_urlsafe(32)
        states[state]=(now+300,)
        url="https://discord.com/oauth2/authorize?"+urlencode(dict(client_id=client_id,redirect_uri=redirect,
            scope="identify",response_type="code",state=state))
        resp=web.Response(status=302,headers={"Location":url})
        resp.set_cookie("ev_state",state,httponly=True,secure=True,samesite="Lax",max_age=300)
        return resp
    @routes.get("/discord/callback")
    async def callback(r):
        state=r.query.get("state","")
        if not state or state!=r.cookies.get("ev_state") or states.pop(state,(0,))[0]<=time.time():
            raise web.HTTPForbidden()
        if 'code' not in r.query:raise web.HTTPBadRequest()
        try:
            async with ClientSession(timeout=ClientTimeout(total=12),headers={"User-Agent":f"DiscordBot ({origin}, 1.0)"}) as http:
                async with http.post("https://discord.com/api/v10/oauth2/token",allow_redirects=False,data=dict(
                    client_id=client_id,client_secret=secret,redirect_uri=redirect,grant_type="authorization_code",
                    code=r.query["code"])) as response:
                    token=(await answer(response,"token"))["access_token"]
                async with http.get("https://discord.com/api/v10/users/@me",allow_redirects=False,
                    headers={"Authorization":"Bearer "+token}) as response:
                    user=await answer(response,"user")
            pin=secrets.token_hex(8).upper()
            codes[digest(pin)]=(time.time()+120,user["id"],user["username"])
            return web.Response(text=f"emo.vision\n\n{pin}\n\nВведите код в загрузчике за 2 минуты. Никому его не передавайте.")
        except (ClientError,TimeoutError,KeyError,ValueError) as e:
            print("OAuth failed:",type(e).__name__,flush=True)
            raise web.HTTPBadGateway()
    @routes.post("/v2/{method:login|account|logout}")
    async def api(r):
        h=r.headers.get("Authorization","")
        if not h.startswith("Bearer "):raise web.HTTPUnauthorized()
        key=digest(h[7:])
        method=r.match_info["method"]
        now=int(time.time())
        if method=="login":
            ticket=codes.pop(key,None)
            if not ticket or ticket[0]<=time.time():raise web.HTTPUnauthorized()
            session=secrets.token_hex(32)
            with db.db:
                db.db.execute("DELETE FROM sessions WHERE expiry<=?",(now,))
                db.db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest(session),ticket[1],ticket[2],now+604800))
            return web.json_response(dict(session=session))
        if method=="logout":
            with db.db:db.db.execute("DELETE FROM sessions WHERE hash=?",(key,))
            return web.Response(status=204)
        row=db.db.execute("SELECT uid,name FROM sessions WHERE hash=? AND expiry>?",(key,now)).fetchone()
        if not row:raise web.HTTPUnauthorized()
        return web.json_response(db.account(*row))
    app.add_routes(routes)
    return app

async def backups(db):
    while True:
        try: db.backup()
        except Exception as e: print("Backup failed:",type(e).__name__,flush=True)
        await asyncio.sleep(3600)

async def main():
    origin=os.environ["EMO_PUBLIC_URL"]
    if not origin.startswith("https://"):raise ValueError("HTTPS required")
    db=Store(os.getenv("DATABASE_PATH","/app/data/emo.db"))
    app=application(db,origin,os.environ["DISCORD_CLIENT_SECRET"],os.getenv("DISCORD_CLIENT_ID","1585249981848354839"))
    runner=web.AppRunner(app,access_log=None)
    await runner.setup()
    task=asyncio.create_task(backups(db))
    try:
        await web.TCPSite(runner,"0.0.0.0",int(os.getenv("PORT","8000"))).start()
        async with build(db) as bot:await bot.start(os.environ["DISCORD_BOT_TOKEN"])
    finally:
        task.cancel()
        await runner.cleanup()
        db.db.close()

if __name__=="__main__":asyncio.run(main())
