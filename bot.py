import discord
from discord.ext import commands
from collections import defaultdict
import datetime
import re

# ================= НАСТРОЙКИ =================
TOKEN = "MTU4NjUxODY5ODc2MjY5ODgxNQ.GYFwQ8.P3IvbB267SNUuki_pum1Kotm_SYYOCtTC9CSro"
LOG_CHANNEL_ID = 1586520528506851328  # ID канала для логов

# Белый список ID (Владелец, тех. админы, которым разрешено всё)
WHITELIST_IDS = [
    1548195819302297611,  # Замените на свой Discord ID
    1572359616329941153,
    
]

# Настройки Анти-Краша
CRASH_LIMIT = 2          # Максимум опасных действий (удаление каналов/ролей, баны)
CRASH_SECONDS = 10       # За сколько секунд

# Настройки Анти-Спама
SPAM_LIMIT = 5           # Максимум сообщений
SPAM_SECONDS = 10      # За сколько секунд
MUTE_MINUTES = 10        # Мут за флуд (в минутах)
MAX_MENTIONS = 4         # Максимум упоминаний в одном сообщении
# =============================================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)

user_messages = defaultdict(list)
crash_actions = defaultdict(list)
URL_REGEX = re.compile(r"(https?://\S+|discord\.gg/\S+|discordapp\.com/invite/\S+)", re.IGNORECASE)


async def send_log(guild: discord.Guild, title: str, description: str, color=discord.Color.red()):
    channel = guild.get_channel(LOG_CHANNEL_ID)
    if channel:
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        await channel.send(embed=embed)


def is_trusted(guild: discord.Guild, user_id: int) -> bool:
    """Проверка, является ли пользователь владельцем или в белом списке"""
    return user_id == guild.owner_id or user_id == bot.user.id or user_id in WHITELIST_IDS


async def punish_crasher(guild: discord.Guild, user: discord.Member, reason: str):
    """Снятие всех ролей и бан при попытке краша"""
    if not user or is_trusted(guild, user.id):
        return

    try:
        # 1. Пытаемся снять все роли, которые бот может снять
        roles_to_remove = [r for r in user.roles if r != guild.default_role and r < guild.me.top_role]
        if roles_to_remove:
            await user.remove_roles(*roles_to_remove, reason=f"Анти-Краш: {reason}")
        
        # 2. Выдаем бан
        await guild.ban(user, reason=f"Анти-Краш: {reason}")

        await send_log(
            guild,
            "🚨 ТРЕВОГА: Предотвращена попытка краша!",
            f"**Нарушитель:** {user.mention} (`{user.id}`)\n"
            f"**Причина:** {reason}\n"
            f"**Действие:** Все роли сняты, аккаунт заблокирован.",
            color=discord.Color.dark_red()
        )
    except discord.Forbidden:
        await send_log(
            guild,
            "⚠️ Ошибка Анти-Краша",
            f"Не удалось наказать {user.mention} (`{user.id}`) за **{reason}**! "
            f"Поднимите роль бота выше всех ролей стаффа!",
            color=discord.Color.orange()
        )


async def register_crash_action(guild: discord.Guild, executor_id: int, action_name: str):
    """Учет опасных действий стаффа"""
    if is_trusted(guild, executor_id):
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    crash_actions[executor_id] = [
        t for t in crash_actions[executor_id]
        if (now - t).total_seconds() <= CRASH_SECONDS
    ]
    crash_actions[executor_id].append(now)

    if len(crash_actions[executor_id]) > CRASH_LIMIT:
        crash_actions[executor_id].clear()
        member = guild.get_member(executor_id)
        if member:
            await punish_crasher(guild, member, f"Массовое действие: {action_name}")


# ================= СОБЫТИЯ АНТИ-КРАША =================

@bot.event
async def on_guild_channel_delete(channel):
    async for entry in channel.guild.audit_logs(limit=1, action=discord.AuditLogAction.channel_delete):
        await register_crash_action(channel.guild, entry.user.id, "Удаление каналов")
        break


