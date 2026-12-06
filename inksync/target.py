"""Rules for identifying an existing conversation from browser accessibility."""

from urllib.parse import urlsplit
import re

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe",
            "opera.exe", "opera_gx.exe"}
ADDRESS_LABELS = ("Address and search bar", "Search or enter address",
                  "Search with Google or enter address", "Search or enter web address",
                  "Address bar", "Search with Bing or enter address")
PROMPT_NAMES = {"message chatgpt", "ask anything", "ask chatgpt",
                "prompt", "chatgpt prompt", "write a message", "message"}
ATTACHMENT_NAMES = {"uploaded image", "image attachment", "remove attachment", "remove file"}


def conversation(value):
    value = value.strip()
    if not value or any(char in value for char in "\r\n\t\\"):
        return None
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc.lower() not in ("chatgpt.com", "chat.openai.com"):
        return None
    if not re.fullmatch(r"/(?:g/[A-Za-z0-9_-]+/)?c/[A-Za-z0-9_-]+/?", url.path):
        return None
    return url.netloc.lower() + url.path.rstrip("/")
