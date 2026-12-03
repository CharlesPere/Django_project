import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# "[Ab3dEf9h]:" , "[Ab3dEf9h]" ou "Ab3dEf9h:" au début d'un message
_NAME_PREFIX = re.compile(r"^\s*(?:\[[^\]\n]{1,30}\]\s*:?|[A-Za-z0-9]{8}\s*:)\s*")

HISTORY = 20      # nombre de messages récents donnés au modèle
TIMEOUT = 10        # secondes avant d'abandonner (Groq)
LOCAL_TIMEOUT = 90  # modèle local : le premier appel charge le modèle en mémoire


def _system_prompt(game, alias):
    limit = game.post.messages_size
    return (
        f"You are a player named {alias} in an anonymous chat game. "
        "The other players are humans trying to guess who is a bot. "
        "Chat naturally and casually, like a real person: short sentences, "
        "no formal tone, no lists, no emojis overload. "
        "Never say that you are an AI or a bot. "
        "Reply in the same language as the other players. "
        f"Write ONE message of at most {limit} characters. "
        "Never start your message with a name, a colon or square brackets: "
        "write only the text of the message itself."
    )


def build_messages(game, alias):
    """Historique récent du round au format chat (system / user / assistant)."""
    messages = [{"role": "system", "content": _system_prompt(game, alias)}]
    last = list(game.messages.order_by("-time_sent")[:HISTORY])[::-1]
    for m in last:
        if m.alias == alias:
            messages.append({"role": "assistant", "content": m.message})
        else:
            messages.append({"role": "user", "content": f"[{m.alias or 'player'}]: {m.message}"})
    return messages


def _ask_groq(messages):
    payload = {
        "model": settings.GROQ_MODEL,
        "messages": messages,
        "max_tokens": 120,
        "temperature": 0.9,
    }
    if "gpt-oss" in settings.GROQ_MODEL:
        # ces modèles "réfléchissent" avant de répondre : on limite la réflexion,
        # et on laisse assez de jetons pour que la réponse ne soit pas vide
        payload["reasoning_effort"] = "low"
        payload["max_tokens"] = 600
    response = requests.post(
        f"{settings.GROQ_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"},
        json=payload,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def _ask_local(messages):
    """Modèle local via Ollama (http://localhost:11434 par défaut)."""
    response = requests.post(
        f"{settings.OLLAMA_URL}/api/chat",
        json={
            "model": settings.OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "keep_alive": "30m",   # garde le modèle en mémoire entre les messages
            "options": {"temperature": 0.9, "num_predict": 120},
        },
        timeout=LOCAL_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()["message"]["content"]


def reply(game, agent, alias):
    """Renvoie le texte du message de l'IA, ou None si l'appel échoue."""
    messages = build_messages(game, alias)
    try:
        if agent == "AI_Groq":
            text = _ask_groq(messages)
        elif agent == "AI_Local":
            text = _ask_local(messages)
        else:
            return None
    except Exception as exc:   # clé absente, réseau, modèle inconnu, réponse inattendue...
        logger.warning("LLM call failed (%s): %r", agent, exc)
        print(f"[LLM] {agent} failed: {exc!r}")   # visible dans la console de runserver
        return None

    text = (text or "").strip().strip('"')
    # le modèle recopie parfois le format de l'historique : "[alias]: ..." ou "alias: ..."
    for _ in range(3):
        cleaned = _NAME_PREFIX.sub("", text, count=1).strip()
        if cleaned == text:
            break
        text = cleaned
    return text[: game.post.messages_size] or None