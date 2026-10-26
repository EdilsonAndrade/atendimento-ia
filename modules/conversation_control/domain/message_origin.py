"""Quem enviou uma mensagem `fromMe` pelo número da empresa (EDI-134) — Domain layer.

- `ai`: a própria IA (mesmo texto que acabou de ser gravado como resposta).
- `human`: digitada no aparelho — a Evolution informa `source` pelo formato do
  id da mensagem (`android`, `ios`, `desktop`).
- `external`: o resto (disparos via API/QR como o Redrive, WhatsApp Web).
  Mensagens de outro app via Baileys e do WhatsApp Web têm o mesmo formato de
  id (`web`), então o WhatsApp Web não dispara a pausa humana.
"""
ORIGIN_AI = "ai"
ORIGIN_HUMAN = "human"
ORIGIN_EXTERNAL = "external"

HUMAN_DEVICE_SOURCES = frozenset({"android", "ios", "desktop"})


def classify_evolution_from_me(device_source: str | None, matches_recent_ai_reply: bool) -> str:
    if matches_recent_ai_reply:
        return ORIGIN_AI
    if (device_source or "").lower() in HUMAN_DEVICE_SOURCES:
        return ORIGIN_HUMAN
    return ORIGIN_EXTERNAL
