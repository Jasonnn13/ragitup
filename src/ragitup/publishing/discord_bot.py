"""Connects assistants to Discord. Only this module talks to Discord."""

import asyncio

import discord

from ragitup.publishing.bots import AnswerFunction, Memory, TokenRejected, split_message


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
        conversation = self._memory.recall(message.channel.id, message.author.id)
        async with message.channel.typing():
            reply = await asyncio.to_thread(
                self._answer, self._assistant_id, conversation, question.strip()
            )
        if reply is None:
            return
        text, conversation = reply
        self._memory.keep(message.channel.id, message.author.id, conversation)
        for part in split_message(text):
            await message.reply(part)
