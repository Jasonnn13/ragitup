"""Turns a picture that someone attached to a question into text."""

from ragitup.assistants.attachments import AttachedFile
from ragitup.db import Connection, Row
from ragitup.knowledge.describing import INSTRUCTIONS, describe
from ragitup.providers.models import Models
from ragitup.providers.store import get_default_models

_FOR_A_QUESTION = """\


The picture came with a question, which someone else will answer. Do not answer it. Describe most
exactly what the question is about."""


def picture_model(db: Connection, assistant: Row) -> str:
    """Return the model for attached pictures, or nothing if the assistant takes none."""
    if not assistant["allow_files"]:
        return ""
    return assistant["picture_model"] or get_default_models(db).get("picture", "")


def look_at(models: Models, model: str, file: AttachedFile, question: str) -> AttachedFile:
    """Return the file with a description of its picture as its text. The picture is not kept."""
    instructions = INSTRUCTIONS.format(language="the language of the question") + _FOR_A_QUESTION
    text = describe(models, model, instructions, f"Question: {question}", file.picture)
    return AttachedFile(file.name, [f"Picture, described by a model:\n{text}"])
