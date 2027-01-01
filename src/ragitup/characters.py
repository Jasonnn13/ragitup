"""Repairs text from other services and files."""


def without_halves(text: str) -> str:
    """Join the two halves of a character, and replace a half that is alone.

    JSON and PDFs store an emoji as two halves, and a service may cut between them. Python keeps
    such a half, but cannot save or send it.
    """
    try:
        text.encode()
    except UnicodeEncodeError:
        return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return text
