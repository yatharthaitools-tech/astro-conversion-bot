"""Support-mode classification and connect-offer text hygiene.

The chat runs in one of two modes per message:
  - SUPPORT: the visitor is raising a payment / refund / account / delete
    (or similar problem) message. The bot must understand, resolve or raise
    a ticket — never sell, never show the recommended-astrologer card.
  - GUIDANCE: everything else (astrology concerns, general chat). The
    existing conversion behaviour applies, capped at ONE card per session.

Deliberately self-contained (no imports from app.py / the DB layer) so the
gate that decides this is trivially unit-testable and can't be bypassed by
a circular import. Kept in code, not just in the prompt: live testing has
repeatedly shown the model doesn't reliably follow prompt-only rules about
when the card may appear (see app.py's safety nets).

Latin-script keywords are matched on a word start (so 'refund' also matches
'refunded'; 'pay' is never used because it would match 'payment' AND
'paying attention'). Indic-script keywords are plain substrings, because
\\b / word boundaries don't work for combining vowel signs. ta/te/ml lists
are a v1 heuristic, not native-reviewed — same caveat as app.py's other
regional-language keyword lists.

Generic words like 'money', 'amount', 'balance' and 'issue' are
intentionally NOT here: "worried about money" is a finance CONCERN
(guidance), not a payment problem.
"""
import re

PAYMENT = 'payment'
REFUND = 'refund'
ACCOUNT = 'account'
DELETE = 'delete'
ISSUE = 'issue'

SUPPORT_KEYWORDS = {
    PAYMENT: [
        'payment', 'paid', 'upi', 'transaction', 'charged', 'deducted', 'debited',
        'recharge', 'wallet', 'coins', 'invoice', 'receipt', 'paise kat',
        'paisa kat', 'paise cut', 'paisa cut', 'kat gaya', 'kat gaye',
        'पेमेंट', 'भुगतान', 'रिचार्ज', 'वॉलेट', 'वालेट', 'पैसे कट', 'पैसा कट',
        'कॉइन', 'सिक्के',
        'கட்டணம்', 'ரீசார்ஜ்', 'பணம் கழிக்க', 'పేమెంట్', 'చెల్లింపు', 'రీచార్జ్',
        'പേയ്മെന്റ്', 'പേയ്‌മെന്റ്', 'റീചാർജ്', 'പണം പോയി',
    ],
    REFUND: [
        'refund', 'money back', 'chargeback', 'paise wapas', 'paisa wapas',
        'wapas chahiye', 'return my money', 'give my money',
        'रिफंड', 'पैसे वापस', 'पैसा वापस', 'பணம் திரும்ப', 'ரீஃபண்ட்',
        'రీఫండ్', 'డబ్బు వాపస్', 'റീഫണ്ട്', 'പണം തിരികെ',
    ],
    ACCOUNT: [
        'account', 'login', 'log in', 'log out', 'sign in', 'sign up', 'password',
        'otp', 'verification', 'phone number', 'mobile number', 'change my number',
        'number change', 'blocked', 'banned', 'suspended',
        'अकाउंट', 'खाता', 'लॉगिन', 'पासवर्ड', 'ओटीपी', 'नंबर बदल',
        'கணக்கு', 'லாகின்', 'ఖాతా', 'లాగిన్', 'അക്കൗണ്ട്', 'ലോഗിൻ',
    ],
    DELETE: [
        'delete', 'deactivate', 'remove my', 'erase my', 'close my account',
        'डिलीट', 'हटा दो', 'हटाओ', 'अकाउंट बंद', 'டெலிட்', 'நீக்க',
        'తొలగ', 'డిలీట్', 'ഡിലീറ്റ്', 'നീക്കം ചെയ്യ',
    ],
    ISSUE: [
        'complaint', 'complain', 'fraud', 'scam', 'cheat', 'not working',
        'not responding', 'no response', "didn't reply", 'didnt reply',
        'did not reply', 'never replied', 'call dropped', 'call got cut',
        'call cut', 'disconnected', 'customer care', 'customer support',
        'support team', 'raise a ticket', 'shikayat', 'dhoka', 'dhokha',
        'शिकायत', 'धोखा', 'ठगी', 'कस्टमर केयर', 'सपोर्ट', 'टिकट',
        'புகார்', 'மோசடி', 'ఫిర్యాదు', 'మోసం', 'പരാതി', 'തട്ടിപ്പ്',
    ],
}

