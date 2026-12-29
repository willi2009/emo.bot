import asyncio,os,time,secrets,hashlib,re,html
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
    pending,approved={},{}
    with db.db:db.db.execute("CREATE TABLE IF NOT EXISTS avatars(uid TEXT PRIMARY KEY,hash TEXT)")
    def page(body,status=200):
        return web.Response(status=status,content_type="text/html",headers={"Content-Security-Policy":
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"},
            text='<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>emo.vision</title>'
            '<style>body{background:#101010;color:#fafafa;font:16px/1.6 "Segoe UI",sans-serif;max-width:420px;margin:14vh auto;padding:24px}'
            'p{color:#aaa}h1{font:600 34px monospace;letter-spacing:4px}button{width:100%;padding:13px;border:0;border-radius:8px;background:#fafafa;color:#111;font:600 15px "Segoe UI"}</style><b>emo.vision</b>'+body)
    trust=os.getenv("TRUST_PROXY")=="1"
    @web.middleware
    async def limit(request,handler):
        path=request.path
        if path not in ("/health","/","/mark.png","/preview.jpg"):
            now=time.time()
            ip=request.remote
            if trust: ip=request.headers.get("X-Forwarded-For",ip).split(",")[-1].strip()
            group="account" if path in ("/v2/account","/v2/logout","/v2/poll","/web/account","/web/logout") else "auth"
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
        response.headers["Referrer-Policy"]="no-referrer"
        # Всё, кроме самой страницы, не кэшируется
        response.headers["Cache-Control"]="no-cache" if request.path=="/" else "no-store"
        return response
    app=web.Application(middlewares=[headers,limit],client_max_size=1024)
    routes=web.RouteTableDef()
    @routes.get("/health")
    async def health(r):return web.json_response({"ok":True})
    here=os.path.dirname(os.path.abspath(__file__))
    @routes.get("/")
    async def site(r):return web.FileResponse(os.path.join(here,"site.html"),headers={"X-Content-Type-Options":"nosniff",
        "Content-Security-Policy":"default-src 'self'; script-src 'unsafe-inline' https://cdnjs.cloudflare.com; style-src 'unsafe-inline'; "
        "img-src 'self' blob: https://cdn.discordapp.com; frame-ancestors 'none'; base-uri 'none'"})
    @routes.get("/mark.png")
    async def mark(r):return web.FileResponse(os.path.join(here,"mark.png"))
    @routes.get("/download")
    async def get_loader(r):
        url=os.getenv("LOADER_URL","").strip()
        raise web.HTTPFound(url if url.startswith("https://") else "https://discord.gg/FJYnBa6gFF")
    def profile(row):
        data=db.account(*row)
        a=db.db.execute("SELECT hash FROM avatars WHERE uid=?",(row[0],)).fetchone()
        data["avatar"]=f"https://cdn.discordapp.com/avatars/{row[0]}/{a[0]}.png?size=128" if a and re.fullmatch("[0-9a-z_]+",a[0]) else None
        return data
    @routes.get("/web/account")
    async def web_account(r):
        row=db.db.execute("SELECT uid,name FROM sessions WHERE hash=? AND expiry>?",(digest(r.cookies.get("ev_web","")),int(time.time()))).fetchone()
        if not row:raise web.HTTPUnauthorized()
        return web.json_response(profile(row))
    @routes.post("/web/logout")
    async def web_logout(r):
        with db.db:db.db.execute("DELETE FROM sessions WHERE hash=?",(digest(r.cookies.get("ev_web","")),))
        resp=web.Response(status=204)
        resp.del_cookie("ev_web")
        return resp
    @routes.get("/preview.jpg")
    async def preview(r):
        path=os.path.join(here,"preview.jpg")
        if not os.path.isfile(path):raise web.HTTPNotFound()
        return web.FileResponse(path)
    @routes.get("/download/info")
    async def download(r):
        url=os.getenv("DOWNLOAD_URL","").strip()
        sha=os.getenv("DOWNLOAD_SHA256","").strip().lower()
        if not url.startswith("https://") or not re.fullmatch("[0-9a-f]{64}",sha):raise web.HTTPNotFound()
        return web.json_response({"url":url,"sha256":sha})
    @routes.get("/discord/start")
    async def start(r):
        now=time.time()
        for store in states,codes,pending,approved:
            for k,v in list(store.items()):
                if v[0]<=now:store.pop(k)
        if len(states)>=2000:raise web.HTTPTooManyRequests()
        state=secrets.token_urlsafe(32)
        challenge="web" if r.query.get("web") else r.query.get("challenge","")
        if challenge not in ("","web") and not re.fullmatch("[0-9a-f]{64}",challenge):raise web.HTTPBadRequest()
        states[state]=(now+300,challenge)
        url="https://discord.com/oauth2/authorize?"+urlencode(dict(client_id=client_id,redirect_uri=redirect,
            scope="identify",response_type="code",state=state))
        resp=web.Response(status=302,headers={"Location":url})
        resp.set_cookie("ev_state",state,httponly=True,secure=True,samesite="Lax",max_age=300)
        return resp
    @routes.get("/discord/callback")
    async def callback(r):
        state=r.query.get("state","")
        if not state or state!=r.cookies.get("ev_state"):raise web.HTTPForbidden()
        expiry,challenge=states.pop(state,(0,""))
        if expiry<=time.time():raise web.HTTPForbidden()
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
            avatar=str(user.get("avatar") or "")
            with db.db:db.db.execute("INSERT OR REPLACE INTO avatars VALUES(?,?)",(user["id"],avatar))
            if challenge=="web":
                session=secrets.token_hex(32)
                with db.db:db.db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest(session),user["id"],user["username"],int(time.time())+604800))
                resp=web.Response(status=302,headers={"Location":"/#cabinet"})
                resp.set_cookie("ev_web",session,httponly=True,secure=True,samesite="Lax",max_age=604800)
                return resp
            if challenge:
                token=secrets.token_urlsafe(32)
                pending[token]=(time.time()+120,challenge,user["id"],user["username"])
                resp=page(f'<p>Вход как @{html.escape(user["username"])}. Сверьте код с кодом в загрузчике:</p><h1>{challenge[:6].upper()}</h1>'
                    '<p>Подтверждайте только если вы сами открыли загрузчик и коды совпадают. Если ссылку вам прислали, закройте страницу.</p>'
                    f'<form method="post" action="/discord/confirm"><input type="hidden" name="token" value="{token}"><button>Коды совпадают, войти</button></form>')
                resp.set_cookie("ev_confirm",token,httponly=True,secure=True,samesite="Strict",max_age=120)
                return resp
            pin=secrets.token_hex(8).upper()
            codes[digest(pin)]=(time.time()+120,user["id"],user["username"])
            return web.Response(text=f"emo.vision\n\n{pin}\n\nВведите код в загрузчике за 2 минуты. Никому его не передавайте.")
        except (ClientError,TimeoutError,KeyError,ValueError) as e:
            print("OAuth failed:",type(e).__name__,flush=True)
            raise web.HTTPBadGateway()
    @routes.post("/discord/confirm")
    async def confirm(r):
        token=str((await r.post()).get("token",""))
        if not token or token!=r.cookies.get("ev_confirm"):raise web.HTTPForbidden()
        item=pending.pop(token,None)
        if not item or item[0]<=time.time():raise web.HTTPForbidden()
        approved[item[1]]=(time.time()+60,item[2],item[3])
        return page("<p>Вход подтверждён. Вернитесь в загрузчик, эту вкладку можно закрыть.</p>")
    @routes.post("/v2/{method:login|account|logout|poll}")
    async def api(r):
        h=r.headers.get("Authorization","")
        if not h.startswith("Bearer "):raise web.HTTPUnauthorized()
        key=digest(h[7:])
        method=r.match_info["method"]
        now=int(time.time())
        if method in ("login","poll"):
            if method=="poll":
                ticket=approved.pop(key,None)
                if not ticket:return web.Response(status=202)
            else:ticket=codes.pop(key,None)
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
        return web.json_response(profile(row))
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
