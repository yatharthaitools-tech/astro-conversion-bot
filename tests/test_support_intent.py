"""Support-mode classification (agent/support_intent.py), the two-mode
system prompt, and which tools the model is allowed to see.

Product rule: payment / refund / account / delete (and other problem)
messages are SUPPORT — resolve or ticket, never sell, never show the
recommended-astrologer card. Everything else is GUIDANCE. Pure functions,
no database needed.
"""
import pytest

from agent import prompt, support_intent, tool_schemas


@pytest.mark.parametrize("text,category", [
    ("I want a refund", "refund"),
    ("please give my money back", "refund"),
    ("paise wapas chahiye", "refund"),
    ("मुझे रिफंड चाहिए", "refund"),
    ("my payment failed", "payment"),
    ("money got deducted but coins not added", "payment"),
    ("recharge nahi hua", "payment"),
    ("पैसे कट गए", "payment"),
    ("I can't login to my account", "account"),
    ("OTP not coming", "account"),
    ("please delete my account", "delete"),
    ("delete my chat with the astrologer", "delete"),
    ("डिलीट कर दो", "delete"),
    ("astrologer didn't reply to me", "issue"),
    ("this is a scam", "issue"),
])
def test_support_messages_are_classified(text, category):
    assert support_intent.classify_support_intent(text) == category


@pytest.mark.parametrize("text", [
    "hi",
    "I'm worried about my career",
    "I'm worried about money and my finances",
    "when will I get married",
    "can you tell me about my love life",
    "tell me about astrology",
    "paying attention to my health lately",
    "",
])
def test_guidance_messages_are_not_support(text):
    assert support_intent.classify_support_intent(text) is None


def test_follow_up_in_a_support_thread_stays_support():
    history = [
        {"sender": "user", "text": "my payment failed"},
        {"sender": "bot", "text": "Sorry about that. What happened exactly?"},
    ]
    assert support_intent.is_support_mode("yes it still hasn't come back", history) == "payment"


def test_support_does_not_leak_two_user_turns_back():
    history = [
        {"sender": "user", "text": "my payment failed"},
        {"sender": "bot", "text": "Raised it with the team."},
        {"sender": "user", "text": "ok thanks"},
        {"sender": "bot", "text": "Anything else?"},
    ]
    # The previous user message ("ok thanks") is not support, so a fresh
    # astrology concern is guidance again.
    assert support_intent.is_support_mode("I'm worried about my career", history) is None


def test_strip_connect_offers_removes_only_the_pitch():
    text = "Sorry about that, I've raised it with the team. Want me to connect you with an astrologer?"
    assert support_intent.strip_connect_offers(text) == "Sorry about that, I've raised it with the team."


def test_strip_keeps_legitimate_astrologer_mentions():
    text = "Your astrologer never replied, so this is not on you."
    assert support_intent.strip_connect_offers(text) == text


def test_strip_falls_back_when_everything_was_an_offer():
    cleaned = support_intent.strip_connect_offers("Want me to connect you?")
    assert cleaned and "connect" not in cleaned.lower()


def test_support_prompt_never_pitches():
    text = prompt.build_system_prompt("en", 3, True, "Asha", support_mode=True)
    assert "@@" not in text
    assert "MODE: SUPPORT" in text
    assert "Want me to connect you" not in text
    assert "I know someone who can help" not in text


def test_card_already_shown_prompt_never_pitches():
    text = prompt.build_system_prompt("en", 3, True, "Asha", card_allowed=False)
    assert "@@" not in text
    assert "already shown" in text
    assert "Want me to connect you" not in text


def test_default_guidance_prompt_is_unchanged_behaviour():
    text = prompt.build_system_prompt("en", 3, True, "Asha")
    assert "@@" not in text
    assert "MODE:" not in text
    assert "Want me to connect you" in text


def test_card_tools_withheld_when_card_not_allowed():
    names = {t["name"] for t in tool_schemas.tools_for_turn(False)}
    assert "trigger_recommend_astrologer" not in names
    assert "search_astrologers" not in names
    assert "create_support_ticket" in names


def test_card_tools_present_when_card_allowed():
    names = {t["name"] for t in tool_schemas.tools_for_turn(True)}
    assert "trigger_recommend_astrologer" in names
