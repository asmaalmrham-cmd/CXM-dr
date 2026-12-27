"""الاتصال بـ Claude عبر Anthropic API (بدل تشغيل نموذج محلي).

الواجهة نفسها اللي يستخدمها باقي الكود: LLM().chat(messages, tools, max_new_tokens) -> str
- لو النموذج اختار أداة: يرجع "<tool_call>{json}</tool_call>" (نفس الصيغة اللي يقرأها parse_tool_call).
- غير كذا: يرجع النص.

المفتاح والموديل من ملف .env (أو متغيرات البيئة) فقط، وما ينطبع المفتاح في أي سجل.
"""
import json
import logging

import anthropic

from config import DEFAULT_MODEL, LLM_EFFORT

log = logging.getLogger(__name__)

# الموديلات اللي تدعم إعادة الطلب تلقائيًا على موديل بديل لو رُفض الطلب لأسباب أمان
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(Exception):
    """خطأ من مزوّد النموذج. الرسالة جاهزة للمستخدم بالعربي."""

    def __init__(self, user_message, status=503):
        super().__init__(user_message)
        self.user_message = user_message
        self.status = status


def _to_claude_tools(tools):
    """تحويل الأدوات من صيغة {"type":"function","function":{...}} لصيغة Claude."""
    out = []
    for t in tools or []:
        f = t.get("function", t)
        out.append({"name": f["name"], "description": f.get("description", ""),
                    "input_schema": f.get("parameters") or {"type": "object", "properties": {}}})
    return out


def _split_messages(messages):
    """Claude يأخذ التوجيه (system) في حقل لحاله، والمحادثة لازم تبدأ برسالة من المستخدم."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    convo = [{"role": m["role"], "content": m["content"]} for m in messages
             if m["role"] in ("user", "assistant") and m.get("content")]
    while convo and convo[0]["role"] != "user":
        convo.pop(0)
    return system, convo


class LLM:
    def __init__(self, model_id=None):
        self.model_id = model_id or DEFAULT_MODEL
        self.effort = LLM_EFFORT
        # Anthropic() يقرأ ANTHROPIC_API_KEY من البيئة. يعيد المحاولة تلقائيًا مرتين عند 429 و5xx.
        self.client = anthropic.Anthropic(timeout=60.0)

    def chat(self, messages, tools=None, max_new_tokens=300) -> str:
        if not (self.client.api_key or self.client.auth_token):
            log.error("ANTHROPIC_API_KEY غير موجود. حطه في ملف .env")
            raise LLMError("فيه مشكلة في إعدادات الخدمة (مفتاح الـ API). تواصل مع فريق التقنية.")
        # max_new_tokens باقي للتوافق مع الكود القديم. Claude يفكّر قبل ما يجاوب والتفكير
        # ينحسب من max_tokens، فنعطيه مساحة كافية بدل الحد الصغير حق النموذج المحلي.
        system, convo = _split_messages(messages)
        kw = dict(model=self.model_id, max_tokens=16000, system=system, messages=convo,
                  output_config={"effort": self.effort})
        if tools:
            kw["tools"] = _to_claude_tools(tools)
            kw["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}  # أداة وحدة لكل سؤال
        try:
            if self.model_id in _FALLBACK_MODELS:
                resp = self.client.beta.messages.create(betas=[_FALLBACK_BETA], fallbacks="default", **kw)
            else:
                resp = self.client.messages.create(**kw)
        except anthropic.AuthenticationError:
            log.error("Anthropic 401: المفتاح غلط أو ملغي")
            raise LLMError("فيه مشكلة في إعدادات الخدمة (مفتاح الـ API). تواصل مع فريق التقنية.")
        except anthropic.PermissionDeniedError:
            log.error("Anthropic 403: المفتاح ما عنده صلاحية")
            raise LLMError("فيه مشكلة في صلاحيات الخدمة. تواصل مع فريق التقنية.")
        except anthropic.NotFoundError:
            log.error("Anthropic 404: الموديل %s غير موجود أو تقاعد. غيّر LLM_MODEL في .env", self.model_id)
            raise LLMError("الخدمة غير متاحة حاليًا. تواصل مع فريق التقنية.")
        except anthropic.RateLimitError:
            log.warning("Anthropic 429: طلبات كثيرة")
            raise LLMError("فيه ضغط على الخدمة الحين. حاول بعد شوي.", status=429)
        except anthropic.BadRequestError as e:
            if "credit" in str(e.message).lower():
                log.error("Anthropic 400: الرصيد خلص")
                raise LLMError("الخدمة متوقفة مؤقتًا. تواصل مع فريق التقنية.")
            log.error("Anthropic 400: %s", e.message)
            raise LLMError("صار خطأ في معالجة الطلب. حاول مرة ثانية.", status=500)
        except anthropic.APIStatusError as e:
            log.error("Anthropic %s", e.status_code)
            raise LLMError("الخدمة غير متاحة حاليًا. حاول بعد شوي.")
        except anthropic.APIConnectionError:
            log.error("ما قدرنا نتصل بـ Anthropic")
            raise LLMError("ما قدرنا نتصل بالخدمة. حاول بعد شوي.")

        if resp.stop_reason == "refusal":
            raise LLMError("ما أقدر أساعد في هذا الطلب.", status=200)
        for b in resp.content:
            if b.type == "tool_use":
                call = {"name": b.name, "arguments": b.input}
                return "<tool_call>\n" + json.dumps(call, ensure_ascii=False) + "\n</tool_call>"
        return "".join(b.text for b in resp.content if b.type == "text").strip()
