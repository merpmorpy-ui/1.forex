"""Run from backend/: python test_chat.py"""
from app.chat import intent

assert intent("Why did the AI hold EUR/USD?")[0] == "decision"
assert intent("What is the current regime?")[0] == "regime"
assert intent("What is a regime?") == ("glossary", "regime")
assert intent("What does RSI mean?") == ("glossary", "rsi")
assert intent("Any news or events today?")[0] == "news"
assert intent("Any recent patterns?")[0] == "patterns"
assert intent("How is my paper account doing?")[0] == "account"
assert intent("hello")[0] == "help"
print("ok")
