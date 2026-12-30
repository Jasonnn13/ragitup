"""The chat apps in which an assistant can have a bot."""

import re

from ragitup.publishing import discord_bot
from ragitup.publishing.bots import ChatApp

CHAT_APPS = {
    "discord": ChatApp(
        "Discord", "the developer portal", re.compile(r"[!-~]{20,200}"), discord_bot.Bot
    ),
}
