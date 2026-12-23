import os,time
import discord
from discord import app_commands as ac
from database import OWNER,FOREVER

GUILD=discord.Object(id=1585245268842909740)
ADMINS={int(x) for x in os.getenv("EMO_ADMIN_IDS","").split(",") if x.strip()}

def allowed(i,owner_only=False):
    return bool(i.guild_id==GUILD.id and i.guild and
        (i.user.id in (OWNER,i.guild.owner_id) or (not owner_only and i.user.id in ADMINS)))

def status(db,uid):
    r=db.get(uid)
    if not r: return "Лицензии нет"
    if r['banned']: return "Доступ заблокирован"
    if r['expiry']<=time.time(): return "Доступ неактивен"
    return "Бессрочно" if r['expiry']==FOREVER else f"До <t:{r['expiry']}:f>"

async def reply(i,text):
    await i.response.send_message(embed=discord.Embed(title="emo.vision",description=text,color=0x171717),
        ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

class Bot(discord.Client):
    async def setup_hook(self):
        await self.tree.sync(guild=GUILD)

def build(db):
    client=Bot(intents=discord.Intents(guilds=True))
    tree=client.tree=ac.CommandTree(client)

    @tree.command(name="license",description="Моя лицензия",guild=GUILD)
    async def license_info(i:discord.Interaction):
        a=db.account(i.user.id,i.user.name)
        await reply(i,f"Discord ID {i.user.id}\n"+status(db,i.user.id)+("\n"+a['key'] if a['active'] else ""))

    async def manage(i,user,action,days=0):
        if not allowed(i,action=="lifetime") or user.bot:
            return await reply(i,"Нет доступа или выбран бот.")
        if action!="check":
            try: db.change(i.user.id,action,user.id,days)
            except ValueError as e: return await reply(i,str(e))
        await reply(i,f"Discord ID {user.id}\n"+status(db,user.id))

    def register(action,desc,timed=False):
        if timed:
            async def handler(i:discord.Interaction,user:discord.Member,days:ac.Range[int,1,3650]):
                await manage(i,user,action,days)
        else:
            async def handler(i:discord.Interaction,user:discord.Member):
                await manage(i,user,action)
        tree.command(name=action,description=desc,guild=GUILD)(handler)

    for name,desc in dict(issue="Выдать доступ на число дней",extend="Продлить активный доступ",
        lifetime="Бессрочная лицензия",revoke="Отозвать лицензию",check="Проверить лицензию",
        ban="Заблокировать доступ к программе",unban="Снять блокировку доступа").items():
        register(name,desc,name in ("issue","extend"))

    @tree.command(name="stats",description="Статистика лицензий",guild=GUILD)
    async def stats(i:discord.Interaction):
        if not allowed(i): return await reply(i,"Нет доступа.")
        total,active,banned=db.db.execute("SELECT COUNT(*),SUM(expiry>? AND banned=0),SUM(banned) FROM licenses",(time.time(),)).fetchone()
        await reply(i,f"Всего записей {total}\nАктивных {active}\nБлокировок {banned}")

    @tree.command(name="licenses",description="Список лицензий по страницам",guild=GUILD)
    async def licenses(i:discord.Interaction,page:ac.Range[int,1,100000]=1):
        if not allowed(i): return await reply(i,"Нет доступа.")
        rows=db.db.execute("SELECT uid FROM licenses ORDER BY uid LIMIT 15 OFFSET ?",((page-1)*15,))
        await reply(i,"\n".join(f"{r[0]} · {status(db,r[0])}" for r in rows) or "Нет записей.")
    return client