@bot.event
async def on_guild_role_delete(role):
    async for entry in role.guild.audit_logs(limit=1, action=discord.AuditLogAction.role_delete):
        await register_crash_action(role.guild, entry.user.id, "Удаление ролей")
        break


@bot.event
async def on_member_ban(guild, user):
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.ban):
        if entry.target.id == user.id:
            await register_crash_action(guild, entry.user.id, "Массовые баны участников")
            break


@bot.event
async def on_member_remove(member):
    # Проверка, был ли это кик
    async for entry in member.guild.audit_logs(limit=1, action=discord.AuditLogAction.kick):
        if entry.target.id == member.id:
            if (datetime.datetime.now(datetime.timezone.utc) - entry.created_at).total_seconds() < 5:
                await register_crash_action(member.guild, entry.user.id, "Массовые кики участников")
            break


@bot.event
async def on_member_join(member):
    # Защита от добавления левых (краш) ботов на сервер
    if member.bot:
        async for entry in member.guild.audit_logs(limit=1, action=discord.AuditLogAction.bot_add):
            if entry.target.id == member.id:
                if not is_trusted(member.guild, entry.user.id):
                    await member.kick(reason="Анти-Краш: Несанкционированное добавление бота")
                    inviter = member.guild.get_member(entry.user.id)
                    if inviter:
                        await punish_crasher(member.guild, inviter, f"Добавление постороннего бота ({member.name})")
                break


# ================= АНТИ-СПАМ И МОДЕРАЦИЯ =================

async def mute_user(message: discord.Message, minutes: int, reason: str):
    try:
        duration = datetime.timedelta(minutes=minutes)
        await message.author.timeout(duration, reason=reason)
        await message.channel.send(
            f"🔇 {message.author.mention} получил мут на **{minutes} мин.** Причина: **{reason}**",
            delete_after=10
        )
        await send_log(
            message.guild,
            "🛡️ Авто-модерация: Мут",
            f"**Нарушитель:** {message.author.mention} (`{message.author.id}`)\n"
            f"**Канал:** {message.channel.mention}\n"
            f"**Причина:** {reason}\n"
            f"**Срок:** {minutes} мин."
        )
    except discord.Forbidden:
        pass


@bot.event
async def on_ready():
    print(f"✅ Бот {bot.user} запущен! Защита Анти-Спам и Анти-Краш активна.")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    if message.author.guild_permissions.administrator or is_trusted(message.guild, message.author.id):
        await bot.process_commands(message)
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    user_id = message.author.id

    # 1. Анти-ссылки
    if URL_REGEX.search(message.content):
        await message.delete()
        await mute_user(message, 30, "Отправка ссылок / рекламы")
        return

    # 2. Анти-масс-пинг
    if len(message.mentions) > MAX_MENTIONS:
        await message.delete()
        await mute_user(message, 15, f"Массовые упоминания ({len(message.mentions)} чел.)")
        return

    # 3. Анти-капс
    letters = [c for c in message.content if c.isalpha()]
    if len(letters) > 10:
        upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper_ratio > 0.7:
            await message.delete()
            await message.channel.send(f"⚠️ {message.author.mention}, не пишите КАПСОМ!", delete_after=5)
            return

    # 4. Анти-флуд
    user_messages[user_id] = [
        t for t in user_messages[user_id]
        if (now - t).total_seconds() <= SPAM_SECONDS
    ]
    user_messages[user_id].append(now)

    if len(user_messages[user_id]) > SPAM_LIMIT:
        user_messages[user_id].clear()
        await message.channel.purge(limit=SPAM_LIMIT + 1, check=lambda m: m.author.id == user_id)
        await mute_user(message, MUTE_MINUTES, "Флуд сообщениями")
        return

    await bot.process_commands(message)


@bot.command()
@commands.has_permissions(manage_messages=True)
async def clear(ctx, amount: int = 10):
    await ctx.channel.purge(limit=amount + 1)
    await ctx.send(f"🧹 Удалено **{amount}** сообщений.", delete_after=4)


bot.run(TOKEN)
