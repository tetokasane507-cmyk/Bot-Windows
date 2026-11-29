import os
import discord
from discord import app_commands

TOKEN = os.environ["DISCORD_BOT_TOKEN"]
OWNER_ID = 1236060274943983676

intents = discord.Intents.default()
intents.message_content = True

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

enabled = True
owner_away = False
pending = {}

def is_owner(user):
    return user.id == OWNER_ID

@bot.event
async def on_ready():
    await tree.sync()
    print(f"Bot connected as {bot.user}")

@tree.command(name="request", description="Request access")
async def request(interaction: discord.Interaction):
    if not enabled:
        return await interaction.response.send_message(
            "The bot is currently disabled. Please try again later.",
            ephemeral=True
        )
    if owner_away:
        return await interaction.response.send_message(
            "The owner is currently unavailable. Please wait until they return.",
            ephemeral=True
        )
    pending[interaction.user.id] = interaction.channel_id
    await interaction.response.send_message("Your request is pending approval.")

@tree.command(name="pending", description="View pending requests")
async def pending_cmd(interaction: discord.Interaction):
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    if not pending:
        return await interaction.response.send_message("No pending requests.", ephemeral=True)
    users = "\n".join(f"<@{uid}>" for uid in pending)
    await interaction.response.send_message(users, ephemeral=True)

@tree.command(name="assign", description="Manually assign AnyDesk credentials")
@app_commands.describe(member="User", anydesk_id="AnyDesk ID", password="AnyDesk password")
async def assign(interaction: discord.Interaction, member: discord.Member,
                 anydesk_id: str, password: str):
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    try:
        await member.send(f"ACCESS APPROVED!\nAnyDesk ID: {anydesk_id}\nPassword: {password}")
        channel_id = pending.pop(member.id, interaction.channel_id)
        channel = bot.get_channel(channel_id)
        if channel:
            await channel.send("ACCESS APPROVED! Please check your DMs for your AnyDesk credentials.")
        await interaction.response.send_message("Credentials sent by DM.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("Could not DM this user.", ephemeral=True)

@tree.command(name="deny", description="Deny an access request")
async def deny(interaction: discord.Interaction, member: discord.Member):
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    pending.pop(member.id, None)
    await member.send("Your access request has been denied.")
    await interaction.response.send_message("Request denied.", ephemeral=True)

@tree.command(name="revoke", description="Revoke access notice")
async def revoke(interaction: discord.Interaction, member: discord.Member):
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    await member.send("Your access has been revoked. The owner must also change the AnyDesk password or disable unattended access.")
    await interaction.response.send_message("Revocation notice sent. Change AnyDesk access manually.", ephemeral=True)

@tree.command(name="status", description="Check bot status")
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "Bot is online." if enabled else "The bot is currently disabled.",
        ephemeral=True
    )

@tree.command(name="off", description="Disable bot")
async def off(interaction: discord.Interaction):
    global enabled
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    enabled = False
    await interaction.response.send_message("Bot disabled.", ephemeral=True)

@tree.command(name="on", description="Enable bot")
async def on(interaction: discord.Interaction):
    global enabled
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    enabled = True
    await interaction.response.send_message("Bot enabled.", ephemeral=True)

@tree.command(name="away", description="Mark owner unavailable")
async def away(interaction: discord.Interaction):
    global owner_away
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    owner_away = True
    await interaction.response.send_message("You are marked as away.", ephemeral=True)

@tree.command(name="back", description="Mark owner available")
async def back(interaction: discord.Interaction):
    global owner_away
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    owner_away = False
    await interaction.response.send_message("You are back.", ephemeral=True)

@tree.command(name="shutdown", description="Stop the bot")
async def shutdown(interaction: discord.Interaction):
    if not is_owner(interaction.user):
        return await interaction.response.send_message("Not authorized.", ephemeral=True)
    await interaction.response.send_message("Bot shutting down.", ephemeral=True)
    await bot.close()

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    if not enabled:
        await message.channel.send("The bot is currently disabled. Please try again later.")

bot.run(TOKEN)
