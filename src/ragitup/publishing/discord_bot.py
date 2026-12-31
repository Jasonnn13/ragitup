"""Connects assistants to Discord. Only this module talks to Discord."""

import asyncio

import discord

from ragitup.publishing.bots import (
    AnswerFunction,
    Memory,
    TokenRejected,
    sent_file,
    split_message,
)

# What the bot needs in a server: to see a question, and to reply to it.
PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, read_message_history=True)


class Bot(discord.Client):
    def __init__(self, assistant_id: int, answer: AnswerFunction) -> None:
        # Discord includes the text of messages that mention the bot or are sent to it directly,
        # so the bot does not need permission to read everything.
        super().__init__(
            intents=discord.Intents(guilds=True, messages=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.state_text = "Connecting"
        self._assistant_id = assistant_id
        self._answer = answer
        self._memory = Memory()

    @property
    def invite_link(self) -> str:
        """The page that adds the bot to a server, or nothing before Discord accepted the token."""
        if self.application_id is None:
            return ""
        return discord.utils.oauth_url(
            self.application_id, permissions=PERMISSIONS, scopes=("bot",)
        )

    @property
    def in_no_server(self) -> bool:
        return self.is_ready() and not self.guilds

    async def start(self, token: str, *, reconnect: bool = True) -> None:
        try:
            await super().start(token, reconnect=reconnect)
        except discord.LoginFailure as error:
            raise TokenRejected from error

    async def on_ready(self) -> None:
        self.state_text = f"Connected as {self.user}"

    async def on_resumed(self) -> None:
        self.state_text = f"Connected as {self.user}"

    async def on_disconnect(self) -> None:
        self.state_text = "Connection lost. Trying again"

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.user is None:
            return
        if message.guild is not None and self.user not in message.mentions:
            return
        question = message.content
        for mention in (f"<@{self.user.id}>", f"<@!{self.user.id}>"):
            question = question.replace(mention, "")
        files = [sent_file(item.filename, item.size, item.read) for item in message.attachments]
        conversation = self._memory.recall(message.channel.id, message.author.id)
        async with message.channel.typing():
            reply = await asyncio.to_thread(
                self._answer, self._assistant_id, conversation, question.strip(), files
            )
        if reply is None:
            return
        text, conversation = reply
        self._memory.keep(message.channel.id, message.author.id, conversation)
        for part in split_message(text):
            await message.reply(part)
