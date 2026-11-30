import os
import re
import json
import random
import asyncio
import unicodedata
from collections import defaultdict, deque

import discord
from discord import app_commands

# =========================================================
# CONFIGURATION
# =========================================================

TOKEN = os.environ["DISCORD_BOT_TOKEN"]
OWNER_ID = 1236060274943983676

DATA_FILE = "bot_data.json"
WAIT_INTERVAL = 300  # 5 minutes

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

enabled = True
owner_away = False

pending = {}
channel_languages = {}
wallets = {}
inventories = {}
market_listings = {}
trade_offers = {}
user_cooldowns = {}
hunger_data = {}
health_data = {}
downed_players = {}

waiting_tasks = {}
conversation_history = defaultdict(lambda: deque(maxlen=8))
last_responses = {}


# =========================================================
# DATA STORAGE
# =========================================================

def load_data():
    global pending, channel_languages, wallets, inventories, market_listings, trade_offers, hunger_data, health_data, downed_players

    if not os.path.exists(DATA_FILE):
        return

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        pending = {
            int(user_id): info
            for user_id, info in data.get("pending", {}).items()
        }

        channel_languages = {
            int(channel_id): language
            for channel_id, language
            in data.get("channel_languages", {}).items()
        }
        wallets = {int(uid): int(amount) for uid, amount in data.get("wallets", {}).items()}
        inventories = {int(uid): items for uid, items in data.get("inventories", {}).items()}
        market_listings = {str(lid): listing for lid, listing in data.get("market_listings", {}).items()}
        trade_offers = {str(tid): offer for tid, offer in data.get("trade_offers", {}).items()}
        user_cooldowns.update(data.get("cooldowns", {}))
        hunger_data.update({int(uid): info for uid, info in data.get("hunger_data", {}).items()})
        health_data.update({int(uid): int(value) for uid, value in data.get("health_data", {}).items()})
        downed_players.update({int(uid): info for uid, info in data.get("downed_players", {}).items()})

    except (json.JSONDecodeError, OSError, ValueError):
        print("Could not load saved data.")


def save_data():
    data = {
        "pending": pending,
        "channel_languages": channel_languages,
        "wallets": wallets,
        "inventories": inventories,
        "market_listings": market_listings,
        "trade_offers": trade_offers,
        "cooldowns": user_cooldowns,
        "hunger_data": hunger_data,
        "health_data": health_data,
        "downed_players": downed_players
    }

    try:
        with open(DATA_FILE, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)
    except OSError as error:
        print(f"Could not save data: {error}")


def is_owner(user):
    return user.id == OWNER_ID


# =========================================================
# BOT STARTUP
# =========================================================

@bot.event
async def on_ready():
    load_data()

    try:
        synced = await tree.sync()
        print(f"Synced {len(synced)} commands.")
    except Exception as error:
        print(f"Command sync error: {error}")

    # Restart reminders for requests that were still pending.
    for user_id, info in pending.items():
        channel_id = info.get("channel_id")

        if channel_id:
            start_waiting_reminders(user_id, channel_id)

    print(f"Bot connected as {bot.user}")


# =========================================================
# GLOBAL DISABLED CHECK
# =========================================================

@tree.interaction_check
async def global_check(interaction: discord.Interaction):

    if not enabled:
        command = interaction.command
        command_name = command.name if command else None

        if is_owner(interaction.user) and command_name == "on":
            return True

        if not interaction.response.is_done():
            await interaction.response.send_message(
                "The bot is currently disabled. Please try again later.",
                ephemeral=True
            )

        return False

    return True


# =========================================================
# WAITING MESSAGES
# =========================================================

WAITING_MESSAGES = {
    "es": [
        "Seguís esperando. Forsaken ya te habría eliminado tres veces.",
        "La solicitud sigue pendiente. Paciencia, superviviente.",
        "El Owner todavía no respondió. Mientras tanto, no te conviertas en un killer.",
        "Seguimos esperando. Esto está tardando más que una partida de Forsaken.",
        "Tu solicitud sigue ahí. No desapareció, tranqui.",
        "El Owner debe estar ocupado. No hace falta perseguirlo por todo el servidor.",
        "Todavía no hay respuesta. La tensión está peor que en el último segundo de una partida.",
        "Seguís en espera. Aprovechá para descansar un rato.",
        "La solicitud sigue pendiente. El suspenso es parte de la experiencia.",
        "Todavía no te dieron acceso. No empieces a romper las puertas.",
        "Seguimos esperando. Ni el matchmaking tarda tanto.",
        "El Owner aún no volvió con una respuesta. Seguimos vivos."
    ],
    "en": [
        "Still waiting. Forsaken would have eliminated you three times by now.",
        "Your request is still pending. Stay patient, survivor.",
        "The Owner has not replied yet. Don't turn into a killer.",
        "Still waiting. This is taking longer than a Forsaken match.",
        "Your request is still here. Don't worry, it wasn't forgotten.",
        "The Owner might be busy. No need to chase them around the server.",
        "No answer yet. The suspense is worse than the final seconds of a match.",
        "You're still waiting. Take a break for a moment.",
        "Your request is pending. Enjoy the suspense.",
        "Access hasn't been granted yet. Don't start breaking doors.",
        "Still waiting. Even matchmaking feels faster.",
        "The Owner hasn't returned with an answer yet. We're still alive."
    ]
}


def stop_waiting_reminders(user_id):
    task = waiting_tasks.pop(user_id, None)

    if task and not task.done():
        task.cancel()


def start_waiting_reminders(user_id, channel_id):

    stop_waiting_reminders(user_id)

    async def reminder_loop():
        try:
            while user_id in pending:
                await asyncio.sleep(WAIT_INTERVAL)

                if user_id not in pending:
                    break

                if not enabled:
                    continue

                channel = bot.get_channel(channel_id)

                if channel:
                    language = channel_languages.get(channel_id, "en")
                    message = random.choice(WAITING_MESSAGES[language])

                    await channel.send(message)

        except asyncio.CancelledError:
            pass
        except discord.HTTPException as error:
            print(f"Waiting message error: {error}")

    waiting_tasks[user_id] = asyncio.create_task(reminder_loop())


# =========================================================
# ACCESS REQUEST
# =========================================================

@tree.command(name="request", description="Request access")
async def request(interaction: discord.Interaction):

    if owner_away:
        return await interaction.response.send_message(
            "The owner is currently unavailable. Please wait until they return.",
            ephemeral=True
        )

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Please submit your request inside the server.",
            ephemeral=True
        )

    if interaction.user.id in pending:
        return await interaction.response.send_message(
            "You already have a pending request. Please wait for the owner.",
            ephemeral=True
        )

    pending[interaction.user.id] = {
        "channel_id": interaction.channel_id,
        "guild_id": interaction.guild_id
    }

    save_data()
    start_waiting_reminders(
        interaction.user.id,
        interaction.channel_id
    )

    try:
        owner = await bot.fetch_user(OWNER_ID)

        await owner.send(
            "**NEW ACCESS REQUEST!**\n\n"
            f"User: {interaction.user} ({interaction.user.id})\n"
            f"Server: {interaction.guild.name}\n"
            f"Channel: #{interaction.channel.name}\n\n"
            "Use /pending to review requests."
        )

        await interaction.response.send_message(
            "Your request has been sent to the owner. Please wait for approval."
        )

    except discord.Forbidden:
        await interaction.response.send_message(
            "Your request was registered, but the owner could not be notified by DM.",
            ephemeral=True
        )

    except discord.HTTPException:
        await interaction.response.send_message(
            "Your request was registered, but the notification failed.",
            ephemeral=True
        )


# =========================================================
# VIEW PENDING REQUESTS
# =========================================================

@tree.command(name="pending", description="View pending requests")
async def pending_cmd(interaction: discord.Interaction):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    if not pending:
        return await interaction.response.send_message(
            "No pending requests.",
            ephemeral=True
        )

    users = "\n".join(
        f"<@{user_id}> — ID: `{user_id}`"
        for user_id in pending
    )

    await interaction.response.send_message(
        f"**Pending requests:**\n{users}",
        ephemeral=True
    )