_PUNCT_RE = re.compile(r'[^\w\sऀ-ॿ஀-௿ఀ-౿ഀ-ൿ]')
_SPACE_RE = re.compile(r'\s+')


def _normalize(text: str) -> str:
    value = (text or '').lower().strip()
    # Drop apostrophes entirely so "didn't" -> "didnt" matches either form.
    value = value.replace("'", '').replace('’', '')
    value = _PUNCT_RE.sub(' ', value)
    return _SPACE_RE.sub(' ', value).strip()


def _compile(keywords):
    parts = []
    for kw in keywords:
        norm = _normalize(kw)
        if not norm:
            continue
        if norm.isascii():
            parts.append(r'(?<!\w)' + re.escape(norm))
        else:
            parts.append(re.escape(norm))
    return re.compile('|'.join(parts))


_PATTERNS = {category: _compile(words) for category, words in SUPPORT_KEYWORDS.items()}


def classify_support_intent(text: str):
    """Returns the support category ('payment'|'refund'|'account'|'delete'|
    'issue') for a message, or None for a guidance (non-support) message.
    Order matters when a message hits several: refund > delete > payment >
    account > issue — only the truthiness of the result gates behaviour;
    the category is for logging/analytics."""
    normalized = _normalize(text)
    if not normalized:
        return None
    for category in (REFUND, DELETE, PAYMENT, ACCOUNT, ISSUE):
        if _PATTERNS[category].search(normalized):
            return category
    return None


def _turn_sender(turn: dict) -> str:
    return turn.get('sender') or turn.get('role') or ''


def is_support_mode(question: str, history) -> str:
    """Support mode applies to this message when it is itself a support
    message, OR when the visitor's immediately previous message was — so a
    follow-up like "yes, it still hasn't come back" or "ok thanks" inside a
    payment/refund thread doesn't flip the bot back into selling. Returns
    the category that triggered it, or None."""
    category = classify_support_intent(question)
    if category:
        return category
    for turn in reversed(history or []):
        if _turn_sender(turn) == 'bot':
            continue
        if _turn_sender(turn) in ('user', 'visitor', ''):
            return classify_support_intent(turn.get('text') or '')
    return None


# Phrases that mean a reply is OFFERING / pointing at the connect card.
# Shared with app.py's answer_offers_connect (the claim-mismatch backstop)
# and used here to strip a dangling offer when the card is withheld.
CONNECT_OFFER_PHRASES = [
    'connect you', 'connect now', 'want to connect', 'tap below',
    'connect right now', 'talking to someone', 'talk to someone',
    'connecting you', 'connect karu', 'connect kar doon', 'connect kardu',
    'connect karoon', 'jodu', 'jod doon', 'jod du', 'jod sakti',
]

# Extra pitch phrasing that never fires the claim-mismatch backstop but must
# still be removed when the card is withheld. Plain 'astrologer' is NOT
# here: "your astrologer never replied" is a legitimate support sentence.
_STRIP_ONLY_PHRASES = [
    'top astrologer', 'best astrologer', 'right astrologer', 'an astrologer who',
    'astrologer who can', 'someone who can help', 'i know someone',
    'कनेक्ट कर', 'जोड़ दू', 'जोड़ सकती',
]

_SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?।])\s+')

_NEUTRAL_FALLBACK = {
    'en': "I've got this noted. Tell me if there's anything else you need help with.",
    'hi': 'मैंने यह नोट कर लिया है। कुछ और मदद चाहिए तो बताइए।',
}


def strip_connect_offers(text: str, lang: str = 'en') -> str:
    """Removes any sentence that offers/points at an astrologer connection.
    Used only when the card is withheld (support mode, or one already shown
    this session) so the reply never promises a card that won't appear.
    Falls back to a neutral line if every sentence was an offer."""
    if not text:
        return text
    kept = [
        s for s in _SENTENCE_SPLIT_RE.split(text.strip())
        if not any(p in s.lower() for p in CONNECT_OFFER_PHRASES + _STRIP_ONLY_PHRASES)
    ]
    cleaned = ' '.join(kept).strip()
    return cleaned or _NEUTRAL_FALLBACK.get(lang, _NEUTRAL_FALLBACK['en'])
