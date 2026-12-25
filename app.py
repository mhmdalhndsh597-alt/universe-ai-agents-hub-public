"""RTL Arabic storefront and control panel for the public agent catalog.

Importing this module performs no network, Docker, or secret-access operations.
"""
from __future__ import annotations

import html
import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote, urlsplit

import requests
from dotenv import load_dotenv

load_dotenv(override=False)


CATALOG_PATH = Path(__file__).resolve().parent / "agents" / "catalog.json"
API_BASE_URL_DEFAULT = "http://127.0.0.1:8000"
REQUEST_TIMEOUT = (2.5, 8.0)
PROVIDER_LABELS = {
    "openai": "OpenAI",
    "gemini": "Google Gemini",
    "anthropic": "Claude",
    "ollama": "Ollama",
    "demo": "Demo آمن",
}
PROVIDER_ORDER = tuple(PROVIDER_LABELS)
API_TOOL_IDS = frozenset({"search_web", "execute_python"})
TOOL_LABELS = {
    "search_web": "بحث الويب",
    "analyze_file": "تحليل الملفات",
    "execute_python": "تنفيذ Python المعزول",
}
DOCKER_IMAGE = "python:3.12-alpine"


def load_catalog(path: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    """Read and minimally validate the public catalog; return [] on invalid data."""
    catalog_path = Path(path) if path is not None else CATALOG_PATH
    try:
        with catalog_path.open("r", encoding="utf-8") as stream:
            raw = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(raw, dict) or raw.get("schema_version") != "1.0":
        return []
    entries = raw.get("agents")
    if not isinstance(entries, list):
        return []
    valid: list[dict[str, Any]] = []
    seen: set[str] = set()
    required = {"id", "name", "category", "description", "allowed_providers", "allowed_tools"}
    for card in entries:
        if not isinstance(card, dict) or set(card) != required:
            continue
        agent_id = card.get("id")
        providers = card.get("allowed_providers")
        tools = card.get("allowed_tools")
        if (
            not isinstance(agent_id, str)
            or not agent_id.strip()
            or agent_id in seen
            or any(not isinstance(card.get(field), str) or not card[field].strip()
                   for field in ("name", "category", "description"))
            or not isinstance(providers, list)
            or not all(isinstance(value, str) for value in providers)
            or not isinstance(tools, list)
            or not all(isinstance(value, str) for value in tools)
        ):
            continue
        seen.add(agent_id)
        valid.append({
            "id": agent_id,
            "name": card["name"],
            "category": card["category"],
            "description": card["description"],
            "allowed_providers": list(providers),
            "allowed_tools": list(tools),
        })
    return valid


def catalog_counts(agents: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Return live agent and distinct-category counts for a catalog view."""
    categories = {
        category.strip()
        for agent in agents
        if isinstance((category := agent.get("category")), str) and category.strip()
    }
    return {"agents": len(agents), "categories": len(categories)}


def available_provider_count(statuses: Any) -> int:
    """Count providers affirmatively marked available by the API."""
    if not isinstance(statuses, list):
        return 0
    return sum(
        1 for item in statuses
        if isinstance(item, dict)
        and isinstance(item.get("provider", item.get("id")), str)
        and item.get("available") is True
    )


def validate_api_base_url(value: str | None) -> str:
    """Accept only absolute HTTP(S) origins/paths without embedded credentials."""
    candidate = (value or API_BASE_URL_DEFAULT).strip().rstrip("/")
    try:
        parsed = urlsplit(candidate)
        valid = (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
        # Accessing port validates malformed port values.
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid:
        return API_BASE_URL_DEFAULT
    return candidate


def build_run_payload(
    agent: Mapping[str, Any],
    provider: str,
    prompt: str,
    selected_tools: Sequence[str] = (),
    *,
    web_query: str | None = None,
    code: str | None = None,
) -> dict[str, Any]:
    """Build and validate the API request body without accessing network state."""
    if provider not in PROVIDER_LABELS:
        raise ValueError("مزود غير مدعوم")
    if provider not in agent.get("allowed_providers", []):
        raise ValueError("هذا الوكيل لا يسمح بالمزود المحدد")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8_000:
        raise ValueError("أدخل طلباً صالحاً لا يتجاوز ٨٠٠٠ حرف")
    tools = list(selected_tools)
    if len(tools) != len(set(tools)) or any(tool not in API_TOOL_IDS for tool in tools):
        raise ValueError("اختيار أداة غير مدعومة من واجهة API")
    if any(tool not in agent.get("allowed_tools", []) for tool in tools):
        raise ValueError("الأداة المختارة غير متاحة لهذا الوكيل")
    inputs: dict[str, dict[str, Any]] = {}
    if "search_web" in tools:
        query = (web_query or prompt).strip()
        if not query:
            raise ValueError("أدخل عبارة للبحث على الويب")
        inputs["search_web"] = {"query": query}
    if "execute_python" in tools:
        if not isinstance(code, str) or not code.strip():
            raise ValueError("أدخل الشيفرة المطلوب تنفيذها")
        inputs["execute_python"] = {"code": code}
    return {
        "prompt": prompt,
        "provider": provider,
        "selected_tools": tools,
        "tool_inputs": inputs,
    }


def make_python_export(base_url: str, agent_id: str, payload: Mapping[str, Any]) -> str:
    """Generate a Python requests example using an environment-variable reference."""
    endpoint = f"{validate_api_base_url(base_url)}/agents/{agent_id}/run"
    encoded = json.dumps(dict(payload), ensure_ascii=False, indent=2)
    return (
        "import os\nimport requests\n\n"
        f"url = {endpoint!r}\n"
        "headers = {'X-API-Key': os.environ.get('HUB_API_KEY', '')}\n"
        f"payload = {encoded}\n"
        "response = requests.post(url, json=payload, headers=headers, timeout=(2.5, 30), "
        "allow_redirects=False)\n"
        "response.raise_for_status()\n"
        "print(response.json())\n"
    )


def make_curl_export(base_url: str, agent_id: str, payload: Mapping[str, Any]) -> str:
    """Generate a safely shell-quoted cURL example; never interpolate a key value."""
    endpoint = f"{validate_api_base_url(base_url)}/agents/{agent_id}/run"
    body = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":"))
    return (
        f"curl --fail-with-body --max-time 30 {shlex.quote(endpoint)} \\\n"
        "  -H 'Content-Type: application/json' \\\n"
        '  -H "X-API-Key: ${HUB_API_KEY:-}" \\\n'
        f"  --data {shlex.quote(body)}"
    )


def check_rootless_docker() -> tuple[bool, str]:
    """Check rootless status and the pinned image without starting a container."""
    try:
        info = subprocess.run(
            ["docker", "info", "--format", "{{json .SecurityOptions}}"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if info.returncode != 0:
            return False, "تعذر التحقق من Docker؛ التنفيذ معطّل افتراضياً."
        security_options = json.loads(info.stdout)
        rootless = (
            isinstance(security_options, list)
            and all(isinstance(item, str) for item in security_options)
            and any("rootless" in item.lower() for item in security_options)
        )
        if not rootless:
            return False, "Docker ليس في وضع rootless؛ التنفيذ غير متاح."
        image = subprocess.run(
            ["docker", "image", "inspect", DOCKER_IMAGE],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if image.returncode != 0:
            return False, "Docker يعمل بوضع rootless لكن صورة التشغيل المطلوبة غير موجودة."
        return True, "Docker rootless وصورة التشغيل المطلوبة متاحان."
    except (OSError, subprocess.SubprocessError, TypeError, json.JSONDecodeError):
        return False, "تعذر التحقق من Docker؛ التنفيذ معطّل افتراضياً."


def _fetch_json(base_url: str, route: str) -> Any | None:
    try:
        response = requests.get(
            f"{base_url}{route}", timeout=REQUEST_TIMEOUT, allow_redirects=False
        )
        if response.status_code != 200:
            return None
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def fetch_api_data(base_url: str) -> tuple[bool, list[dict[str, Any]] | None, Any | None]:
    """Fetch public API status and data only when the UI is being rendered."""
    health = _fetch_json(base_url, "/health")
    if not isinstance(health, dict) or health.get("status") != "ok":
        return False, None, None
    agents = _fetch_json(base_url, "/agents")
    providers = _fetch_json(base_url, "/providers")
    normalized_agents: list[dict[str, Any]] | None = None
    if isinstance(agents, list) and all(isinstance(card, dict) for card in agents):
        normalized_agents = [dict(card) for card in agents]
    return True, normalized_agents, providers


def _safe_result(value: Any, secret: str) -> Any:
    """Redact the configured hub key from all API response strings before display."""
    if isinstance(value, str):
        return value.replace(secret, "[محجوب]") if secret else value
    if isinstance(value, list):
        return [_safe_result(item, secret) for item in value]
    if isinstance(value, dict):
        return {key: _safe_result(item, secret) for key, item in value.items()}
    return value


def format_micro_usd(value: Any) -> str:
    """Format an integer micro-USD amount without floating-point rounding."""
    if isinstance(value, bool) or not isinstance(value, int):
        return "—"
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), 1_000_000)
    return f"{sign}${whole}.{fraction:06d}"


def _admin_api_call(method: str, base_url: str, route: str, *, body: Mapping[str, Any] | None = None):
    """Call a protected admin route without exposing the key in output or errors."""
    admin_key = os.environ.get("HUB_ADMIN_KEY", "")
    if not admin_key:
        return None, "إعداد HUB_ADMIN_KEY غير موجود على خادم لوحة التحكم."
    try:
        response = requests.request(
            method,
            f"{base_url}{route}",
            headers={"X-Admin-Key": admin_key},
            json=dict(body) if body is not None else None,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=False,
        )
        return response, None
    except requests.RequestException:
        return None, "تعذر الاتصال بخدمة الإدارة. لم تُعرض تفاصيل الاعتماد."


def _render_monetization_page(st: Any, base_url: str) -> None:
    st.title("💰 لوحة أرباح المطورين والاشتراكات")
    st.info(
        "تعرض هذه اللوحة دفتر استخدام واعتمادات SQLite المحلي. نسبة 80/20 تُسجّل محاسبيًا فقط؛ "
        "لا يوجد تحصيل بطاقات أو اشتراك متكرر أو تحويل أرباح فعلي."
    )
    if not os.environ.get("HUB_ADMIN_KEY"):
        st.warning("لوحة الإدارة مغلقة. اضبط HUB_ADMIN_KEY في بيئة خادم لوحة التحكم وAPI.")
        return

    response, error = _admin_api_call("GET", base_url, "/admin/monetization/summary")
    if error:
        st.error(error)
    elif response is not None and response.status_code == 200:
        try:
            summary = response.json()
            columns = st.columns(4)
            columns[0].metric("التشغيلات المسوّاة", int(summary.get("usage_count", 0)))
            columns[1].metric("اعتمادات مستهلكة", int(summary.get("credits_charged", 0)))
            columns[2].metric("حصة المطورين المسجّلة", format_micro_usd(summary.get("developer_microusd")))
            columns[3].metric("حصة المنصة المسجّلة", format_micro_usd(summary.get("platform_microusd")))
        except (TypeError, ValueError):
            st.error("تعذر قراءة ملخص دفتر الاستخدام.")
    else:
        st.error(f"تعذر تحميل الملخص الإداري (HTTP {response.status_code if response else '—'}).")

    st.subheader("ملخص مطور")
    developer_id = st.text_input("معرّف المطور", value="universe-platform", key="revenue_developer_id")
    if st.button("عرض الأرباح المسجّلة", key="load_developer_summary") and developer_id.strip():
        response, error = _admin_api_call(
            "GET", base_url, f"/admin/developers/{quote(developer_id.strip(), safe='')}/summary"
        )
        if error:
            st.error(error)
        elif response is not None and response.status_code == 200:
            details = response.json()
            columns = st.columns(4)
            columns[0].metric("التشغيلات", int(details.get("usage_count", 0)))
            columns[1].metric("الرصيد المحاسبي للمطور", format_micro_usd(details.get("developer_microusd")))
            columns[2].metric("الإجمالي", format_micro_usd(details.get("gross_microusd")))
            columns[3].metric("حصة المنصة", format_micro_usd(details.get("platform_microusd")))
        else:
            st.error(f"تعذر تحميل بيانات المطور (HTTP {response.status_code if response else '—'}).")

    st.subheader("مراجعة manifests الوكلاء")
    response, error = _admin_api_call("GET", base_url, "/admin/agents")
    if error:
        st.error(error)
    elif response is not None and response.status_code == 200:
        records = response.json()
        if records:
            st.dataframe(records, use_container_width=True, hide_index=True)
            pending = [item.get("agent_id") for item in records if item.get("status") == "pending_review"]
            if pending:
                selected = st.selectbox("وكيل بانتظار الموافقة", pending, key="pending_agent")
                if st.button("اعتماد للتشغيل المحاسبي", key="approve_agent"):
                    approval, error = _admin_api_call(
                        "POST", base_url, f"/admin/agents/{quote(selected, safe='')}/status",
                        body={"status": "approved"},
                    )
                    if error:
                        st.error(error)
                    elif approval is not None and approval.status_code == 200:
                        st.success("تم اعتماد الوكيل للتشغيل المحاسبي المحلي.")
                        st.rerun()
                    else:
                        st.error("تعذر اعتماد الوكيل.")
        else:
            st.caption("لا توجد manifests مسجلة بعد. استخدم نقطة المزامنة الإدارية في API.")
    else:
        st.error(f"تعذر تحميل قائمة الوكلاء (HTTP {response.status_code if response else '—'}).")

    st.subheader("العملاء والاعتمادات")
    create_col, key_col = st.columns(2)
    with create_col:
        with st.form("create_customer_form"):
            client_id = st.text_input("معرّف العميل (أحرف صغيرة وأرقام وواصلات)")
            display_name = st.text_input("اسم العميل")
            create_submitted = st.form_submit_button("إنشاء حساب عميل")
        if create_submitted:
            response, error = _admin_api_call(
                "POST", base_url, "/admin/clients",
                body={"client_id": client_id, "display_name": display_name},
            )
            if error:
                st.error(error)
            elif response is not None and response.status_code == 201:
                st.success("تم إنشاء العميل.")
            else:
                st.error("تعذر إنشاء العميل؛ تحقق من المعرّف أو وجوده مسبقًا.")
    with key_col:
        with st.form("issue_customer_key_form"):
            key_client_id = st.text_input("معرّف العميل لإصدار المفتاح", key="key_client_id")
            key_label = st.text_input("اسم وصفي للمفتاح", value="default")
            key_submitted = st.form_submit_button("إصدار مفتاح عميل")
        if key_submitted:
            response, error = _admin_api_call(
                "POST", base_url, f"/admin/clients/{quote(key_client_id.strip(), safe='')}/keys",
                body={"label": key_label},
            )
            if error:
                st.error(error)
            elif response is not None and response.status_code == 201:
                issued = response.json()
                st.success("انسخ المفتاح الآن؛ لن يمكن عرضه مرة أخرى.")
                st.code(issued.get("api_key", ""), language="text")
            else:
                st.error("تعذر إصدار المفتاح للعميل المحدد.")

    with st.form("grant_customer_credits_form"):
        grant_client_id = st.text_input("معرّف العميل لإضافة اعتمادات", key="grant_client_id")
        grant_credits = st.number_input("عدد الاعتمادات", min_value=1, max_value=10_000_000, value=10, step=1)
        grant_reason = st.text_input("سبب الإضافة", value="admin_adjustment")
        grant_reference = st.text_input("مرجع فريد للمعاملة/التعديل", key="grant_reference")
        grant_submitted = st.form_submit_button("إضافة اعتمادات يدويًا")
    if grant_submitted:
        response, error = _admin_api_call(
            "POST", base_url, f"/admin/clients/{quote(grant_client_id.strip(), safe='')}/credits",
            body={"credits": int(grant_credits), "reason": grant_reason, "reference": grant_reference},
        )
        if error:
            st.error(error)
        elif response is not None and response.status_code == 200:
            result = response.json()
            st.success(f"أُضيفت {result.get('credits_added', 0)} اعتمادات؛ الرصيد الحالي {result.get('balance', 0)}.")
        else:
            st.error("تعذرت إضافة الاعتمادات.")
    st.caption("إضافة الاعتمادات يدوية وإدارية؛ لا توجد بوابة دفع أو اشتراكات تلقائية مفعّلة.")


def _render_app() -> None:
    import streamlit as st

    st.set_page_config(page_title="مركز وكلاء الذكاء الاصطناعي", page_icon="✦", layout="wide")
    page = st.sidebar.radio(
        "التنقل",
        ["دليل الوكلاء", "💰 لوحة أرباح المطورين والاشتراكات"],
    )
    if page == "💰 لوحة أرباح المطورين والاشتراكات":
        base_url = validate_api_base_url(os.environ.get("API_BASE_URL", API_BASE_URL_DEFAULT))
        _render_monetization_page(st, base_url)
        return
    st.markdown(
        """<style>
        html, body, [data-testid="stAppViewContainer"], [data-testid="stSidebar"] {
          direction: rtl; text-align: right;
        }
        [data-testid="stAppViewContainer"] { background: #f5f7fb; }
        .block-container { max-width: 1180px; padding-top: 2rem; }
        .hero { background: linear-gradient(115deg,#101b3c,#2855a6); color:#fff;
          border-radius:20px; padding:28px 32px; margin-bottom:20px; }
        .hero h1 { color:#fff; margin:0 0 8px; font-size:2rem; }
        .hero p { color:#dce7ff; margin:0; }
        .agent-card { background:#fff; border:1px solid #e5eaf3; border-radius:16px;
          padding:18px; margin:8px 0 12px; min-height:150px; box-shadow:0 5px 18px #172b4d0a; }
        .agent-card h3 { margin:0 0 6px; color:#17264b; font-size:1.1rem; }
        .tag { display:inline-block; background:#edf3ff; color:#315da8; padding:3px 10px;
          border-radius:20px; font-size:.82rem; margin-bottom:8px; }
        .muted { color:#63718a; }
        </style>""",
        unsafe_allow_html=True,
    )

    base_url = validate_api_base_url(os.environ.get("API_BASE_URL", API_BASE_URL_DEFAULT))
    local_agents = load_catalog()
    api_online, api_agents, provider_statuses = fetch_api_data(base_url)
    agents = api_agents if api_online and api_agents is not None else local_agents
    status_label = "متصل · بيانات API مباشرة" if api_online else "غير متصل · يعرض الفهرس المحلي"
    st.markdown(
        "<div class='hero'><h1>✦ مركز وكلاء الذكاء الاصطناعي</h1>"
        f"<p>اكتشف الوكلاء، اختر الإعدادات، وأرسل طلبك بأمان. حالة الخدمة: {status_label}</p></div>",
        unsafe_allow_html=True,
    )
    if not local_agents:
        st.error("تعذر تحميل agents/catalog.json أو أن تنسيقه غير صالح.")
    if not api_online:
        st.warning("واجهة API غير متاحة حالياً. يمكنك استعراض الفهرس، لكن تشغيل الوكلاء يتطلب اتصالاً بالخدمة.")

    totals = catalog_counts(agents)
    provider_count = available_provider_count(provider_statuses) if api_online else None
    metric_cols = st.columns(3)
    metric_cols[0].metric("الوكلاء", totals["agents"])
    metric_cols[1].metric("الفئات", totals["categories"])
    metric_cols[2].metric("المزودون المتاحون", provider_count if provider_count is not None else "—")

    category_names = sorted({str(item["category"]) for item in agents if item.get("category")})
    search_col, category_col = st.columns([2, 1])
    search_text = search_col.text_input("ابحث عن وكيل", placeholder="الاسم أو الوصف أو الفئة")
    selected_category = category_col.selectbox("الفئة", ["الكل", *category_names])
    needle = search_text.strip().casefold()
    visible_agents = [
        agent for agent in agents
        if (selected_category == "الكل" or agent.get("category") == selected_category)
        and (not needle or needle in " ".join(str(agent.get(key, "")) for key in ("name", "description", "category")).casefold())
    ]

    st.subheader("دليل الوكلاء")
    if not visible_agents:
        st.info("لا توجد نتائج تطابق البحث الحالي.")
    card_cols = st.columns(2)
    for index, agent in enumerate(visible_agents):
        name = html.escape(str(agent.get("name", "وكيل")))
        description = html.escape(str(agent.get("description", "")))
        category = html.escape(str(agent.get("category", "")))
        with card_cols[index % 2]:
            st.markdown(
                f"<div class='agent-card'><span class='tag'>{category}</span>"
                f"<h3>{name}</h3><p class='muted'>{description}</p></div>",
                unsafe_allow_html=True,
            )

    st.divider()
    st.subheader("تشغيل وكيل")
    if not agents:
        st.info("لا يوجد وكيل متاح للاختيار.")
        return
    agent_by_name = {f"{agent.get('name', agent.get('id'))} · {agent.get('category', '')}": agent for agent in agents}
    selected_label = st.selectbox("اختر الوكيل", list(agent_by_name))
    selected_agent = agent_by_name[selected_label]
    allowed_providers = set(selected_agent.get("allowed_providers", []))
    allowed_tools = set(selected_agent.get("allowed_tools", []))
    provider_options = [provider for provider in PROVIDER_ORDER if provider in allowed_providers]
    if not provider_options:
        st.error("لا توجد مزودات مسموحة لهذا الوكيل.")
        return
    provider = st.selectbox(
        "مزود النموذج",
        provider_options,
        format_func=lambda item: PROVIDER_LABELS[item],
    )
    statuses_by_name = {
        item.get("provider", item.get("id")): item
        for item in provider_statuses if isinstance(item, dict)
    } if isinstance(provider_statuses, list) else {}
    status = statuses_by_name.get(provider)
    if status is not None:
        if status.get("available") is True:
            st.caption(f"حالة {PROVIDER_LABELS[provider]}: متاح وفق إعدادات الخادم")
        else:
            st.caption(f"حالة {PROVIDER_LABELS[provider]}: غير متاح وفق إعدادات الخادم")

    rootless_available, rootless_message = check_rootless_docker()
    with st.form("agent_run_form"):
        prompt = st.text_area("ما المهمة التي تريد من الوكيل تنفيذها؟", height=120, max_chars=8_000)
        st.markdown("**الأدوات — معطّلة افتراضياً**")
        web_enabled = st.checkbox(
            "بحث الويب",
            value=False,
            disabled="search_web" not in allowed_tools,
            help="متاح فقط للوكلاء المصرّح لهم به.",
        )
        file_enabled = st.checkbox(
            "تحليل الملفات",
            value=False,
            disabled=(not api_online or not bool(os.environ.get("HUB_API_KEY"))),
            help="يتطلب مفتاح عميل ورصيدًا؛ الملف يُحلل في الذاكرة ولا يُحفظ على الخادم.",
        )
        uploaded_file = st.file_uploader(
            "اختر ملفًا نصيًا أو PDF (حتى 2 ميغابايت)",
            type=["txt", "md", "csv", "json", "yaml", "yml", "py", "js", "ts", "html", "css", "sql", "pdf"],
        ) if file_enabled else None
        code_enabled = st.checkbox(
            "تنفيذ Python المعزول",
            value=False,
            disabled=("execute_python" not in allowed_tools or not rootless_available),
            help="يتطلب تصريح الوكيل وDocker rootless وصورة التنفيذ المحلية.",
        )
        if "execute_python" in allowed_tools:
            st.caption(rootless_message)
        web_query = st.text_input("عبارة البحث (اختياري — تستخدم نص الطلب افتراضياً)") if web_enabled else ""
        code = st.text_area("شيفرة Python للتنفيذ داخل الحاوية المعزولة", height=140) if code_enabled else ""
        submitted = st.form_submit_button("إرسال الطلب", type="primary", disabled=not api_online)

    if submitted:
        selected_tools: list[str] = []
        if web_enabled:
            selected_tools.append("search_web")
        if code_enabled:
            selected_tools.append("execute_python")
        headers: dict[str, str] = {}
        hub_api_key = os.environ.get("HUB_API_KEY", "")
        if hub_api_key:
            headers["X-API-Key"] = hub_api_key
        effective_prompt = prompt
        file_billing: dict[str, Any] | None = None
        if file_enabled:
            if uploaded_file is None:
                st.error("اختر ملفًا لتحليله أو أوقف خيار تحليل الملفات.")
                return
            try:
                analysis_response = requests.post(
                    f"{base_url}/tools/analyze",
                    headers=headers,
                    files={"file": (uploaded_file.name, uploaded_file.getvalue(), uploaded_file.type or "application/octet-stream")},
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=False,
                )
            except requests.RequestException:
                st.error("تعذر الاتصال بخدمة تحليل الملفات.")
                return
            if analysis_response.status_code >= 300:
                st.error(f"تعذر تحليل الملف أو أن الرصيد/الموافقة غير كافيين (HTTP {analysis_response.status_code}).")
                return
            try:
                analysis = _safe_result(analysis_response.json(), hub_api_key)
                extracted = analysis.get("extracted_text", "")
                file_billing = analysis.get("billing")
            except (ValueError, AttributeError):
                st.error("أعادت خدمة تحليل الملفات استجابة غير صالحة.")
                return
            if not isinstance(extracted, str):
                st.error("تعذر استخراج نص صالح من الملف.")
                return
            remaining = 7_800 - len(prompt) - 80
            if remaining <= 0:
                st.error("قصّر نص الطلب لإتاحة مساحة لمحتوى الملف بعد تحليله.")
                return
            effective_prompt = (
                f"{prompt.rstrip()}\n\n[محتوى مستخرج من الملف {uploaded_file.name}]\n"
                f"{extracted[:remaining]}"
            )
        try:
            payload = build_run_payload(
                selected_agent,
                provider,
                effective_prompt,
                selected_tools,
                web_query=web_query,
                code=code,
            )
        except ValueError as exc:
            st.error(str(exc))
            return
        endpoint = f"{base_url}/agents/{selected_agent['id']}/run"
        try:
            response = requests.post(
                endpoint,
                json=payload,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        except requests.RequestException:
            st.error("تعذر الاتصال بالخادم. لم يتم عرض تفاصيل الاتصال أو بيانات الاعتماد.")
            return
        if response.status_code >= 300:
            if response.status_code in {401, 503}:
                st.error("رفض الخادم الطلب أو أن التشغيل الموثّق غير مهيأ. راجع إعداد الخادم دون إدخال الأسرار هنا.")
            else:
                st.error(f"تعذر إكمال الطلب (HTTP {response.status_code}).")
            return
        try:
            result = _safe_result(response.json(), hub_api_key)
        except ValueError:
            st.error("أعاد الخادم استجابة غير صالحة.")
            return
        st.success("اكتمل الطلب.")
        if file_billing:
            st.caption(f"تحليل الملف: {file_billing.get('credits_charged', 0)} اعتماد محلي.")
        st.json(result)
        with st.expander("تصدير التكامل — Python و cURL"):
            st.caption("الأمثلة تقرأ HUB_API_KEY من متغير البيئة فقط؛ لا تُدرج قيمة المفتاح.")
            st.code(make_python_export(base_url, selected_agent["id"], payload), language="python")
            st.code(make_curl_export(base_url, selected_agent["id"], payload), language="bash")

    if not submitted:
        # Keep examples available before running; reflect currently selected options safely.
        # Widgets inside forms are committed on submit; exports use a safe no-tool draft.
        try:
            sample_payload = build_run_payload(selected_agent, provider, "اكتب طلبك هنا")
            with st.expander("تصدير مثال Python و cURL"):
                st.caption("عدّل الطلب والأدوات في النماذج؛ HUB_API_KEY يُقرأ من البيئة فقط.")
                st.code(make_python_export(base_url, selected_agent["id"], sample_payload), language="python")
                st.code(make_curl_export(base_url, selected_agent["id"], sample_payload), language="bash")
        except ValueError:
            pass


if __name__ == "__main__":
    _render_app()
