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
WAIT_INTERVAL = 120  # 2 minutes

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

enabled = True
owner_away = False

pending = {}
channel_languages = {}

waiting_tasks = {}
conversation_history = defaultdict(lambda: deque(maxlen=8))
last_responses = {}


# =========================================================
# DATA STORAGE
# =========================================================

def load_data():
    global pending, channel_languages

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

    except (json.JSONDecodeError, OSError, ValueError):
        print("Could not load saved data.")


def save_data():
    data = {
        "pending": pending,
        "channel_languages": channel_languages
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

    options = RESPONSES[category][language]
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

    greetings = [
        "hola", "buenas", "holaa", "holi", "hey",
        "hello", "hi", "sup", "yo", "good morning",
        "good evening", "good afternoon", "que onda"
    ]

    how_are_you = [
        "como estas", "como andas", "todo bien",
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
        "quien sos", "quien eres", "que sos",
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
        "no servis", "sos malo", "sos malisimo",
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

    # Respond only when mentioned or when someone replies to the bot.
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

    if not mentioned and not replied_to_bot:
        return

    text = message.content

    text = re.sub(
        rf"<@!?{bot.user.id}>",
        "",
        text
    ).strip()

    if not text:
        text = "hola" if language == "es" else "hello"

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
# RUN
# =========================================================

load_data()
bot.run(TOKEN)
