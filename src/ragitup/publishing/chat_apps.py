"""The chat apps in which an assistant can have a bot."""

import re

from ragitup.publishing import discord_bot, telegram_bot
from ragitup.publishing.bots import ChatApp

CHAT_APPS = {
    "discord": ChatApp(
        "Discord",
        "the developer portal",
        re.compile(r"[!-~]{20,200}"),
        # Whoever manages a Discord server already chooses who can write to the bot.
        lambda assistant_id, answer, chosen: discord_bot.Bot(assistant_id, answer),
    ),
    # The token becomes part of an address, so nothing else is allowed in it.
    "telegram": ChatApp(
        "Telegram", "BotFather", re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}"), telegram_bot.Bot
    ),
}