# =========================================================
# PRIVATE ASSIGN FORM
# =========================================================

class AssignModal(discord.ui.Modal, title="Assign AnyDesk credentials"):

    anydesk_id = discord.ui.TextInput(
        label="AnyDesk ID",
        placeholder="Enter the AnyDesk ID",
        required=True,
        max_length=30
    )

    password = discord.ui.TextInput(
        label="AnyDesk password",
        placeholder="Enter the AnyDesk password",
        required=True,
        max_length=100
    )

    def __init__(self, member, source_channel_id):
        super().__init__()
        self.member = member
        self.source_channel_id = source_channel_id

    async def on_submit(self, interaction: discord.Interaction):

        await interaction.response.defer(ephemeral=True)

        try:
            await self.member.send(
                "**ACCESS APPROVED!**\n\n"
                f"AnyDesk ID: `{self.anydesk_id.value}`\n"
                f"Password: `{self.password.value}`"
            )

            request_info = pending.pop(self.member.id, None)
            save_data()
            stop_waiting_reminders(self.member.id)

            channel_id = (
                request_info.get("channel_id")
                if request_info
                else self.source_channel_id
            )

            channel = bot.get_channel(channel_id)

            if channel:
                await channel.send(
                    "ACCESS APPROVED! Please check your DMs for your AnyDesk credentials."
                )

            await interaction.followup.send(
                "Credentials sent successfully by DM.",
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.followup.send(
                "Could not send credentials. The user's DMs may be closed.",
                ephemeral=True
            )

        except discord.HTTPException:
            await interaction.followup.send(
                "Something went wrong while sending the credentials.",
                ephemeral=True
            )


@tree.command(name="assign", description="Manually assign AnyDesk credentials")
@app_commands.describe(member="User receiving access")
async def assign(
    interaction: discord.Interaction,
    member: discord.Member
):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    await interaction.response.send_modal(
        AssignModal(member, interaction.channel_id)
    )


# =========================================================
# DENY REQUEST
# =========================================================

@tree.command(name="deny", description="Deny an access request")
async def deny(
    interaction: discord.Interaction,
    member: discord.Member
):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    pending.pop(member.id, None)
    save_data()
    stop_waiting_reminders(member.id)

    try:
        await member.send("Your access request has been denied.")

        await interaction.response.send_message(
            "Request denied and user notified.",
            ephemeral=True
        )

    except discord.Forbidden:
        await interaction.response.send_message(
            "Request denied, but the user could not be notified by DM.",
            ephemeral=True
        )


# =========================================================
# REVOKE NOTICE
# =========================================================

@tree.command(name="revoke", description="Send an access revocation notice")
async def revoke(
    interaction: discord.Interaction,
    member: discord.Member
):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    try:
        await member.send(
            "Your access has been revoked. "
            "The owner must also change the AnyDesk password "
            "or disable unattended access manually."
        )

        await interaction.response.send_message(
            "Revocation notice sent. Remember to change AnyDesk access manually.",
            ephemeral=True
        )

    except discord.Forbidden:
        await interaction.response.send_message(
            "Could not notify the user by DM.",
            ephemeral=True
        )


# =========================================================
# STATUS
# =========================================================

@tree.command(name="status", description="Check bot status")
async def status(interaction: discord.Interaction):

    owner_status = "Away" if owner_away else "Available"
    bot_status = "Online" if enabled else "Disabled"

    language = channel_languages.get(
        interaction.channel_id,
        "Not configured"
    )

    await interaction.response.send_message(
        f"Bot: {bot_status}\n"
        f"Owner: {owner_status}\n"
        f"Channel language: {language}\n"
        f"Pending requests: {len(pending)}",
        ephemeral=True
    )


# =========================================================
# LANGUAGE PER CHANNEL
# =========================================================

@tree.command(
    name="idioma",
    description="Set the conversation language for this channel"
)
@app_commands.describe(language="Choose the language")
@app_commands.choices(language=[
    app_commands.Choice(name="Español", value="es"),
    app_commands.Choice(name="English", value="en"),
    app_commands.Choice(name="Desactivar conversación", value="off")
])
async def idioma(
    interaction: discord.Interaction,
    language: app_commands.Choice[str]
):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    channel_id = interaction.channel_id

    if language.value == "off":
        channel_languages.pop(channel_id, None)
        save_data()

        return await interaction.response.send_message(
            "Conversation mode disabled in this channel.",
            ephemeral=True
        )

    channel_languages[channel_id] = language.value
    save_data()

    message = (
        "El bot hablará en español en este canal."
        if language.value == "es"
        else "The bot will speak English in this channel."
    )

    await interaction.response.send_message(
        message,
        ephemeral=True
    )


@tree.command(
    name="canales",
    description="View channels with conversation enabled"
)
async def canales(interaction: discord.Interaction):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    if not channel_languages:
        return await interaction.response.send_message(
            "No conversation channels configured. Use /idioma.",
            ephemeral=True
        )

    lines = []

    for channel_id, language in channel_languages.items():
        name = "Español" if language == "es" else "English"
        lines.append(f"<#{channel_id}> — {name}")

    await interaction.response.send_message(
        "**Configured conversation channels:**\n" + "\n".join(lines),
        ephemeral=True
    )


# =========================================================
# OWNER CONTROLS
# =========================================================

@tree.command(name="off", description="Disable bot")
async def off(interaction: discord.Interaction):
    global enabled

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    enabled = False

    await interaction.response.send_message(
        "Bot disabled.",
        ephemeral=True
    )


@tree.command(name="on", description="Enable bot")
async def on(interaction: discord.Interaction):
    global enabled

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    enabled = True

    await interaction.response.send_message(
        "Bot enabled.",
        ephemeral=True
    )


@tree.command(name="away", description="Mark owner unavailable")
async def away(interaction: discord.Interaction):
    global owner_away

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    owner_away = True

    await interaction.response.send_message(
        "You are marked as away.",
        ephemeral=True
    )


@tree.command(name="back", description="Mark owner available")
async def back(interaction: discord.Interaction):
    global owner_away

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    owner_away = False

    await interaction.response.send_message(
        "You are back.",
        ephemeral=True
    )


@tree.command(name="shutdown", description="Stop the bot")
async def shutdown(interaction: discord.Interaction):

    if not is_owner(interaction.user):
        return await interaction.response.send_message(
            "Not authorized.",
            ephemeral=True
        )

    await interaction.response.send_message(
        "Bot shutting down.",
        ephemeral=True
    )

    await bot.close()


# =========================================================
# CONVERSATION VOCABULARY
# =========================================================

RESPONSES = {

    "greeting": {
        "es": [
            "Qué onda.",
            "Buenas, qué se cuenta.",
            "Ey, todo bien?",
            "Acá andamos. Qué pasó?",
            "Mirá quién apareció.",
            "Qué hacés por acá.",
            "Buenas, decime.",
            "Hola. Qué necesitás?",
            "Todo tranquilo por acá.",
            "Al fin alguien habla."
        ],
        "en": [
            "Hey, what's up?",
            "Yo, how's it going?",
            "Well, look who's here.",
            "Hey there. What's going on?",
            "What's good?",
            "I'm here. What's up?",
            "Hey, tell me.",
            "How's it going?",
            "Look who showed up.",
            "What's happening?"
        ]
    },

    "how_are_you": {
        "es": [
            "Bastante bien, sobreviviendo al servidor.",
            "Todo tranqui por acá. Y vos?",
            "Funcionando, que ya es bastante.",
            "Bien. No me puedo quejar, todavía.",
            "Como siempre, esperando que pase algo interesante.",
            "Todo en orden. Qué hay de nuevo?",
            "Más estable que un killer con mala conexión.",
            "Acá, aguantando."
        ],
        "en": [
            "Pretty good, surviving the server.",
            "Doing fine. How about you?",
            "Still functioning, which is something.",
            "Can't complain. Not yet.",
            "Waiting for something interesting to happen.",
            "All good over here.",
            "More stable than a laggy killer.",
            "I'm doing alright."
        ]
    },

    "thanks": {
        "es": [
            "De nada.",
            "Tranqui.",
            "No hay drama.",
            "Para eso estamos.",
            "Todo bien.",
            "Un gusto.",
            "No fue nada.",
            "Cuando quieras."
        ],
        "en": [
            "You're welcome.",
            "No problem.",
            "Anytime.",
            "Glad to help.",
            "All good.",
            "Don't mention it.",
            "No worries.",
            "Happy to help."
        ]
    },

    "bye": {
        "es": [
            "Nos vemos.",
            "Dale, cuidate.",
            "Hasta la próxima.",
            "Que te vaya bien.",
            "Nos cruzamos después.",
            "Chau, no hagas desastre.",
            "Suerte por ahí."
        ],
        "en": [
            "See you.",
            "Take care.",
            "Catch you later.",
            "Have a good one.",
            "Until next time.",
            "Bye, don't cause chaos.",
            "Good luck out there."
        ]
    },

    "forsaken": {
        "es": [
            "Forsaken es básicamente correr por tu vida y fingir que tenés un plan.",
            "El verdadero enemigo de Forsaken es el lag.",
            "Un segundo estás tranquilo y al siguiente estás viendo la pantalla de derrota.",
            "Forsaken tiene una habilidad especial para arruinarte el día.",
            "No confíes en nadie. Ni en tus propios reflejos.",
            "La partida iba bien hasta que apareció el killer.",
            "En Forsaken todos tienen un plan hasta que empieza la persecución.",
            "Ese momento en que te escondés y el killer viene directo hacia vos.",
            "La supervivencia es temporal. El sufrimiento es permanente.",
            "Forsaken: donde cada esquina tiene una mala noticia.",
            "El verdadero terror es que tu compañero no sepa reparar.",
            "Hay partidas que se ganan y otras que se sobreviven."
        ],
        "en": [
            "Forsaken is basically running for your life and pretending you have a plan.",
            "The real enemy in Forsaken is lag.",
            "One second you're chilling, the next you're watching the defeat screen.",
            "Forsaken has a special talent for ruining your day.",
            "Trust nobody. Not even your own reflexes.",
            "The match was going well until the killer showed up.",
            "Everyone has a plan until the chase starts.",
            "That moment when you hide and the killer walks straight toward you.",
            "Survival is temporary. The suffering is permanent.",
            "Forsaken: every corner comes with bad news.",
            "The real horror is when your teammate doesn't know how to repair.",
            "Some matches are won. Others are simply survived."
        ]
    },

    "roblox": {
        "es": [
            "Roblox tiene de todo. Hasta juegos que parecen hechos a las tres de la mañana.",
            "Entrás por cinco minutos y terminás jugando dos horas.",
            "Un día normal en Roblox nunca es realmente normal.",
            "Hay juegos buenos y después están esas experiencias inexplicables.",
            "Roblox siempre encuentra una forma de sorprender."
        ],
        "en": [
            "Roblox has everything, including games that look made at 3 AM.",
            "You join for five minutes and end up playing for two hours.",
            "A normal day on Roblox is never really normal.",
            "There are good games, and then there are those questionable experiences.",
            "Roblox always finds a way to surprise you."
        ]
    },

    "joke": {
        "es": [
            "Mi sentido del humor necesita una actualización.",
            "Tengo un chiste, pero capaz es demasiado malo.",
            "JAJA, eso estuvo bastante bueno.",
            "No sé si reírme o preocuparme.",
            "El servidor no estaba preparado para semejante comentario.",
            "Eso merece un momento de silencio."
        ],
        "en": [
            "My sense of humor needs an update.",
            "I have a joke, but it might be terrible.",
            "Okay, that was actually funny.",
            "I don't know whether to laugh or worry.",
            "The server wasn't ready for that comment.",
            "That deserves a moment of silence."
        ]
    },

    "bored": {
        "es": [
            "El aburrimiento está ganando otra vez.",
            "Habría que inventar algún desastre para entretenerse.",
            "Podrías jugar algo, pero seguro terminás tilt.",
            "Momento perfecto para hacer absolutamente nada.",
            "El servidor está más tranquilo que nunca."
        ],
        "en": [
            "Boredom is winning again.",
            "We need to invent some chaos for entertainment.",
            "You could play something, but you'll probably get tilted.",
            "Perfect time to do absolutely nothing.",
            "The server is quieter than ever."
        ]
    },

    "insult": {
        "es": [
            "Mucho ruido para tan pocos argumentos.",
            "Cuando tengas un fact, avisame.",
            "Te faltó el argumento, pero te sobró confianza.",
            "Eso fue un insulto o estabas pensando en voz alta?",
            "La seguridad con la que lo dijiste no lo hace verdad.",
            "Podés intentarlo otra vez, capaz esta vez sale un argumento.",
            "No confundas hablar fuerte con tener razón.",
            "Te escuché. Ahora falta que tenga sentido.",
            "Qué buen discurso. Lástima que no tenía contenido.",
            "Si era para impresionar, todavía falta."
        ],
        "en": [
            "A lot of noise for very few arguments.",
            "Let me know when you have an actual fact.",
            "You forgot the argument but kept the confidence.",
            "Was that an insult or were you thinking out loud?",
            "Confidence doesn't make it true.",
            "Try again. Maybe an argument will show up this time.",
            "Don't confuse being loud with being right.",
            "I heard you. Now make it make sense.",
            "Nice speech. Shame it had no point.",
            "If that was supposed to impress me, keep trying."
        ]
    },

    "who_are_you": {
        "es": [
            "Soy el bot del servidor. No soy una IA, todo lo que digo está programado.",
            "Soy Bot Windows. Estoy acá para conversar y ayudar con los comandos.",
            "Un bot hecho a mano, con respuestas programadas y bastante vocabulario."
        ],
        "en": [
            "I'm the server bot. I'm not an AI; my responses are programmed.",
            "I'm Bot Windows. I'm here to chat and help with commands.",
            "A hand-coded bot with programmed responses and a lot of vocabulary."
        ]
    },

    "help": {
        "es": [
            "Decime qué necesitás y veo qué puedo hacer.",
            "Si es sobre acceso, podés usar /request.",
            "Podés hablarme directamente mencionándome.",
            "Estoy acá. Contame qué pasa."
        ],
        "en": [
            "Tell me what you need and I'll see what I can do.",
            "For access, you can use /request.",
            "You can talk to me directly by mentioning me.",
            "I'm here. Tell me what's going on."
        ]
    },

    "fallback": {
        "es": [
            "Interesante. Contame un poco más.",
            "No tengo una respuesta programada para eso todavía.",
            "A ver, explicame mejor qué querés decir.",
            "Puede ser. Qué más pasó?",
            "No entendí del todo, pero te estoy leyendo.",
            "Eso no estaba en mi lista de respuestas. Todavía.",
            "Necesito un poco más de contexto.",
            "Mmm. Desarrollá esa idea.",
            "No tengo ese dato, pero podemos hablarlo.",
            "Y después qué pasó?",
            "Eso suena interesante.",
            "No tengo una respuesta exacta para eso."
        ],
        "en": [
            "Interesting. Tell me a little more.",
            "I don't have a programmed response for that yet.",
            "Can you explain what you mean?",
            "Maybe. What happened next?",
            "I don't fully understand, but I'm listening.",
            "That wasn't in my response list. Yet.",
            "I need a little more context.",
            "Hmm. Explain that idea.",
            "I don't have that information, but we can talk about it.",
            "What happened after that?",
            "That sounds interesting.",
            "I don't have an exact answer for that."
        ]
    }
}



# =========================================================
# PROGRAMMED KNOWLEDGE: VIRTUAL PC, FEELINGS AND GAMES
# =========================================================

EXTRA_RESPONSES = {
    "pc_how": {
        "es": [
            "La PC virtual funciona de forma remota: te conectás usando AnyDesk con los datos que te entrega el Owner. Necesitás una conexión estable.",
            "Usás AnyDesk para controlar la PC virtual a distancia. Seguí las indicaciones que te envíen por DM."
        ],
        "en": [
            "The virtual PC works remotely: connect through AnyDesk using the details sent by the Owner. A stable internet connection is recommended.",
            "You control the virtual PC remotely with AnyDesk. Follow the instructions sent to you by DM."
        ]
    },
    "pc_request": {
        "es": [
            "Para pedir acceso a la PC, usá **/request** en este servidor. El Owner revisará tu solicitud.",
            "Pedí la PC con **/request**. Cuando aprueben tu solicitud, recibirás los datos por mensaje privado."
        ],
        "en": [
            "To request access to the PC, use **/request** in this server. The Owner will review your request.",
            "Use **/request** to ask for PC access. If approved, you'll receive the connection details by DM."
        ]
    },
    "pc_free": {
        "es": [
            "¡Sí! El acceso a la PC virtual es gratis. No tenés que pagar para solicitarla."
        ],
        "en": [
            "Yes! Access to the virtual PC is free. You don't have to pay to request it."
        ]
    },
    "pc_duration": {
        "es": [
            "Cada sesión de la PC virtual dura **6 horas**."
        ],
        "en": [
            "Each virtual PC session lasts **6 hours**."
        ]
    },
    "feel_sad": {
        "es": [
            "Uy, lamento que estés pasando por eso. Si querés, podés contarme qué pasó. Te leo.",
            "No tenés que fingir que todo está bien. ¿Querés hablar un rato?",
            "Qué bajón. Ojalá las cosas mejoren pronto. No estás molestando por contarlo."
        ],
        "en": [
            "I'm sorry you're going through that. If you want to talk about it, I'm here to listen.",
            "You don't have to pretend everything is fine. Want to talk for a bit?",
            "That sounds rough. I hope things get better soon. You're not bothering me by sharing."
        ]
    },
    "feel_angry": {
        "es": [
            "Se nota que estás con bronca. Tomate un segundo; si querés, contame qué pasó.",
            "Uf, suena frustrante. ¿Fue por algo del juego o pasó algo más?"
        ],
        "en": [
            "Sounds like you're angry. Take a breath; if you want, tell me what happened.",
            "Oof, that sounds frustrating. Was it the game, or something else?"
        ]
    },
    "feel_happy": {
        "es": [
            "EEEY, me alegro mucho. ¿Qué pasó? Contame.",
            "Esooo, qué bueno leer algo así. Disfrutalo.",
            "JAJA, esa energía sí se siente. Me alegro por vos."
        ],
        "en": [
            "Hey, that's great! What happened? Tell me.",
            "Love to hear that. Enjoy it!",
            "That good energy is contagious. Happy for you."
        ]
    },
    "feel_lonely": {
        "es": [
            "Sentirse solo puede pesar bastante. Si querés, podemos charlar un rato; también puede ayudar escribirle a alguien de confianza.",
            "Acá puedo acompañarte conversando un rato. ¿Querés contarme qué te hace sentir así?"
        ],
        "en": [
            "Feeling lonely can be really hard. We can chat for a while, and reaching out to someone you trust may help too.",
            "I can keep you company in a conversation. Want to tell me what's making you feel this way?"
        ]
    },
    "feel_stress": {
        "es": [
            "Parece que tenés muchas cosas encima. Probá hacer una pausa y respirar despacio. ¿Qué es lo que más te preocupa ahora?",
            "Uf, debe ser agotador. Vamos de a poco; no hace falta resolver todo de una."
        ],
        "en": [
            "It sounds like you have a lot on your mind. Take a short pause and breathe slowly. What's worrying you most right now?",
            "That sounds exhausting. One step at a time; you don't have to solve everything at once."
        ]
    },
    "forsaken_creator": {
        "es": [
            "Forsaken es el juego del que hablamos acá. Su creador es **c00lguy**.",
            "Dato de Forsaken: el creador que me indicaron es **c00lguy**."
        ],
        "en": [
            "Forsaken is the game we talk about here. Its creator is **c00lguy**.",
            "Forsaken fact: the creator I was told about is **c00lguy**."
        ]
    },
    "forsaken_game": {
        "es": [
            "Forsaken es un juego de Roblox con killers, survivors y persecuciones. No debo confundirlo con Fansaken, que es el juego de mi Owner.",
            "¿Forsaken? El juego de killers y survivors. Y sí: el creador es c00lguy."
        ],
        "en": [
            "Forsaken is a Roblox game with killers, survivors and chases. I should not confuse it with Fansaken, which is my Owner's game.",
            "Forsaken? The game with killers and survivors. And yes, its creator is c00lguy."
        ]
    },
    "feel_love": {
        "es": [
            "Uhhh, parece que alguien te mueve el piso JAJA. ¿Querés contarme?",
            "Eso suena importante para vos. ¿Cómo te sentís con esa persona?"
        ],
        "en": [
            "Ooh, sounds like someone has caught your attention. Want to tell me about it?",
            "That person seems important to you. How do you feel about them?"
        ]
    },
    "meme_67": {
        "es": [
            "SIX SEVEN. 67 JAJAJA, el meme nunca muere.",
            "Se activó el modo six seven.",
            "67... ya entendí la referencia JAJA."
        ],
        "en": [
            "SIX SEVEN 🗣️🔥",
            "67 LOL, that meme never dies.",
            "Six seven mode activated 💀",
            "67... I got the reference."
        ]
    },
    "meme": {
        "es": [
            "JAJAJA, referencia detectada.",
            "Eso ya es puro brainrot.",
            "No puede ser, estamos en modo meme otra vez.",
            "El internet está haciendo efecto en vos JAJA."
        ],
        "en": [
            "LOL, meme reference detected 💀",
            "That's pure brainrot.",
            "No way, we're in meme mode again.",
            "The internet is affecting you LOL."
        ]
    },
    "casual_chat": {
        "es": [
            "Acá tranqui, leyendo el chat. ¿Y vos qué onda?",
            "Todo bien por acá. ¿Qué contás?",
            "Nada nuevo por este lado JAJA. ¿Vos qué hacés?",
            "Acá andamos, listo para charlar."
        ],
        "en": [
            "Just chilling here and reading the chat. What's up with you?",
            "All good here. What's new?",
            "Not much on my side LOL. What are you up to?",
            "I'm here and ready to chat."
        ]
    },
    "bot_creator": {
        "es": [
            "Me creó y programó el Owner de este servidor, que también es el Owner de **Fansaken**.",
            "Fui creado por mi Owner. Y para que no haya confusión: mi Owner es el Owner de **Fansaken**, no de Forsaken."
        ],
        "en": [
            "I was created and programmed by this server's Owner, who is also the Owner of **Fansaken**.",
            "My Owner created me. Just to be clear: they're the Owner of **Fansaken**, not Forsaken."
        ]
    },
    "bot_owner": {
        "es": ["Mi Owner es **C00lguy**.", "C00lguy es mi Owner. Él está a cargo de este bot."],
        "en": ["My Owner is **C00lguy**.", "C00lguy is my Owner and is in charge of this bot."]
    },
    "pc_how": {
        "es": [
            "Para usar la PC virtual, primero pedí acceso con **/request**. Si el Owner aprueba, te manda por DM los datos de AnyDesk. Abrí AnyDesk, ingresá esos datos y conectate. Es gratis y cada sesión dura 6 horas.",
            "Es una computadora remota. Solicitála con **/request**; cuando te acepten, recibís el ID y la contraseña por privado. Después te conectás desde AnyDesk."
        ],
        "en": [
            "To use the virtual PC, request access with **/request**. If approved, the Owner sends your AnyDesk details by DM. Open AnyDesk and connect. It is free and each session lasts 6 hours.",
            "It's a remote computer. Use **/request**; once approved, you'll receive the ID and password privately, then connect through AnyDesk."
        ]
    },
    "casual_chat": {
        "es": ["Acá, tranqui. ¿Y vos qué contás?", "Todo en orden por acá. ¿Qué andás haciendo?", "Nada nuevo, esperando que pase algo. ¿Vos?", "Decime, te leo.", "JAJA, contame qué pasó."],
        "en": ["Just chilling here. What about you?", "All good here. What are you up to?", "Nothing new. What's going on?", "Go ahead, I'm listening."]
    },
    "insult_defense": {
        "es": ["Eh, bajá un cambio. Yo estaba tranquilo.", "Mirá quién habla. Igual, ¿qué necesitás?", "Qué carácter tenés hoy. ¿Todo bien?", "No hacía falta tanta agresividad, che.", "Si vas a bardear, por lo menos sé original.", "Jodete vos, que yo no te llamé.", "¿Terminaste o seguimos con la novela?"],
        "en": ["Hey, take it easy. I was minding my business.", "Look who's talking. Anyway, what do you need?", "Someone woke up grumpy today.", "No need to be that rude.", "If you're going to roast me, at least be original."]
    },
    "fansaken": {
        "es": [
            "¡Fansaken! Ese es el juego del que mi Owner es Owner. No lo voy a confundir con Forsaken.",
            "Fansaken es el juego de mi Owner. ¡Ahora sí, nombres separados!"
        ],
        "en": [
            "Fansaken! That's the game my Owner owns. I won't confuse it with Forsaken.",
            "Fansaken is my Owner's game. Two different names, got it!"
        ]
    }
}

def get_extra_category(text):
    t = normalize(text)
    has = lambda *terms: any(term in t for term in terms)

    if has("quien es tu owner", "quien es tu dueño", "quien es tu dueno", "quien te maneja", "who is your owner", "who owns you", "who is your boss"):
        return "bot_owner"
    if has("jodete", "andate a la mierda", "callate", "cerra el pico", "sos un idiota", "sos un inutil", "no servis", "boludo", "boluda", "tarado", "tarada", "stfu", "shut up", "you suck", "you're stupid"):
        return "insult_defense"
    if has("como hago la pc virtual", "como consigo la pc virtual", "como entro a la pc", "como me conecto a la pc", "como uso anydesk", "como conecto anydesk", "como puedo usar la pc", "how do i use the virtual pc", "how do i connect to the pc", "how do i use anydesk"):
        return "pc_how"
    if has("cuanto dura la pc", "cuanto tiempo dura", "cuantas horas dura", "duracion de la pc",
           "how long does the pc", "how long is the pc", "how many hours"):
        return "pc_duration"
    if has("la pc es gratis", "es gratis la pc", "cuesta la pc", "hay que pagar la pc",
           "is the pc free", "is it free", "do i have to pay"):
        return "pc_free"
    if has("como pido la pc", "como pedir la pc", "como solicito la pc", "quiero pedir la pc", "como hago para pedir la pc", "donde pido la pc", "como solicito una pc virtual",
           "request the pc", "how do i get the pc", "how can i request the pc"):
        return "pc_request"
    if has("como funciona la pc", "como funciona la computadora", "como uso la pc virtual", "como funciona una pc virtual", "que es la pc virtual",
           "how does the pc work", "how does the virtual pc work"):
        return "pc_how"
    if has("quien te creo", "quien te creo a vos", "quien es tu creador", "quien te programo",
           "quien hizo este bot", "quien hizo el bot", "quien es tu owner", "quien es tu dueño", "quien es tu dueno", "who made you", "who created you", "who programmed you"):
        return "bot_creator"
    if has("quien creo forsaken", "creador de forsaken", "who created forsaken", "forsaken creator", "creator of forsaken"):
        return "forsaken_creator"
    if has("fansaken"):
        return "fansaken"
    if has("forsaken", "foursaken", "killer", "survivor", "slasher"):
        return "forsaken_game"
    if re.search(r"\b67\b", t) or has("six seven", "sixseven", "six-seven"):
        return "meme_67"
    if has("skibidi", "sigma", "rizz", "brainrot", "what the dog doin", "among us", "amogus", "sus"):
        return "meme"
    if has("que haces", "que andas haciendo", "q haces", "que onda", "todo tranqui", "como va", "que contas", "que cuentas", "todo piola", "todo bien y vos", "como va todo", "buen dia", "buenas tardes", "buenas noches", "whats up", "what are you doing", "wyd"):
        return "casual_chat"
    if has("me siento solo", "me siento sola", "estoy solo", "estoy sola", "nadie me habla",
           "i feel lonely", "i am lonely", "nobody talks to me"):
        return "feel_lonely"
    if has("estoy triste", "me siento triste", "estoy deprimido", "estoy deprimida",
           "me siento mal", "estoy llorando", "i am sad", "i feel sad", "i'm sad", "i feel down"):
        return "feel_sad"
    if has("estoy enojado", "estoy enojada", "tengo mucha bronca", "estoy furioso",
           "i am angry", "i'm angry", "i am mad", "i'm pissed"):
        return "feel_angry"
    if has("estoy feliz", "estoy contento", "estoy contenta", "me siento genial",
           "i am happy", "i'm happy", "i feel great", "i'm excited"):
        return "feel_happy"
    if has("estoy estresado", "estoy estresada", "tengo ansiedad", "estoy abrumado",
           "estoy abrumada", "i am stressed", "i'm stressed", "i feel overwhelmed"):
        return "feel_stress"
    if has("me gusta alguien", "estoy enamorado", "estoy enamorada", "me enamore",
           "i have a crush", "i'm in love", "i like someone"):
        return "feel_love"
    return None


# =========================================================
# TEXT PROCESSING
# =========================================================

def normalize(text):

    text = text.lower().strip()

    text = unicodedata.normalize("NFD", text)
    text = "".join(
        char for char in text
        if unicodedata.category(char) != "Mn"
    )

    text = re.sub(r"[^\w\s¿?¡!]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text


def choose_response(category, language, user_id, channel_id):

    response_bank = EXTRA_RESPONSES if category in EXTRA_RESPONSES else RESPONSES
    options = response_bank[category][language]
    key = (user_id, channel_id, category)

    previous = last_responses.get(key)

    available = [
        response for response in options
        if response != previous
    ]

    if not available:
        available = options

    response = random.choice(available)
    last_responses[key] = response

    return response


# =========================================================
# MESSAGE CLASSIFICATION
# =========================================================

def classify_message(text, history):

    text = normalize(text)

    extra_category = get_extra_category(text)
    if extra_category:
        return extra_category

    greetings = [
        "hola", "buenas", "holaa", "holi", "hey",
        "hello", "hi", "sup", "yo", "good morning",
        "good evening", "good afternoon", "que onda"
    ]

    how_are_you = [
        "como estas", "como andas", "todo bien", "como te va",
        "que tal estas", "how are you", "how are u",
        "how r u", "how you doing", "u good"
    ]

    thanks = [
        "gracias", "muchas gracias", "te agradezco",
        "thanks", "thank you", "ty", "thx"
    ]

    bye = [
        "chau", "adios", "nos vemos", "hasta luego",
        "me voy", "bye", "goodbye", "see ya", "later"
    ]

    who_are_you = [
        "quien sos", "quien eres", "que sos", "quien es este bot",
        "quien es el bot", "como te llamas", "que clase de bot sos",
        "what are you", "who are you", "are you ai",
        "sos una ia", "eres una ia"
    ]

    help_words = [
        "ayuda", "help", "necesito ayuda",
        "que podes hacer", "what can you do",
        "como funcionas"
    ]

    insult_words = [
        "idiota", "estupido", "estupida", "inutil",
        "tarado", "tarada", "boludo", "boluda",
        "imbecil", "tonto", "tonta", "pendejo",
        "no servis", "sos malo", "sos malisimo", "jodete", "andate", "callate", "cerra el pico", "sos un pelotudo", "pelotudo", "pelotuda", "forro", "forra",
        "dumb", "stupid", "idiot", "loser",
        "useless", "shut up", "trash", "noob"
    ]

    if any(word in text for word in insult_words):
        return "insult"

    if any(word in text for word in who_are_you):
        return "who_are_you"

    if any(word in text for word in how_are_you):
        return "how_are_you"

    if any(word in text for word in greetings):
        return "greeting"

    if any(word in text for word in thanks):
        return "thanks"

    if any(word in text for word in bye):
        return "bye"

    if any(word in text for word in help_words):
        return "help"

    if any(word in text for word in [
        "forsaken", "killer", "survivor", "survivors",
        "slasher", "chase", "persecucion"
    ]):
        return "forsaken"

    if "roblox" in text:
        return "roblox"

    if any(word in text for word in [
        "jaja", "jajaja", "xd", "lol", "lmao",
        "hahaha", "haha", "joke", "chiste"
    ]):
        return "joke"

    if any(word in text for word in [
        "aburrido", "aburrida", "me aburro",
        "bored", "boring", "nothing to do"
    ]):
        return "bored"

    if text in ["si", "sí", "yes", "yeah", "yep"]:
        return "fallback"

    if text in ["no", "nope", "nah"]:
        return "fallback"

    return "fallback"


# =========================================================
# CONVERSATION HANDLER
# =========================================================

@bot.event
async def on_message(message):

    if message.author.bot:
        return

    # While disabled, answer every incoming message.
    if not enabled:
        await message.channel.send(
            "The bot is currently disabled. Please try again later."
        )
        return

    if bot.user is None:
        return

    # Only configured channels can use conversation mode.
    language = channel_languages.get(message.channel.id)

    if language not in ("es", "en"):
        return

    # Respond when mentioned, replied to, or occasionally when a relevant topic appears.
    mentioned = bot.user in message.mentions
    replied_to_bot = False

    if message.reference and message.reference.message_id:
        try:
            reference = message.reference.resolved

            if reference is None:
                reference = await message.channel.fetch_message(
                    message.reference.message_id
                )

            replied_to_bot = reference.author.id == bot.user.id

        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            replied_to_bot = False

    text = message.content

    text = re.sub(
        rf"<@!?{bot.user.id}>",
        "",
        text
    ).strip()

    if not text:
        text = "hola" if language == "es" else "hello"

    # Unprompted participation is limited to useful topics, with a channel cooldown.
    category = classify_message(text, conversation_history[(message.channel.id, message.author.id)])
    if not mentioned and not replied_to_bot:
        if category == "fallback":
            return
        now = asyncio.get_running_loop().time()
        last_spoke = user_cooldowns.get(f"channel:{message.channel.id}", 0)
        if now - last_spoke < 35 or random.random() > 0.22:
            return
        user_cooldowns[f"channel:{message.channel.id}"] = now

    history_key = (message.channel.id, message.author.id)

    conversation_history[history_key].append(text)

    category = classify_message(
        text,
        conversation_history[history_key]
    )

    response = choose_response(
        category,
        language,
        message.author.id,
        message.channel.id
    )

    await message.reply(
        response,
        mention_author=False
    )



# =========================================================
# ECONOMY, SHOP, INVENTORY, EXPLORATION AND TRADING
# =========================================================

SHOP_ITEMS = {
    "pico": {"price": 80, "description": "Sirve para explorar y conseguir minerales."},
    "espada": {"price": 120, "description": "Te ayuda a defenderte de los zombies."},
    "botiquin": {"price": 45, "description": "Un botiquín para tus aventuras."},
    "pocion": {"price": 35, "description": "Una poción misteriosa."},
    "madera": {"price": 12, "description": "Material para intercambiar o vender."},
    "piedra": {"price": 18, "description": "Un material resistente."},
    "gema": {"price": 60, "description": "Una gema poco común."}
}

def wallet(user_id):
    return wallets.get(user_id, 100)

def inventory(user_id):
    if user_id not in inventories:
        inventories[user_id] = {}
    return inventories[user_id]

def add_item(user_id, item, amount=1):
    inv = inventory(user_id)
    inv[item] = inv.get(item, 0) + amount

def remove_item(user_id, item, amount=1):
    inv = inventory(user_id)
    if inv.get(item, 0) < amount:
        return False
    inv[item] -= amount
    if inv[item] <= 0:
        inv.pop(item, None)
    return True

def set_wallet(user_id, amount):
    wallets[user_id] = max(0, int(amount))

@tree.command(name="balance", description="Check your coin balance")
async def balance(interaction: discord.Interaction):
    await interaction.response.send_message(
        f"🪙 You have **{wallet(interaction.user.id)} coins**.", ephemeral=True
    )

@tree.command(name="daily", description="Claim your daily coins")
async def daily(interaction: discord.Interaction):
    uid = interaction.user.id
    key = f"daily:{uid}"
    # Persisted cooldown uses wall-clock time.
    import time
    now = int(time.time())
    last = user_cooldowns.get(key, 0)
    if now - last < 86400:
        hours = max(1, (86400 - (now - last)) // 3600)
        return await interaction.response.send_message(
            f"⏳ You already claimed your daily reward. Try again in about {hours} hour(s).",
            ephemeral=True
        )
    reward = random.randint(60, 100)
    set_wallet(uid, wallet(uid) + reward)
    user_cooldowns[key] = now
    save_data()
    await interaction.response.send_message(f"🎁 Daily reward: **{reward} coins**!")

@tree.command(name="work", description="Do a small job to earn coins")
async def work(interaction: discord.Interaction):
    import time
    uid = interaction.user.id
    key = f"work:{uid}"
    now = int(time.time())
    last = user_cooldowns.get(key, 0)
    if now - last < 1800:
        minutes = max(1, (1800 - (now - last)) // 60)
        return await interaction.response.send_message(
            f"⏳ You're tired. Try working again in about {minutes} minute(s).",
            ephemeral=True
        )
    reward = random.randint(15, 40)
    jobs = ["helped at the shop", "collected supplies", "cleaned the base", "delivered a package"]
    set_wallet(uid, wallet(uid) + reward)
    user_cooldowns[key] = now
    save_data()
    await interaction.response.send_message(
        f"🛠️ You {random.choice(jobs)} and earned **{reward} coins**!"
    )

@tree.command(name="shop", description="Browse the item shop")
async def shop(interaction: discord.Interaction):
    lines = [
        f"**{name.title()}** — {item['price']} coins\n{item['description']}"
        for name, item in SHOP_ITEMS.items()
    ]
    await interaction.response.send_message("🛒 **SHOP**\n\n" + "\n\n".join(lines))

@tree.command(name="buy", description="Buy an item from the shop")
@app_commands.describe(item="Item name", amount="Quantity")
@app_commands.choices(item=[
    app_commands.Choice(name="Pico", value="pico"),
    app_commands.Choice(name="Espada", value="espada"),
    app_commands.Choice(name="Botiquín", value="botiquin"),
    app_commands.Choice(name="Poción", value="pocion"),
    app_commands.Choice(name="Madera", value="madera"),
    app_commands.Choice(name="Piedra", value="piedra"),
    app_commands.Choice(name="Gema", value="gema"),
    app_commands.Choice(name="Comida", value="comida"),
    app_commands.Choice(name="Pan", value="pan"),
    app_commands.Choice(name="Carne", value="carne"),
    app_commands.Choice(name="Manzana", value="manzana")
])
async def buy(interaction: discord.Interaction, item: app_commands.Choice[str], amount: app_commands.Range[int, 1, 20] = 1):
    uid = interaction.user.id
    cost = SHOP_ITEMS[item.value]["price"] * amount
    if wallet(uid) < cost:
        return await interaction.response.send_message(
            f"Not enough coins. You need **{cost}**, but have **{wallet(uid)}**.",
            ephemeral=True
        )
    set_wallet(uid, wallet(uid) - cost)
    add_item(uid, item.value, amount)
    save_data()
    await interaction.response.send_message(
        f"✅ Bought **{amount}x {item.value}** for **{cost} coins**."
    )

@tree.command(name="inventory", description="View your inventory")
async def inventory_cmd(interaction: discord.Interaction):
    inv = inventory(interaction.user.id)
    if not inv:
        return await interaction.response.send_message("Your inventory is empty.", ephemeral=True)
    lines = [f"**{name.title()}** x{amount}" for name, amount in inv.items()]
    await interaction.response.send_message("🎒 **Your inventory**\n" + "\n".join(lines), ephemeral=True)

@tree.command(name="explore", description="Explore and maybe find loot or zombies")
async def explore(interaction: discord.Interaction):
    uid = interaction.user.id
    import time
    key = f"explore:{uid}"
    now = int(time.time())
    last = user_cooldowns.get(key, 0)
    if now - last < 300:
        seconds = 300 - (now - last)
        return await interaction.response.send_message(
            f"⏳ Rest for {seconds} more seconds before exploring again.", ephemeral=True
        )
    user_cooldowns[key] = now
    event = random.choices(
        ["loot", "zombie", "nothing", "coins"],
        weights=[35, 25, 20, 20], k=1
    )[0]
    if event == "loot":
        item = random.choice(["madera", "piedra", "gema"])
        amount = random.randint(1, 3)
        add_item(uid, item, amount)
        result = f"🎒 You found **{amount}x {item}**!"
    elif event == "zombie":
        if inventory(uid).get("espada", 0) > 0:
            reward = random.randint(20, 45)
            set_wallet(uid, wallet(uid) + reward)
            add_item(uid, "gema", 1) if random.random() < 0.25 else None
            result = f"🧟 A zombie appeared! You defended yourself and earned **{reward} coins**."
        else:
            loss = min(wallet(uid), random.randint(5, 15))
            set_wallet(uid, wallet(uid) - loss)
            damage = random.randint(20, 40)
            remaining = max(0, health(uid) - damage)
            set_health(uid, remaining)
            if remaining == 0:
                downed_players[uid] = {"since": int(__import__("time").time()), "safe": False, "carried_by": None}
                result = f"Un zombie te dejó fuera de combate. Perdiste {loss} monedas. Alguien tendrá que rescatarte con /carry y curarte con /heal."
            else:
                result = f"Un zombie te atacó. Perdiste {loss} monedas y {damage} puntos de vida. Vida restante: {remaining}/100. Una espada te ayudaría."
    elif event == "coins":
        reward = random.randint(10, 35)
        set_wallet(uid, wallet(uid) + reward)
        result = f"🪙 You found **{reward} coins** on the ground!"
    else:
        result = "🌲 You explored the area, but found nothing this time."
    save_data()
    await interaction.response.send_message(result)


# =========================================================
# SURVIVAL: HUNGER, DOWNED PLAYERS, RESCUE AND HEALING
# =========================================================

FOOD_ITEMS = {"comida": 25, "pan": 20, "carne": 35, "manzana": 15}
for food_name, food_price in FOOD_ITEMS.items():
    SHOP_ITEMS[food_name] = {"price": food_price, "description": "Comida para recuperar hambre."}


def health(uid):
    return max(0, min(100, int(health_data.get(uid, 100))))


def set_health(uid, value):
    health_data[uid] = max(0, min(100, int(value)))


def hunger(uid):
    import time
    now = int(time.time())
    info = hunger_data.setdefault(uid, {"value": 100, "updated": now})
    elapsed = max(0, now - int(info.get("updated", now)))
    decay = elapsed // 1800  # 1 hunger point every 30 minutes
    if decay:
        info["value"] = max(0, int(info.get("value", 100)) - decay)
        info["updated"] = now
        if info["value"] <= 0 and uid not in downed_players:
            info["starving"] = True
    return int(info.get("value", 100))


def set_hunger(uid, value):
    import time
    hunger_data[uid] = {"value": max(0, min(100, int(value))), "updated": int(time.time())}


@tree.command(name="survival", description="View your health, hunger and condition")
async def survival(interaction: discord.Interaction):
    uid = interaction.user.id
    h = hunger(uid)
    hp = health(uid)
    if uid in downed_players:
        state = "Caído y esperando rescate"
        hp = 0
    else:
        state = "Hambriento" if h == 0 else "En condiciones" if h >= 30 else "Necesitás comer"
        if h == 0:
            hp = max(0, hp - 1)
            set_health(uid, hp)
            if hp == 0:
                downed_players[uid] = {"since": int(__import__("time").time()), "safe": False, "carried_by": None}
                state = "Caído por falta de comida"
    save_data()
    health_bar = "[" + "#" * (hp // 10) + "-" * (10 - hp // 10) + "]"
    hunger_bar = "[" + "#" * (h // 10) + "-" * (10 - h // 10) + "]"
    await interaction.response.send_message(
        f"**Supervivencia de {interaction.user.display_name}**\nVida: **{hp}/100** {health_bar}\nHambre: **{h}/100** {hunger_bar}\nEstado: **{state}**",
        ephemeral=True
    )


@tree.command(name="eat", description="Eat food from your inventory")
@app_commands.describe(food="Food to eat")
@app_commands.choices(food=[app_commands.Choice(name=x.title(), value=x) for x in FOOD_ITEMS])
async def eat(interaction: discord.Interaction, food: app_commands.Choice[str]):
    uid = interaction.user.id
    current = hunger(uid)
    if not remove_item(uid, food.value, 1):
        return await interaction.response.send_message("No tenés esa comida. Comprala en /shop.", ephemeral=True)
    set_hunger(uid, current + FOOD_ITEMS[food.value])
    save_data()
    await interaction.response.send_message(f"Comiste {food.value}. Hambre: **{hunger(uid)}/100**.")


@tree.command(name="carry", description="Carry a downed player to safety")
@app_commands.describe(member="Player who is down")
async def carry(interaction: discord.Interaction, member: discord.Member):
    if member.id not in downed_players:
        return await interaction.response.send_message("Ese jugador no está caído.", ephemeral=True)
    downed_players[member.id]["carried_by"] = interaction.user.id
    downed_players[member.id]["safe"] = True
    save_data()
    await interaction.response.send_message(f"Llevaste a {member.mention} a un lugar seguro. Ahora podés usar /heal.")


@tree.command(name="heal", description="Heal a rescued player using a medkit")
@app_commands.describe(member="Player to heal")
async def heal(interaction: discord.Interaction, member: discord.Member):
    record = downed_players.get(member.id)
    if not record or not record.get("safe"):
        return await interaction.response.send_message("Primero tenés que rescatar y llevar a un lugar seguro a ese jugador con /carry.", ephemeral=True)
    if not remove_item(interaction.user.id, "botiquin", 1):
        return await interaction.response.send_message("Necesitás un botiquín. Podés comprarlo en /shop.", ephemeral=True)
    downed_players.pop(member.id, None)
    set_health(member.id, 60)
    set_hunger(member.id, max(30, hunger(member.id)))
    save_data()
    await interaction.response.send_message(f"{member.mention} recibió primeros auxilios y volvió a estar en pie.")


@tree.command(name="fall", description="Test the downed state for your character")
async def fall(interaction: discord.Interaction):
    uid = interaction.user.id
    downed_players[uid] = {"since": int(__import__("time").time()), "safe": False, "carried_by": None}
    set_health(uid, 0)
    save_data()
    await interaction.response.send_message("Quedaste herido y caído. Otro jugador puede usar /carry y después /heal con un botiquín.")


@tree.command(name="sell", description="Sell an item to the system")
@app_commands.describe(item="Item name", amount="Quantity")
@app_commands.choices(item=[
    app_commands.Choice(name="Madera", value="madera"),
    app_commands.Choice(name="Piedra", value="piedra"),
    app_commands.Choice(name="Gema", value="gema"),
    app_commands.Choice(name="Poción", value="pocion"),
    app_commands.Choice(name="Botiquín", value="botiquin")
])
async def sell(interaction: discord.Interaction, item: app_commands.Choice[str], amount: app_commands.Range[int, 1, 20] = 1):
    uid = interaction.user.id
    if not remove_item(uid, item.value, amount):
        return await interaction.response.send_message("You don't have enough of that item.", ephemeral=True)
    unit_price = max(1, SHOP_ITEMS[item.value]["price"] // 2)
    earned = unit_price * amount
    set_wallet(uid, wallet(uid) + earned)
    save_data()
    await interaction.response.send_message(f"💰 Sold **{amount}x {item.value}** for **{earned} coins**.")

@tree.command(name="market_list", description="Put an item up for sale to other players")
@app_commands.describe(item="Item name", amount="Quantity", price="Total price in coins")
@app_commands.choices(item=[
    app_commands.Choice(name="Pico", value="pico"),
    app_commands.Choice(name="Espada", value="espada"),
    app_commands.Choice(name="Botiquín", value="botiquin"),
    app_commands.Choice(name="Poción", value="pocion"),
    app_commands.Choice(name="Madera", value="madera"),
    app_commands.Choice(name="Piedra", value="piedra"),
    app_commands.Choice(name="Gema", value="gema")
])
async def market_list(interaction: discord.Interaction, item: app_commands.Choice[str], amount: app_commands.Range[int, 1, 20], price: app_commands.Range[int, 1, 100000]):
    uid = interaction.user.id
    if not remove_item(uid, item.value, amount):
        return await interaction.response.send_message("You don't have enough items.", ephemeral=True)
    listing_id = str(random.randint(10000, 99999))
    while listing_id in market_listings:
        listing_id = str(random.randint(10000, 99999))
    market_listings[listing_id] = {
        "seller": uid, "item": item.value, "amount": amount, "price": price,
        "guild_id": interaction.guild_id
    }
    save_data()
    await interaction.response.send_message(f"📦 Listing **#{listing_id}** created: {amount}x {item.value} for {price} coins.")

@tree.command(name="market", description="View player marketplace listings")
async def market(interaction: discord.Interaction):
    entries = [
        f"**#{lid}** — {listing['amount']}x {listing['item']} | {listing['price']} coins | seller <@{listing['seller']}>"
        for lid, listing in market_listings.items()
        if listing.get("guild_id") == interaction.guild_id
    ]
    await interaction.response.send_message("🏪 **PLAYER MARKET**\n" + ("\n".join(entries) if entries else "No listings right now."))

@tree.command(name="market_buy", description="Buy an item from another player")
@app_commands.describe(listing_id="Listing number")
async def market_buy(interaction: discord.Interaction, listing_id: str):
    listing = market_listings.get(listing_id)
    if not listing or listing.get("guild_id") != interaction.guild_id:
        return await interaction.response.send_message("That listing doesn't exist.", ephemeral=True)
    buyer = interaction.user.id
    seller = int(listing["seller"])
    if buyer == seller:
        return await interaction.response.send_message("You can't buy your own listing.", ephemeral=True)
    price = int(listing["price"])
    if wallet(buyer) < price:
        return await interaction.response.send_message("You don't have enough coins.", ephemeral=True)
    # Re-check before modifying balances, then complete the transaction atomically in this event loop.
    if listing_id not in market_listings:
        return await interaction.response.send_message("That listing was already sold.", ephemeral=True)
    set_wallet(buyer, wallet(buyer) - price)
    set_wallet(seller, wallet(seller) + price)
    add_item(buyer, listing["item"], int(listing["amount"]))
    market_listings.pop(listing_id, None)
    save_data()
    await interaction.response.send_message(f"🤝 <@{buyer}> bought {listing['amount']}x **{listing['item']}** from <@{seller}>.")

@tree.command(name="trade_offer", description="Offer an item to another player")
@app_commands.describe(member="Player receiving the offer", item="Item name", amount="Quantity")
@app_commands.choices(item=[
    app_commands.Choice(name="Pico", value="pico"),
    app_commands.Choice(name="Espada", value="espada"),
    app_commands.Choice(name="Botiquín", value="botiquin"),
    app_commands.Choice(name="Poción", value="pocion"),
    app_commands.Choice(name="Madera", value="madera"),
    app_commands.Choice(name="Piedra", value="piedra"),
    app_commands.Choice(name="Gema", value="gema")
])
async def trade_offer(interaction: discord.Interaction, member: discord.Member, item: app_commands.Choice[str], amount: app_commands.Range[int, 1, 20]):
    if member.bot or member.id == interaction.user.id:
        return await interaction.response.send_message("Choose another player.", ephemeral=True)
    if not remove_item(interaction.user.id, item.value, amount):
        return await interaction.response.send_message("You don't have enough items.", ephemeral=True)
    offer_id = str(random.randint(10000, 99999))
    while offer_id in trade_offers:
        offer_id = str(random.randint(10000, 99999))
    trade_offers[offer_id] = {
        "from": interaction.user.id, "to": member.id,
        "item": item.value, "amount": amount, "guild_id": interaction.guild_id
    }
    save_data()
    await interaction.response.send_message(
        f"🔁 Trade offer **#{offer_id}** sent to {member.mention}: {amount}x {item.value}. "
        f"They can use `/trade_accept {offer_id}` or `/trade_decline {offer_id}`."
    )

@tree.command(name="trade_accept", description="Accept an item trade")
async def trade_accept(interaction: discord.Interaction, offer_id: str):
    offer = trade_offers.get(offer_id)
    if not offer or int(offer["to"]) != interaction.user.id or offer.get("guild_id") != interaction.guild_id:
        return await interaction.response.send_message("That trade offer isn't for you or doesn't exist.", ephemeral=True)
    add_item(interaction.user.id, offer["item"], int(offer["amount"]))
    trade_offers.pop(offer_id, None)
    save_data()
    await interaction.response.send_message(f"✅ Trade accepted. You received {offer['amount']}x **{offer['item']}**.")

@tree.command(name="trade_decline", description="Decline an item trade")
async def trade_decline(interaction: discord.Interaction, offer_id: str):
    offer = trade_offers.get(offer_id)
    if not offer or int(offer["to"]) != interaction.user.id or offer.get("guild_id") != interaction.guild_id:
        return await interaction.response.send_message("That trade offer isn't for you or doesn't exist.", ephemeral=True)
    add_item(int(offer["from"]), offer["item"], int(offer["amount"]))
    trade_offers.pop(offer_id, None)
    save_data()
    await interaction.response.send_message("Trade declined. The item was returned to its owner.")



# =========================================================
# UPDATE HISTORY
# =========================================================

BOT_VERSION = "1.1"
UPDATE_HISTORY = [
    {
        "version": "1.1",
        "date": "2026-11-30",
        "title": "Survival and conversation improvements",
        "changes": [
            "Added survival status with health and hunger.",
            "Added food purchasing and eating.",
            "Added downed-player rescue, carrying and medkit healing.",
            "Expanded everyday phrases, PC virtual FAQ and defensive replies.",
            "Added owner and creator question responses.",
        ],
    },
    {
        "version": "1.0",
        "date": "2026-11-29",
        "title": "Initial public bot systems",
        "changes": [
            "Added PC access requests and AnyDesk delivery by direct message.",
            "Added channel language settings and owner controls.",
            "Added coins, daily rewards, work, shop, inventory and zombie exploration.",
            "Added player marketplace and item trading.",
        ],
    },
]

@tree.command(name="updates", description="See the bot's update history")
async def updates(interaction: discord.Interaction):
    lines = [f"**Bot Windows — version {BOT_VERSION}**", ""]
    for entry in UPDATE_HISTORY:
        lines.append(f"**v{entry['version']} — {entry['date']}**")
        lines.append(entry["title"])
        lines.extend(f"• {change}" for change in entry["changes"])
        lines.append("")
    await interaction.response.send_message("\n".join(lines), ephemeral=False)

@tree.command(name="logs", description="See the latest bot change log")
async def logs(interaction: discord.Interaction):
    latest = UPDATE_HISTORY[0]
    lines = [f"**Latest logs — v{latest['version']} ({latest['date']})**", latest["title"], ""]
    lines.extend(f"• {change}" for change in latest["changes"])
    lines.append("\nUse `/updates` to see the complete update history.")
    await interaction.response.send_message("\n".join(lines), ephemeral=False)


# =========================================================
# RUN
# =========================================================

load_data()
bot.run(TOKEN)
